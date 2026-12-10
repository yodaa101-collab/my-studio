"""My Studio Advanced Edit desktop interface and local worker adapter."""
import base64
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import queue
import shutil
import subprocess
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from uuid import uuid4

from memguard import windows_reader
from pose_geometry import approval_block
from pose_preview import load_monitor
from release_backend import comfy_python, merged_available, setup_guide
from studio_paths import DATA_DIR, output_folder

ASPECTS = ("Original", "1:1", "4:3", "3:4", "16:9", "9:16")
MODES = ("Image edit", "Pose transfer")
STAGES = {
    "qwen-stage0-pose.py": "Extracting pose",
    "qwen-stage1-encode.py": "Encoding images and instruction",
    "qwen-stage2-sample.py": "Generating and decoding image",
}


@dataclass(frozen=True)
class EditRequest:
    image: Path
    reference: Path | None
    instruction: str
    seed: int
    aspect: str
    pose: bool
    compiled: bool = False    # True: instruction already holds the prompt compiler's picture roles (no prefix)


POSE_PREFIX = ("Picture 1 is the source image. Picture 2 is the approved pose skeleton. "
               "Use the poses from picture 2 and preserve the identities from picture 1. ")


def worker_prompt(instruction, pose, compiled):
    """The exact text the Qwen worker receives (used by the worker and by prompt history)."""
    return POSE_PREFIX + instruction if pose and not compiled else instruction


def image_signature(path):
    info = path.stat()
    return path.resolve(), info.st_size, info.st_mtime_ns, info.st_ino


class LocalWorker:
    """Run an edit and report progress through the supplied event callback."""

    def run(self, request, emit, cancelled, *, preview=None):
        guide = setup_guide("pose-preview" if preview is not None else "qwen-pose" if request.pose else "qwen-ref")
        if guide:
            raise RuntimeError(guide)
        python = comfy_python()
        check = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
             "if (Get-Process -Name 'AI Playground' -ErrorAction SilentlyContinue) { exit 3 }"],
            creationflags=subprocess.CREATE_NO_WINDOW, capture_output=True, timeout=10,
        )
        if check.returncode == 3:
            raise RuntimeError("Close the AI Playground window before running an edit.")
        if check.returncode:
            raise RuntimeError("Could not check whether AI Playground is running.")
        if cancelled.is_set():
            return
        monitor = load_monitor()
        output = DATA_DIR / "runs" / f"advanced-{uuid4().hex}"
        output.mkdir(parents=True)
        cancel_file = output / "cancel.request"
        if preview is not None:
            script = "pose_preview.py"
            flags = [str(preview[0]), str(output / "pose.png"), str(cancel_file)]
        else:
            script = "qwen_staged_monitor.py"
            prompt = worker_prompt(request.instruction, request.pose, request.compiled)
            prompt64 = base64.b64encode(prompt.encode("utf-8")).decode("ascii")
            flags = ["--novram", "--paging-tolerant", "--input", str(request.image),
                     "--seed", str(request.seed), "--output-dir", str(output),
                     f"--prompt-base64={prompt64}", "--cancel-file", str(cancel_file)]
            if merged_available():
                flags.append("--merged")
            if request.reference:
                flags += ["--ref2", str(request.reference)]
            if request.aspect != "Original":
                flags += ["--aspect", request.aspect]
        job = monitor.StageJob()
        process = None
        result = None
        report_path = None
        cancel_deadline = None
        failure = "See the run log for details."
        log = output / "runner.log"
        try:
            with log.open("wb") as stream:
                process = monitor.launch_in_job(
                    job, monitor.ASSETS / script, flags, stream, python=python, env=monitor.worker_environment()
                )
            with log.open(encoding="utf-8", errors="replace") as stream:
                while True:
                    if cancelled.is_set() and cancel_deadline is None:
                        cancel_file.touch()
                        cancel_deadline = time.monotonic() + 12
                    if cancel_deadline is not None and time.monotonic() >= cancel_deadline:
                        break
                    offset = stream.tell()
                    line = stream.readline()
                    if not line.endswith("\n"):
                        if process.poll() is not None:
                            break
                        stream.seek(offset)
                        time.sleep(0.15)
                        continue
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if event.get("event") == "run_started":
                        report_path = Path(event["report"])
                    elif event.get("event") == "run_error":
                        failure = event["message"]
                    elif event.get("event") == "stage_start":
                        emit("stage", STAGES[event["stage"]])
                    elif event.get("event") == "sample_progress":
                        current = event.get("current")
                        label = event["phase"]
                        if current is not None:
                            label += f" ({current}/{event['total']})"
                        emit("stage", label)
                    elif event.get("event") == "stage_end" and event["outcome"] != "pass":
                        rule = event.get("rule_fired") or ""
                        reason = event.get("error") or {
                            "preflight_free_ram": "Available RAM is below the safe starting threshold",
                            "preflight_commit": "System memory commit is already too high",
                            "hard_free_ram": "Stopped to keep Windows responsive because available RAM fell too low",
                            "soft_free_ram": "Stopped after sustained low available RAM",
                            "hard_commit": "Stopped because Windows was approaching its memory commit limit",
                        }.get(rule, rule or event["outcome"])
                        stage_log = event.get("log")
                        failure = f"{STAGES[event['stage']]}: {reason}."
                        if stage_log:
                            failure += f"\nStage log: {stage_log}"
                    elif event.get("event") == "completed":
                        result = Path(event["edit"])
                    elif event.get("event") == "pose_ready":
                        result = Path(event["image"])
            if not cancelled.is_set() and (process.returncode or result is None or not result.is_file()):
                raise RuntimeError(f"{failure}\n\nRun log: {log}")
        finally:
            job.close()
            if process is not None:
                process.wait(timeout=15)
            locator = output / "report-location.json"
            if report_path is None and locator.is_file():
                report_path = Path(json.loads(locator.read_text(encoding="utf-8"))["path"])
            if report_path is not None and report_path.is_file():
                outcome = "cancelled" if cancelled.is_set() else "interrupted"
                monitor.finish_interrupted_report(report_path, outcome)
            if cancelled.is_set() and log.is_file():
                with log.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps({"event": "cancelled"}) + "\n")
        if cancelled.is_set():
            return
        if preview is not None:
            emit("pose_ready", (preview, result))
            return
        emit("stage", "Exporting image")
        folder = output_folder()
        folder.mkdir(parents=True, exist_ok=True)
        destination = folder / f"Qwen-Edit-{request.image.stem[:80]}-{result.stem.rsplit('-', 1)[-1]}.png"
        temporary = destination.with_suffix(".part")
        try:
            shutil.copyfile(result, temporary)
            if not cancelled.is_set():
                temporary.rename(destination)
                emit("saved", destination)
        finally:
            temporary.unlink(missing_ok=True)


class AdvancedEdit:
    def __init__(self, root, worker, library=None):
        self.root = root
        self.worker = worker
        self.events = queue.Queue()
        self.cancelled = threading.Event()
        self.started = None
        self.elapsed_text = ""
        self.closing = False
        self.read_memory = windows_reader()
        self.pose_candidate = None
        self.pose_approved = False
        self.pose_image = None
        self.on_saved = None      # optional callback(result, source); My Studio sets it to show the result preview
        self.job_source = None
        self.job_prompt = None    # user words, sent text and compiler plan of the running job (for history)
        self.preset_error = None
        self.library = library

        root.title("My Studio - Advanced Edit")
        root.minsize(650, 470)
        root.protocol("WM_DELETE_WINDOW", self.close)
        panel = ttk.Frame(root, padding=22)
        panel.pack(fill="both", expand=True)
        panel.columnconfigure(1, weight=1)
        panel.rowconfigure(4, weight=1)
        ttk.Label(panel, text="Advanced Edit", font=("Segoe UI", 19)).grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 12))
        self.mode = tk.StringVar(value=MODES[0])
        modes = ttk.Combobox(panel, textvariable=self.mode, values=MODES, state="readonly")
        modes.grid(row=1, column=1, sticky="w")
        modes.bind("<<ComboboxSelected>>", self.update_mode)
        ttk.Label(panel, text="Mode").grid(row=1, column=0, sticky="w")
        self.primary = tk.StringVar()
        self.reference = tk.StringVar()
        self.reference_label = ttk.Label(panel)
        for row, label, variable in ((2, ttk.Label(panel, text="Source image"), self.primary),
                                     (3, self.reference_label, self.reference)):
            label.grid(row=row, column=0, sticky="w", padx=(0, 12), pady=5)
            ttk.Entry(panel, textvariable=variable).grid(row=row, column=1, sticky="ew")
            ttk.Button(panel, text="Browse…", command=lambda field=variable: self.choose(field)).grid(
                row=row, column=2, padx=(8, 0))
        ttk.Label(panel, text="Edit instruction").grid(row=4, column=0, sticky="nw", pady=5)
        instruction_box = ttk.Frame(panel)
        instruction_box.grid(row=4, column=1, columnspan=2, sticky="nsew", pady=5)
        self.instruction = tk.Text(instruction_box, height=5, width=45, wrap="word", font=("Segoe UI", 10))
        self.presets = None
        try:   # prompt library + compiler (Phase 12, Claude); the editor still works without it
            if self.library is None:
                from prompt_library import PromptLibrary
                self.library = PromptLibrary()
            from prompt_library_ui import PresetBar
            self.presets = PresetBar(instruction_box, self.library,
                                     lambda: self.instruction.get("1.0", "end-1c").strip(), self.prompt_engine)
            self.presets.pack(side="bottom", fill="x", pady=(4, 0))
        except Exception as error:  # noqa: BLE001 - the editor still works, but say so instead of hiding it
            self.library = self.presets = None
            self.preset_error = f"Presets unavailable ({type(error).__name__}: {error}). Instructions are sent as typed."
        self.instruction.pack(side="top", fill="both", expand=True)
        settings = ttk.Frame(panel)
        settings.grid(row=5, column=1, columnspan=2, sticky="w", pady=5)
        self.seed = tk.StringVar(value="853476")
        self.aspect = tk.StringVar(value=ASPECTS[0])
        ttk.Label(settings, text="Seed").pack(side="left")
        ttk.Entry(settings, width=21, textvariable=self.seed).pack(side="left", padx=(6, 16))
        ttk.Label(settings, text="Aspect ratio").pack(side="left")
        ttk.Combobox(settings, width=9, textvariable=self.aspect, values=ASPECTS,
                     state="readonly").pack(side="left", padx=6)
        actions = ttk.Frame(panel)
        actions.grid(row=6, column=0, columnspan=3, sticky="ew", pady=12)
        self.start_button = ttk.Button(actions, text="Run edit", command=self.start)
        self.start_button.pack(side="left")
        self.cancel_button = ttk.Button(actions, text="Cancel", command=self.cancel, state="disabled")
        self.cancel_button.pack(side="left", padx=8)
        self.preview_button = ttk.Button(actions, text="Preview pose", command=self.preview_pose)
        ttk.Button(actions, text="Open exports", command=self.open_exports).pack(side="right")
        self.status = tk.StringVar(value="Ready")
        self.metrics = tk.StringVar()
        ttk.Label(panel, textvariable=self.status, wraplength=590).grid(
            row=7, column=0, columnspan=3, sticky="w")
        ttk.Label(panel, textvariable=self.metrics).grid(row=8, column=0, columnspan=3, sticky="w")
        self.pose_review = ttk.Frame(panel)
        self.pose_review.grid(row=9, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        self.pose_thumbnail = ttk.Label(self.pose_review)
        self.pose_thumbnail.pack(anchor="w")
        self.approve_button = ttk.Button(self.pose_review, text="Use this skeleton", command=self.approve_pose)
        self.approve_button.pack(anchor="w", pady=(6, 0))
        self.reference.trace_add("write", self.invalidate_pose)
        self.update_mode()
        if self.preset_error:
            self.status.set(self.preset_error)
        self.refresh()

    def prompt_engine(self):
        if self.mode.get() == MODES[1]:
            return "qwen-pose"
        return "qwen-ref" if self.reference.get().strip() else "qwen"

    def update_mode(self, _event=None):
        pose = self.mode.get() == MODES[1]
        label = "Pose photo (required)" if pose else "Reference (optional)"
        self.reference_label.configure(text=label)
        self.invalidate_pose()
        if pose:
            self.preview_button.pack(side="left", padx=(0, 8))
        else:
            self.preview_button.pack_forget()

    def invalidate_pose(self, *_args):
        self.pose_candidate = None
        self.pose_approved = False
        self.pose_thumbnail.configure(image="")
        self.pose_image = None
        self.pose_review.grid_remove()

    def preview_pose(self):
        if self.started is not None or self.mode.get() != MODES[1]:
            return
        self.invalidate_pose()
        try:
            path = Path(self.reference.get().strip())
            if not path.is_file():
                raise ValueError("Select a pose photo before previewing it.")
            preview = image_signature(path)
        except (OSError, ValueError) as error:
            self.status.set(str(error))
            return
        self.start_job(None, preview=preview)

    def show_pose(self, preview, output):
        if self.mode.get() != MODES[1]:
            return
        self.pose_candidate = None
        self.pose_approved = False
        self.approve_button.configure(state="disabled")
        try:
            if image_signature(Path(self.reference.get().strip())) != preview:
                self.status.set("The pose photo changed. Preview the current photo.")
                return
            image = tk.PhotoImage(master=self.root, file=str(output))
            factor = max(1, math.ceil(max(image.width(), image.height()) / 320))
            self.pose_image = image.subsample(factor, factor) if factor > 1 else image
            signature = image_signature(output)
        except (OSError, tk.TclError) as error:
            self.status.set(f"Could not show pose preview. {error}")
            return
        self.pose_thumbnail.configure(image=self.pose_image)
        self.pose_review.grid()
        try:
            diagnostics = json.loads(Path(output).with_suffix(".pose.json").read_text(encoding="utf-8"))
            people = diagnostics["people"]
            blocked = approval_block(people)
            cropped = any(person.get("cropped_at_bottom") is True for person in people)
            coverage = ", ".join(f"{person['hips_visible']}/2 hips, {person['limbs_connected']}/4 complete limbs"
                                 for person in people)
        except (OSError, ValueError, KeyError, TypeError):
            self.status.set("Pose coverage could not be verified. Preview the pose photo again.")
            return
        crop_note = " The photo appears cropped at the bottom." if cropped else ""
        if blocked:
            self.status.set(blocked + crop_note)
            return
        self.pose_candidate = (preview, signature)
        self.approve_button.configure(state="normal")
        self.status.set(f"{len(people)} pose(s): {coverage}. Check the skeleton before approving." + crop_note)

    def approve_pose(self):
        if self.started is None and self.pose_candidate is not None:
            self.pose_approved = True
            self.approve_button.configure(state="disabled")
            self.status.set("Skeleton approved. Run edit when ready.")

    def choose(self, field):
        path = filedialog.askopenfilename(parent=self.root, filetypes=[
            ("Images", "*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff"), ("All files", "*.*")])
        if path:
            field.set(path)

    def open_exports(self):
        try:
            folder = output_folder()
            folder.mkdir(parents=True, exist_ok=True)
            os.startfile(folder)
        except OSError as error:
            messagebox.showerror("Cannot open exports", str(error), parent=self.root)

    def start(self):
        if self.started is not None:
            return
        try:
            image = Path(self.primary.get().strip())
            reference = self.reference.get().strip()
            ref = Path(reference) if reference else None
            pose = self.mode.get() == MODES[1]
            instruction = self.instruction.get("1.0", "end-1c").strip()
            if not image.is_file() or (ref is not None and not ref.is_file()):
                raise ValueError("Select valid image files.")
            if pose and ref is None:
                raise ValueError("Select a photo for pose extraction.")
            if pose:
                if not self.pose_approved or self.pose_candidate is None:
                    raise ValueError("Preview the pose and approve its skeleton before running the edit.")
                preview, skeleton = self.pose_candidate
                if image_signature(ref) != preview or image_signature(skeleton[0]) != skeleton:
                    self.invalidate_pose()
                    raise ValueError("The pose photo or skeleton changed. Preview it again.")
                ref = skeleton[0]
            if not instruction:
                raise ValueError("Enter an edit instruction.")
            seed = int(self.seed.get())
            if not 0 <= seed < 2**64:
                raise ValueError("Seed must be between 0 and 18446744073709551615.")
            sent, compiled = instruction, False
            self.job_prompt = None
            if self.library is not None:
                plan = self.library.plan(instruction, self.prompt_engine())
                sent, compiled = plan.text, plan.mode == "compiled"
                self.job_prompt = {"user_text": instruction, "sent": worker_prompt(sent, pose, compiled), "mode": plan.mode,
                                   "plan": plan.summary_lines(), "engine": self.prompt_engine(), "seed": seed,
                                   "presets": [p["id"] for p in self.library.selected_presets()]}
            request = EditRequest(image.resolve(), ref.resolve() if ref else None, sent,
                                  seed, self.aspect.get(), pose, compiled)
        except (ValueError, OSError) as error:
            messagebox.showerror("Check edit settings", str(error), parent=self.root)
            return
        self.start_job(request)

    def start_job(self, request, *, preview=None):
        self.started = time.monotonic()
        self.job_source = request.image if request is not None else None
        self.elapsed_text = "Elapsed 0:00    "
        self.status.set("Starting local worker…")
        self.cancelled.clear()
        self.start_button.state(["disabled"])
        self.preview_button.state(["disabled"])
        self.cancel_button.state(["!disabled"])
        threading.Thread(target=self.run, args=(request,), kwargs={"preview": preview}).start()

    def run(self, request, *, preview=None):
        def emit(event, value):
            self.events.put((event, value))

        try:
            if preview is None:
                self.worker.run(request, emit, self.cancelled)
            else:
                self.worker.run(request, emit, self.cancelled, preview=preview)
        except Exception as error:
            emit("error", str(error))
        finally:
            emit("finished", None)

    def cancel(self):
        self.cancelled.set()
        self.cancel_button.state(["disabled"])
        self.status.set("Cancelling…")

    def close(self):
        if self.started is None:
            self.root.destroy()
        else:
            self.closing = True
            self.cancel()

    def refresh(self):
        saved = failed = False
        while not self.events.empty():
            event, value = self.events.get_nowait()
            if event == "stage" and not self.cancelled.is_set():
                self.status.set(value)
            elif event == "pose_ready" and not self.cancelled.is_set():
                self.show_pose(*value)
            elif event == "saved":
                saved = True
                self.status.set(f"Saved {value.name}")
                if self.on_saved is not None:
                    try:
                        self.on_saved(value, self.job_source)
                    except Exception:  # noqa: BLE001 - the preview must never break the editor
                        pass
            elif event == "error":
                failed = True
                self.status.set(f"Edit failed. {value}")
            elif event == "finished":
                if self.closing:
                    self.root.destroy()
                    return
                if self.cancelled.is_set() and not saved and not failed and not self.status.get().startswith("Saved"):
                    self.status.set("Cancelled")
                self.started = None
                self.start_button.state(["!disabled"])
                self.preview_button.state(["!disabled"])
                self.cancel_button.state(["disabled"])
        elapsed = int(time.monotonic() - self.started) if self.started is not None else None
        try:
            sample = self.read_memory()
            gib = 2**30
            used = (sample.physical_total_bytes - sample.free_ram_bytes) / gib
            memory = (f"RAM {used:.1f}/{sample.physical_total_bytes / gib:.1f} GiB    "
                      f"Commit {sample.committed_bytes / gib:.1f}/{sample.commit_limit_bytes / gib:.1f} GiB")
        except (OSError, RuntimeError):
            memory = "Memory readings unavailable"
        if elapsed is not None:
            self.elapsed_text = f"Elapsed {elapsed // 60}:{elapsed % 60:02d}    "
        self.metrics.set(self.elapsed_text + memory)
        self.root.after(250, self.refresh)


if __name__ == "__main__":
    window = tk.Tk()
    AdvancedEdit(window, LocalWorker())
    window.mainloop()


