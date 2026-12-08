"""Run local workflows in a private, owned ComfyUI worker."""
from dataclasses import dataclass
import json
import msvcrt
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

from memguard import Guard, Limits, Rules, windows_reader
import qwen_staged_monitor as monitor
from release_backend import COMFY, comfy_python, read_workflow, setup_guide
from studio_paths import DATA_DIR, output_folder

ROOT = DATA_DIR
ENGINES = {
    "mage": ("mage-edit-turbo-local-fp8te-keep-aspect-025mp", "42", "Mage-Edit"),
    "klein": ("flux", "13", "Klein-Image"),
    "upscale": ("upscale", "9", "RealESRGAN"),
}


class RunnerBusy(RuntimeError):
    """Another inference job holds the runner lock."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass(frozen=True)
class PresetRequest:
    engine: str
    image: Path | None
    prompt: str
    seed: int
    scale: int
    references: tuple[Path, ...] = ()
    high_detail: bool = False
    mask: Path | None = None
    quality: tuple = ()       # effective quality settings (quality_modes.resolve); empty = preset graph unchanged


def build_workflow(request, source_name, reference_names=()):
    stem, output, label = ENGINES[request.engine]
    quality = dict(request.quality)
    if request.engine == "mage" and (request.high_detail or quality.get("megapixels") == 0.5):
        stem = "mage-edit-turbo-local-fp8te-keep-aspect-05mp"
    graph = read_workflow(stem)
    graph[output]["inputs"]["filename_prefix"] = label
    if request.engine == "mage":
        graph["10"]["inputs"]["image"] = source_name
        graph["4"]["inputs"]["value"] = request.prompt
        for node, name in zip(("11", "12"), reference_names):
            graph[node]["inputs"]["image"] = name
        conditioning = ("20", "21", "23")[len(reference_names)]
        graph["40"]["inputs"].update(seed=request.seed, positive=[conditioning, 0],
                                     negative=[conditioning, 1], latent_image=[conditioning, 2])
    elif request.engine == "klein":
        graph["4"]["inputs"]["text"] = request.prompt
        graph["9"]["inputs"]["noise_seed"] = request.seed
        for node in ("7", "8"):
            graph[node]["inputs"].update(width=512, height=512)
        # The installed SafetyChecker declares image and threshold only.
        graph["98"]["inputs"].pop("cuda", None)
    else:
        graph["15"]["inputs"]["image"] = source_name
        graph["24"]["inputs"]["value"] = float(request.scale)
    if quality:   # Phase 12 quality modes (Claude): steps / sampler / scheduler / CFG / Klein size
        from quality_modes import apply_to_graph
        apply_to_graph(request.engine, graph, quality)
    # Drop inactive source placeholders, retaining the preset's safety path.
    keep = set()
    pending = [output]
    while pending:
        key = pending.pop()
        if key in keep:
            continue
        keep.add(key)
        pending.extend(value[0] for value in graph[key]["inputs"].values()
                       if isinstance(value, list) and len(value) == 2
                       and isinstance(value[0], str) and value[0] in graph)
    return {key: node for key, node in graph.items() if key in keep}, output, label


class LocalPresetWorker:
    def run(self, request, emit, cancelled, *, warmup_only=False):
        if request.engine not in ENGINES:
            raise ValueError("Select an installed local engine.")
        if not 0 <= request.seed < 2**64 or request.scale not in (2, 4):
            raise ValueError("Check the seed and upscaling factor.")
        if request.engine != "klein" and (request.image is None or not request.image.is_file()):
            raise ValueError("Select an existing input image.")
        if request.references and (request.engine != "mage" or len(request.references) > 2):
            raise ValueError("Mage accepts up to two optional reference images.")
        if any(not reference.is_file() for reference in request.references):
            raise ValueError("Select existing reference images.")
        if request.mask is not None and (request.engine != "mage" or not request.mask.is_file()):
            raise ValueError("Select an existing region mask for Mage.")
        if request.engine != "upscale" and not request.prompt.strip():
            raise ValueError("Enter a prompt or edit instruction.")
        if cancelled.is_set():
            return
        guidance = setup_guide(request.engine)
        if guidance:
            raise RuntimeError(guidance)
        staging = ROOT / "qwen-stage"
        staging.mkdir(parents=True, exist_ok=True)
        with (staging / "runner.lock").open("a+b") as lock:
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise RunnerBusy("Another image job is already using the graphics chip (for example the Qwen editor or a "
                                   "benchmark). Only one runs at a time to protect memory; press Run again when it finishes.") from None
            self._run_owned(request, monitor, emit, cancelled, warmup_only)

    def _run_owned(self, request, monitor, emit, cancelled, warmup_only):
        check = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
             "if (Get-Process -Name 'AI Playground','My Studio' -ErrorAction SilentlyContinue) { exit 3 }"],
            creationflags=subprocess.CREATE_NO_WINDOW, capture_output=True, timeout=10,
        )
        if check.returncode:
            raise RuntimeError("Close Intel AI Playground first." if check.returncode == 3
                               else "Could not check whether Intel AI Playground is open.")
        python = comfy_python()
        run = ROOT / "phase6-out" / f"studio-{uuid4().hex}"
        inputs, outputs, user_dir = (run / name for name in ("input", "output", "user"))
        for directory in (inputs, outputs, user_dir):
            directory.mkdir(parents=True)
        staged = []
        if request.image is not None and request.engine != "klein":
            staged.append((request.image, f"source{request.image.suffix.lower()}"))
        staged.extend((reference, f"reference-{number}{reference.suffix.lower()}")
                      for number, reference in enumerate(request.references, start=2))
        source_name = staged[0][1] if staged else None
        graph, output_id, label = build_workflow(request, source_name, tuple(name for _, name in staged[1:]))
        token = secrets.token_urlsafe(32)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        opener = build_opener(ProxyHandler({}), NoRedirect)

        def call(route, payload=None, timeout=2):
            data = None if payload is None else json.dumps(payload).encode("utf-8")
            endpoint = Request(f"http://127.0.0.1:{port}{route}", data=data,
                               headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
            with opener.open(endpoint, timeout=timeout) as response:
                return json.load(response)

        log = run / "worker.log"
        reader = windows_reader()
        limits = Limits()
        settle_deadline = time.monotonic() + 20
        waiting = False
        while Rules(reader(), limits).preflight():
            if cancelled.is_set():
                return
            if time.monotonic() >= settle_deadline:
                break
            if not waiting:
                emit("stage", "Waiting for Windows memory to recover")
                waiting = True
            cancelled.wait(0.5)
        guard = Guard(reader, lambda *_args, **_fields: None, limits)

        def stopped():
            if guard.triggered.is_set():
                rule = guard.abort["rule"]
                reason = {
                    "preflight_free_ram": "Available RAM is below the safe starting threshold",
                    "preflight_commit": "Windows memory commit is too high to start",
                    "soft_free_ram": "Available RAM stayed too low",
                    "hard_free_ram": "Available RAM fell below the emergency threshold",
                    "hard_commit": "Windows approached its commit limit",
                }.get(rule, rule)
                raise RuntimeError(f"Memory guard stopped the job. {reason}.\nLog: {log}")
            return cancelled.is_set()

        job = process = None
        output = None
        try:
            guard.start()
            if stopped():
                return
            if not warmup_only:
                for original, name in staged:
                    shutil.copyfile(original, inputs / name)
            cache = ROOT / "phase6-out/.numba-cache"
            cache.mkdir(exist_ok=True)
            env = monitor.worker_environment()
            env.update(AIPG_LOOPBACK_TOKEN=token, NUMBA_CACHE_DIR=str(cache))
            args = [
                "--listen", "127.0.0.1", "--port", str(port),
                "--input-directory", str(inputs), "--output-directory", str(outputs),
                "--user-directory", str(user_dir), "--temp-directory", str(run / "temp"),
                "--lowvram", "--reserve-vram", "6",
                "--disable-auto-launch", "--disable-api-nodes", "--disable-all-custom-nodes",
                "--whitelist-custom-nodes", "aipg-auth", "SafetyChecker", "ComfyMath",
            ]
            emit("stage", "Starting the local ComfyUI worker")
            job = monitor.StageJob()
            with log.open("wb") as stream:
                process = monitor.launch_in_job(job, COMFY / "main.py", args, stream,
                                                python=python, cwd=COMFY, env=env)
            deadline = time.monotonic() + 90
            while not stopped():
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError(f"The local ComfyUI worker did not start.\nLog: {log}")
                try:
                    stats = call("/system_stats")
                    break
                except (URLError, TimeoutError):
                    cancelled.wait(0.25)
            else:
                return
            if not any("xpu" in str(device.get("type", "")).lower() for device in stats.get("devices", [])):
                raise RuntimeError(f"ComfyUI did not report an Intel XPU device.\nLog: {log}")
            if warmup_only:
                classes = call("/object_info", timeout=10)
                expected = {node["class_type"] for node in graph.values()}
                missing = expected.difference(classes)
                if missing:
                    raise RuntimeError(f"ComfyUI is missing required nodes: {', '.join(sorted(missing))}")
                emit("stage", "Authenticated local worker and installed nodes verified")
                return
            if stopped():
                return
            try:
                prompt_id = call("/prompt", {"prompt": graph}, timeout=10)["prompt_id"]
            except HTTPError as error:
                detail = error.read(2048).decode("utf-8", errors="replace")
                raise RuntimeError(f"ComfyUI could not accept the preset.\n{detail}\nLog: {log}") from None
            emit("stage", {"mage": "Editing with Mage", "klein": "Generating with Klein",
                           "upscale": "Upscaling with Real-ESRGAN"}[request.engine])
            while not stopped():
                if process.poll() is not None:
                    raise RuntimeError(f"The local worker exited before export.\nLog: {log}")
                try:
                    result = call(f"/history/{prompt_id}").get(prompt_id)
                except (URLError, TimeoutError):
                    result = None
                if result:
                    if result.get("status", {}).get("status_str") != "success":
                        raise RuntimeError(f"ComfyUI could not complete the preset.\nLog: {log}")
                    images = result.get("outputs", {}).get(output_id, {}).get("images", [])
                    for item in images:
                        candidate = (outputs / item.get("subfolder", "") / item["filename"]).resolve()
                        if candidate.is_relative_to(outputs.resolve()) and candidate.is_file():
                            output = candidate
                            break
                    if output is None:
                        raise RuntimeError(f"The worker did not produce an export.\nLog: {log}")
                    break
                cancelled.wait(0.25)
        finally:
            try:
                if job is not None:
                    job.close()
                if process is not None:
                    process.wait(timeout=12)
            finally:
                guard.close()
                report = guard.record()
                try:
                    report["after_cleanup"] = reader().record(guard.baseline)
                except (OSError, RuntimeError):
                    pass
                (run / "memory.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
                for _, name in staged:
                    (inputs / name).unlink(missing_ok=True)
        if output is None or cancelled.is_set():
            return
        emit("stage", "Exporting image")
        folder = output_folder()
        folder.mkdir(parents=True, exist_ok=True)
        destination = folder / f"MyStudio-{label}-{run.name[-12:]}.png"
        temporary = destination.with_suffix(".part")
        try:
            if request.mask is None:
                shutil.copyfile(output, temporary)
            else:
                emit("stage", "Preserving pixels outside the mask")
                composite_job = monitor.StageJob()
                try:
                    with (run / "region.log").open("wb") as compositing_log:
                        process = monitor.launch_in_job(
                            composite_job, "studio_region.py",
                            [str(request.image), str(output), str(request.mask), str(temporary)],
                            compositing_log, python=python,
                        )
                        returncode = process.wait(timeout=30)
                finally:
                    composite_job.close()
                if returncode:
                    raise RuntimeError(f"Region export failed. Check that the mask matches the source dimensions and has a white region.\nLog: {run / 'region.log'}")
            if not cancelled.is_set():
                temporary.rename(destination)
                emit("saved", destination)
        finally:
            temporary.unlink(missing_ok=True)
