"""Self-test for quality modes (no inference; reads the installed preset graphs, temporary library only).

Run:  python -B quality_selftest.py
"""
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
import tkinter as tk

TMP = Path(tempfile.mkdtemp(prefix="quality-test-"))
os.environ["MYSTUDIO_PROMPT_LIBRARY"] = str(TMP / "library.json")

import mystudio_backends as backends  # noqa: E402
import my_studio  # noqa: E402
import quality_modes as q  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)


def graph(engine, settings=(), high_detail=False):
    request = backends.PresetRequest(engine=engine, image=Path("x.png"), prompt="p", seed=853476, scale=2,
                                     high_detail=high_detail, quality=settings)
    return backends.build_workflow(request, "source.png")[0]


def main():
    none = {}
    # ---- rules -------------------------------------------------------------------------------------
    fast = q.resolve("mage", "Fast", data=none)
    check("Fast = verified baseline, preset graph untouched", fast.settings == () and fast.verified, fast.label())
    auto = q.resolve("mage", "Intelligent Auto", free_gb=20, data=none)
    check("Auto uses Fast until a benchmark proves a better mode", auto.used == "Fast" and auto.settings == ()
          and "no benchmark" in auto.note, auto.label())
    better = {"mage": {"High Quality": {"verified": True, "better": True, "summary": "sharper faces"},
                       "Maximum Quality": {"verified": True, "better": False}}}
    auto = q.resolve("mage", "Intelligent Auto", free_gb=20, data=better)
    check("Auto picks the best benchmark-verified mode", auto.used == "High Quality" and auto.verified, auto.label())
    auto = q.resolve("mage", "Intelligent Auto", free_gb=6, data=better)
    check("Auto falls back to Fast when free RAM is too low", auto.used == "Fast" and "GiB" in auto.note, auto.note)
    auto = q.resolve("mage", "Intelligent Auto", free_gb=20, data={"mage": {"High Quality": {
        "verified": True, "better": True, "skip_tasks": ["pose"]}}}, task="pose")
    check("Auto keeps pose edits on Fast when the benchmark says so", auto.used == "Fast" and "pose" in auto.note,
          auto.note)
    real = q.resolve("klein", "Intelligent Auto", free_gb=20)
    check("stored benchmark: Auto picks Klein High Quality", real.used == "High Quality" and real.verified, real.label())
    bal = q.resolve("mage", "Balanced", data=none)
    check("unbenchmarked modes are labelled experimental", not bal.verified and "experimental" in bal.label(),
          bal.label())
    manual = q.resolve("klein", "Manual", manual={"steps": 99, "cfg": 9, "size": 777, "sampler": "bogus",
                                                  "scheduler": "beta"}, data=none)
    m = manual.as_dict()
    check("manual values are clamped to safe ranges", m.get("steps") == 12 and m.get("cfg") == 3.0
          and m.get("size") == 512 and m.get("sampler") == "euler" and "scheduler" not in m, str(m))
    same = q.resolve("mage", "Manual", manual=q.BASE["mage"], data=none)
    check("manual = baseline sends the untouched preset", same.settings == () and same.verified)
    check("upscale has no quality settings", q.resolve("upscale", "Maximum Quality").settings == ())

    # ---- graphs ------------------------------------------------------------------------------------
    base = graph("mage")
    check("Fast graph is byte-identical to the preset build", json.dumps(base, sort_keys=True) ==
          json.dumps(graph("mage", fast.settings), sort_keys=True))
    hq = graph("mage", q.resolve("mage", "Maximum Quality", data=none).settings)
    stem_05 = graph("mage", high_detail=True)
    expect = json.loads(json.dumps(stem_05)); expect["40"]["inputs"]["steps"] = 8
    check("Mage Maximum: 8 steps on the 0.5 MP preset", json.dumps(hq, sort_keys=True) == json.dumps(expect, sort_keys=True)
          and json.dumps(stem_05) != json.dumps(base), str(hq["40"]["inputs"]))
    check("Mage 0.5 MP setting uses the installed 0.5 MP preset graph",
          json.dumps(graph("mage", (("megapixels", 0.5),)), sort_keys=True) == json.dumps(stem_05, sort_keys=True))
    man = graph("mage", q.resolve("mage", "Manual", manual={"steps": 6, "sampler": "dpmpp_2m",
                                                            "scheduler": "beta", "cfg": 1.5}, data=none).settings)
    check("Mage manual settings reach the KSampler", man["40"]["inputs"]["steps"] == 6
          and man["40"]["inputs"]["sampler_name"] == "dpmpp_2m" and man["40"]["inputs"]["scheduler"] == "beta"
          and man["40"]["inputs"]["cfg"] == 1.5)
    kq = graph("klein", q.resolve("klein", "High Quality", data=none).settings)
    check("Klein High: 6 steps at 768 x 768", kq["7"]["inputs"]["steps"] == 6
          and kq["8"]["inputs"]["width"] == 768 and kq["7"]["inputs"]["height"] == 768)
    check("Klein Fast graph unchanged (4 steps, 512, CFG 1.1)", graph("klein")["7"]["inputs"]["steps"] == 4
          and graph("klein")["6"]["inputs"]["cfg"] == 1.1 and graph("klein")["8"]["inputs"]["width"] == 512)

    # ---- UI ----------------------------------------------------------------------------------------
    root = tk.Tk()
    studio = my_studio.MyStudio(root, worker=None)
    studio.library = type("NoHistory", (), {"record": lambda *a, **k: None, "path": TMP / "h.sqlite3"})()
    root.geometry("1120x740+30+30")

    def pump(seconds=0.3):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            root.update()
            time.sleep(0.01)

    pump(0.5)
    studio.tool.set("Edit an image"); studio.update_tool(); pump(0.2)
    check("Quality picker defaults to Intelligent Auto", studio.quality.get() == "Intelligent Auto")
    check("effective settings shown next to the model", "steps" in studio.quality_info.get()
          and "MP" in studio.quality_info.get(), studio.quality_info.get())
    studio.quality.set("Maximum Quality"); studio.quality_changed(); pump(0.1)
    check("tested-but-no-gain mode is labelled in the window", "no visible gain" in studio.quality_info.get(),
          studio.quality_info.get())
    studio.quality.set("Intelligent Auto"); studio.prompt.delete("1.0", "end")
    studio.prompt.insert("1.0", "Change the shirt to navy."); studio.quality_changed(); pump(0.1)
    ordinary = studio.quality_info.get()
    studio.prompt_library.set_mode("raw")
    studio.prompt.delete("1.0", "end"); studio.prompt.insert("1.0", "Make them stand side by side, facing the camera.")
    studio.prompt.focus_force(); pump(0.2); studio.prompt.event_generate("<KeyRelease>"); pump(0.7)
    if "Fast" not in studio.quality_info.get():      # focus can be taken by another window during tests
        studio.quality_changed()
    check("preview line: pose edit -> Fast even in Raw mode, ordinary edit -> High", "Fast" in studio.quality_info.get()
          and "High Quality" in ordinary, f"{ordinary} | {studio.quality_info.get()}")
    studio.prompt_library.set_mode("compiled"); studio.prompt.delete("1.0", "end")
    eff = q.resolve("mage", "Intelligent Auto", free_gb=20, high_detail=True, task="pose")
    check("old 0.5 MP tick box does not override Auto", eff.used == "Fast" and dict(eff.settings).get("megapixels", 0.25) == 0.25,
          eff.label())
    studio.tool.set("Upscale an image"); studio.update_tool(); pump(0.1)
    check("Quality is disabled for upscaling", str(studio.quality_picker.cget("state")) == "disabled"
          and studio.quality_info.get() == "")
    studio.tool.set("Generate an image"); studio.update_tool(); pump(0.1)
    check("Klein shows its own settings", "px" in studio.quality_info.get(), studio.quality_info.get())

    before = set(root.winfo_children())
    studio.tool.set("Edit an image"); studio.update_tool()
    studio.edit_options(); pump(0.4)
    window = next(w for w in root.winfo_children() if w not in before and isinstance(w, tk.Toplevel))
    use = [w for w in window.winfo_children()[0].winfo_children()[0].winfo_children()
           if isinstance(w, tk.ttk.Frame)][-1].winfo_children()[0]
    spin = [w for w in window.winfo_children()[0].winfo_children()[0].winfo_children()
            if isinstance(w, tk.ttk.Spinbox)][0]
    spin.set("6"); use.invoke(); pump(0.2)
    check("Manual settings window applies steps", studio.quality.get() == "Manual"
          and "6 steps" in studio.quality_info.get(), studio.quality_info.get())
    window.destroy()

    for size in ("800x650", "1120x740"):
        root.geometry(size); pump(0.5)
        picker = studio.quality_picker
        right = picker.winfo_rootx() + picker.winfo_width()
        limit = studio.result.winfo_rootx() if studio.result.winfo_ismapped() else root.winfo_rootx() + root.winfo_width()
        check(f"{size}: Quality picker fully visible, not under the preview", right <= limit and picker.winfo_ismapped(),
              f"right={right - root.winfo_rootx()} limit={limit - root.winfo_rootx()}")

    root.destroy()
    shutil.rmtree(TMP, ignore_errors=True)
    print(f"\n{sum(results)}/{len(results)} checks passed", flush=True)
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
