"""Sample Qwen INT8 from the saved conditioning and decode the result."""
import argparse
import gc
import math
import json
from pathlib import Path
import shutil

from qwen_staged_common import LORA, MERGED, ROOT, UNET, init_comfy, load_vae, save_png


def read_encoded(stage_dir):
    from safetensors.torch import load_file

    metadata = json.loads((stage_dir / "encoded.json").read_text(encoding="utf-8"))
    if metadata["format_version"] != 1:
        raise ValueError("Unsupported staged conditioning format.")
    tensors = load_file(stage_dir / "encoded.safetensors", device="cpu")

    def unpack(value):
        if isinstance(value, dict):
            if value.keys() == {"tensor"}:
                return tensors[value["tensor"]]
            return {key: unpack(item) for key, item in value.items()}
        if isinstance(value, list):
            return [unpack(item) for item in value]
        return value

    return unpack(metadata["conditioning"]), {"samples": tensors[metadata["initial_latent"]]}, metadata


def sample(cond, initial, args, seed, progress):
    from comfy import sd, utils
    from comfy_extras.nodes_cfg import CFGNorm
    from comfy_extras.nodes_model_advanced import ModelSamplingAuraFlow
    from nodes import common_ksampler

    checkpoint = MERGED if args.merged else UNET
    print(f"Loading INT8 diffusion model: {checkpoint.name}", flush=True)
    progress("Loading diffusion model")
    model = sd.load_diffusion_model(str(checkpoint), disable_dynamic=True)
    model, = ModelSamplingAuraFlow().patch_aura(model, 3.1)
    model = CFGNorm.execute(model, strength=1.0, pre_cfg=False)[0]
    if not args.merged and not args.base_only:
        progress("Preparing runtime Lightning patches")
        lora, metadata = utils.load_torch_file(str(LORA), safe_load=True, return_metadata=True)
        model, _ = sd.load_lora_for_models(model, None, lora, 1.0, 0.0, lora_metadata=metadata)
        del lora
        if not model.patches:
            raise RuntimeError("Lightning LoRA did not match any model weights.")
    steps, cfg = (20, 4.0) if args.base_only else (4, 1.0)
    print(f"Sampling with {len(model.patches)} runtime patches, {steps} steps, CFG {cfg}", flush=True)
    progress("Sampling", 0, steps)
    utils.set_progress_bar_global_hook(
        lambda current, total, preview, **_: progress("Sampling", current, total)
    )
    sampled, = common_ksampler(model, seed, steps, cfg, "euler", "simple",
                               cond["positive"], cond["negative"], initial, denoise=1.0)
    return sampled, model


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage-dir", type=Path, default=ROOT / "qwen-stage/manual")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "phase6-out")
    parser.add_argument("--prefix")
    parser.add_argument("--novram", action="store_true")
    variant = parser.add_mutually_exclusive_group()
    variant.add_argument("--merged", action="store_true", help="Use offline merged Lightning weights.")
    variant.add_argument("--base-only", action="store_true", help="Try the original model, 20 steps and CFG 4.")
    parser.add_argument("--reserve-vram", type=float, default=12.0,
                        help="GiB reserved from ComfyUI XPU admission budget. Higher keeps fewer weights resident.")
    args = parser.parse_args()
    if args.prefix is not None and (not args.prefix or Path(args.prefix).name != args.prefix
                                    or args.prefix in {".", ".."}):
        parser.error("--prefix must be a filename prefix")
    if not math.isfinite(args.reserve_vram) or args.reserve_vram < 0:
        parser.error("--reserve-vram must be finite and nonnegative")
    if args.merged and not (MERGED.is_file() and MERGED.with_suffix(".json").is_file()):
        parser.error(f"Missing verified merged checkpoint or manifest: {MERGED}")
    mm = init_comfy(novram=args.novram, reserve_vram=args.reserve_vram)
    import torch
    from nodes import VAEDecode

    with torch.inference_mode():
        cond, initial, metadata = read_encoded(args.stage_dir)
        phase_file = args.stage_dir / "sample-phase.jsonl"

        def progress(phase, current=None, total=None):
            try:
                with phase_file.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(dict(phase=phase, current=current, total=total)) + "\n")
            except OSError as error:
                print(f"Phase metrics unavailable: {error}", flush=True)
            print(phase if total is None else f"{phase} {current}/{total}", flush=True)

        sampled, model = sample(cond, initial, args, metadata["plan"].get("seed", 853476), progress)
        progress("Unloading diffusion model")
        sampled["samples"] = sampled["samples"].cpu()
        del cond, initial
        mm.synchronize()
        mm.unload_all_models()
        del model
        gc.collect()
        mm.soft_empty_cache(force=True)

        print("Loading VAE for decode", flush=True)
        progress("Loading VAE")
        vae = load_vae()
        progress("Decoding image")
        image, = VAEDecode().decode(vae, sampled)
        progress("Saving image")
        width, height = metadata["plan"]["size"]
        if tuple(image.shape[1:3]) != (height, width):
            raise RuntimeError(f"Unexpected decoded size: {tuple(image.shape)}.")
        output = args.output_dir
        output.mkdir(parents=True, exist_ok=True)
        prefix = args.prefix or f"qwen-staged-{args.stage_dir.name}"
        save_png(image, output / f"{prefix}.png")
        shutil.copyfile(args.stage_dir / "input-scaled.png", output / f"{prefix}-input-scaled.png")
        print(f"Saved {output / (prefix + '.png')}", flush=True)


if __name__ == "__main__":
    main()
