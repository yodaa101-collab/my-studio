"""Result preview panel for the My Studio window.

Shows the newest saved image (with the source beside it for edits and upscales), fitted to the panel.
Images are decoded on a background thread; Tk objects are only touched on the Tk thread.
Previews stay in memory only: no thumbnail files, no cache folder, no network.
"""

import ctypes
import ctypes.wintypes as wt
import os
from pathlib import Path
import queue
import subprocess
import threading
import tkinter as tk
from tkinter import messagebox, ttk

try:
    from PIL import Image, ImageTk
except ImportError:  # Fallback: Tk can show PNG/GIF without Pillow.
    Image = ImageTk = None

CACHE_EDGE = 1024      # longest edge kept in memory per image
GAP = 12               # pixels between before/after
CAPTION = 20           # caption height on the canvas
BREAKPOINT = 760       # panel narrower than this puts the preview below the form


class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", wt.HWND), ("wFunc", wt.UINT), ("pFrom", wt.LPCWSTR), ("pTo", wt.LPCWSTR),
                ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wt.BOOL),
                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wt.LPCWSTR)]


def recycle(path):
    """Send one file to the Windows Recycle Bin (restorable). Returns True when the file is gone from its folder."""
    path = Path(path).resolve()
    op = _SHFILEOPSTRUCTW(wFunc=3, pFrom=str(path) + "\0\0",   # FO_DELETE, double-NUL terminated
                          fFlags=0x40 | 0x10 | 0x4 | 0x400)    # ALLOWUNDO | NOCONFIRMATION | SILENT | NOERRORUI
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    return result == 0 and not op.fAnyOperationsAborted and not path.exists()


def _decode(path):
    """Return (cached image, original size). Runs on a worker thread."""
    if Image is None:
        return None, None
    with Image.open(path) as image:
        size = image.size
        image.draft("RGB", (CACHE_EDGE, CACHE_EDGE))
        image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
        image.thumbnail((CACHE_EDGE, CACHE_EDGE), Image.LANCZOS)
        return image, size


class ResultPreview(ttk.Frame):
    def __init__(self, parent, on_use_as_source=None):
        super().__init__(parent)
        self.on_use_as_source = on_use_as_source
        self.result = None          # Path of the shown result
        self.images = []            # [(caption, cached image or Tk photo, original size)]
        self.photos = []            # Tk photos currently drawn (keep references)
        self.loaded = queue.Queue()
        self.generation = 0
        self.resize_job = None

        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        ttk.Label(self, text="Result", font=("Segoe UI", 12)).grid(row=0, column=0, sticky="w")
        self.canvas = tk.Canvas(self, width=240, height=220, highlightthickness=1,
                                highlightbackground="#c8c8c8", background="#f4f4f4", cursor="hand2")
        self.canvas.grid(row=1, column=0, sticky="nsew", pady=(4, 6))
        self.canvas.bind("<Configure>", self._schedule_render)
        self.canvas.bind("<Button-1>", lambda _event: self.open_full())
        self.info = tk.StringVar(value="No result yet")
        ttk.Label(self, textvariable=self.info, wraplength=360).grid(row=2, column=0, sticky="w")
        buttons = ttk.Frame(self)
        buttons.grid(row=3, column=0, sticky="w", pady=(6, 0))
        self.open_button = ttk.Button(buttons, text="Open full size", command=self.open_full)
        self.folder_button = ttk.Button(buttons, text="Show in folder", command=self.show_in_folder)
        self.source_button = ttk.Button(buttons, text="Use as source", command=self.use_as_source)
        self.delete_button = ttk.Button(buttons, text="Delete…", command=self.delete_result)
        self.open_button.grid(row=0, column=0, sticky="ew")
        self.folder_button.grid(row=0, column=1, sticky="ew", padx=6)
        if on_use_as_source is not None:
            self.source_button.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        self.delete_button.grid(row=1, column=1, sticky="ew", padx=6, pady=(4, 0))
        self.on_deleted = None      # optional callback(path) after a result goes to the Recycle Bin
        self._set_buttons()
        self._placeholder()
        self.after(60, self._poll)

    # ---- public ---------------------------------------------------------------------------------
    def show(self, result, source=None):
        """Show a saved result. Safe to call from the Tk thread only. Keeps the old preview on failure."""
        result = Path(result)
        source = Path(source) if source else None
        if source is not None and (not source.is_file() or source.resolve() == result.resolve()):
            source = None
        self.generation += 1
        generation = self.generation
        threading.Thread(target=self._load, args=(generation, result, source), daemon=True).start()

    def form_share(self, width):
        """Width left for the form beside the preview (used for label wrapping)."""
        return width if width < BREAKPOINT else int(width * 0.52)

    # ---- loading --------------------------------------------------------------------------------
    def _load(self, generation, result, source):
        try:
            items = []
            if source is not None:
                items.append(("Before", source))
            items.append(("After" if source is not None else "", result))
            decoded = [(caption, path) + _decode(path) for caption, path in items]
            self.loaded.put((generation, result, decoded, None))
        except Exception as error:  # noqa: BLE001 - any decode failure keeps the old preview
            self.loaded.put((generation, result, None, error))

    def _poll(self):
        try:
            while True:
                generation, result, decoded, error = self.loaded.get_nowait()
                if generation != self.generation:
                    continue
                if error is not None:
                    self.info.set(f"Could not show {result.name}. {error}")
                    continue
                self._accept(result, decoded)
        except queue.Empty:
            pass
        if self.winfo_exists():
            self.after(60, self._poll)

    def _accept(self, result, decoded):
        images = []
        for caption, path, image, size in decoded:
            if image is None:  # no Pillow: Tk PhotoImage (PNG/GIF only)
                try:
                    image = tk.PhotoImage(master=self, file=str(path))
                except tk.TclError as error:
                    self.info.set(f"Could not show {result.name}. {error}")
                    return
                size = (image.width(), image.height())
            images.append((caption, image, size))
        self.result = result
        self.images = images
        width, height = images[-1][2]
        self.info.set(f"{result.name}   ·   {width} × {height} px")
        self._set_buttons()
        self._render()

    # ---- drawing --------------------------------------------------------------------------------
    def _schedule_render(self, _event=None):
        if self.resize_job is not None:
            self.after_cancel(self.resize_job)
        self.resize_job = self.after(90, self._render)

    def _placeholder(self):
        self.canvas.delete("all")
        w, h = max(self.canvas.winfo_width(), 120), max(self.canvas.winfo_height(), 120)
        self.canvas.create_text(w // 2, h // 2, width=w - 24,
                                text="No result yet\nYour image appears here when a job finishes.",
                                justify="center", fill="#777777", font=("Segoe UI", 10))

    def _render(self):
        self.resize_job = None
        if not self.images:
            self._placeholder()
            return
        cw, ch = self.canvas.winfo_width(), self.canvas.winfo_height()
        if cw < 20 or ch < 20:
            return
        count = len(self.images)
        has_captions = count > 1
        slot_w = (cw - GAP * (count + 1)) // count
        slot_h = ch - 2 * GAP - (CAPTION if has_captions else 0)
        if slot_w < 10 or slot_h < 10:
            return
        self.canvas.delete("all")
        self.photos = []
        for index, (caption, image, _size) in enumerate(self.images):
            photo = self._fit(image, slot_w, slot_h)
            self.photos.append(photo)
            x = GAP + index * (slot_w + GAP) + slot_w // 2
            top = GAP + (CAPTION if has_captions else 0)
            self.canvas.create_image(x, top + slot_h // 2, image=photo)
            if has_captions:
                self.canvas.create_text(x, GAP + CAPTION // 2 - 2, text=caption, fill="#444444",
                                        font=("Segoe UI", 9, "bold"))

    def _fit(self, image, max_w, max_h):
        if Image is not None and not isinstance(image, tk.PhotoImage):
            fitted = image.copy()
            fitted.thumbnail((max_w, max_h), Image.LANCZOS)
            return ImageTk.PhotoImage(fitted, master=self)
        factor = max(1, -(-image.width() // max_w), -(-image.height() // max_h))
        return image.subsample(factor, factor) if factor > 1 else image

    # ---- buttons --------------------------------------------------------------------------------
    def _set_buttons(self):
        state = "normal" if self.result is not None else "disabled"
        for button in (self.open_button, self.folder_button, self.source_button, self.delete_button):
            button.configure(state=state)

    def delete_result(self, confirm=True):
        """Move the shown result (never the source) to the Recycle Bin after confirmation."""
        if self.result is None:
            return False
        path = self.result
        if not path.is_file():
            self.info.set(f"{path.name} is no longer on disk.")
            self._clear()
            return False
        if confirm and not messagebox.askyesno(
                "Delete image", f"Move {path.name} to the Recycle Bin?\n\nYou can restore it from the Recycle Bin "
                "if you change your mind. The source image is not touched.", parent=self, icon="warning"):
            return False
        if not recycle(path):
            self.info.set(f"Could not move {path.name} to the Recycle Bin. It was not deleted.")
            return False
        self._clear()
        self.info.set(f"{path.name} moved to the Recycle Bin.")
        if self.on_deleted is not None:
            self.on_deleted(path)
        return True

    def _clear(self):
        self.generation += 1          # ignore any load still in flight
        self.result, self.images, self.photos = None, [], []
        self._set_buttons()
        self._placeholder()

    def open_full(self):
        if self.result is not None and self.result.is_file():
            try:
                os.startfile(self.result)
            except OSError as error:
                self.info.set(f"Could not open {self.result.name}. {error}")

    def show_in_folder(self):
        if self.result is not None:
            subprocess.Popen(["explorer.exe", "/select,", str(self.result)])

    def use_as_source(self):
        if self.result is not None and self.on_use_as_source is not None:
            self.on_use_as_source(self.result)


def attach(panel, preview, form_columns, last_row):
    """Grid the preview beside the form when wide, below it when narrow."""
    state = {"wide": None}

    def layout(_event=None):
        wide = panel.winfo_width() >= BREAKPOINT
        if wide == state["wide"]:
            return
        state["wide"] = wide
        if wide:
            panel.rowconfigure(last_row + 1, weight=0, minsize=0)
            panel.columnconfigure(form_columns, weight=1, minsize=260)
            preview.grid(row=0, column=form_columns, rowspan=last_row + 1, sticky="nsew", padx=(22, 0))
        else:
            panel.columnconfigure(form_columns, weight=0, minsize=0)
            panel.rowconfigure(last_row + 1, weight=1, minsize=200)
            preview.grid(row=last_row + 1, column=0, columnspan=form_columns, sticky="nsew", pady=(12, 0))

    panel.bind("<Configure>", layout, add="+")
    layout()

