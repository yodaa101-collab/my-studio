"""Run each Qwen stage in a separate Windows process under memguard."""
import argparse
import base64
import ctypes
from ctypes import wintypes
import json
import math
import msvcrt
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

from memguard import Guard, Limits, windows_reader
import dataclasses
QWEN_LIMITS = Limits(
    interval=0.25, preflight_free=16 * 10**9, preflight_commit_ratio=0.45,
    hard_commit_ratio=0.85, commit_reserve=8 * 10**9,
    hard_free=750 * 10**6, hard_samples=1,
    soft_free=2 * 10**9, soft_seconds=3, soft_window=15, case_seconds=900,
)
from qwen_staged_common import MERGED
from release_backend import ASSETS
from studio_paths import DATA_DIR

ROOT = DATA_DIR
RESULTS = ROOT / "qwen-staged-results.json"


def emit(event, **fields):
    print(json.dumps({"event": event, **fields}), flush=True)


class BasicJobLimits(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD)]


class ExtendedJobLimits(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", BasicJobLimits),
                ("IoInfo", ctypes.c_uint64 * 6),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t)]


class StageJob:
    def __init__(self):
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                                    ctypes.c_void_p, wintypes.DWORD]
        kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel = kernel
        self.handle = kernel.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = ExtendedJobLimits()
        limits.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(self.handle, 9, ctypes.byref(limits),
                                              ctypes.sizeof(limits)):
            error = ctypes.get_last_error()
            self.close()
            raise ctypes.WinError(error)

    def attach(self, process):
        if not self.kernel.AssignProcessToJobObject(self.handle, int(process._handle)):
            raise ctypes.WinError(ctypes.get_last_error())

    def close(self):
        if not self.kernel.CloseHandle(self.handle):
            raise ctypes.WinError(ctypes.get_last_error())


def worker_environment():
    env = {name: value for name, value in os.environ.items() if not name.lower().endswith("_proxy")}
    env.pop("MYSTUDIO_ISOLATION", None)
    env.update(
        PYTHONPATH=str(ASSETS / "worker_isolation"),
        PYTHONNOUSERSITE="1",
        HF_HUB_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        TRANSFORMERS_OFFLINE="1",
        DO_NOT_TRACK="1",
        ONEAPI_DEVICE_SELECTOR="level_zero:0",
    )
    return env


_BOOTSTRAP = (
    "import os, runpy, sys; "
    "sys.exit('My Studio worker isolation did not load') "
    "if os.environ.get('MYSTUDIO_ISOLATION') != 'enabled' else None; "
    "sys.argv = sys.argv[1:]; "
    "sys.path.insert(0, os.path.dirname(sys.argv[0])); "
    "runpy.run_path(sys.argv[0], run_name='__main__')"
)


def launch_in_job(job, script, args, log, *, python=sys.executable, cwd=ASSETS, env=None):
    resume = ctypes.WinDLL("ntdll").NtResumeProcess
    resume.argtypes = [wintypes.HANDLE]
    resume.restype = ctypes.c_long
    create_suspended = 0x00000004
    command = [str(python), "-B", "-u", "-c", _BOOTSTRAP, str(ASSETS / script), *args]
    if getattr(sys, "frozen", False):
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    try:
        process = subprocess.Popen(command, cwd=cwd, env=worker_environment() if env is None else env,
                                   stdout=log, stderr=subprocess.STDOUT,
                                   creationflags=subprocess.CREATE_NO_WINDOW | create_suspended)
    finally:
        if getattr(sys, "frozen", False):
            ctypes.windll.kernel32.SetDllDirectoryW(sys._MEIPASS)
    try:
        job.attach(process)
        status = resume(int(process._handle))
        if status:
            raise RuntimeError(f"Could not resume stage process (NTSTATUS {status & 0xffffffff:#x}).")
    except BaseException:
        process.kill()
        process.wait(timeout=10)
        raise
    return process


def monitor(script, args, directory, cancel_file):
    result = {"stage": script, "outcome": "failed"}
    phase_path = directory / "sample-phase.jsonl"
    reader = windows_reader()
    phases = {}
    last_phase = None

    def read_memory():
        nonlocal last_phase
        snapshot = reader()
        if script == "qwen-stage2-sample.py":
            phase = last_phase or {"phase": "Starting model worker"}
            try:
                contents = phase_path.read_text(encoding="utf-8")
                complete = contents[:contents.rfind("\n")].splitlines() if "\n" in contents else []
                if complete:
                    phase = json.loads(complete[-1])
            except (OSError, ValueError):
                pass
            if phase != last_phase:
                try:
                    emit("sample_progress", **phase)
                except OSError:
                    pass
                last_phase = phase
            metrics = phases.setdefault(phase["phase"], {
                "peak_commit_bytes": 0, "min_free_ram_bytes": snapshot.free_ram_bytes,
                "first_sample": snapshot.timestamp, "samples": 0,
            })
            metrics["peak_commit_bytes"] = max(metrics["peak_commit_bytes"], snapshot.committed_bytes)
            metrics["min_free_ram_bytes"] = min(metrics["min_free_ram_bytes"], snapshot.free_ram_bytes)
            metrics["last_sample"] = snapshot.timestamp
            metrics["samples"] += 1
        return snapshot

    guard = Guard(read_memory, emit, QWEN_LIMITS)
    process = None
    job = None
    log_path = directory / Path(script).with_suffix(".log")
    result["log"] = str(log_path)
    try:
        if cancel_file and cancel_file.exists():
            result["outcome"] = "cancelled"
        elif guard.start() and not guard.triggered.is_set():
            job = StageJob()
            emit("stage_start", stage=script, log=str(log_path))
            with log_path.open("wb") as log:
                # The venv launcher can spawn Python before job assignment. A suspended
                # launch keeps the entire process tree inside the job from its first instruction.
                process = launch_in_job(job, script, args, log)
                while process.poll() is None:
                    if cancel_file and cancel_file.exists():
                        result["outcome"] = "cancelled"
                        break
                    if guard.triggered.wait(0.1):
                        break
                if result["outcome"] != "cancelled" and not guard.triggered.is_set() and process.returncode == 0:
                    result["outcome"] = "pass"
    except KeyboardInterrupt:
        result["outcome"] = "cancelled"
    except Exception as error:
        result["error"] = str(error) or type(error).__name__
    finally:
        try:
            if job is not None:
                job.close()
            if process is not None:
                process.wait(timeout=10)
        except (Exception, KeyboardInterrupt) as error:
            result["cleanup_error"] = str(error) or type(error).__name__
        finally:
            guard.close()
            result.update(
                seconds=round(time.monotonic() - guard.baseline.monotonic, 3),
                exit_code=process.returncode if process else None,
                peak_commit_bytes=guard.peak.committed_bytes,
                start_limit_bytes=guard.baseline.commit_limit_bytes,
                max_limit_growth_bytes=guard.max_limit_growth,
                min_free_ram_bytes=guard.lowest,
                rule_fired=guard.abort["rule"] if guard.abort else None,
                memory_guard=guard.record(),
            )
            if guard.abort:
                result["outcome"] = "aborted"
            if "cleanup_error" in result:
                result["outcome"] = "failed"
    if phases:
        result["phase_memory"] = phases
    emit("stage_end", **{key: value for key, value in result.items() if key != "memory_guard"})
    return result


def write_json(path, report):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def write_results(report):
    write_json(Path(report["stage_directory"]) / "results.json", report)
    write_json(RESULTS, report)


def finish_interrupted_report(path, outcome):
    report = json.loads(path.read_text(encoding="utf-8"))
    if report["outcome"] != "running":
        return
    report["outcome"] = outcome
    write_json(path, report)
    with (path.parent.parent / "runner.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return
        if RESULTS.is_file():
            latest = json.loads(RESULTS.read_text(encoding="utf-8"))
            if latest["run_id"] == report["run_id"]:
                write_json(RESULTS, report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("input", "ref2", "ref3", "output-dir"):
        parser.add_argument(f"--{name}", type=Path)
    prompt = parser.add_mutually_exclusive_group()
    prompt.add_argument("--prompt")
    prompt.add_argument("--prompt-base64", help=argparse.SUPPRESS)
    parser.add_argument("--negative")
    parser.add_argument("--aspect", choices=("1:1", "4:3", "3:4", "16:9", "9:16"))
    parser.add_argument("--pose-reference", action="store_true")
    parser.add_argument("--cancel-file", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--novram", action="store_true", help="Use minimal XPU weight residency.")
    variant = parser.add_mutually_exclusive_group()
    variant.add_argument("--merged", action="store_true")
    variant.add_argument("--base-only", action="store_true")
    parser.add_argument("--reserve-vram", type=float, default=12.0)
    parser.add_argument("--paging-tolerant", action="store_true", help="Compatibility name for the responsive Qwen memory profile.")
    args = parser.parse_args()
    if args.pose_reference and not args.ref2:
        parser.error("--pose-reference requires --ref2")
    if args.seed is not None and not 0 <= args.seed < 2**64:
        parser.error("--seed must be an unsigned 64-bit integer")
    if args.prompt_base64 is not None:
        try:
            args.prompt = base64.b64decode(args.prompt_base64, validate=True).decode("utf-8")
        except ValueError:
            parser.error("--prompt-base64 must encode UTF-8 text")
    encode_args = []
    for name in ("input", "ref2", "ref3"):
        path = getattr(args, name)
        if path is not None:
            if not path.is_file():
                parser.error(f"--{name} file not found: {path}")
            encode_args.extend((f"--{name}", str(path.resolve())))
    for name in ("prompt", "negative", "seed"):
        value = getattr(args, name)
        if value is not None:
            encode_args.append(f"--{name}={value}")
    output_dir = args.output_dir.resolve() if args.output_dir else ROOT / "phase6-out"
    emit("guard_profile", profile="responsive-qwen", limits=dataclasses.asdict(QWEN_LIMITS))
    if not math.isfinite(args.reserve_vram) or args.reserve_vram < 0:
        parser.error("--reserve-vram must be finite and nonnegative")
    if args.merged and not (MERGED.is_file() and MERGED.with_suffix(".json").is_file()):
        parser.error(f"Missing verified merged checkpoint or manifest: {MERGED}")
    sample_args = ["--reserve-vram", str(args.reserve_vram), "--output-dir", str(output_dir)]
    if args.novram:
        sample_args.append("--novram")
    if args.merged:
        sample_args.append("--merged")
    if args.base_only:
        sample_args.append("--base-only")
    staging = ROOT / "qwen-stage"
    staging.mkdir(parents=True, exist_ok=True)
    with (staging / "runner.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            emit("run_error", message="Another staged Qwen edit is already running.")
            return 1

        directory = staging / uuid4().hex[:12]
        directory.mkdir()
        report = {"run_id": directory.name, "stage_directory": str(directory),
                  "novram": args.novram, "merged": args.merged, "base_only": args.base_only,
                  "reserve_vram": args.reserve_vram, "outcome": "running", "stages": []}
        if args.cancel_file:
            write_json(args.cancel_file.with_name("report-location.json"),
                       {"path": str(directory / "results.json")})
        write_results(report)
        emit("run_started", report=str(directory / "results.json"))
        stage_args = ["--stage-dir", str(directory)]
        stages = []
        if args.aspect:
            encode_args.append(f"--aspect={args.aspect}")
        if args.pose_reference:
            pose = directory / "pose.png"
            stages.append(("qwen-stage0-pose.py", [str(args.ref2), str(pose)]))
            encode_args = [flag for flag in encode_args if not flag.startswith("--ref2=")]
            encode_args.append(f"--ref2={pose}")
        stages += [
            ("qwen-stage1-encode.py", stage_args + encode_args),
            ("qwen-stage2-sample.py", stage_args + sample_args),
        ]
        for script, arguments in stages:
            try:
                result = monitor(script, arguments, directory, args.cancel_file)
            except KeyboardInterrupt:
                result = {"stage": script, "outcome": "cancelled"}
            except Exception as error:
                result = {"stage": script, "outcome": "failed",
                          "error": str(error) or type(error).__name__}
            report["stages"].append(result)
            if result["outcome"] != "pass":
                report["outcome"] = result["outcome"]
            write_results(report)
            if result["outcome"] != "pass":
                return 1

        prefix = output_dir / f"qwen-staged-{directory.name}"
        report["edit"] = str(prefix.with_suffix(".png"))
        report["scaled_input"] = str(prefix.with_name(prefix.name + "-input-scaled.png"))
        if args.cancel_file and args.cancel_file.exists():
            report["outcome"] = "cancelled"
            write_results(report)
            return 1
        if not Path(report["edit"]).is_file():
            report["outcome"] = "failed"
            report["error"] = "The sampling worker did not save the output image."
            write_results(report)
            emit("run_error", message=report["error"])
            return 1
        report["outcome"] = "pass"
        write_results(report)
        emit("completed", edit=report["edit"])
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
