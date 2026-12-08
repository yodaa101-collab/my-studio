"""Extract the SDPose reference in a disposable worker."""
import argparse
import json
from pathlib import Path

from qwen_staged_common import init_comfy, save_png
from release_backend import POSE_DETECTOR, POSE_MODEL, model_path


def pose_diagnostics(boxes, people):
    def visible(points):
        return [score >= 0.5 for score in points[2::3]]

    details = []
    for person in people:
        body = visible(person["pose_keypoints_2d"])
        details.append({
            "body_visible": sum(body),
            "hips_visible": sum(body[index] for index in (8, 11)),
            "limbs_connected": sum(all(body[index] for index in limb)
                                   for limb in ((2, 3, 4), (5, 6, 7), (8, 9, 10), (11, 12, 13))),
            "left_hand_visible": sum(visible(person["hand_left_keypoints_2d"])),
            "right_hand_visible": sum(visible(person["hand_right_keypoints_2d"])),
        })
    overlap = None
    if len(boxes) == 2:
        a, b = boxes
        width = max(0, min(a["x"] + a["width"], b["x"] + b["width"]) - max(a["x"], b["x"]))
        height = max(0, min(a["y"] + a["height"], b["y"] + b["height"]) - max(a["y"], b["y"]))
        intersection = width * height
        union = a["width"] * a["height"] + b["width"] * b["height"] - intersection
        if union > 0:
            overlap = round(intersection / union, 3)
    return {"detections": len(boxes), "detector_scores": [round(box["score"], 3) for box in boxes],
            "box_iou": overlap, "people": details}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    init_comfy(reserve_vram=6.0, pose=True)

    import numpy as np
    import torch
    from PIL import Image, ImageOps
    from comfy import sd, utils
    import comfy.sample  # SDPose calls this through the comfy package namespace.
    from comfy_extras.nodes_rtdetr import RTDETR_detect
    from comfy_extras.nodes_sdpose import SDPoseDrawKeypoints, SDPoseKeypointExtractor
    from comfy import model_management as mm

    with Image.open(args.image) as source:
        photo = ImageOps.exif_transpose(source).convert("RGB")
        image = torch.from_numpy(np.asarray(photo).astype(np.float32) / 255)[None]
    detector_path = model_path("diffusion_models", POSE_DETECTOR)
    pose_path = model_path("checkpoints", POSE_MODEL)
    with torch.inference_mode():
        detector = sd.load_diffusion_model(str(detector_path))
        if detector is None:
            raise RuntimeError("Could not load the existing RT-DETR model.")
        boxes = RTDETR_detect.execute(detector, image, 0.5, "person", 2)[0]
        if not boxes[0]:
            raise RuntimeError("No people detected in the pose reference.")
        mm.synchronize()
        mm.unload_all_models()
        del detector
        mm.soft_empty_cache(force=True)
        model, _, vae, *_ = sd.load_checkpoint_guess_config(
            str(pose_path), output_vae=True, output_clip=False
        )
        keypoints = SDPoseKeypointExtractor.execute(model, vae, image, 1, boxes)[0]
        if not keypoints[0]["people"]:
            raise RuntimeError("SDPose returned no people.")
        drawing = SDPoseDrawKeypoints.execute(
            keypoints, draw_body=True, draw_hands=True, draw_face=True, draw_feet=True,
            draw_head=True, stick_width=4, face_point_size=2, score_threshold=0.5,
        )[0]
        _, height, width, _ = drawing.shape
        drawing = utils.common_upscale(
            drawing.movedim(-1, 1), max(1, round(width * 1024 / max(width, height))),
            max(1, round(height * 1024 / max(width, height))), "lanczos", "disabled",
        ).movedim(1, -1)
        save_png(drawing, args.output)
        diagnostics = pose_diagnostics(boxes[0], keypoints[0]["people"])
        args.output.with_suffix(".pose.json").write_text(json.dumps(diagnostics, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
