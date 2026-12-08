"""CPU-only exact protected-pixel compositing using the installed Pillow."""
import argparse
from pathlib import Path

from PIL import Image, ImageOps

MAX_PIXELS = 16_000_000


def open_oriented(path, mode):
    with Image.open(path) as image:
        if image.width * image.height > MAX_PIXELS:
            raise ValueError("Region exports support up to 16 megapixels per input.")
        return ImageOps.exif_transpose(image).convert(mode)


def protected_export(source, generated, mask, output):
    original = open_oriented(source, "RGB")
    edited = open_oriented(generated, "RGB")
    region = open_oriented(mask, "L")
    if region.size != original.size:
        raise ValueError("The mask must match the oriented source image dimensions.")
    # A binary RGB composite preserves every protected source pixel exactly.
    region = region.point(lambda value: 255 if value >= 128 else 0, mode="1")
    if not region.getbbox():
        raise ValueError("The mask has no editable white region.")
    if edited.size != original.size:
        edited = edited.resize(original.size, Image.Resampling.LANCZOS)
    Image.composite(edited, original, region).save(output, format="PNG")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("generated", type=Path)
    parser.add_argument("mask", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    protected_export(args.source, args.generated, args.mask, args.output)


if __name__ == "__main__":
    main()
