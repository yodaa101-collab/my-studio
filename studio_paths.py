"""Persistent local settings and user data."""
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


DATA_DIR = Path(os.environ["LOCALAPPDATA"]) / "MyStudio"
SETTINGS = DATA_DIR / "settings.json"


def output_folder():
    try:
        folder = Path(json.loads(SETTINGS.read_text(encoding="utf-8"))["output_folder"])
        if folder.is_absolute():
            return folder
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return Path.home() / "Pictures" / "MyStudio"


def set_output_folder(folder):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=DATA_DIR, mode="w", encoding="utf-8", delete=False) as stream:
        temporary = Path(stream.name)
    try:
        temporary.write_text(json.dumps({"output_folder": str(folder)}, indent=2), encoding="utf-8")
        temporary.replace(SETTINGS)
    finally:
        temporary.unlink(missing_ok=True)
