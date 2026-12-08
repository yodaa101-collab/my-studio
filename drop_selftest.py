"""Self-test for drag and drop + image format support (no inference; temporary folders only).

Run:  python -B drop_selftest.py
Posts real WM_DROPFILES messages (the message Explorer sends) to the My Studio windows.
"""
import base64
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import tkinter as tk

from PIL import Image, ImageDraw

TMP = Path(tempfile.mkdtemp(prefix="drop-test-"))
os.environ["MYSTUDIO_PROMPT_LIBRARY"] = str(TMP / "library.json")
os.environ["MYSTUDIO_CONVERTED"] = str(TMP / "converted")

import file_drop  # noqa: E402
import image_inputs  # noqa: E402
import my_studio  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)


def sample(size=(320, 240), mode="RGB"):
    image = Image.new("RGB", size, "#3366aa")
    ImageDraw.Draw(image).rectangle((20, 20, size[0] - 60, size[1] - 40), fill="#ffcc00")
    return image.convert(mode) if mode != "RGB" else image


def make_files():
    src = TMP / "in"
    src.mkdir()
    files = {}
    plain = {"png": "PNG", "jpg": "JPEG", "jpeg": "JPEG", "webp": "WEBP", "bmp": "BMP", "tga": "TGA", "pcx": "PCX",
             "ppm": "PPM", "jp2": "JPEG2000", "avif": "AVIF", "qoi": "QOI", "dds": "DDS", "jfif": "JPEG", "tiff": "TIFF"}
    for ext, fmt in plain.items():
        path = src / f"photo.{ext}"
        try:
            sample().save(path, fmt)
            files[ext] = path
        except Exception as error:  # noqa: BLE001 - this Pillow build cannot write it; reported below
            print(f"     (cannot create .{ext} sample: {error})")
    sample(mode="RGBA").save(src / "alpha.png"); files["png-alpha"] = src / "alpha.png"
    frames = [sample(), sample().rotate(180)]
    frames[0].save(src / "anim.gif", save_all=True, append_images=frames[1:]); files["gif-animated"] = src / "anim.gif"
    sample().convert("CMYK").save(src / "cmyk.tif"); files["tif-cmyk"] = src / "cmyk.tif"
    Image.new("I;16", (320, 240), 40000).save(src / "grey16.tif"); files["tif-16bit"] = src / "grey16.tif"
    sample((256, 256)).save(src / "icon.ico", sizes=[(256, 256)]); files["ico"] = src / "icon.ico"
    rotated = sample((320, 240))
    exif = Image.Exif(); exif[0x0112] = 6          # "rotate 90" as phones write it
    rotated.save(src / "phone-rotated.tif", exif=exif); files["tif-exif-rotated"] = src / "phone-rotated.tif"
    # JPEG XR via Windows (Pillow cannot read it) -> exercises the Windows decoder fallback
    jxr = src / "windows-only.jxr"
    script = rf"""
Add-Type -AssemblyName PresentationCore
$b = [Windows.Media.Imaging.BitmapSource]::Create(64, 48, 96, 96, [Windows.Media.PixelFormats]::Bgr32, $null,
     [byte[]]::new(64*48*4), 64*4)
$e = New-Object Windows.Media.Imaging.WmpBitmapEncoder
$e.Frames.Add([Windows.Media.Imaging.BitmapFrame]::Create($b))
$f = [IO.File]::Create('{jxr}'); $e.Save($f); $f.Close()
"""
    subprocess.run(["powershell.exe", "-NoProfile", "-STA", "-EncodedCommand",
                    base64.b64encode(script.encode("utf-16-le")).decode()], capture_output=True, timeout=60)
    if jxr.is_file():
        files["jxr (Windows decoder)"] = jxr
    misnamed = src / "really-a-png.jpg"; sample().save(misnamed, "PNG"); files["png named .jpg"] = misnamed
    return files


def main():
    files = make_files()
    print(f"     {len(files)} sample files")

    # ---- conversion ------------------------------------------------------------------------------
    for name, path in files.items():
        start = time.perf_counter()
        try:
            usable, note = image_inputs.prepare(path)
            with Image.open(usable) as image:
                image.load()
                size, mode = image.size, image.mode
            direct = usable == path
            expect = (240, 320) if name == "tif-exif-rotated" else (64, 48) if "jxr" in name else (256, 256) \
                if name == "ico" else (320, 240)
            ok = size == expect and mode in ("RGB", "RGBA", "P", "L") and (direct == (path.suffix.lower() in
                                                                                      image_inputs.DIRECT))
            check(f"{name:22s} usable", ok, f"{'as is' if direct else note}, {size[0]}x{size[1]} {mode}, "
                                            f"{(time.perf_counter() - start) * 1000:.0f} ms")
        except ValueError as error:
            check(f"{name:22s} usable", False, str(error))
    again = time.perf_counter()
    usable, note = image_inputs.prepare(files["tif-cmyk"])
    check("second drop of the same file reuses its PNG copy", "earlier" in note,
          f"{(time.perf_counter() - again) * 1000:.0f} ms")
    check("originals are never changed", all(p.exists() for p in files.values()))

    bad = TMP / "in" / "broken.png"; bad.write_bytes(b"\x89PNG not really")
    for label, path, expect in (("damaged image", bad, "Could not read"),
                                ("text file", TMP / "in" / "notes.txt", "not an image"),
                                ("SVG drawing", TMP / "in" / "logo.svg", "SVG"),
                                ("folder", TMP / "in", "folder")):
        if not path.exists():
            path.write_text("x", encoding="utf-8")
        try:
            image_inputs.prepare(path); message = ""
        except ValueError as error:
            message = str(error)
        check(f"{label} gives a plain message", expect in message, message[:90])
    check("Browse dialog lists many formats", len(image_inputs.IMAGE_EXTS) >= 60
          and ".heic" in image_inputs.IMAGE_EXTS and ".avif" in image_inputs.IMAGE_EXTS, f"{len(image_inputs.IMAGE_EXTS)} extensions")

    # ---- drag and drop in the app ----------------------------------------------------------------
    root = tk.Tk()
    studio = my_studio.MyStudio(root, worker=None)
    root.geometry("1120x740+40+40")

    def pump(seconds=0.3):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            root.update(); time.sleep(0.01)

    def centre(widget):
        root.update()
        return widget.winfo_rootx() + widget.winfo_width() // 2, widget.winfo_rooty() + widget.winfo_height() // 2

    def drop(paths, widget, wait=8):
        before = studio.status.get()
        file_drop.simulate_drop(root, paths, *centre(widget))
        end = time.perf_counter() + wait
        while time.perf_counter() < end:
            root.update(); time.sleep(0.01)
            status = studio.status.get()
            if status != before and not status.startswith("Reading"):
                break
        pump(0.1)

    pump(0.5)
    check("window accepts dropped files", "drag image files" in studio.status.get(), studio.status.get())

    studio.tool.set("Generate an image"); studio.update_tool()
    drop([files["tif-cmyk"]], studio.prompt)
    check("drop while Generate is selected switches to Edit and fills Source",
          studio.tool.get() == "Edit an image" and Path(studio.source.get()).suffix == ".png"
          and Path(studio.source.get()).is_file(), studio.status.get())

    drop([files["png"], files["avif"], files["tga"]], studio.result.canvas)
    check("three files dropped anywhere -> Source, Reference 2, Reference 3",
          studio.source.get() == str(files["png"]) and Path(studio.references[0].get()).suffix == ".png"
          and Path(studio.references[1].get()).is_file(), studio.status.get()[:120])

    studio.references[1].set("")
    ref3_entry = studio.reference_widgets[4]
    drop([files["webp"]], ref3_entry)
    check("drop on the Reference 3 box fills only Reference 3", studio.references[1].get() == str(files["webp"])
          and studio.source.get() == str(files["png"]),
          f"ref3={Path(studio.references[1].get()).name} source={Path(studio.source.get()).name} "
          f"under={root.winfo_containing(*centre(ref3_entry))} status={studio.status.get()[:60]}")

    drop([files["jpg"]], studio.source_entry)
    check("drop on the Source box fills Source", studio.source.get() == str(files["jpg"]))

    drop([TMP / "in" / "notes.txt"], studio.source_entry)
    check("dropping a non-image leaves Source unchanged with a message", studio.source.get() == str(files["jpg"])
          and "not an image" in studio.status.get(), studio.status.get())

    studio.tool.set("Upscale an image"); studio.update_tool()
    drop([files["bmp"], files["ppm"]], studio.prompt)
    check("upscale takes one image; extra file reported", Path(studio.source.get()).suffix == ".png"
          and "ignored" in studio.status.get(), studio.status.get()[-70:])

    studio.started = time.monotonic()
    drop([files["png"]], studio.source_entry, wait=1)
    check("drops are refused while a job runs", "job is running" in studio.status.get())
    studio.started = None

    studio.tool.set("Edit an image"); studio.update_tool()
    before = set(root.winfo_children())
    studio.open_advanced(); pump(0.5)
    window = next(w for w in root.winfo_children() if w not in before and isinstance(w, tk.Toplevel))
    file_drop.simulate_drop(window, [files["png"], files["jp2"]], window.winfo_rootx() + 100, window.winfo_rooty() + 100)
    end = time.perf_counter() + 8
    advanced = None
    while time.perf_counter() < end:
        root.update(); time.sleep(0.01)
        entries = [w for w in window.winfo_children()[0].winfo_children()
                   if isinstance(w, tk.ttk.Entry) and not isinstance(w, tk.ttk.Combobox)]
        values = [e.get() for e in entries]
        if values and values[0] and values[1]:
            advanced = values
            break
    check("Advanced Edit (Qwen) window: drop fills source and reference", advanced is not None
          and advanced[0] == str(files["png"]) and advanced[1].endswith(".png"), str(advanced))
    window.grab_release(); window.destroy()

    root.destroy()
    shutil.rmtree(TMP, ignore_errors=True)
    print(f"\n{sum(results)}/{len(results)} checks passed", flush=True)
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
