"""Exercise prompt compilation with an empty library and the optional starter pack."""
import json
from pathlib import Path

from prompt_compiler import compile_prompt

HERE = Path(__file__).resolve().parent
P = {p["id"]: p for p in json.loads((HERE / "starter-pack.json").read_text(encoding="utf-8"))["presets"]}
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)


def run(text, ids, engine="mage", mode="compiled", extra=()):
    return compile_prompt(text, [P[i] for i in ids] + list(extra), engine, mode)


def words(plan):
    return len(plan.text.split())


def main():
    user_words = "Move both people one step to the left."
    empty_mage = run(user_words, ())
    check("empty library gives Mage a short prompt with user words only",
          empty_mage.form == "short" and empty_mage.text == user_words)
    empty_qwen = run(user_words, (), "qwen-pose")
    check("empty library gives Qwen a structured edit with reference roles",
          empty_qwen.form == "structured" and "Picture 2" in empty_qwen.text
          and empty_qwen.text.endswith(f"Edit: {user_words}"))
    check("empty library gives Klein the user's text only",
          run(user_words, (), "klein").text == user_words)

    couple = ["P03", "P04", "P06", "P07", "P17", "P18"]
    shirt = "Change only the man's shirt to plain white linen."
    plan = run(shirt, couple)
    raw = run(shirt, couple, mode="raw")
    check("user words go first, unchanged", plan.text.startswith(shirt))
    check("shirt change frees only the man's clothing", "the woman's clothes" in plan.text
          and "clothing" in plan.locks and "Keep both people's faces" in plan.text)
    check("compiled is shorter than raw", words(plan) < words(raw), f"{words(plan)} vs {words(raw)} words")
    check("raw mode = user words + full preset texts", raw.text == "\n\n".join([shirt] + [P[i]["text"] for i in couple]))

    plan = run("Move the two people into a side-by-side standing pose.", ["P03", "P09", "P07", "P18", "P12"], "qwen")
    check("pose transfer lifts the pose lock but keeps identity", "the pose" not in plan.text
          and "both people's faces" in plan.text)
    check("P12 + P09 contradiction reported", any("P12" in c for c in plan.conflicts))
    check("Qwen text starts with reference roles", plan.text.startswith("Picture 1 is the source photo")
          and "Picture 2 is the approved pose skeleton" in plan.text and "\nEdit: Move" in plan.text)

    plan = run("Brighten the room.", ["P05", "P15", "P04"])
    check("lighting presets lift the lighting lock, colours stay", "lighting" not in plan.locks
          and "colours" in plan.locks and "background" in plan.locks and "colours" in plan.keep_line)

    plan = run("Brighten the room.", ["P04", "P11"])
    check("'Brighten the room' does not unlock the background", "background" in plan.locks
          and "background" in plan.keep_line)
    plan = run("Brighten the room.", ["P03", "P04"])
    check("scene-wide change does not ask 'who'", not any("does not say who" in a for a in plan.assumptions))

    plan = run("Change the shirt to navy blue.", ["P03", "P04"])
    check("unnamed person with two people -> labelled assumption", any("does not say who" in a for a in plan.assumptions))

    plan = run("Make her waist 10% slimmer.", ["P14", "P04", "P01"])
    check("proportion change frees her body lock only", "the woman's face" in plan.text
          and "body proportions" not in plan.keep_line)
    check("percentages flagged as approximate", any("approximate" in a for a in plan.assumptions))

    plan = run("A woman reading in a sunlit cafe.", ["P04", "P06", "P17", "P03"], "klein")
    check("Klein skips preservation presets, keeps look presets", "Keep " not in plan.text.replace("Keep natural skin", "")
          and any("P04" in s for s in plan.skipped) and "matte finish" in plan.text)

    check("upscale sends nothing", run("x", couple, "upscale").text == "")

    plan = run("Change only the man's shirt to white.", ["P01", "P03", "P04"])
    check("duplicate person locks merged (P01 inside P03)", "the woman's face" not in plan.text
          and plan.text.count("faces") == 1)

    plan = run("Replace the park with a plain grey studio background. Keep the yellow dress.", ["P04"])
    check("user's narrow 'keep' never removes a preset lock", "clothing" in plan.locks
          and "background" not in plan.locks)

    edited = dict(P["P06"], text="My own skin wording.")
    plan = compile_prompt("Change the shirt to red.", [P["P04"], edited], "mage", "compiled")
    check("edited built-in preset sent in the user's words", "My own skin wording." in plan.text
          and "matte finish" not in plan.text and any("edited" in s for s in plan.skipped))

    custom = {"id": "Uabc12345", "name": "Mine", "text": "Soft film grain."}
    plan = run("Change the shirt to red.", ["P04"], extra=[custom])
    check("own presets included word for word", plan.text.endswith("Soft film grain."))

    plan = run("Keep the background. Replace the background with a beach.", ["P04"])
    check("keep + change of the same thing reported", any("background" in c for c in plan.conflicts))

    plan = run("Put her arms around him.", ["P01", "P04"])
    check("arm placement is a pose change, not a body change", "body" in plan.locks
          and "pose" not in plan.locks)

    plan = run("Make it look nice.", ["P04"])
    check("no recognisable change -> assumption, all locks kept", any("no specific change" in a for a in plan.assumptions)
          and "background" in plan.keep_line)

    walk = "Make them stand side by side, facing the camera."
    plan = run(walk, couple)
    raw = run(walk, couple, mode="raw")
    check("Mage pose change -> short form", plan.form == "short" and words(plan) <= 25
          and plan.text.startswith(walk), f"{words(plan)} words vs raw {words(raw)}: {plan.text}")
    check("short form keeps identity, drops pose/quality lines", "faces" in plan.text and "pose" not in plan.locks
          and "Natural" not in plan.text and "expressions" not in plan.text)
    check("short form explains what it left out", any("short, direct prompt" in s for s in plan.skipped)
          and any("P06" in s for s in plan.skipped))
    check("'face the camera' is a direction, not a face change", "face" in plan.locks)
    plan = run("Make them walk away from the camera.", ["P03", "P09", "P18"])
    check("Mage pose transfer adds one short picture-2 line", "pose and positions from picture 2" in plan.text
          and words(plan) <= 35, f"{words(plan)} words")
    plan = run(shirt, couple)
    check("Mage ordinary edit -> compact form under 70 words", plan.form == "compact" and words(plan) < 70,
          f"{words(plan)} words")
    plan = run(shirt, couple, "qwen")
    check("Qwen without second picture starts with the edit", plan.text.startswith("Edit: " + shirt)
          and plan.form == "structured" and "matte finish" in plan.text)
    plan = run("Use the jacket colour from picture 2.", ["P03", "P04"], "qwen-ref")
    check("Qwen with a reference names both pictures", plan.text.startswith("Picture 1 is the source photo")
          and "Picture 2 is a reference" in plan.text)
    plan = run("Use the new pose.", ["P03", "P04", "P12"], "qwen-pose")
    check("Qwen pose mode lifts pose, keeps expression", "pose" not in plan.locks and "expression" in plan.locks
          and "approved pose skeleton" in plan.text and any("P12" in c for c in plan.conflicts))
    plan = run("Move them apart.", ["P03", "P09"], "qwen")
    check("P09 without a second picture -> assumption", any("no second picture" in a for a in plan.assumptions))
    walking_prompt = ("Take two forward steps side by side. Shoulders and hips aligned. "
                      "The man's hand rests on the woman's shoulder. Keep their clothes.")
    walk = run(walking_prompt, couple)
    check("posture words (aligned, steps, hand rests) are pose, not body shape", walk.form == "short"
          and "body" in walk.locks and not any("body" in c for c in walk.conflicts), "; ".join(walk.conflicts))
    check("plan summary shows form and word count", "Form: structured" in plan.summary_lines()[0]
          and "Words:" in plan.summary_lines()[0])

    same = [run(shirt, couple).text for _ in range(3)]
    check("deterministic", len(set(same)) == 1)

    print("\nExample (Mage, Couple Quality):\n" + run(shirt, couple).text)
    print(f"\n{sum(results)}/{len(results)} checks passed", flush=True)
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
