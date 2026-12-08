"""Shared paths, ComfyUI initialization and image I/O for the staged edit."""
import logging
import os
import sys

from release_backend import COMFY, QWEN_ENCODER, QWEN_LORA, QWEN_MERGED, QWEN_MODEL, QWEN_VAE, model_path
from studio_paths import DATA_DIR

ROOT = DATA_DIR
CLIP = model_path("text_encoders", QWEN_ENCODER)
VAE = model_path("vae", QWEN_VAE)
UNET = model_path("diffusion_models", QWEN_MODEL)
MERGED = model_path("diffusion_models", QWEN_MERGED)
LORA = model_path("loras", QWEN_LORA)


def init_comfy(*, cpu=False, novram=False, reserve_vram=12.0, pose=False):
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                      ONEAPI_DEVICE_SELECTOR="level_zero:0")
    sys.path.insert(0, str(COMFY))
    import comfy.options
    comfy.options.enable_args_parsing()
    flags = [] if pose else ["--disable-pinned-memory", "--disable-dynamic-vram", "--disable-async-offload"]
    if cpu:
        flags += ["--cpu"]
    else:
        flags += ["--novram" if novram else "--lowvram", "--reserve-vram", str(reserve_vram)]
    sys.argv[1:] = flags
    from comfy import model_management
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    device = model_management.get_torch_device()
    if not cpu and device.type != "xpu":
        raise RuntimeError(f"Expected Intel XPU, found {device}.")
    return model_management


def load_vae():
    from comfy import sd, utils
    weights, metadata = utils.load_torch_file(str(VAE), return_metadata=True)
    vae = sd.VAE(sd=weights, metadata=metadata)
    vae.throw_exception_if_invalid()
    return vae


def save_png(image, path):
    import numpy as np
    from PIL import Image
    pixels = (image[0].detach().cpu().numpy() * 255.0).clip(0, 255).astype(np.uint8)
    Image.fromarray(pixels).save(path)
