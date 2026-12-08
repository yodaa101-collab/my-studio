"""Compile prompt text and selected presets into a model-specific editing plan.

Mage uses concise wording, especially for pose and position changes. Qwen
uses a structured edit with reference roles. Klein applies selected look
and quality presets when generating a new image.
"""
from dataclasses import dataclass, field
import json
import re

from prompt_library import STARTER_PACK

try:
    STARTER_TEXT = {preset["id"]: preset["text"] for preset in
                    json.loads(STARTER_PACK.read_text(encoding="utf-8"))["presets"]}
except (OSError, ValueError, KeyError, TypeError):
    STARTER_TEXT = {}

PERSON = ("face", "hair", "agetone", "body")
SCENE_ORDER = ("pose", "expression", "clothing", "colours", "background", "lighting", "camera", "aspect")

# preset id -> (person locks, subject, scene locks, directive key)
PRESET_LOCKS = {
    "P01": (PERSON, "woman", (), "P01"),
    "P02": (PERSON, "man", (), "P02"),
    "P03": (PERSON, "both", (), "P03"),
    "P04": ((), None, ("clothing", "pose", "expression", "background", "lighting", "camera"), "P04"),
    "P05": ((), None, ("colours",), "P05"),
    "P06": ((), None, (), "P06"),
    "P07": ((), None, (), "P07"),
    "P08": (("face", "body"), "all", ("pose", "clothing", "colours", "camera"), "P08"),
    "P09": ((), None, (), "P09"),
    "P10": ((), None, ("clothing",), "P10"),
    "P11": ((), None, ("background", "camera"), "P11"),
    "P12": ((), None, ("pose", "expression"), "P12"),
    "P13": ((), None, (), "P13"),
    "P14": ((), None, (), "P14"),
    "P15": ((), None, ("colours",), "P15"),
    "P16": ((), None, (), "P16"),
    "P17": ((), None, (), "P17"),
    "P18": ((), None, ("aspect", "camera"), "P18"),
}
DIRECTIVES = {
    "P01": "Do not beautify or reshape her face or build.",
    "P02": "Do not add muscle definition, enlarge his frame or age him.",
    "P02_with_P13": "Do not enlarge his frame or age him.",
    "P03": "Keep each person's identity distinct; do not swap their features or clothing.",
    "P04": "Change nothing else and do not restyle the image.",
    "P05": "Use bright, even, neutral daylight with soft natural shadows and balanced exposure; remove red, orange "
           "and yellow casts without overexposure or glow.",
    "P06": "Keep natural skin texture with fine pores and a matte finish; no smoothing or waxy, plastic skin.",
    "P07": "Keep natural anatomy and head-to-body scale, correctly connected limbs and realistic hands and fingers.",
    "P08": "Restore clarity and fine detail and reduce blur, grain and compression artifacts, without inventing "
           "features or beauty retouching.",
    "P09": "Use reference 1 for the people, identities, hairstyles, body proportions and clothing. Use reference 2 "
           "only for the target pose, head and torso orientation, limb placement and relative positions; do not copy "
           "its faces, physique, clothing or background.",
    "P13": "Keep the man's natural average physique, without exaggerated muscles or a bigger frame.",
    "P14": "Apply only the stated proportion change to the named person and body region, keeping neighbouring "
           "anatomy naturally connected; treat percentages as approximate.",
    "P15": "Adjust only illumination and white balance.",
    "P16": "Use each person's assigned identity reference; never merge, swap or average identities.",
    "P17": "Aim for a natural photographic look with realistic detail and believable light; no CGI look, "
           "over-sharpening or artificial smoothing.",
    "P18": "Do not stretch, squash, crop heads or limbs, or zoom.",
}
NEW_IMAGE_PRESETS = {"P05", "P06", "P07", "P13", "P17"}   # meaningful when Klein makes a new image from text

# Mage uses short directives and limits extra wording for pose or position edits.
SHORT_DIRECTIVES = {
    "P01": "Do not beautify her.",
    "P02": "Do not bulk up or age him.",
    "P02_with_P13": "Do not bulk up or age him.",
    "P03": "Keep each person distinct.",
    "P04": "Change nothing else.",
    "P05": "Use even, neutral daylight with no warm cast.",
    "P06": "Natural skin texture.",
    "P07": "Natural anatomy and hands.",
    "P08": "Sharpen without inventing detail.",
    "P09": "Use only the pose and positions from picture 2; keep the people from picture 1.",
    "P13": "Average build.",
    "P14": "Change only that body part; amounts are approximate.",
    "P15": "Change only light and white balance.",
    "P16": "Do not mix identities.",
    "P17": "Natural photo look.",
    "P18": "No crop, stretch or zoom.",
}
MAGE_POSE_NOTE = "pose or position change: Mage uses a short, direct prompt"
QWEN_ROLE_POSE = ("Picture 2 is the approved pose skeleton: copy only the body poses, head and torso orientation, "
                  "limb placement and positions; take nothing else from it.")
QWEN_ROLE_REF = "Picture 2 is a reference: use it only for what the edit asks."
QWEN_ROLE_SOURCE = ("Picture 1 is the source photo: the people, their identities, faces, hairstyles, body proportions "
                    "and clothing come from it.")


def _engine_context(engine):
    """'qwen-pose' / 'qwen-ref' carry Advanced Edit's mode through the shared PresetBar."""
    if engine.startswith("qwen"):
        return "qwen", engine.endswith("-pose"), engine.endswith("-ref") or engine.endswith("-pose")
    return engine, False, False


def _render_short(locks, people_context, changed_clothing, structural):
    """Mage wording: few words. Structural (pose/position) edits keep only who the people are."""
    plural = {"face": "faces", "hair": "hair", "agetone": "ages and skin tones", "body": "body shapes"}
    who = [plural[t] for t in PERSON if t in locks]
    if structural:
        items = [w for w in who if w in ("faces", "hair")]
        if "clothing" in locks and not changed_clothing:
            items.append("clothes")
        if "background" in locks:
            items.append("background")
        return ("Keep the same " + _join(items) + ".") if items else ""
    people = ""
    if who:
        owner = "both people's" if people_context == "both" else "the subject's" if people_context is None else \
            f"the {people_context}'s"
        people = f"Keep {owner} {_join(who)}."
    scene = {"pose": "pose", "expression": "expressions", "background": "background", "lighting": "lighting",
             "camera": "framing", "aspect": "aspect ratio"}
    items = []
    for token in SCENE_ORDER:
        if token not in locks:
            continue
        if token == "clothing":
            items.append({"man": "the woman's clothes", "woman": "the man's clothes"}.get(changed_clothing, "other clothes")
                         if changed_clothing and people_context == "both" else "other clothes" if changed_clothing
                         else "clothes")
        elif token == "colours":
            items.append("other colours" if changed_clothing else "colours")
        else:
            items.append(scene[token])
    rest = ("Keep the " + _join(items) + " the same.") if items else ""
    return " ".join(part for part in (people, rest) if part)

KEEP_START = re.compile(r"^\s*(keep|preserve|retain|maintain|leave|don't|do not|never|avoid|without|"
                        r"make sure|ensure)\b", re.I)
CHANGE_VERB = re.compile(
    r"\b(change|changes|replace|make|turn|add|remove|put|give|swap|convert|recolou?r|dye|adjust|increase|reduce|"
    r"decrease|brighten|darken|soften|warm|cool|move|place|transfer|apply|enlarge|shrink|slim|widen|straighten|"
    r"lengthen|shorten|set|edit|fix|restore|relight|crop|zoom|rotate|dress|wear|wearing)\b", re.I)
LEXICON = {
    "clothing": r"shirt|t-shirt|blouse|dress|skirt|jacket|coat|suit|top|trousers|pants|jeans|shorts|sweater|hoodie|"
                r"outfit|clothes|clothing|garment|saree|sari|kurta|scarf|tie|shoes|boots|sleeves?|collar|bikini|"
                r"swimsuit|uniform|vest|lingerie|robe|gown",
    "hair": r"hair|hairstyle|haircut|fringe|bangs|beard|moustache|mustache",
    "agetone": r"younger|older|age|aged|wrinkles|skin tone|tan|tanned",
    "body": r"proportions?|slimmer|thinner|fatter|taller|shorter|waist|hips|thighs|chest|bust|shoulders|arms?|legs?|"
            r"physique|build|muscles?|belly|abdomen|weight|height|\d+\s?%|percent",
    "face": r"face|facial|eyes|nose|lips|jaw|makeup|make-up",
    "pose": r"pose|poses|posture|stand|stands|standing|sitting|kneeling|walk|walks|walking|lying|arms? around|"
            r"hand placement|gesture|turn(ed)? (to|towards)|side by side|next to each other|facing|forward-facing|"
            r"face (the )?(camera|viewer|forward|front)|apart|holding hands|positions?|positioned|kiss|kissing|"
            r"hug|hugging|embrac(e|ing)|lean(ing)?|aligned|alignment|in step|steps?|stride|hand (rests?|resting|on)|"
            r"hands? (rests?|resting|on)|rests? (on|against)|touch|touching",
    "expression": r"smile|smiling|expression|frown|laugh|gaze|looking at",
    "background": r"background|scene|location|backdrop|setting|room|park|beach|street|studio|sky|wall|floor",
    "lighting": r"light|lighting|lit|daylight|sunlight|shadow|shadows|exposure|white balance|brighter|darker|"
                r"brighten|darken|warmer|cooler|golden hour|cast",
    "camera": r"crop|zoom|framing|frame|camera angle|angle|perspective|close-up|wide shot|composition",
    "aspect": r"aspect ratio|aspect|portrait orientation|landscape orientation|square",
}
LEX = {key: re.compile(r"\b(" + pattern + r")\b", re.I) for key, pattern in LEXICON.items()}
WOMAN = re.compile(r"\b(woman|woman's|women|she|her|hers|girl|lady|wife|bride)\b", re.I)
MAN = re.compile(r"\b(man|man's|men|he|him|his|boy|guy|husband|groom)\b", re.I)
BOTH = re.compile(r"\b(both|couple|them|their|they|everyone|two people|the people)\b", re.I)
PERCENT = re.compile(r"\d+\s?%|\bpercent\b", re.I)


@dataclass
class Change:
    sentence: str
    attributes: tuple
    subject: str | None


@dataclass
class Plan:
    engine: str
    mode: str
    user_text: str
    changes: list = field(default_factory=list)
    user_keeps: set = field(default_factory=set)
    locks: dict = field(default_factory=dict)          # person token -> set of subjects; scene token -> True
    lifted: list = field(default_factory=list)         # human-readable lines
    skipped: list = field(default_factory=list)
    assumptions: list = field(default_factory=list)
    conflicts: list = field(default_factory=list)
    directives: list = field(default_factory=list)
    keep_line: str = ""
    text: str = ""
    form: str = ""       # short / compact (Mage), structured (Qwen), new-image (Klein), raw

    def summary_lines(self):
        form = f"    Form: {self.form}" if self.form else ""
        lines = [f"Model: {self.engine}    Mode: {self.mode}{form}    Words: {len(self.text.split())}"]
        for change in self.changes:
            who = f" ({change.subject})" if change.subject else ""
            lines.append(f"Change{who}: {', '.join(change.attributes) or 'unrecognised'} - “{change.sentence}”")
        if not self.changes and self.engine != "klein":
            lines.append("Change: none recognised")
        lines += [f"Lock lifted: {item}" for item in self.lifted]
        lines += [f"Skipped: {item}" for item in self.skipped]
        lines += [f"Assumption: {item}" for item in self.assumptions]
        lines += [f"Conflict: {item}" for item in self.conflicts]
        return lines


def _join(items):
    items = [item for item in items if item]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _sentences(text):
    parts = re.split(r"(?<=[.!?;])\s+|\n+", text.strip())
    return [part.strip() for part in parts if part.strip()]


def _subject(sentence):
    woman, man, both = bool(WOMAN.search(sentence)), bool(MAN.search(sentence)), bool(BOTH.search(sentence))
    if both or (woman and man):
        return "both"
    return "woman" if woman else "man" if man else None


FACE_DIRECTION = re.compile(r"\bface (the )?(camera|viewer|forward|front)\b|\bforward-facing\b", re.I)


def _attributes(sentence):
    found = [key for key, pattern in LEX.items() if pattern.search(sentence)]
    # "face the camera" is a pose/direction, not a change to the face itself
    if "face" in found and not LEX["face"].search(FACE_DIRECTION.sub(" ", sentence)):
        found.remove("face")
    # "Brighten the room" is a lighting change, not a new background
    if "lighting" in found and "background" in found and not re.search(r"\b(background|backdrop|location)\b",
                                                                      sentence, re.I):
        found.remove("background")
    # "Put her arms around him" / "shoulders and hips aligned" are poses, not body-shape changes: body parts only
    # count as a shape change with a size word ("slimmer waist", "wider hips") or an explicit proportion/%.
    if "pose" in found and "body" in found and not re.search(
            r"\b(proportions?|slimmer|thinner|fatter|taller|shorter|bigger|smaller|wider|narrower|fuller|larger|"
            r"broader|longer|physique|build|muscles?|muscular|belly|weight|height|\d+\s?%|percent)\b",
            sentence, re.I):
        found.remove("body")
    if "clothing" in found and re.search(r"\b(colou?r|white|black|red|blue|green|yellow|navy|pink|grey|gray|brown|"
                                         r"beige|orange|purple|gold|silver)\b", sentence, re.I):
        found.append("colours")
    return tuple(dict.fromkeys(found))


def analyse(user_text):
    """Split the user's words into requested changes and things they asked to keep."""
    changes, keeps, people = [], {}, set()
    for sentence in _sentences(user_text):
        subject = _subject(sentence)
        if subject:
            people.add(subject)
        attributes = _attributes(sentence)
        if KEEP_START.match(sentence) or (not CHANGE_VERB.search(sentence) and re.search(r"\bunchanged\b", sentence, re.I)):
            for attribute in attributes:
                keeps.setdefault(attribute, set()).add(subject or "all")
        elif CHANGE_VERB.search(sentence) or attributes:
            changes.append(Change(sentence, attributes, subject))
    return changes, keeps, people


def _render_keep(locks, people_context, changed_clothing):
    """Two short sentences: one for the people, one for the rest of the picture."""
    plural = {"face": ["faces"], "hair": ["hairstyles"], "agetone": ["apparent ages", "skin tones"],
              "body": ["body proportions", "relative heights"]}
    single = {"face": ["face"], "hair": ["hairstyle"], "agetone": ["apparent age", "skin tone"],
              "body": ["body proportions"]}
    by_subject = {}
    for token in PERSON:
        for subject in sorted(locks.get(token, ())):
            by_subject.setdefault(subject, []).append(token)
    groups = []
    for subject, tokens in by_subject.items():
        if subject in ("both", "all"):
            who = "both people's" if people_context == "both" or subject == "both" else "the subjects'"
            groups.append(f"{who} {_join([w for t in tokens for w in plural[t]])}")
        else:
            groups.append(f"the {subject}'s {_join([w for t in tokens for w in single[t]])}")
    people = ("Keep " + "; keep ".join(groups) + ".") if groups else ""

    scene = {"pose": ["the pose", "hand placement"], "expression": ["expressions", "gaze"],
             "background": ["the background", "objects"], "lighting": ["the lighting"],
             "camera": ["camera angle", "framing"], "aspect": ["the original aspect ratio"]}
    items = []
    for token in SCENE_ORDER:
        if token not in locks:
            continue
        if token == "clothing":
            if changed_clothing == "man" and people_context == "both":
                items.append("the woman's clothing")
            elif changed_clothing == "woman" and people_context == "both":
                items.append("the man's clothing")
            elif changed_clothing:
                items.append("all other clothing")
            else:
                items += ["clothing", "accessories"]
        elif token == "colours":
            items += ["other colours" if changed_clothing else "clothing colours", "natural skin tones"]
        else:
            items += scene[token]
    rest = ("Keep " + _join(items) + " unchanged.") if items else ""
    return " ".join(part for part in (people, rest) if part)


def compile_prompt(user_text, presets, engine="mage", mode="compiled"):
    """presets: list of dicts with id/name/text in library order (ticked only). Returns a Plan."""
    engine, qwen_pose, qwen_second = _engine_context(engine)
    plan = Plan(engine=engine, mode=mode, user_text=user_text.strip())
    if engine == "upscale":
        plan.skipped.append("upscaling has no prompt")
        return plan
    if mode == "raw":
        plan.form = "raw"
        plan.text = "\n\n".join([plan.user_text] + [p["text"] for p in presets if p["text"].strip()]).strip()
        return plan

    # A starter preset the user re-worded is sent in their own words (no locks or short form for it).
    edited = [p for p in presets if p["id"] in PRESET_LOCKS and STARTER_TEXT.get(p["id"]) != p["text"]]
    for p in edited:
        plan.skipped.append(f"{p['id']} {p['name']} - you edited its wording, so your text is sent as written")
    custom = [p for p in presets if p["id"] not in PRESET_LOCKS or p in edited]
    ids = [p["id"] for p in presets if p not in custom]
    changes, keeps, people = analyse(plan.user_text)
    plan.changes = changes
    plan.user_keeps = set(keeps)

    if engine == "klein":
        plan.form = "new-image"
        for p in presets:
            if p["id"] in PRESET_LOCKS and p["id"] not in NEW_IMAGE_PRESETS:
                plan.skipped.append(f"{p['id']} {p['name']} - there is no source image to preserve when making a new image")
        plan.directives = [DIRECTIVES[i] for i in ids if i in NEW_IMAGE_PRESETS and i in DIRECTIVES]
        plan.directives += [p["text"] for p in custom if p["text"].strip()]
        plan.text = " ".join([plan.user_text] + plan.directives).strip()
        return plan

    # people in the picture, as far as the presets and words tell
    if "P03" in ids or "both" in people or ({"P01", "P02"} <= set(ids)) or {"man", "woman"} <= people:
        context = "both"
    elif "P01" in ids or "woman" in people:
        context = "woman"
    elif "P02" in ids or "man" in people:
        context = "man"
    else:
        context = None

    # collect locks from ticked presets
    locks = {}
    for pid in ids:
        if pid not in PRESET_LOCKS:
            continue
        person, subject, scene, _directive = PRESET_LOCKS[pid]
        for token in person:
            locks.setdefault(token, set()).add(subject)
        for token in scene:
            locks[token] = True
    for token in PERSON:   # "both" already covers the single-person locks (duplicate clauses merged)
        subjects = locks.get(token)
        if subjects and ({"both", "all"} & subjects) and ({"woman", "man"} & subjects):
            subjects.discard("woman")
            subjects.discard("man")

    # presets that are themselves changes lift the matching locks
    if ("P05" in ids or "P15" in ids) and "lighting" in locks:
        del locks["lighting"]
        plan.lifted.append("lighting - the lighting preset (P05/P15) changes the light; colours stay locked")
    if "P09" in ids or qwen_pose:
        if "pose" in locks:
            del locks["pose"]
            plan.lifted.append("pose - pose transfer " + ("(P09) " if "P09" in ids else "mode ") +
                               "sets a new pose; identity stays locked")
        if "P12" in ids:
            plan.conflicts.append("P12 (Preserve Pose and Expression) contradicts pose transfer; "
                                  "the pose part of P12 was dropped, expression kept")
    if "P14" in ids and "body" in locks:
        plan.assumptions.append("P14 lifts body proportions only for the person and region your words name")

    # requested changes lift only what they touch
    changed_clothing = None
    for change in changes:
        subject = change.subject or (context if context in ("woman", "man") else None)
        person_related = set(change.attributes) & {*PERSON, "clothing", "colours", "pose", "expression"}
        if change.subject is None and context == "both" and person_related:
            plan.assumptions.append(f"“{change.sentence}” does not say who; it may apply to both people. "
                                    "Name the man or the woman to be exact.")
        for attribute in change.attributes:
            if attribute in PERSON and attribute in locks:
                subjects = locks[attribute]
                if subject in ("woman", "man") and ({"both", "all"} & subjects):
                    other = "man" if subject == "woman" else "woman"
                    subjects.difference_update({"both", "all"})
                    subjects.add(other)
                    plan.lifted.append(f"{attribute} for the {subject} only - you asked to change it")
                elif subject in subjects or subject is None or subject == "both":
                    plan.lifted.append(f"{attribute}" + (f" for the {subject}" if subject else "") +
                                       " - you asked to change it")
                    subjects.discard(subject) if subject in subjects else subjects.clear()
                if not subjects:
                    del locks[attribute]
            elif attribute == "clothing" and "clothing" in locks:
                changed_clothing = subject or "unknown"
                plan.lifted.append("clothing" + (f" for the {subject} only" if subject else " being changed") +
                                   " - other clothing stays locked")
            elif attribute == "colours" and "colours" in locks:
                pass   # handled with clothing wording ("other colours")
            elif attribute in locks and attribute not in PERSON:
                del locks[attribute]
                plan.lifted.append(f"{attribute} - you asked to change it")
        if PERCENT.search(change.sentence):
            plan.assumptions.append("percentages are approximate; the model cannot measure them")

    for attribute, subjects in keeps.items():
        changed = [c for c in changes if attribute in c.attributes and (c.subject in subjects or "all" in subjects
                                                                         or c.subject is None)]
        if changed:
            plan.conflicts.append(f"you asked both to keep and to change {attribute}; your words are sent as written")

    if plan.user_text and not any(change.attributes for change in changes):
        plan.assumptions.append("no specific change recognised; your words go first unchanged and all ticked locks apply")

    # drop locks the user already spelled out in their own words (no duplicate clauses)
    # The user's own "keep" words never remove a preset lock: "keep the yellow dress" is narrower than
    # "keep all clothing", so dropping the lock would leave other clothing unprotected.

    plan.locks = locks
    structural = "P09" in ids or qwen_pose or any("pose" in change.attributes for change in changes)
    own = [p["text"].strip() for p in custom if p["text"].strip()]

    if engine == "mage":
        plan.keep_line = _render_short(locks, context, changed_clothing, structural)
        if structural:
            plan.form = "short"
            plan.directives = ([SHORT_DIRECTIVES["P09"]] if "P09" in ids else []) + own
            left_out = [pid for pid in ids if pid in SHORT_DIRECTIVES and pid != "P09"]
            plan.skipped.append(MAGE_POSE_NOTE)
            if left_out:
                plan.skipped.append("left out of the short form: " + ", ".join(left_out) +
                                    " (switch to Raw to send them anyway)")
        else:
            plan.form = "compact"
            short = []
            for pid in ids:
                if pid == "P02" and "P13" in ids:
                    short.append(SHORT_DIRECTIVES["P02_with_P13"])
                elif pid == "P12" and "P09" in ids:
                    continue
                elif pid in SHORT_DIRECTIVES:
                    short.append(SHORT_DIRECTIVES[pid])
            plan.directives = list(dict.fromkeys(short + own))
        plan.text = " ".join(part for part in [plan.user_text, plan.keep_line] + plan.directives if part)
        return plan

    # Qwen: structured, reference-aware. Labelled picture roles first, then the edit, then constraints.
    plan.form = "structured"
    plan.keep_line = _render_keep(locks, context, changed_clothing)
    directives = []
    for pid in ids:
        if pid == "P02" and "P13" in ids:
            directives.append(DIRECTIVES["P02_with_P13"])
        elif pid in ("P09",) or (pid == "P12" and ("P09" in ids or qwen_pose)):
            continue
        elif pid in DIRECTIVES:
            directives.append(DIRECTIVES[pid])
    plan.directives = list(dict.fromkeys(directives + own))
    roles = []
    if qwen_second or "P09" in ids:
        roles.append(QWEN_ROLE_SOURCE)
        roles.append(QWEN_ROLE_POSE if (qwen_pose or "P09" in ids) else QWEN_ROLE_REF)
    if "P09" in ids and not qwen_second:
        plan.assumptions.append("pose transfer (P09) is ticked but there is no second picture; add a pose photo")
    lines = roles + [f"Edit: {plan.user_text}" if plan.user_text else ""] + [plan.keep_line, " ".join(plan.directives)]
    plan.text = "\n".join(line for line in lines if line)
    return plan
