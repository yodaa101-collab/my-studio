"""Extract one guarded pose preview under the shared inference lock."""

import argparse
import msvcrt
from pathlib import Path

import qwen_staged_monitor

ROOT = qwen_staged_monitor.ROOT


def load_monitor():
    return qwen_staged_monitor


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("cancel_file", type=Path)
    parser.add_argument("--evidence", action="store_true")
    parser.add_argument("--baseline-crop", action="store_true")
    parser.add_argument("--pose-fp32", action="store_true")
    args = parser.parse_args()
    monitor = load_monitor()
    staging = ROOT / "qwen-stage"
    staging.mkdir(parents=True, exist_ok=True)
    with (staging / "runner.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            monitor.emit("run_error", message="Another My Studio job is running. Wait for it to finish.")
            return 1
        flags = [str(args.reference), str(args.output)]
        if args.evidence:
            flags.append("--evidence")
        if args.baseline_crop:
            flags.append("--baseline-crop")
        if args.pose_fp32:
            flags.append("--pose-fp32")
        result = monitor.monitor("qwen-stage0-pose.py", flags,
                                 args.output.parent, args.cancel_file)
        monitor.write_json(args.output.parent / "results.json", result)
        if result["outcome"] != "pass":
            return 1
        if not args.output.is_file() or not args.output.stat().st_size:
            monitor.emit("run_error", message="Pose extraction did not produce an image.")
            return 1
        monitor.emit("pose_ready", image=str(args.output))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
