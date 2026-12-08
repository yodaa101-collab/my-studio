"""Store and edit user-owned presets and combinations."""

import copy
import json
import os
from pathlib import Path
import sys
import time
import uuid

from studio_paths import DATA_DIR

HERE = Path(__file__).resolve().parent
APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else HERE
STARTER_PACK = APP_DIR / "starter-pack.json"
SCHEMA = 1
HOTKEYS = tuple(f"Ctrl+{n}" for n in range(1, 10))


def empty_library():
    return {"schema": SCHEMA, "presets": [], "combinations": [],
            "selected": [], "settings": {"mode": "compiled"}}


def _valid(data):
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        return False
    presets, combos = data.get("presets"), data.get("combinations")
    if not isinstance(presets, list) or not isinstance(combos, list) or not isinstance(data.get("selected"), list):
        return False
    for p in presets:
        if not (isinstance(p, dict) and isinstance(p.get("id"), str) and isinstance(p.get("name"), str)
                and isinstance(p.get("text"), str)):
            return False
    for c in combos:
        if not (isinstance(c, dict) and isinstance(c.get("id"), str) and isinstance(c.get("name"), str)
                and isinstance(c.get("presets"), list)):
            return False
    return True


def _normalise(data):
    ids = set()
    presets = []
    for p in data["presets"]:
        if p["id"] in ids:
            continue
        ids.add(p["id"])
        presets.append({"id": p["id"], "name": p["name"].strip() or p["id"], "text": p["text"].strip(),
                        "builtin": bool(p.get("builtin")), "favorite": bool(p.get("favorite")),
                        "hotkey": p.get("hotkey") if p.get("hotkey") in HOTKEYS else None})
    combos = [{"id": c["id"], "name": c["name"].strip() or c["id"],
               "presets": [i for i in c["presets"] if i in ids], "note": str(c.get("note", "")),
               "builtin": bool(c.get("builtin"))} for c in data["combinations"]]
    selected = [i for i in dict.fromkeys(data["selected"]) if i in ids]
    settings = data.get("settings") if isinstance(data.get("settings"), dict) else {}
    mode = settings.get("mode") if settings.get("mode") in ("compiled", "raw") else "compiled"
    return {"schema": SCHEMA, "presets": presets, "combinations": combos, "selected": selected,
            "settings": {"mode": mode}}


class PromptLibrary:
    def __init__(self, path=None):
        self.path = Path(path or os.environ.get("MYSTUDIO_PROMPT_LIBRARY")
                         or DATA_DIR / "prompt-library.local.json")
        self.warning = ""
        self.data = self._load()

    # ---- storage --------------------------------------------------------------------------------
    def _load(self):
        if not self.path.is_file():
            return empty_library()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not _valid(data):
                raise ValueError("unknown format or schema")
            return _normalise(data)
        except (OSError, ValueError) as error:
            aside = self.path.with_name(f"{self.path.stem}.damaged-{time.strftime('%Y%m%d-%H%M%S')}.json")
            try:
                self.path.replace(aside)
                self.warning = f"Prompt library file was damaged ({error}); kept as {aside.name}. Opened an empty library."
            except OSError:
                self.warning = f"Prompt library file could not be read ({error}). Opened an empty library."
            return empty_library()

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    # ---- presets --------------------------------------------------------------------------------
    @property
    def presets(self):
        return self.data["presets"]

    @property
    def combinations(self):
        return self.data["combinations"]

    def get(self, preset_id):
        return next((p for p in self.presets if p["id"] == preset_id), None)

    def add(self, name, text):
        preset = {"id": "U" + uuid.uuid4().hex[:8], "name": name.strip() or "New preset", "text": text.strip(),
                  "builtin": False, "favorite": True, "hotkey": None}
        self.presets.append(preset)
        self.save()
        return preset["id"]

    def update(self, preset_id, name=None, text=None):
        preset = self.get(preset_id)
        if preset is None:
            return
        if name is not None:
            preset["name"] = name.strip() or preset["name"]
        if text is not None:
            preset["text"] = text.strip()
        self.save()

    def duplicate(self, preset_id):
        preset = self.get(preset_id)
        if preset is None:
            return None
        new_id = self.add(preset["name"] + " (copy)", preset["text"])
        self.move_to(new_id, self.presets.index(preset) + 1)
        return new_id

    def delete(self, preset_id):
        self.data["presets"] = [p for p in self.presets if p["id"] != preset_id]
        self.data["selected"] = [i for i in self.data["selected"] if i != preset_id]
        for combo in self.combinations:
            combo["presets"] = [i for i in combo["presets"] if i != preset_id]
        self.save()

    def move(self, preset_id, delta):
        preset = self.get(preset_id)
        if preset is not None:
            self.move_to(preset_id, self.presets.index(preset) + delta)

    def move_to(self, preset_id, index):
        preset = self.get(preset_id)
        if preset is None:
            return
        self.presets.remove(preset)
        self.presets.insert(max(0, min(index, len(self.presets))), preset)
        self.save()

    def set_favorite(self, preset_id, favorite):
        preset = self.get(preset_id)
        if preset is not None:
            preset["favorite"] = bool(favorite)
            self.save()

    def set_hotkey(self, preset_id, hotkey):
        if hotkey not in HOTKEYS:
            hotkey = None
        for preset in self.presets:
            if hotkey is not None and preset["hotkey"] == hotkey:
                preset["hotkey"] = None
            if preset["id"] == preset_id:
                preset["hotkey"] = hotkey
        self.save()

    # ---- selection ------------------------------------------------------------------------------
    def is_selected(self, preset_id):
        return preset_id in self.data["selected"]

    def set_selected(self, preset_id, selected):
        current = [i for i in self.data["selected"] if i != preset_id]
        if selected and self.get(preset_id) is not None:
            current.append(preset_id)
        self.data["selected"] = current
        self.save()

    def toggle(self, preset_id):
        self.set_selected(preset_id, not self.is_selected(preset_id))

    def clear_selection(self):
        self.data["selected"] = []
        self.save()

    def selected_presets(self):
        """Selected presets in library order (the order the user arranged)."""
        chosen = set(self.data["selected"])
        return [p for p in self.presets if p["id"] in chosen]

    # ---- combinations ---------------------------------------------------------------------------
    def get_combination(self, combo_id):
        return next((c for c in self.combinations if c["id"] == combo_id), None)

    def apply_combination(self, combo_id):
        combo = self.get_combination(combo_id)
        if combo is not None:
            self.data["selected"] = [i for i in combo["presets"] if self.get(i) is not None]
            self.save()
        return combo

    def save_combination(self, name, preset_ids=None):
        ids = list(preset_ids if preset_ids is not None else [p["id"] for p in self.selected_presets()])
        combo = {"id": "K" + uuid.uuid4().hex[:8], "name": name.strip() or "My combination",
                 "presets": [i for i in ids if self.get(i) is not None], "note": "", "builtin": False}
        self.combinations.append(combo)
        self.save()
        return combo["id"]

    def rename_combination(self, combo_id, name):
        combo = self.get_combination(combo_id)
        if combo is not None and name.strip():
            combo["name"] = name.strip()
            self.save()

    def delete_combination(self, combo_id):
        self.data["combinations"] = [c for c in self.combinations if c["id"] != combo_id]
        self.save()

    # ---- prompt ---------------------------------------------------------------------------------
    @property
    def mode(self):
        return self.data["settings"]["mode"]

    def set_mode(self, mode):
        if mode in ("compiled", "raw"):
            self.data["settings"]["mode"] = mode
            self.save()

    def plan(self, user_text, engine="mage", mode=None):
        """Compiler plan for the current selection (step 3). plan.text is what is sent."""
        from prompt_compiler import compile_prompt
        return compile_prompt(user_text, self.selected_presets(), engine, mode or self.mode)

    def compose(self, user_text, engine="mage", mode=None):
        """Text actually sent to the model. Raw: user's words then the full preset texts. Compiled: see compiler."""
        return self.plan(user_text, engine, mode).text

    # ---- import / export / reset ----------------------------------------------------------------
    def export(self, path):
        Path(path).write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")

    def import_file(self, path):
        """Merge presets and combinations from a JSON export. Same ID replaces; returns (added, replaced)."""
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not _valid(data):
            raise ValueError("This is not a My Studio prompt library file (schema 1).")
        data = _normalise(data)
        added = replaced = 0
        for preset in data["presets"]:
            existing = self.get(preset["id"])
            if existing is None:
                self.presets.append(preset)
                added += 1
            else:
                existing.update(name=preset["name"], text=preset["text"])
                replaced += 1
        for combo in data["combinations"]:
            existing = self.get_combination(combo["id"])
            if existing is None:
                self.combinations.append(combo)
            else:
                existing.update(name=combo["name"], presets=combo["presets"], note=combo["note"])
        self.save()
        return added, replaced

    def snapshot(self):
        return copy.deepcopy(self.data)
