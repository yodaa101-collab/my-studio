"""Accept almost any image file as a My Studio input (drag and drop or Browse).

Added by Claude on 7 Dec 2026. PNG, JPEG and WebP go to the backend as they are. Every other format is converted
once to a PNG copy in the local conversion cache (the original is never changed):
  1. Pillow (about 50 raster formats on this PC: AVIF, TIFF incl. 16-bit, PSD, TGA, BMP, GIF, ICO, DDS, JPEG 2000,
     QOI, PCX, PPM ... ; first frame, EXIF rotation applied, CMYK/16-bit/palette turned into normal RGB(A));
  2. Windows' own image decoders (WIC) for what Pillow cannot read: HEIC/HEIF (needs Microsoft's free
     "HEIF Image Extensions"), JPEG XR, camera RAW (needs "Raw Image Extension"), JPEG XL if installed.
Everything stays on this PC.
"""
import base64
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile

from PIL import Image, ImageOps
from studio_paths import DATA_DIR

Image.init()
DIRECT = {".png", ".jpg", ".jpeg", ".webp"}
NOT_IMAGES = {".pdf", ".ps", ".eps", ".mpeg", ".mpg", ".h5", ".hdf", ".bufr", ".grib", ".fit", ".fits", ".wmf", ".emf"}
PILLOW_EXTS = {ext.lower() for ext in Image.registered_extensions()} - NOT_IMAGES
WINDOWS_EXTS = {".heic", ".heif", ".hif", ".avci", ".jxr", ".wdp", ".hdp", ".jxl", ".dng", ".cr2", ".cr3", ".nef",
                ".nrw", ".arw", ".srf", ".sr2", ".orf", ".rw2", ".raf", ".pef", ".srw", ".erf", ".kdc", ".3fr", ".mrw"}
IMAGE_EXTS = sorted(PILLOW_EXTS | WINDOWS_EXTS | DIRECT)
FILETYPES = (("Images", " ".join("*" + ext for ext in IMAGE_EXTS)), ("All files", "*.*"))
CONVERTED = Path(os.environ.get("MYSTUDIO_CONVERTED") or DATA_DIR / "converted")

WIC_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName PresentationCore
$in = [IO.File]::OpenRead($env:MYSTUDIO_WIC_IN)
try {
  $decoder = [Windows.Media.Imaging.BitmapDecoder]::Create($in, [Windows.Media.Imaging.BitmapCreateOptions]::None,
                                                           [Windows.Media.Imaging.BitmapCacheOption]::OnLoad)
  $frame = $decoder.Frames[0]
  $angle = 0
  try { switch ([int]$frame.Metadata.GetQuery('System.Photo.Orientation')) { 3 {$angle=180} 6 {$angle=90} 8 {$angle=270} } } catch {}
  $source = $frame
  if ($angle) { $source = New-Object Windows.Media.Imaging.TransformedBitmap($frame, (New-Object Windows.Media.RotateTransform($angle))) }
  $encoder = New-Object Windows.Media.Imaging.PngBitmapEncoder
  $encoder.Frames.Add([Windows.Media.Imaging.BitmapFrame]::Create($source))
  $out = [IO.File]::Create($env:MYSTUDIO_WIC_OUT)
  try { $encoder.Save($out) } finally { $out.Close() }
} finally { $in.Close() }
"""


def is_image_name(path):
    return Path(path).suffix.lower() in IMAGE_EXTS


def _target(path):
    stat = path.stat()
    key = f"{path.resolve()}|{stat.st_size}|{stat.st_mtime_ns}".encode("utf-8")
    return CONVERTED / f"{path.stem[:80]}-{hashlib.sha1(key).hexdigest()[:8]}.png"


def _to_rgb(image):
    if image.mode.startswith("I"):   # 16/32-bit greyscale (scans, medical, some TIFF/PNG)
        image = image.convert("I")
        if image.getextrema()[1] > 255:
            image = image.point(lambda value: value / 257)
        return image.convert("L").convert("RGB")
    if image.mode == "F":
        return image.convert("L").convert("RGB")
    if image.mode in ("RGBA", "LA", "PA") or (image.mode == "P" and "transparency" in image.info):
        return image.convert("RGBA")
    return image.convert("RGB")


def _with_pillow(path, target):
    with Image.open(path) as image:
        image.seek(0)
        image.load()
        image = ImageOps.exif_transpose(image)
        tmp = target.with_suffix(".part.png")
        _to_rgb(image).save(tmp, "PNG")
        os.replace(tmp, target)


def _with_windows(path, target):
    tmp = target.with_suffix(".part.png")
    env = dict(os.environ, MYSTUDIO_WIC_IN=str(path), MYSTUDIO_WIC_OUT=str(tmp))
    encoded = base64.b64encode(WIC_SCRIPT.encode("utf-16-le")).decode("ascii")
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-STA", "-EncodedCommand", encoded],
                            env=env, capture_output=True, text=True, timeout=90,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode != 0 or not tmp.is_file() or tmp.stat().st_size == 0:
        tmp.unlink(missing_ok=True)
        raise ValueError(result.stderr.strip().splitlines()[-1] if result.stderr.strip() else "Windows could not read it")
    with Image.open(tmp) as check:
        check.verify()
    os.replace(tmp, target)


def prepare(path):
    """Return (path to give the backend, short note). Raises ValueError with a plain-language message."""
    path = Path(path)
    if path.is_dir():
        raise ValueError(f"{path.name} is a folder. Drop image files instead.")
    if not path.is_file():
        raise ValueError(f"{path.name} was not found.")
    suffix = path.suffix.lower()
    if suffix == ".svg":
        raise ValueError(f"{path.name} is a drawing (SVG), not a photo. Export it as PNG first.")
    if suffix in NOT_IMAGES or (suffix and suffix not in IMAGE_EXTS):
        raise ValueError(f"{path.name} is not an image file.")
    if suffix in DIRECT:
        try:
            with Image.open(path) as image:
                image.verify()
            return path, ""
        except Exception:  # noqa: BLE001 - misnamed or damaged file: try converting below
            pass
    target = _target(path)
    if target.is_file():
        return target, f"using the PNG copy made earlier from {suffix or 'this file'}"
    CONVERTED.mkdir(parents=True, exist_ok=True)
    try:
        _with_pillow(path, target)
        return target, f"converted {suffix or 'file'} to PNG"
    except Exception as pillow_error:  # noqa: BLE001
        try:
            _with_windows(path, target)
            return target, f"converted {suffix or 'file'} to PNG with Windows' image decoder"
        except Exception as windows_error:  # noqa: BLE001
            hint = ""
            if suffix in (".heic", ".heif", ".hif", ".avci"):
                hint = " Install Microsoft's free “HEIF Image Extensions” from the Microsoft Store, then try again."
            elif suffix in WINDOWS_EXTS:
                hint = " Microsoft's free “Raw Image Extension” from the Microsoft Store may add support."
            raise ValueError(f"Could not read {path.name}.{hint} ({type(pillow_error).__name__}; {windows_error})")
