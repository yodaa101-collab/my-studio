"""Quality modes for My Studio.

Fast = the verified baseline settings of the bundled workflows.
Balanced / High Quality / Maximum Quality = more steps and/or more pixels. They stay labelled EXPERIMENTAL until a
matched-seed comparison verifies them. Verified mode choices are stored in quality-benchmarks.json.
Intelligent Auto = picks the best mode that the benchmark marked "better" and that fits the free RAM right now;
until then it uses Fast. Manual = the user's own steps / resolution / sampler / scheduler / CFG.
The effective settings of every job are returned by resolve() and saved with the output.
"""
from dataclasses import dataclass
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
BENCHMARKS = HERE / "quality-benchmarks.json"
MODES = ("Intelligent Auto", "Fast", "Balanced", "High Quality", "Maximum Quality", "Manual")

# Baselines read from the installed presets (7 Dec 2026):
#   Mage FP8 Keep Aspect: KSampler euler / simple, CFG 1, 4 steps, 0.25 MP (0.5 MP preset also installed).
#   Klein 4B FP8: SamplerCustomAdvanced euler, CFGGuider 1.1, Flux2Scheduler 4 steps, 512 x 512.
TABLE = {
    "mage": {
        "Fast":            {"steps": 4, "megapixels": 0.25},
        "Balanced":        {"steps": 6, "megapixels": 0.25},
        "High Quality":    {"steps": 4, "megapixels": 0.5},
        "Maximum Quality": {"steps": 8, "megapixels": 0.5},
    },
    "klein": {
        "Fast":            {"steps": 4, "size": 512},
        "Balanced":        {"steps": 6, "size": 512},
        "High Quality":    {"steps": 6, "size": 768},
        "Maximum Quality": {"steps": 8, "size": 1024},
    },
}
BASE = {"mage": {"steps": 4, "megapixels": 0.25, "sampler": "euler", "scheduler": "simple", "cfg": 1.0},
        "klein": {"steps": 4, "size": 512, "sampler": "euler", "cfg": 1.1}}
# Free RAM (GiB) a mode should have before Auto picks it; the memory guard still protects every job.
AUTO_MIN_FREE_GB = {"Fast": 0, "Balanced": 10, "High Quality": 12, "Maximum Quality": 14}
CHOICES = {"sampler": ("euler", "euler_ancestral", "dpmpp_2m", "heun"),
           "scheduler": ("simple", "normal", "beta", "sgm_uniform"),
           "megapixels": (0.25, 0.5), "size": (512, 768, 1024)}
LIMITS = {"steps": (1, 12), "cfg": (1.0, 3.0)}


@dataclass(frozen=True)
class Effective:
    engine: str
    mode: str            # the mode the user picked
    used: str            # the mode actually applied (Auto resolves to one of the fixed modes)
    settings: tuple      # sorted (key, value) pairs; empty = untouched preset graph
    verified: bool
    note: str
    gain: bool = True    # False = benchmarked but no visible gain over a cheaper mode

    def as_dict(self):
        return dict(self.settings)

    def label(self):
        s = self.as_dict() or dict(BASE.get(self.engine, {}))
        parts = [f"{s['steps']} steps"] if "steps" in s else []
        if "megapixels" in s:
            parts.append(f"{s['megapixels']:g} MP")
        if "size" in s:
            parts.append(f"{s['size']} px")
        if s.get("sampler") and s.get("sampler") != BASE.get(self.engine, {}).get("sampler"):
            parts.append(s["sampler"])
        if s.get("scheduler") and s.get("scheduler") != BASE.get(self.engine, {}).get("scheduler"):
            parts.append(s["scheduler"])
        if "cfg" in s and s["cfg"] != BASE.get(self.engine, {}).get("cfg"):
            parts.append(f"CFG {s['cfg']:g}")
        tag = " (experimental)" if not self.verified else "" if self.gain else " (tested: no visible gain)"
        head = self.used if self.mode == self.used else f"Auto → {self.used}"
        return f"{head}: {', '.join(parts) or 'preset defaults'}{tag}"


def load_benchmarks(path=BENCHMARKS):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def verified_modes(engine, data=None):
    """Modes the benchmark verified for this engine: {mode: {"better": bool, ...}}. Fast is always verified."""
    data = load_benchmarks() if data is None else data
    found = {"Fast": {"better": False}}
    found.update({mode: info for mode, info in data.get(engine, {}).items() if info.get("verified")})
    return found


def clamp_manual(engine, manual):
    base = dict(BASE[engine])
    out = {}
    for key, value in (manual or {}).items():
        if key == "steps":
            low, high = LIMITS["steps"]
            out[key] = max(low, min(high, int(value)))
        elif key == "cfg":
            low, high = LIMITS["cfg"]
            out[key] = round(max(low, min(high, float(value))), 2)
        elif key in ("sampler", "scheduler") and value in CHOICES[key]:
            out[key] = value
        elif key == "megapixels" and engine == "mage" and float(value) in CHOICES["megapixels"]:
            out[key] = float(value)
        elif key == "size" and engine == "klein" and int(value) in CHOICES["size"]:
            out[key] = int(value)
    if engine == "klein":
        out.pop("scheduler", None)       # Klein uses its own Flux2Scheduler
    base.update(out)
    return base


def resolve(engine, mode, *, free_gb=None, manual=None, high_detail=False, data=None, task=None):
    """Return the Effective settings for one job. Upscale has no quality settings.
    task: 'pose' for pose/position edits (benchmark showed 0.5 MP does not help those)."""
    if engine not in TABLE:
        return Effective(engine, mode, mode, (), True, "no quality settings for this tool")
    verified = verified_modes(engine, data)
    if mode == "Manual":
        settings = clamp_manual(engine, manual)
        same = settings == BASE[engine]
        return Effective(engine, mode, "Manual", tuple(sorted(settings.items())) if not same else (), same,
                         "your own settings" if not same else "manual settings equal the verified baseline")
    used = mode
    note = ""
    if mode == "Intelligent Auto":
        used = "Fast"
        note = "no benchmark has shown a better mode yet, so Auto uses the verified Fast settings"
        for candidate in ("Maximum Quality", "High Quality", "Balanced"):
            info = verified.get(candidate)
            if not info or not info.get("better"):
                continue
            if task and task in info.get("skip_tasks", ()):
                note = f"{candidate} is better for ordinary edits but not for {task} edits, so Auto uses Fast"
                continue
            if free_gb is not None and free_gb < AUTO_MIN_FREE_GB[candidate]:
                note = f"{candidate} is better but needs about {AUTO_MIN_FREE_GB[candidate]} GiB free RAM"
                continue
            used, note = candidate, f"benchmark: {info.get('summary', 'better than Fast')}"
            break
    settings = dict(BASE[engine])
    settings.update(TABLE[engine][used])
    if engine == "mage" and high_detail and mode == "Fast":   # the older "0.5 MP Mage" tick box: explicit Fast only;
        # Intelligent Auto decides resolution itself (it may choose Fast for pose edits or low memory).
        settings["megapixels"] = 0.5
    untouched = settings == BASE[engine]
    as_tabled = settings == {**BASE[engine], **TABLE[engine][used]}
    is_verified = untouched or (used in verified and as_tabled)
    gain = untouched or not is_verified or bool(verified.get(used, {}).get("better"))
    if not note:
        note = "verified baseline" if untouched else (
            verified[used].get("summary", "verified by benchmark") if is_verified
            else "not benchmarked yet; compare with Fast")
    return Effective(engine, mode, used, () if untouched else tuple(sorted(settings.items())), is_verified, note, gain)


def apply_to_graph(engine, graph, settings):
    """Apply effective settings to a loaded preset graph (node ids as in mystudio_backends.build_workflow).
    Only values that differ from the preset are written, so untouched inputs stay byte-identical."""
    s = dict(settings)
    if not s:
        return graph

    def put(node, key, value, kind):
        inputs = graph[node]["inputs"]
        if kind(inputs[key]) != kind(value):
            inputs[key] = kind(value)

    if engine == "mage":
        for key, name, kind in (("steps", "steps", int), ("cfg", "cfg", float),
                                ("sampler", "sampler_name", str), ("scheduler", "scheduler", str)):
            if key in s:
                put("40", name, s[key], kind)
    elif engine == "klein":
        if "steps" in s:
            put("7", "steps", s["steps"], int)
        if "size" in s:
            for node in ("7", "8"):
                put(node, "width", s["size"], int)
                put(node, "height", s["size"], int)
        if "cfg" in s:
            put("6", "cfg", s["cfg"], float)
        if "sampler" in s:
            put("10", "sampler_name", s["sampler"], str)
    return graph
