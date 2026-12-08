"""Self-test: prompt library + compiler inside Advanced Edit (Qwen). No inference; temporary library and history.

Run:  python -B advanced_presets_selftest.py
"""
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import time
import tkinter as tk

from PIL import Image

TMP = Path(tempfile.mkdtemp(prefix="adv-presets-"))
os.environ["MYSTUDIO_PROMPT_LIBRARY"] = str(TMP / "library.json")

import advanced_edit  # noqa: E402
import my_studio  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)


class FakeWorker:
    requests = []

    def run(self, request, emit, cancelled, *, preview=None):
        if request is not None:
            FakeWorker.requests.append(request)
            out = TMP / f"out-{len(FakeWorker.requests)}.png"
            Image.new("RGB", (40, 60), "white").save(out)
            emit("saved", out)


def main():
    src, ref, skel = (TMP / name for name in ("source.png", "ref.png", "skeleton.png"))
    for path in (src, ref, skel):
        Image.new("RGB", (64, 96), "#456").save(path)

    root = tk.Tk()
    root.geometry("1120x740+30+30")
    studio = my_studio.MyStudio(root, worker=None)
    history_db = TMP / "history.sqlite3"
    studio.library = type("NoHistory", (), {"record": lambda *a, **k: None, "path": history_db})()
    my_studio.LocalWorker = FakeWorker              # Advanced Edit gets the fake worker
    lib = studio.prompt_library

    def pump(seconds=0.3):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            root.update()
            time.sleep(0.01)

    studio.tool.set("Edit an image"); studio.update_tool()
    before = set(root.winfo_children())
    studio.open_advanced(); pump(0.6)
    window = next(w for w in root.winfo_children() if w not in before and isinstance(w, tk.Toplevel))
    # find the AdvancedEdit object through the preset bar's engine callback
    editor = None
    for widget in window.winfo_children()[0].winfo_children():
        for child in widget.winfo_children():
            owner = getattr(getattr(child, "get_engine", None), "__self__", None)
            if isinstance(owner, advanced_edit.AdvancedEdit):
                editor = owner
    check("Advanced Edit shows the preset bar", editor is not None and editor.presets is not None)
    check("both windows share one library", editor.library is lib)
    check("Advanced Edit opens with an empty library and a starter hint",
          not editor.presets.chips
          and editor.presets.summary.get() == "Add your own presets, or import the starter pack")
    lib.import_file(Path(__file__).with_name("starter-pack.json"))
    for pid in ("P03", "P04", "P06", "P18"):
        lib.set_selected(pid, True)
    studio.presets.refresh()
    editor.presets.refresh()
    ticked = {pid for _c, v, pid in editor.presets.chips if v.get()}
    check("the main window's selection appears in Advanced Edit", ticked == {"P03", "P04", "P06", "P18"}, str(ticked))

    def run_edit(text, mode_index=0, reference=None):
        editor.mode.set(advanced_edit.MODES[mode_index]); editor.update_mode()
        editor.primary.set(str(src))
        editor.reference.set(str(reference) if reference else "")
        if mode_index == 1:
            editor.pose_candidate = (advanced_edit.image_signature(ref), advanced_edit.image_signature(skel))
            editor.pose_approved = True
        editor.instruction.delete("1.0", "end"); editor.instruction.insert("1.0", text)
        count = len(FakeWorker.requests)
        editor.start()
        end = time.perf_counter() + 5
        while len(FakeWorker.requests) == count and time.perf_counter() < end:
            pump(0.05)
        pump(0.4)
        return FakeWorker.requests[-1] if len(FakeWorker.requests) > count else None

    shirt = "Change only the man's shirt to plain white linen."
    request = run_edit(shirt)
    check("image edit, no reference: structured Qwen text", request and request.compiled
          and request.instruction.startswith("Edit: " + shirt) and "matte finish" in request.instruction,
          request.instruction[:80] if request else "no request")
    request = run_edit("Use the jacket colour from picture 2.", reference=ref)
    check("image edit with a reference names both pictures", request and
          request.instruction.startswith("Picture 1 is the source photo") and "Picture 2 is a reference" in
          request.instruction)
    request = run_edit("Use the new pose.", mode_index=1, reference=ref)
    check("pose transfer: skeleton role, pose lock lifted, no double prefix", request and request.compiled
          and "approved pose skeleton" in request.instruction and "the pose," not in request.instruction
          and request.reference == skel.resolve())
    source = Path(advanced_edit.__file__).read_text(encoding="utf-8")
    check("worker adds its old picture prefix only when the text is not compiled",
          advanced_edit.worker_prompt("x", True, True) == "x"
          and advanced_edit.worker_prompt("x", True, False) == advanced_edit.POSE_PREFIX + "x"
          and "worker_prompt(request.instruction, request.pose, request.compiled)" in source)

    editor.presets.mode.set("raw"); editor.presets._mode_changed()
    request = run_edit("Use the new pose.", mode_index=1, reference=ref)
    check("Raw mode: words + full preset texts, old prefix kept", request and not request.compiled
          and request.instruction.startswith("Use the new pose.\n\n"))
    editor.presets.mode.set("compiled"); editor.presets._mode_changed()

    rows = sqlite3.connect(history_db).execute("select user_text, sent_text, engine, mode from prompts").fetchall()
    check("Raw pose history records the exact worker text, prefix included",
          any(r[1].startswith(advanced_edit.POSE_PREFIX) and r[3] == "raw" for r in rows))
    check("each Advanced Edit result is saved with words, sent text and engine", len(rows) == 4
          and rows[0][0] == shirt and rows[0][1].startswith("Edit: ") and rows[2][2] == "qwen-pose",
          f"{len(rows)} rows")
    check("result preview shows the Advanced Edit image", studio.result.result is not None
          and Path(studio.result.result).name.startswith("out-"))

    editor.presets.open_preview(); pump(0.5)
    preview = editor.presets.preview
    check("Preview prompt opens from Advanced Edit (above its modal grab)", preview is not None
          and preview.winfo_viewable())
    preview.destroy()

    for size in ("650x470", "900x620"):
        window.geometry(size); pump(0.5)
        box = editor.instruction
        bar = editor.presets
        inside = bar.winfo_rooty() + bar.winfo_height() <= window.winfo_rooty() + window.winfo_height() + 2
        lines = box.winfo_height() // max(1, int(box.tk.call("font", "metrics", box.cget("font"), "-linespace")))
        check(f"{size}: instruction keeps >=2 lines and the bar is inside the window", lines >= 2 and inside,
              f"lines={lines} bar_bottom={bar.winfo_rooty() + bar.winfo_height() - window.winfo_rooty()}")

    editor.presets.toggle("P07"); pump(0.1)
    window.grab_release(); window.destroy(); pump(0.3)
    ticked = {pid for _c, v, pid in studio.presets.chips if v.get()}
    check("closing Advanced Edit refreshes the main window's chips", "P07" in ticked, str(ticked))

    root.destroy()
    shutil.rmtree(TMP, ignore_errors=True)
    print(f"\n{sum(results)}/{len(results)} checks passed", flush=True)
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
