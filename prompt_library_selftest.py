"""Exercise preset storage and the GUI with temporary data and a fake worker."""
import ctypes.wintypes as wt
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
import tkinter as tk
from tkinter import font as tkfont

from PIL import Image

HERE = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="prompt-lib-test-"))
os.environ["MYSTUDIO_PROMPT_LIBRARY"] = str(TMP / "library.json")

import my_studio  # noqa: E402  (after the env var so the app uses the temporary library)
from prompt_library import PromptLibrary  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)


def model_tests():
    path = TMP / "model.json"
    lib = PromptLibrary(path)
    check("new library is empty",
          not lib.presets and not lib.combinations and not lib.data["selected"])
    check("open does not write the library", not path.exists())
    check("empty library passes user wording to Mage",
          lib.compose("Move them one step to the left.", "mage") == "Move them one step to the left.")
    added, replaced = lib.import_file(HERE / "starter-pack.json")
    check("optional pack imports 18 unchanged presets", (added, replaced) == (18, 0))
    check("optional import leaves the selection empty", not lib.data["selected"])
    lib.set_selected("P04", True)
    combos = {c["name"]: c["presets"] for c in lib.combinations}
    check("7 named combinations as specified", len(combos) == 7
          and combos["Couple Quality"] == ["P03", "P04", "P06", "P07", "P17", "P18"]
          and combos["Pose Transfer"] == ["P03", "P09", "P07", "P18"] and combos["Restore Only"] == ["P08", "P18"]
          and combos["Neutral Light"] == ["P05", "P15", "P04"], str(list(combos)))
    p04 = lib.get("P04")["text"]
    check("default prompt mode is compiled", lib.mode == "compiled")
    check("raw compose: user text first, then ticked presets", lib.compose("  Make the shirt white. ", "mage", "raw")
          == "Make the shirt white.\n\n" + p04)
    check("compose: upscale sends no prompt", lib.compose("x", "upscale") == "")
    check("compiled compose starts with the user's words", lib.compose("Make the shirt white.", "mage")
          .startswith("Make the shirt white. Keep"))
    lib.set_selected("P01", True)
    check("ticked presets follow library order", [p["id"] for p in lib.selected_presets()] == ["P01", "P04"])

    uid = lib.add("My lighting", "Golden hour light.")
    lib.update(uid, name="My warm light", text="Warm golden light.")
    check("create, rename, edit", lib.get(uid)["name"] == "My warm light" and lib.get(uid)["text"] == "Warm golden light.")
    dup = lib.duplicate(uid)
    check("duplicate placed after original", lib.presets.index(lib.get(dup)) == lib.presets.index(lib.get(uid)) + 1)
    lib.move("P18", -17)
    check("reorder", lib.presets[0]["id"] == "P18" and lib.presets[1]["id"] == "P01")
    lib.set_favorite("P10", True)
    lib.set_hotkey("P06", "Ctrl+1"); lib.set_hotkey("P07", "Ctrl+1")
    check("hotkeys unique", lib.get("P07")["hotkey"] == "Ctrl+1" and lib.get("P06")["hotkey"] is None)
    kid = lib.save_combination("Mine")
    lib.rename_combination(kid, "Mine renamed")
    check("save + rename combination", lib.get_combination(kid)["name"] == "Mine renamed"
          and lib.get_combination(kid)["presets"] == ["P01", "P04"])
    lib.set_selected(dup, True)
    lib.delete(dup)
    check("delete removes preset from selection", lib.get(dup) is None and dup not in lib.data["selected"])

    again = PromptLibrary(path)
    check("everything persists across restart", again.data == lib.data)
    check("atomic write: no temp file left, schema 1", not path.with_name(path.name + ".tmp").exists()
          and json.loads(path.read_text(encoding="utf-8"))["schema"] == 1)

    export = TMP / "export.json"
    lib.export(export)
    other = PromptLibrary(TMP / "other.json")
    added, replaced = other.import_file(export)
    check("export / import round trip", added == 19 and replaced == 0 and other.get(uid)["text"] == "Warm golden light."
          and other.get_combination(kid) is not None, f"added {added}, updated {replaced}")
    bad = TMP / "bad.json"; bad.write_text('{"hello": 1}', encoding="utf-8")
    try:
        other.import_file(bad); rejected = False
    except ValueError:
        rejected = True
    check("invalid import file rejected", rejected)

    lib.update("P04", text="changed")
    reopened = PromptLibrary(path)
    check("upgrading preserves user changes to saved presets and combinations",
          reopened.snapshot() == lib.snapshot() and reopened.get("P04")["text"] == "changed")
    lib.clear_selection()
    check("clear selection", lib.data["selected"] == [])

    damaged = TMP / "damaged.json"; damaged.write_text("{not json", encoding="utf-8")
    broken = PromptLibrary(damaged)
    kept = list(TMP.glob("damaged.damaged-*.json"))
    check("damaged file kept aside and empty library opened", not broken.presets and kept and broken.warning)


class FakeWorker:
    def __init__(self):
        self.requests = []
        self.save_to = None

    def run(self, request, emit, cancelled, **_kw):
        self.requests.append(request)
        time.sleep(0.05)
        if self.save_to is not None:
            Image.new("RGB", (32, 32), "white").save(self.save_to)
            emit("saved", Path(self.save_to))


def gui_tests():
    root = tk.Tk()
    worker = FakeWorker()
    studio = my_studio.MyStudio(root, worker)
    history_db = TMP / "history.sqlite3"   # prompt records go to a temporary database, never the real one
    studio.library = type("NoHistory", (), {"record": lambda *a, **k: None, "path": history_db})()
    lib, bar = studio.prompt_library, studio.presets
    root.update()
    check("main window shows the starter hint for an empty library",
          not bar.chips and bar.summary.get() == "Add your own presets, or import the starter pack")
    lib.import_file(HERE / "starter-pack.json")
    lib.set_selected("P04", True)
    bar.refresh()
    bar.mode.set("raw"); bar._mode_changed()   # step-2 checks below expect the raw (append) wording

    def pump(seconds=0.3):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            root.update(); time.sleep(0.01)

    def run(tool, text, source=None):
        studio.tool.set(tool); studio.update_tool()
        if source:
            studio.source.set(str(source))
        studio.prompt.delete("1.0", "end"); studio.prompt.insert("1.0", text)
        count = len(worker.requests)
        studio.start_button.invoke()
        end = time.perf_counter() + 5
        while time.perf_counter() < end and (studio.started is not None or len(worker.requests) == count):
            root.update(); time.sleep(0.01)
        return worker.requests[-1] if len(worker.requests) > count else None

    pump(0.5)
    chip_ids = [pid for _c, _v, pid in bar.chips]
    check("chips show favourites + ticked", chip_ids == ["P01", "P02", "P03", "P04", "P06", "P07", "P17", "P18"],
          str(chip_ids))
    check("idle progress bar is empty", str(studio.progress.cget("mode")) == "determinate"
          and float(studio.progress.cget("value")) == 0)

    request = run("Generate an image", "A red apple on a table.")
    check("Run sends user text + ticked preset", request and request.prompt == "A red apple on a table.\n\n"
          + lib.get("P04")["text"])
    check("progress bar back to empty after job", str(studio.progress.cget("mode")) == "determinate")

    chip = next(c for c, _v, pid in bar.chips if pid == "P07")
    chip.invoke(); pump()
    check("clicking a chip ticks it and saves", lib.is_selected("P07")
          and "P07" in json.loads(Path(os.environ["MYSTUDIO_PROMPT_LIBRARY"]).read_text(encoding="utf-8"))["selected"])

    bar.apply_combination("C01"); pump()
    source = TMP / "src.png"; Image.new("RGB", (64, 64), "gray").save(source)
    request = run("Edit an image", "Change only the man's shirt to plain white linen.", source)
    expected = "\n\n".join(["Change only the man's shirt to plain white linen."]
                           + [lib.get(i)["text"] for i in ("P03", "P04", "P06", "P07", "P17", "P18")])
    check("Couple Quality combination sent in library order (raw)", request and request.prompt == expected)

    # step 3: compiled mode
    compiled_radio = bar.mode_box.winfo_children()[0]
    compiled_radio.invoke(); pump()
    check("Compiled/Raw switch saves the mode", lib.mode == "compiled"
          and json.loads(Path(os.environ["MYSTUDIO_PROMPT_LIBRARY"]).read_text(encoding="utf-8"))["settings"]["mode"]
          == "compiled")
    text = "Change only the man's shirt to plain white linen."
    expected = lib.plan(text, "mage").text
    worker.save_to = TMP / "out-1.png"
    request = run("Edit an image", text, source)
    check("Run sends the compiled text", request and request.prompt == expected and "the woman's clothes" in expected
          and len(expected.split()) < len(lib.plan(text, "mage", "raw").text.split()),
          f"{len(expected.split())} words")
    import prompt_history
    record = prompt_history.lookup(history_db, worker.save_to)
    check("history keeps the user's words and the exact sent text", record is not None
          and record["user_text"] == text and record["sent_text"] == expected and record["mode"] == "compiled"
          and record["presets"] == ["P03", "P04", "P06", "P07", "P17", "P18"] and record["plan"])
    worker.save_to = None

    lib.set_hotkey("P05", "Ctrl+1"); bar.refresh()
    root.attributes("-topmost", True); root.focus_force(); studio.prompt.focus_force(); pump(0.5)
    studio.prompt.event_generate("<Control-Key-1>"); pump()
    check("hotkey Ctrl+1 toggles its preset", lib.is_selected("P05"))
    root.focus_force(); studio.prompt.focus_force(); pump(0.5)
    studio.prompt.event_generate("<Control-Key-1>"); pump()
    check("hotkey again un-ticks it", not lib.is_selected("P05"))
    root.attributes("-topmost", False)

    request = run("Upscale an image", "", source)
    states = [c.instate(["disabled"]) for c, _v, _p in bar.chips]
    check("upscale: chips disabled and no prompt sent", all(states) and request and request.prompt == "")

    studio.tool.set("Edit an image"); studio.update_tool()
    studio.prompt.delete("1.0", "end"); studio.prompt.insert("1.0", "Brighten the room.")
    bar.open_preview(); pump(0.7)
    shown = bar.preview_text.get("1.0", "end-1c")
    notes = bar.preview_notes.get("1.0", "end-1c")
    check("Preview prompt shows the exact text sent", shown == bar.composed() and shown.startswith("Brighten the room."))
    check("Preview explains what the compiler did", "Change: lighting" in notes, notes.splitlines()[1] if notes else "")
    bar.preview.destroy()

    bar.open_manager(); pump(0.6)
    manager = bar.manager
    check("Manage window lists all presets and combinations", manager.listbox.size() == 18
          and manager.combo_list.size() == 7)
    manager.listbox.selection_clear(0, "end"); manager.listbox.selection_set(3); manager._select_from_list()
    manager.text.delete("1.0", "end"); manager.text.insert("1.0", "Edited in the manager.")
    manager._save_text(); pump()
    check("editing a preset in the Manage window saves it", lib.get(lib.presets[3]["id"])["text"] == "Edited in the manager.")
    manager.window.destroy()

    for w, h in ((800, 650), (1120, 740)):
        root.geometry(f"{w}x{h}"); pump(0.6)
        bottom = studio.start_button.winfo_rooty() + studio.start_button.winfo_height()
        limit = root.winfo_rooty() + root.winfo_height()
        lines = studio.prompt.winfo_height() // tkfont.Font(font=studio.prompt.cget("font")).metrics("linespace")
        check(f"{w}x{h}: form fits, prompt box {studio.prompt.winfo_height()} px = {lines} lines", bottom <= limit
              and lines >= 3, f"bottom {bottom - root.winfo_rooty()} of {root.winfo_height()}")
        bar_right = bar.winfo_rootx() + bar.winfo_width()
        items = [(pid, c) for c, _v, pid in bar.chips] + [(f"control {n}", c) for n, c in enumerate(bar.controls)]
        outside = [name for name, c in items if c.winfo_rootx() + c.winfo_width() > bar_right
                   or c.winfo_rooty() + c.winfo_height() > bar.flow.winfo_rooty() + bar.flow.winfo_height()]
        check(f"{w}x{h}: every chip fully visible", not outside and bar_right <= studio.result.winfo_rootx(),
              f"{len(bar.chips)} chips, outside {outside}")

    selected = list(lib.data["selected"])
    for callback in root.tk.splitlist(root.tk.call("after", "info")):
        root.tk.call("after", "cancel", callback)
    root.destroy()
    root2 = tk.Tk()
    studio2 = my_studio.MyStudio(root2, FakeWorker())
    root2.update()
    ticked = [pid for _c, v, pid in studio2.presets.chips if v.get()]
    check("selection and mode survive app restart", studio2.prompt_library.data["selected"] == selected
          and set(ticked) == set(selected) and studio2.presets.mode.get() == "compiled", str(selected))
    root2.destroy()


def main():
    try:
        model_tests()
        gui_tests()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print(f"\n{sum(results)}/{len(results)} checks passed", flush=True)
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
