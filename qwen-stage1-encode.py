"""Encode both Qwen prompts and up to three reference latents."""
import argparse
import gc
import json
import math
from pathlib import Path

from qwen_staged_common import CLIP, ROOT, init_comfy, load_vae, save_png


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", "--image", type=Path, dest="image", required=True)
    parser.add_argument("--ref2", type=Path)
    parser.add_argument("--ref3", type=Path)
    parser.add_argument("--prompt", "--positive", dest="positive", required=True)
    parser.add_argument("--negative", default="")
    parser.add_argument("--seed", type=int, default=853476)
    parser.add_argument("--stage-dir", type=Path, default=ROOT / "qwen-stage/manual")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--aspect", choices=("1:1", "4:3", "3:4", "16:9", "9:16"))
    args = parser.parse_args()
    if not 0 <= args.seed < 2**64:
        parser.error("--seed must be an unsigned 64-bit integer")
    return args


def image_size(width, height):
    return tuple(16 * min(512, max(1, round(math.sqrt(262144 * a / b) / 16)))
                 for a, b in ((width, height), (height, width)))


def serialize(conditionings, latent, destination, plan):
    import torch
    from safetensors.torch import save_file

    tensors = {"reference_latent": latent.detach().cpu().contiguous()}
    names = {id(latent): "reference_latent"}

    def pack(value):
        if isinstance(value, torch.Tensor):
            if id(value) not in names:
                name = f"tensor_{len(tensors)}"
                names[id(value)] = name
                # Separate any views that share storage in the encoder's output.
                tensors[name] = value.detach().cpu().contiguous().clone()
            return {"tensor": names[id(value)]}
        if isinstance(value, dict):
            return {key: pack(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [pack(item) for item in value]
        if value is None or isinstance(value, (str, int, float, bool)):
            return value
        raise TypeError(f"Unsupported conditioning metadata: {type(value).__name__}")

    metadata = {"format_version": 1, "plan": plan, "conditioning": pack(conditionings),
                "initial_latent": "reference_latent"}
    destination.mkdir(parents=True, exist_ok=True)
    save_file(tensors, destination / "encoded.safetensors")
    (destination / "encoded.json").write_text(json.dumps(metadata, indent=2, allow_nan=False),
                                              encoding="utf-8")


def main():
    args = arguments()
    mm = init_comfy(cpu=args.dry_run, reserve_vram=6.0)
    import numpy as np
    from PIL import Image, ImageOps
    import torch
    from comfy import sd
    from comfy_extras.nodes_edit_model import ReferenceLatent
    from comfy_extras.nodes_flux import FluxKontextMultiReferenceLatentMethod
    from comfy_extras.nodes_qwen import TextEncodeQwenImageEditPlus
    from nodes import ImageScale, VAEEncode

    with torch.inference_mode():
        references = []
        scaled_images = []
        vision_slots = {}
        for path in (args.image, args.ref2, args.ref3):
            if path is None:
                continue
            with Image.open(path) as source:
                source = ImageOps.exif_transpose(source).convert("RGB")
                source_size = source.size
                image = torch.from_numpy(np.array(source).astype(np.float32) / 255.0)[None, ...]
            aspect = args.aspect if not references else None
            width, height = image_size(*(map(int, aspect.split(":")) if aspect else source_size))
            crop = "center" if aspect else "disabled"
            scaled_images.append(ImageScale().upscale(image, "bicubic", width, height, crop)[0])
            vision_slots[f"image{len(references) + 1}"] = image
            references.append({"image": str(path), "source_size": source_size, "size": [width, height]})
        plan = {**references[0], "references": references, "seed": args.seed,
                "scale": "bicubic/center (primary only)" if args.aspect else "bicubic/disabled",
                "vision_input": "original image via TextEncodeQwenImageEditPlus",
                "positive": args.positive, "negative": args.negative,
                "reference_latents_method": "index_timestep_zero"}
        print(json.dumps(plan), flush=True)
        if args.dry_run:
            for scaled, reference in zip(scaled_images, references):
                width, height = reference["size"]
                assert tuple(scaled.shape) == (1, height, width, 3)
            return

        vae = load_vae()
        latents = [VAEEncode().encode(vae, scaled)[0] for scaled in scaled_images]
        mm.synchronize()
        mm.unload_all_models()
        del vae
        gc.collect()
        mm.soft_empty_cache(force=True)

        cpu = torch.device("cpu")
        clip = sd.load_clip([str(CLIP)], clip_type=sd.CLIPType.QWEN_IMAGE,
                            model_options={"load_device": cpu, "offload_device": cpu})
        conditionings = {}
        for name, prompt in (("positive", args.positive), ("negative", args.negative)):
            print(f"Encoding {name} prompt", flush=True)
            cond = TextEncodeQwenImageEditPlus.execute(clip, prompt, **vision_slots)[0]
            for latent in latents:
                cond = ReferenceLatent.execute(cond, latent)[0]
            conditionings[name] = FluxKontextMultiReferenceLatentMethod.execute(
                cond, plan["reference_latents_method"])[0]
        serialize(conditionings, latents[0]["samples"], args.stage_dir, plan)
        save_png(scaled_images[0], args.stage_dir / "input-scaled.png")


if __name__ == "__main__":
    main()
