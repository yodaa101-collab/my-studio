"""Extract SDPose reference in a guarded disposable worker."""

import argparse
import json
from pathlib import Path
from time import perf_counter

from pose_geometry import SCORE, box_iou, clean_person, coverage, crop_bounds, same_person, triples
from qwen_staged_common import init_comfy, save_png
from release_backend import POSE_DETECTOR, POSE_MODEL, model_path


def extract_person(photo, image, box, model, vae, extractor, baseline):
    if baseline:
        person = extractor.execute(model, vae, image(photo), 1, [[box]])[0][0]["people"][0]
        return person, None

    from PIL import Image

    heatmap_width, heatmap_height = model.model.diffusion_model.heatmap_head.heatmap_size
    bounds = crop_bounds(box, heatmap_width * 4, heatmap_height * 4)
    left, top, right, bottom = bounds
    inside = max(0, left), max(0, top), min(photo.width, right), min(photo.height, bottom)
    crop = Image.new("RGB", (right - left, bottom - top), (127, 127, 127))
    crop.paste(photo.crop(inside), (inside[0] - left, inside[1] - top))
    person = extractor.execute(model, vae, image(crop), 1)[0][0]["people"][0]
    return {
        name: [value for x, y, score in triples(points)
               for value in ((x + left, y + top, score) if x >= 0 else (-1, -1, 0))]
        for name, points in person.items()
    }, bounds


def save_overlays(photo, output, boxes, bounds, raw_people, people):
    from PIL import ImageDraw

    colors = ("#18e0ff", "#ffb234")
    overlay = photo.copy()
    draw = ImageDraw.Draw(overlay)
    for index, (box, crop) in enumerate(zip(boxes, bounds)):
        x, y, w, h = (box[key] for key in ("x", "y", "width", "height"))
        if crop is not None:
            draw.rectangle(crop, outline="white", width=1)
        draw.rectangle((x, y, x + w, y + h), outline=colors[index], width=3)
    overlay.save(output.with_suffix(".boxes.png"))

    draw = ImageDraw.Draw(overlay)
    for index, person in enumerate(raw_people):
        for points in person.values():
            for x, y, score in triples(points):
                if 0 <= x < photo.width and 0 <= y < photo.height:
                    color = colors[index] if score >= SCORE else "gray"
                    draw.ellipse((x - 2, y - 2, x + 2, y + 2), fill=color)
    overlay.save(output.with_suffix(".raw-keypoints.png"))

    overlay = photo.copy()
    draw = ImageDraw.Draw(overlay)
    for index, person in enumerate(people):
        for points in person.values():
            for x, y, score in triples(points):
                if score >= SCORE:
                    draw.ellipse((x - 3, y - 3, x + 3, y + 3), fill=colors[index])
    overlay.save(output.with_suffix(".keypoints.png"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--evidence", action="store_true")
    parser.add_argument("--baseline-crop", action="store_true")
    parser.add_argument("--pose-fp32", action="store_true")
    args = parser.parse_args()

    init_comfy(reserve_vram=6.0, pose=True)
    import numpy as np
    import torch
    from PIL import Image, ImageOps
    from comfy import model_management as mm, sd, utils
    import comfy.sample  # Registers the sampler used by the pose nodes.
    from comfy_extras.nodes_rtdetr import RTDETR_detect
    from comfy_extras.nodes_sdpose import SDPoseDrawKeypoints, SDPoseKeypointExtractor

    def image(photo):
        return torch.from_numpy(np.asarray(photo).astype(np.float32) / 255)[None]

    with Image.open(args.image) as source:
        photo = ImageOps.exif_transpose(source).convert("RGB")
    detector_path = model_path("diffusion_models", POSE_DETECTOR)
    pose_path = model_path("checkpoints", POSE_MODEL)
    with torch.inference_mode():
        detector = sd.load_diffusion_model(str(detector_path))
        if detector is None:
            raise RuntimeError("Could not load RT-DETR.")
        boxes = RTDETR_detect.execute(detector, image(photo), 0.5, "person", 2)[0][0]
        if not boxes:
            raise RuntimeError("No person detected in the pose reference.")
        del detector
        mm.synchronize()
        mm.unload_all_models()
        mm.soft_empty_cache(force=True)
        model, _, vae, *_ = sd.load_checkpoint_guess_config(
            str(pose_path), output_vae=True, output_clip=False,
            model_options={"dtype": torch.float32} if args.pose_fp32 else {},
        )
        started = perf_counter()
        extracted = [extract_person(photo, image, box, model, vae, SDPoseKeypointExtractor,
                                    args.baseline_crop) for box in boxes]
        extraction_seconds = round(perf_counter() - started, 3)
        raw_people, bounds = zip(*extracted)
        people = [clean_person(person, box, photo.width, photo.height)
                  for person, box in zip(raw_people, boxes)]
        overlap = box_iou(*boxes) if len(boxes) == 2 else None
        duplicate = len(boxes) == 2 and same_person(*boxes, *people)
        kept = [0, 1] if len(people) == 2 and not duplicate else [0]
        details = [coverage(people[i], boxes[i], photo.height) for i in kept]
        keypoints = [{"canvas_width": photo.width, "canvas_height": photo.height,
                      "people": [people[i] for i in kept]}]
        drawing = SDPoseDrawKeypoints.execute(
            keypoints, draw_body=True, draw_hands=True, draw_face=True, draw_feet=True, draw_head=True,
            stick_width=4, face_point_size=2, score_threshold=SCORE,
        )[0]
        h, w = drawing.shape[1:3]
        drawing = utils.common_upscale(
            drawing.movedim(-1, 1), max(1, round(w * 1024 / max(h, w))),
            max(1, round(h * 1024 / max(h, w))), "lanczos", "disabled",
        ).movedim(1, -1)
        save_png(drawing, args.output)

    diagnostics = {
        "detections": len(boxes),
        "detector_scores": [round(box["score"], 3) for box in boxes],
        "box_iou": round(overlap, 3) if overlap is not None else None,
        "duplicate_suppressed": duplicate,
        "people": details,
        "extraction_seconds": extraction_seconds,
    }
    if args.evidence:
        save_overlays(photo, args.output, boxes, bounds, raw_people, keypoints[0]["people"])
        diagnostics.update(image_size=photo.size, boxes=boxes, crop_bounds=bounds,
                           raw_people=raw_people, kept_detection_indices=kept,
                           rendered_people=keypoints[0]["people"], baseline_crop=args.baseline_crop,
                           model_dtype=str(model.model.get_dtype()),
                           inference_dtype=str(model.model.get_dtype_inference()))
    args.output.with_suffix(".pose.json").write_text(json.dumps(diagnostics, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
