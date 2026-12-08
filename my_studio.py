"""Desktop launcher for My Studio's local image tools."""

import os
from pathlib import Path
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from advanced_edit import AdvancedEdit, LocalWorker
from mystudio_backends import LocalPresetWorker, PresetRequest
from studio_library import StudioLibrary, show_characters, show_history
from studio_paths import output_folder, set_output_folder
from release_backend import setup_guide
from result_preview import ResultPreview, attach as attach_preview
from prompt_library import PromptLibrary
import prompt_history
import file_drop
import image_inputs
from prompt_library_ui import PresetBar
import quality_modes
from memguard import windows_reader


TOOLS = {
    "Edit an image": "mage",
    "Generate an image": "klein",
    "Upscale an image": "upscale",
}
IMAGE_TYPES = image_inputs.FILETYPES   # almost every image format; unusual ones are converted to PNG


class MyStudio:
    def __init__(self, root, worker):
        self.root = root
        self.worker = worker
        self.library = StudioLibrary()
        self.events = queue.Queue()
        self.cancelled = threading.Event()
        self.started = None
        self.closing = False
        root.title("My Studio")
        root.minsize(560, 500)
        root.protocol("WM_DELETE_WINDOW", self.close)

        panel = ttk.Frame(root, padding=22)
        panel.pack(fill="both", expand=True)
        panel.columnconfigure(1, weight=1)
        panel.rowconfigure(6, weight=1)
        ttk.Label(panel, text="My Studio", font=("Segoe UI", 20)).grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 14))
        ttk.Label(panel, text="Tool").grid(row=1, column=0, sticky="w")
        self.tool = tk.StringVar(value="Edit an image")
        self.tool_picker = ttk.Combobox(panel, textvariable=self.tool,
                                        values=tuple(TOOLS), state="readonly")
        self.tool_picker.grid(row=1, column=1, sticky="ew", pady=4)
        self.tool_picker.bind("<<ComboboxSelected>>", self.update_tool)
        self.advanced_button = ttk.Button(panel, text="Experimental Qwen", command=self.open_advanced)
        self.advanced_button.grid(row=1, column=2, padx=(8, 0), sticky="e")
        self.model = tk.StringVar()
        model_line = ttk.Frame(panel)
        model_line.grid(row=2, column=1, columnspan=2, sticky="w", pady=(0, 5))
        ttk.Label(model_line, textvariable=self.model).pack(side="left")
        self.quality_info = tk.StringVar()      # effective quality settings of the next job
        ttk.Label(model_line, textvariable=self.quality_info, foreground="#555").pack(side="left", padx=(10, 0))

        ttk.Label(panel, text="Source image").grid(row=3, column=0, sticky="w", padx=(0, 10))
        self.source = tk.StringVar()
        self.source_entry = ttk.Entry(panel, textvariable=self.source)
        self.source_entry.grid(row=3, column=1, sticky="ew", pady=5)
        self.browse_button = ttk.Button(panel, text="Browse", command=lambda: self.browse(self.source))
        self.browse_button.grid(row=3, column=2, padx=(8, 0), sticky="e")
        self.references = (tk.StringVar(), tk.StringVar())
        self.region_mask = tk.StringVar()
        self.high_detail = tk.BooleanVar(value=False)
        self.reference_widgets = []
        for index, field in enumerate(self.references, start=2):
            row = index + 2   # rows 4-5 (was index + 3, which put Reference 3 under the prompt box on row 6)
            label = ttk.Label(panel, text=f"Reference {index} (optional)")
            label.grid(row=row, column=0, sticky="w", padx=(0, 10))
            entry = ttk.Entry(panel, textvariable=field)
            entry.grid(row=row, column=1, sticky="ew", pady=5)
            button = ttk.Button(panel, text="Browse", command=lambda target=field: self.browse(target))
            button.grid(row=row, column=2, padx=(8, 0), sticky="e")
            self.reference_widgets.extend((label, entry, button))
        self.prompt_label = ttk.Label(panel, text="Edit instruction")
        self.prompt_label.grid(row=6, column=0, sticky="nw", pady=5)
        prompt_box = ttk.Frame(panel)   # prompt text + preset chips (Phase 12 prompt library)
        prompt_box.grid(row=6, column=1, columnspan=2, sticky="nsew", pady=5)
        self.prompt = tk.Text(prompt_box, height=3, width=40, wrap="word", font=("Segoe UI", 10))
        self._quality_timer = None

        def typed(_event=None):     # keep the effective-quality line in step with the words (pose edits differ)
            if self._quality_timer is not None:
                self.root.after_cancel(self._quality_timer)
            self._quality_timer = self.root.after(400, self.quality_changed)
        self.prompt.bind("<KeyRelease>", typed, add="+")
        self.prompt_library = PromptLibrary()
        self.presets = PresetBar(prompt_box, self.prompt_library,
                                 get_user_text=lambda: self.prompt.get("1.0", "end-1c"),
                                 get_engine=lambda: TOOLS[self.tool.get()])
        self.presets.pack(side="bottom", fill="x", pady=(6, 0))   # chips keep their room; the text box shrinks first
        self.prompt.pack(fill="both", expand=True)
        self.presets.bind_hotkeys(root)

        settings = ttk.Frame(panel)
        settings.grid(row=7, column=1, columnspan=2, sticky="w", pady=4)
        self.seed = tk.StringVar(value="853476")
        ttk.Label(settings, text="Seed").pack(side="left")
        self.seed_entry = ttk.Entry(settings, width=12, textvariable=self.seed)
        self.seed_entry.pack(side="left", padx=(6, 14))
        self.quality = tk.StringVar(value=quality_modes.MODES[0])      # Intelligent Auto
        self.manual_quality = {}
        self.quality_label = ttk.Label(settings, text="Quality")
        self.quality_picker = ttk.Combobox(settings, width=16, values=quality_modes.MODES,
                                           textvariable=self.quality, state="readonly")

        self.quality_picker.bind("<<ComboboxSelected>>", self.quality_changed)
        self.scale = tk.StringVar(value="2")
        self.scale_label = ttk.Label(settings, text="Upscale factor")
        self.scale_picker = ttk.Combobox(settings, width=4, values=("2", "4"),
                                         textvariable=self.scale, state="readonly")


        actions = ttk.Frame(panel)
        actions.grid(row=8, column=0, columnspan=3, sticky="ew", pady=12)
        self.start_button = ttk.Button(actions, text="Run", command=self.start)
        self.start_button.pack(side="left")
        self.cancel_button = ttk.Button(actions, text="Cancel", command=self.cancel, state="disabled")
        self.cancel_button.pack(side="left", padx=8)
        ttk.Button(actions, text="Open exports", command=self.open_exports).pack(side="right")
        options = ttk.Menubutton(actions, text="Image tools")
        menu = tk.Menu(options, tearoff=False)
        menu.add_command(label="Character references", command=lambda: show_characters(
            self.root, self.library, self.source, self.references[0]))
        menu.add_command(label="Image history and comparison", command=lambda: show_history(self.root, self.library))
        menu.add_command(label="Quality and region mask", command=self.edit_options)
        menu.add_command(label="Choose output folder", command=self.choose_output)
        menu.add_command(label="Backend setup", command=self.check_setup)
        options.configure(menu=menu)
        options.pack(side="left", padx=6)
        self.progress = ttk.Progressbar(panel, mode="determinate", value=0)   # indeterminate only while running
        self.progress.grid(row=9, column=0, columnspan=3, sticky="ew")
        self.status = tk.StringVar(value="Ready")
        self.elapsed = tk.StringVar()
        self.status_label = ttk.Label(panel, textvariable=self.status, wraplength=510)
        self.status_label.grid(row=10, column=0, columnspan=3, sticky="w", pady=(5, 0))
        ttk.Label(panel, textvariable=self.elapsed).grid(row=11, column=0, columnspan=3, sticky="w")
        self.result = ResultPreview(panel, on_use_as_source=self.use_result_as_source)
        attach_preview(panel, self.result, form_columns=3, last_row=11)
        def wrap_labels(event):
            width = max(300, self.result.form_share(event.width) - 44)
            self.status_label.configure(wraplength=width)
        panel.bind("<Configure>", wrap_labels, add="+")
        root.geometry(f"{min(1120, root.winfo_screenwidth() - 60)}x{min(740, root.winfo_screenheight() - 90)}")
        if self.prompt_library.warning:
            self.status.set(self.prompt_library.warning)
        else:
            self.status.set("Ready · Tip: drag image files onto this window")
        try:
            file_drop.enable(root, self.on_drop)
        except Exception as error:  # noqa: BLE001 - drag and drop is a convenience; Browse still works
            self.status.set(f"Drag and drop unavailable ({error}). Use Browse.")
        self.update_tool()
        self.refresh()

    def update_tool(self, _event=None):
        engine = TOOLS[self.tool.get()]
        self.model.set({
            "mage": "Mage FP8 Keep Aspect",
            "klein": "FLUX.2 Klein 4B",
            "upscale": "Real-ESRGAN",
        }[engine])
        self.prompt_label.configure(text="Image prompt" if engine == "klein" else "Edit instruction")
        self.source_entry.configure(state="disabled" if engine == "klein" else "normal")
        self.browse_button.configure(state="disabled" if engine == "klein" else "normal")
        self.prompt.configure(state="disabled" if engine == "upscale" else "normal")
        self.seed_entry.configure(state="disabled" if engine == "upscale" else "normal")
        if engine == "upscale":
            self.quality_label.pack_forget()
            self.quality_picker.pack_forget()
            self.scale_label.pack(side="left")
            self.scale_picker.pack(side="left", padx=6)
        else:
            self.scale_label.pack_forget()
            self.scale_picker.pack_forget()
            self.quality_label.pack(side="left")
            self.quality_picker.pack(side="left", padx=(6, 14))
        self.presets.set_enabled(engine != "upscale")
        self.quality_picker.configure(state="disabled" if engine == "upscale" else "readonly")
        self.quality_changed()
        for widget in self.reference_widgets:
            if engine == "mage":
                widget.grid()
            else:
                widget.grid_remove()

    def browse(self, field):
        path = filedialog.askopenfilename(parent=self.root, filetypes=IMAGE_TYPES)
        if path:
            self.load_images([path], [field])

    def on_drop(self, paths, x_root, y_root):
        """Files dropped on the window: on a field -> that field; elsewhere -> source, then references."""
        if self.started is not None:
            self.status.set("A job is running. Drop the images again when it has finished.")
            return
        widget = self.root.winfo_containing(x_root, y_root)
        chain = []
        while widget is not None:
            chain.append(widget)
            widget = widget.master
        def hit(w):
            # Geometry test as well as winfo_containing: the drop point is in this window by definition, but Tk can
            # report no widget there when another window overlaps that screen point (seen in tests).
            try:
                return w in chain or (w.winfo_ismapped() and w.winfo_rootx() <= x_root < w.winfo_rootx() + w.winfo_width()
                                      and w.winfo_rooty() <= y_root < w.winfo_rooty() + w.winfo_height())
            except tk.TclError:
                return False

        fields = []
        for index, field in enumerate(self.references):
            if any(hit(w) for w in self.reference_widgets[index * 3:index * 3 + 3]):
                fields = list(self.references[index:])
        if not fields:
            if TOOLS[self.tool.get()] == "klein":     # a dropped image means the user wants to edit it
                self.tool.set("Edit an image")
                self.update_tool()
            fields = [self.source] + (list(self.references) if TOOLS[self.tool.get()] == "mage" else [])
        self.load_images(paths, fields)

    def load_images(self, paths, fields, on_done=None):
        """Check/convert images off the Tk thread, then fill the fields in order."""
        paths = [Path(p) for p in paths]
        self.status.set(f"Reading {len(paths)} image file(s)…" if len(paths) > 1 else f"Reading {paths[0].name}…")

        def work():
            prepared, problems = [], []
            for path in paths:
                try:
                    prepared.append((path, *image_inputs.prepare(path)))
                except ValueError as error:
                    problems.append(str(error))
            self.events.put(("call", lambda: finish(prepared, problems)))   # refresh() runs it on the Tk thread

        def finish(prepared, problems):
            notes = []
            for field, (original, usable, note) in zip(fields, prepared):
                field.set(str(usable))
                label = "Source image" if field is self.source else \
                    f"Reference {self.references.index(field) + 2}" if field in self.references else "Image"
                notes.append(f"{label}: {original.name}" + (f" ({note})" if note else ""))
            extra = len(prepared) - len(fields)
            if extra > 0:
                notes.append(f"{extra} more file(s) ignored - no free image slot for this tool")
            self.status.set(" · ".join(notes + problems) or "No image files found in the drop.")
            if on_done is not None:
                on_done(prepared, problems)

        threading.Thread(target=work, daemon=True).start()

    def free_gb(self):
        try:
            return windows_reader()().free_ram_bytes / 2**30
        except (OSError, RuntimeError, AttributeError):
            return None

    def effective_quality(self, engine=None, task=None):
        engine = engine or TOOLS[self.tool.get()]
        return quality_modes.resolve(engine, self.quality.get(), free_gb=self.free_gb(),
                                     manual=self.manual_quality.get(engine),
                                     high_detail=engine == "mage" and self.high_detail.get(), task=task)

    def job_task(self, engine, text=None):
        """'pose' for pose/position edits, decided from the words and ticked presets - the same in Raw and Compiled."""
        if engine != "mage":
            return None
        text = self.prompt.get("1.0", "end-1c").strip() if text is None else text
        return "pose" if self.prompt_library.plan(text, engine, "compiled").form == "short" else None

    def quality_changed(self, _event=None):
        engine = TOOLS[self.tool.get()]
        if engine == "upscale":
            self.quality_info.set("")
            return
        if self.quality.get() == "Manual" and _event is not None:
            self.edit_options()
        self.quality_info.set(self.effective_quality(engine, task=self.job_task(engine)).label())

    def _manual_quality_panel(self, panel):
        """Manual advanced settings for the current engine (Mage or Klein)."""
        engine = TOOLS[self.tool.get()]
        if engine not in quality_modes.BASE:
            ttk.Label(panel, text="Upscaling has no quality settings.").pack(anchor="w", pady=(0, 10))
            return
        name = {"mage": "Mage edit", "klein": "Klein image"}[engine]
        box = ttk.LabelFrame(panel, text=f"Manual settings - {name}", padding=10)
        box.pack(fill="x", pady=(0, 10))
        current = quality_modes.clamp_manual(engine, self.manual_quality.get(engine))
        fields = {}

        def row(label, widget, number):
            ttk.Label(box, text=label).grid(row=number, column=0, sticky="w", padx=(0, 10), pady=2)
            widget.grid(row=number, column=1, sticky="w", pady=2)

        fields["steps"] = tk.StringVar(value=str(current["steps"]))
        row("Steps", ttk.Spinbox(box, from_=1, to=12, width=6, textvariable=fields["steps"]), 0)
        key = "megapixels" if engine == "mage" else "size"
        fields[key] = tk.StringVar(value=f"{current[key]:g}" if engine == "mage" else str(current[key]))
        values = ("0.25", "0.5") if engine == "mage" else ("512", "768", "1024")
        row("Resolution (MP)" if engine == "mage" else "Size (px, square)",
            ttk.Combobox(box, width=8, values=values, textvariable=fields[key], state="readonly"), 1)
        fields["sampler"] = tk.StringVar(value=current["sampler"])
        row("Sampler", ttk.Combobox(box, width=16, values=quality_modes.CHOICES["sampler"],
                                    textvariable=fields["sampler"], state="readonly"), 2)
        if engine == "mage":
            fields["scheduler"] = tk.StringVar(value=current["scheduler"])
            row("Scheduler", ttk.Combobox(box, width=16, values=quality_modes.CHOICES["scheduler"],
                                          textvariable=fields["scheduler"], state="readonly"), 3)
        fields["cfg"] = tk.StringVar(value=f"{current['cfg']:g}")
        row("CFG", ttk.Spinbox(box, from_=1.0, to=3.0, increment=0.1, width=6, textvariable=fields["cfg"]), 4)
        ttk.Label(box, text="Baseline (verified): " + quality_modes.resolve(engine, "Fast").label().split(": ", 1)[1]
                  + ". Other values are experimental: compare with the same seed.", wraplength=380,
                  foreground="#555").grid(row=5, column=0, columnspan=2, sticky="w", pady=(6, 4))
        buttons = ttk.Frame(box)
        buttons.grid(row=6, column=0, columnspan=2, sticky="w")

        def use():
            try:
                self.manual_quality[engine] = quality_modes.clamp_manual(
                    engine, {k: v.get() for k, v in fields.items()})
            except ValueError:
                self.status.set("Check the manual quality numbers.")
                return
            self.quality.set("Manual")
            self.quality_changed()

        def reset():
            self.manual_quality.pop(engine, None)
            self.quality.set("Fast")
            self.quality_changed()
            for k, v in quality_modes.BASE[engine].items():
                if k in fields:
                    fields[k].set(f"{v:g}" if isinstance(v, float) else str(v))

        ttk.Button(buttons, text="Use manual settings", command=use).pack(side="left")
        ttk.Button(buttons, text="Back to Fast (verified)", command=reset).pack(side="left", padx=6)

    def edit_options(self):
        window = tk.Toplevel(self.root)
        window.title("Quality settings and region mask")
        panel = ttk.Frame(window, padding=14)
        panel.pack(fill="both", expand=True)
        self._manual_quality_panel(panel)
        ttk.Checkbutton(panel, variable=self.high_detail,
                        text="0.5 MP Mage (uses more memory)").pack(anchor="w")
        ttk.Label(panel, text="Optional mask. White pixels can change; black pixels retain the source.",
                  wraplength=420).pack(anchor="w", pady=6)
        ttk.Entry(panel, textvariable=self.region_mask, width=55).pack(fill="x")
        buttons = ttk.Frame(panel)
        buttons.pack(anchor="w", pady=(7, 0))
        ttk.Button(buttons, text="Browse", command=lambda: self.browse(self.region_mask)).pack(side="left")
        ttk.Button(buttons, text="Clear mask", command=lambda: self.region_mask.set("")).pack(side="left", padx=6)

    def reference_paths(self):
        paths = [field.get().strip() for field in self.references]
        if paths[1] and not paths[0]:
            raise ValueError("Select Reference 2 before adding Reference 3.")
        references = []
        for index, value in enumerate(paths, start=2):
            if value:
                path = Path(value)
                if not path.is_file():
                    raise ValueError(f"Select an existing file for Reference {index}.")
                references.append(path.resolve())
        return tuple(references)

    def choose_output(self):
        if self.started is not None:
            return
        current = output_folder()
        folder = filedialog.askdirectory(parent=self.root, initialdir=current if current.is_dir() else Path.home())
        if folder:
            try:
                set_output_folder(Path(folder))
            except OSError as error:
                messagebox.showerror("Output folder", str(error), parent=self.root)
            else:
                self.status.set(f"Output folder: {folder}")

    def check_setup(self, first=False):
        guide = setup_guide("mage" if first else TOOLS[self.tool.get()])
        if guide:
            messagebox.showinfo("My Studio setup", guide, parent=self.root)
        elif not first:
            messagebox.showinfo("My Studio setup", "The selected tool's backend files are available.", parent=self.root)

    def open_exports(self):
        try:
            folder = output_folder()
            folder.mkdir(parents=True, exist_ok=True)
            os.startfile(folder)
        except OSError as error:
            self.status.set(f"Could not open exports. {error}")

    def use_result_as_source(self, path):
        if self.started is not None:
            return
        self.tool.set("Edit an image")
        self.update_tool()
        self.source.set(str(path))

    def open_advanced(self):
        if self.started is not None:
            return
        window = tk.Toplevel(self.root)
        editor = AdvancedEdit(window, LocalWorker(), library=self.prompt_library)

        def saved(result, source):
            self.result.show(result, source)
            job, db = editor.job_prompt, getattr(self.library, "path", None)
            if job and db is not None:
                try:
                    prompt_history.record(db, result, job["user_text"], job["sent"], job["mode"], job["presets"],
                                          job["engine"], job["seed"], job["plan"])
                except Exception:  # noqa: BLE001 - history must never break the editor
                    pass
            if self.presets is not None:
                self.presets.refresh()     # selection may have changed in the Advanced Edit window
        editor.on_saved = saved
        def closed(event):
            try:
                if event.widget is window and self.presets.winfo_exists() and self.presets.flow.winfo_exists():
                    self.presets.refresh()
            except tk.TclError:
                pass     # the whole app is closing
        window.bind("<Destroy>", closed, add="+")
        try:   # drop images on the Advanced Edit window: first -> source, second -> reference / pose photo
            file_drop.enable(window, lambda paths, _x, _y: self.load_images(
                paths, [editor.primary, editor.reference],
                on_done=lambda prepared, problems: editor.status.set(self.status.get())))
        except Exception:  # noqa: BLE001
            pass
        window.grab_set()
        window.lift()

    def start(self):
        if self.started is not None:
            return
        engine = TOOLS[self.tool.get()]
        try:
            source = None
            if engine != "klein":
                source = Path(self.source.get().strip())
                if not source.is_file():
                    raise ValueError("Select an existing source image.")
                source = source.resolve()
            prompt = self.prompt.get("1.0", "end-1c").strip() if engine != "upscale" else ""
            if engine != "upscale" and not prompt:
                raise ValueError("Enter an edit instruction or image prompt.")
            plan = self.prompt_library.plan(prompt, engine)   # your words first, then the ticked presets
            self.job_prompt = {"user_text": prompt, "mode": self.prompt_library.mode, "plan": plan.summary_lines(),
                               "presets": [p["id"] for p in self.prompt_library.selected_presets()]}
            prompt = plan.text
            quality = self.effective_quality(engine, task=self.job_task(engine, self.job_prompt["user_text"]))
            self.job_prompt["plan"] = self.job_prompt["plan"] + [f"Quality: {quality.label()} - {quality.note}"]
            self.job_quality = quality
            try:
                seed = int(self.seed.get()) if engine != "upscale" else 0
            except ValueError as error:
                raise ValueError("Enter a whole number for the seed.") from error
            if not 0 <= seed < 2**64:
                raise ValueError("Seed must be between 0 and 18446744073709551615.")
            mask = self.region_mask.get().strip() if engine == "mage" else ""
            request = PresetRequest(engine=engine, image=source, prompt=prompt,
                                    seed=seed, scale=int(self.scale.get()),
                                    references=self.reference_paths() if engine == "mage" else (),
                                    high_detail=engine == "mage" and self.high_detail.get(),
                                    mask=Path(mask).resolve() if mask else None,
                                    quality=quality.settings)
        except (OSError, ValueError) as error:
            self.status.set(str(error))
            return

        self.cancelled.clear()
        self.started = time.monotonic()
        self.status.set("Starting local worker…")
        self.progress.configure(mode="indeterminate")
        self.progress.start(55)
        self.start_button.configure(state="disabled")
        self.advanced_button.configure(state="disabled")
        self.tool_picker.configure(state="disabled")
        self.cancel_button.configure(state="normal")
        threading.Thread(target=self.run, args=(request,)).start()

    def run(self, request):
        saved = None

        def emit(event, value):
            nonlocal saved
            if event == "saved":
                saved = Path(value)
            elif event == "stage":
                self.events.put(("stage", value))

        try:
            self.worker.run(request, emit, self.cancelled)
            if saved is not None:
                self.library.record(saved, request.image, request.engine)
                self.record_prompt(saved, request)
        except Exception as error:
            status = (f"Saved {saved.name}. History failed: {error}" if saved is not None
                      else f"Job failed. {error}")
        else:
            if saved is not None:
                status = f"Saved {saved.name}"
            elif self.cancelled.is_set():
                status = "Cancelled"
            else:
                status = "Job ended without an export."
        if saved is not None and saved.is_file():
            self.events.put(("result", (saved, request.image)))
        self.events.put(("finished", status))

    def record_prompt(self, saved, request):
        """Keep the user's original words and the exact sent text with the image (never blocks the job)."""
        job = getattr(self, "job_prompt", None)
        db = getattr(self.library, "path", None)
        if not job or db is None:
            return
        try:
            prompt_history.record(db, saved, job["user_text"], request.prompt, job["mode"], job["presets"],
                                  request.engine, request.seed, job["plan"])
        except Exception:  # noqa: BLE001 - a history problem must never fail the job
            pass

    def cancel(self):
        self.cancelled.set()
        self.cancel_button.configure(state="disabled")
        self.status.set("Cancelling…")

    def close(self):
        if self.started is None:
            self.root.destroy()
        else:
            self.closing = True
            self.cancel()

    def refresh(self):
        if self.started is not None:
            seconds = int(time.monotonic() - self.started)
            self.elapsed.set(f"Elapsed {seconds // 60}:{seconds % 60:02d}")
        while not self.events.empty():
            event, value = self.events.get_nowait()
            if event == "stage" and not self.cancelled.is_set():
                self.status.set(value)
            elif event == "result":
                self.result.show(*value)
            elif event == "call":
                value()
            elif event == "finished":
                if self.closing:
                    self.root.destroy()
                    return
                self.status.set(value)
                self.started = None
                self.progress.stop()
                self.progress.configure(mode="determinate", value=0)
                self.start_button.configure(state="normal")
                self.advanced_button.configure(state="normal")
                self.tool_picker.configure(state="readonly")
                self.cancel_button.configure(state="disabled")
        self.root.after(150, self.refresh)


if __name__ == "__main__":
    try:
        root = tk.Tk()
    except tk.TclError:
        # Some Windows environments resolve relative Tcl library paths more reliably.
        for variable in ("TCL_LIBRARY", "TK_LIBRARY"):
            path = os.environ.get(variable)
            if path:
                os.environ[variable] = os.path.relpath(path)
        root = tk.Tk()
    app = MyStudio(root, LocalPresetWorker())
    root.after_idle(lambda: app.check_setup(first=True))
    root.mainloop()



