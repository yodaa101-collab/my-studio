"""Image-space validation and coverage for SDPose previews."""

import math

SCORE = 0.5
BODY = "pose_keypoints_2d"
LIMBS = ((2, 3, 4), (5, 6, 7), (8, 9, 10), (11, 12, 13))
TWO_HIPS = (8, 11)


def crop_bounds(box, model_width, model_height):
    """Pad around the detector box without changing the person's proportions."""
    scale = 1.10 * max(box["width"] / model_width, box["height"] / model_height)
    width, height = math.ceil(scale * model_width), math.ceil(scale * model_height)
    left = math.floor(box["x"] + (box["width"] - width) / 2)
    top = math.floor(box["y"] + (box["height"] - height) / 2)
    return left, top, left + width, top + height


def triples(flat):
    return list(zip(flat[::3], flat[1::3], flat[2::3]))


def valid(point, box, width, height):
    x, y, score = point
    if not all(map(math.isfinite, point)) or score < SCORE:
        return False
    if not (0 <= x < width and 0 <= y < height) or (x < 1 and y < 1):
        return False
    dx, dy = box["width"] * .10, box["height"] * .10
    if (min(x, width - x) <= .02 * width and min(y, height - y) <= .02 * height):
        # At corners, require support from the actual detection, without tolerance.
        dx = dy = 0
    return (box["x"] - dx <= x <= box["x"] + box["width"] + dx
            and box["y"] - dy <= y <= box["y"] + box["height"] + dy)


def clean_person(person, box, width, height):
    missing = (-1.0, -1.0, 0.0)
    cleaned = {}
    for name, flat in person.items():
        cleaned[name] = [point if valid(point, box, width, height) else missing
                         for point in triples(flat)]
    for side, wrist_index in (("right", 4), ("left", 7)):
        hand = cleaned[f"hand_{side}_keypoints_2d"]
        wrist = cleaned[BODY][wrist_index]
        if (wrist == missing or hand[0] == missing
                or math.dist(wrist[:2], hand[0][:2]) > .12 * box["height"]):
            hand[:] = [missing] * len(hand)
    return {name: [value for point in points for value in point]
            for name, points in cleaned.items()}


def box_iou(a, b):
    def overlap(start, size):
        return max(0, min(a[start] + a[size], b[start] + b[size])
                   - max(a[start], b[start]))

    intersection = overlap("x", "width") * overlap("y", "height")
    return intersection / (a["width"] * a["height"] + b["width"] * b["height"]
                           - intersection)


def same_person(a, b, first, second):
    if box_iou(a, b) <= .6:
        return False
    torso = (0, 2, 5, 8, 11)
    pairs = [(p, q) for p, q in zip(triples(first[BODY]), triples(second[BODY]))
             if p[2] >= SCORE and q[2] >= SCORE]
    first_body, second_body = triples(first[BODY]), triples(second[BODY])
    anchors = [(first_body[i], second_body[i]) for i in torso
               if first_body[i][2] >= SCORE and second_body[i][2] >= SCORE]
    tolerance = .05 * min(a["height"], b["height"])
    return (len(anchors) >= 3
            and all(math.dist(p[:2], q[:2]) <= tolerance for p, q in pairs))


def coverage(person, box, height):
    body = triples(person[BODY])
    visible = [point[2] >= SCORE for point in body]
    # A detected knee near the bottom and a missing ankle give positive crop
    # evidence. Missing joints alone are also consistent with occlusion.
    cropped = (box["y"] + box["height"] >= .98 * height
               and any(visible[knee] and not visible[ankle] and body[knee][1] >= .90 * height
                       for knee, ankle in ((9, 10), (12, 13))))
    return {
        "body_visible": sum(visible) - visible[1],
        "hips_visible": sum(visible[i] for i in TWO_HIPS),
        "limbs_connected": sum(all(visible[i] for i in limb) for limb in LIMBS),
        "left_hand_visible": sum(p[2] >= SCORE for p in triples(person["hand_left_keypoints_2d"])),
        "right_hand_visible": sum(p[2] >= SCORE for p in triples(person["hand_right_keypoints_2d"])),
        "cropped_at_bottom": cropped,
    }


def approval_block(people):
    if not isinstance(people, list):
        raise ValueError("Pose coverage must be a list.")
    if not people:
        return "No usable pose was detected. Choose a different pose photo."
    for index, person in enumerate(people, 1):
        hips, limbs = person["hips_visible"], person["limbs_connected"]
        if type(hips) is not int or type(limbs) is not int or not (0 <= hips <= 2 and 0 <= limbs <= 4):
            raise ValueError("Invalid pose coverage counts.")
        if hips != 2:
            return f"Person {index}: both hips must be visible. Try a clearer pose photo."
        if limbs < 2:
            return f"Person {index}: fewer than two complete arms or legs are visible. Try a clearer pose photo."
    return None
