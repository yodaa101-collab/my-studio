"""Self-test for the result preview (no inference, no model memory, no history writes).

Run:  python -B preview_selftest.py
Uses a fake worker and temporary images; saves window screenshots to evidence/preview-*.png.
"""
import ctypes
import os
import ctypes.wintypes as wt
import shutil
import tempfile
import time
import tkinter as tk
from pathlib import Path
from types import SimpleNamespace

from PIL import Image, ImageDraw

import my_studio
from advanced_edit import AdvancedEdit

HERE = Path(__file__).resolve().parent
EVIDENCE = HERE.parent / "mystudio-release-evidence"
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)


def working_set_mb():
    class PMC(ctypes.Structure):
        _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD)] + [
            (n, ctypes.c_size_t) for n in ("Peak", "WS", "QPP", "QP", "QNPP", "QNP", "PU", "PPU")]
    pmc = PMC(); pmc.cb = ctypes.sizeof(PMC)
    k32 = ctypes.windll.kernel32
    k32.GetCurrentProcess.restype = wt.HANDLE
    k32.K32GetProcessMemoryInfo.argtypes = (wt.HANDLE, ctypes.POINTER(PMC), wt.DWORD)
    k32.K32GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
    return pmc.WS / 2**20


class FakeWorker:
    """Emits like LocalPresetWorker. mode: 'save', 'fail' or 'cancel'."""
    def __init__(self):
        self.mode, self.output, self.finished_at = "save", None, None

    def run(self, request, emit, cancelled, **_kw):
        emit("stage", "Fake job running…")
        time.sleep(0.2)
        try:
            if self.mode == "fail":
                raise RuntimeError("simulated backend failure")
            if self.mode == "save":
                emit("saved", Path(self.output))   # real workers emit a Path
        finally:
            self.finished_at = time.perf_counter()


def make_images(folder):
    paths = {}
    for i, (ext, colour) in enumerate((("png", "#d04040"), ("jpg", "#3070d0"), ("webp", "#30a050"))):
        img = Image.new("RGB", (1024, 1024), colour)
        d = ImageDraw.Draw(img)
        d.ellipse((200, 200, 824, 824), fill="white"); d.text((480, 500), ext.upper(), fill="black")
        paths[ext] = folder / f"result-{ext}.{ext}"
        img.save(paths[ext])
    src = Image.new("RGB", (768, 1024), "#999999"); ImageDraw.Draw(src).rectangle((100, 100, 668, 924), fill="#555")
    paths["source"] = folder / "source.png"; src.save(paths["source"])
    return paths


def main():
    tmp = Path(tempfile.mkdtemp(prefix="preview-test-"))
    EVIDENCE.mkdir(exist_ok=True)
    imgs = make_images(tmp)
    os.environ["MYSTUDIO_PROMPT_LIBRARY"] = str(tmp / "prompt-library.json")   # never touch the real library
    root = tk.Tk()
    worker = FakeWorker()
    my_studio.StudioLibrary = lambda: SimpleNamespace(record=lambda *a, **k: None)
    studio = my_studio.MyStudio(root, worker)
    studio.library = SimpleNamespace(record=lambda *a, **k: None)   # never touch the real history


    def pump(seconds):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            root.update(); time.sleep(0.01)

    def run_job(tool, output, mode="save", source=None, timeout=10):
        worker.mode, worker.output, worker.finished_at = mode, output, None
        studio.tool.set(tool); studio.update_tool()
        if source: studio.source.set(str(source))
        studio.prompt.delete("1.0", "end"); studio.prompt.insert("1.0", "self-test prompt")
        studio.start_button.invoke()
        end = time.perf_counter() + timeout
        while time.perf_counter() < end:
            root.update()
            if studio.started is None and worker.finished_at and (mode != "save" or (
                    studio.result.result == Path(output) and studio.result.photos)):
                return time.perf_counter() - worker.finished_at
            time.sleep(0.005)
        return None

    def grab(name):
        """Capture only the My Studio window (PrintWindow), never the rest of the screen."""
        root.update(); pump(0.4)
        u32, g32 = ctypes.windll.user32, ctypes.windll.gdi32
        u32.GetAncestor.restype = wt.HWND; u32.GetAncestor.argtypes = (wt.HWND, wt.UINT)
        hwnd = u32.GetAncestor(root.winfo_id(), 2)
        rect = wt.RECT(); u32.GetWindowRect(hwnd, ctypes.byref(rect))
        w, h = rect.right - rect.left, rect.bottom - rect.top
        u32.GetDC.restype = wt.HDC; g32.CreateCompatibleDC.restype = wt.HDC
        g32.CreateCompatibleBitmap.restype = wt.HBITMAP
        g32.CreateCompatibleDC.argtypes = (wt.HDC,); g32.CreateCompatibleBitmap.argtypes = (wt.HDC, ctypes.c_int, ctypes.c_int)
        g32.SelectObject.argtypes = (wt.HDC, wt.HGDIOBJ); u32.PrintWindow.argtypes = (wt.HWND, wt.HDC, wt.UINT)
        g32.GetBitmapBits.argtypes = (wt.HBITMAP, ctypes.c_long, ctypes.c_void_p)
        g32.DeleteObject.argtypes = (wt.HGDIOBJ,); g32.DeleteDC.argtypes = (wt.HDC,); u32.ReleaseDC.argtypes = (wt.HWND, wt.HDC)
        screen = u32.GetDC(None); mem = g32.CreateCompatibleDC(screen); bmp = g32.CreateCompatibleBitmap(screen, w, h)
        g32.SelectObject(mem, bmp)
        u32.PrintWindow(hwnd, mem, 2)
        buf = ctypes.create_string_buffer(w * h * 4); g32.GetBitmapBits(bmp, len(buf), buf)
        Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1).save(EVIDENCE / name)
        g32.DeleteObject(bmp); g32.DeleteDC(mem); u32.ReleaseDC(None, screen)
    def layout_ok():
        root.update()
        pv = studio.result
        px0, py0 = pv.winfo_rootx(), pv.winfo_rooty()
        px1, py1 = px0 + pv.winfo_width(), py0 + pv.winfo_height()
        wx1, wy1 = root.winfo_rootx() + root.winfo_width(), root.winfo_rooty() + root.winfo_height()
        form = [studio.start_button, studio.cancel_button, studio.prompt, studio.source_entry, studio.status_label,
                studio.tool_picker, studio.seed_entry]
        overlap = [w for w in form if w.winfo_ismapped() and not (
            w.winfo_rootx() + w.winfo_width() <= px0 or w.winfo_rootx() >= px1 or
            w.winfo_rooty() + w.winfo_height() <= py0 or w.winfo_rooty() >= py1)]
        buttons = [pv.open_button, pv.folder_button, pv.source_button, pv.delete_button, studio.start_button]
        clipped = [b for b in buttons if b.winfo_rootx() + b.winfo_width() > wx1 or b.winfo_rooty() + b.winfo_height() > wy1]
        canvas = (pv.canvas.winfo_width(), pv.canvas.winfo_height())
        return not overlap and not clipped and min(canvas) >= 150, f"canvas {canvas[0]}x{canvas[1]}, overlaps {len(overlap)}, clipped {len(clipped)}"

    pump(0.5)
    check("placeholder before first job", studio.result.result is None and studio.result.info.get() == "No result yet")

    # 1-2: generate jobs, three formats
    for ext in ("png", "jpg", "webp"):
        t = run_job("Generate an image", imgs[ext])
        check(f"{ext.upper()} result shown within 1 s", t is not None and t < 1.0, f"{t * 1000:.0f} ms" if t else "timeout")

    # 3: layouts
    root.state("normal"); root.geometry("800x650"); pump(0.6)
    ok, detail = layout_ok(); check("800x650 layout fits, no overlap", ok, detail); grab("preview-800x650.png")
    root.state("zoomed"); pump(0.8)
    ok, detail = layout_ok(); check("maximised layout fits, no overlap", ok, detail + f", window {root.winfo_width()}x{root.winfo_height()}")
    grab("preview-maximised.png")
    root.state("normal"); root.geometry("1120x700"); pump(0.5)

    # 5: edit job shows before/after
    t = run_job("Edit an image", imgs["png"], source=imgs["source"])
    captions = [c for c, _i, _s in studio.result.images]
    check("edit job shows Before and After", captions == ["Before", "After"] and len(studio.result.photos) == 2,
          f"{captions}, {t * 1000:.0f} ms" if t else "timeout")
    grab("preview-before-after.png")

    # 4: use as source
    studio.tool.set("Generate an image"); studio.update_tool()
    studio.result.source_button.invoke()
    check("Use as source fills path and selects Edit", studio.source.get() == str(imgs["png"]) and studio.tool.get() == "Edit an image")

    # 6: failed and cancelled jobs keep the preview
    before = (studio.result.result, len(studio.result.photos))
    run_job("Generate an image", imgs["jpg"], mode="fail"); pump(0.3)
    check("failed job keeps previous preview", (studio.result.result, len(studio.result.photos)) == before
          and studio.status.get().startswith("Job failed"), studio.status.get())
    run_job("Generate an image", imgs["jpg"], mode="cancel"); pump(0.3)
    check("job without export keeps previous preview", studio.result.result == before[0])
    bad = tmp / "broken.png"; bad.write_bytes(b"not an image")
    studio.result.show(bad); pump(0.5)
    check("broken image file keeps previous preview", studio.result.result == before[0] and "Could not show" in studio.result.info.get(),
          studio.result.info.get())

    # Delete: result goes to the Recycle Bin, source untouched, preview cleared
    victim = tmp / "my-studio-selftest-delete-me.png"
    shutil.copy(imgs["png"], victim)
    t = run_job("Edit an image", victim, source=imgs["source"])
    ok = studio.result.delete_result(confirm=False); pump(0.3)
    check("Delete moves the result to the Recycle Bin and clears the preview", ok and not victim.exists()
          and studio.result.result is None and studio.result.delete_button.instate(["disabled"])
          and imgs["source"].exists() and "Recycle Bin" in studio.result.info.get(), studio.result.info.get())
    check("Delete does nothing when no result is shown", studio.result.delete_result(confirm=False) is False)

    # Advanced Edit callback
    window = tk.Toplevel(root)
    editor = AdvancedEdit(window, worker)
    editor.on_saved = studio.result.show
    worker.mode, worker.output = "save", imgs["webp"]
    editor.start_job(SimpleNamespace(image=imgs["source"]))
    end = time.perf_counter() + 8
    while time.perf_counter() < end and studio.result.result != Path(imgs["webp"]):
        root.update(); time.sleep(0.01)
    pump(0.3)
    check("Advanced Edit (Qwen) result appears in My Studio preview", studio.result.result == Path(imgs["webp"])
          and len(studio.result.images) == 2)
    window.destroy()

    # 7: ten jobs memory
    pump(0.5); start_mb = working_set_mb()
    for i in range(10):
        run_job("Generate an image", imgs[("png", "jpg", "webp")[i % 3]] if i % 3 else imgs["png"])
        if i % 2: run_job("Edit an image", imgs["jpg"], source=imgs["source"])
    pump(0.5); end_mb = working_set_mb()
    check("10+ jobs: working set grows < 100 MB", end_mb - start_mb < 100, f"{start_mb:.0f} MB -> {end_mb:.0f} MB")

    root.destroy()
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{sum(results)}/{len(results)} checks passed", flush=True)
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())

