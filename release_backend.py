"""Discover the local AI Playground runtime and its model files."""

import json
import os
from pathlib import Path

ASSETS = Path(__file__).resolve().parent


def find_playground():
    locations = [
        Path(os.environ[key]) / suffix
        for key, suffix in (
            ("LOCALAPPDATA", "Programs/AI Playground"),
            ("ProgramFiles", "AI Playground"),
        )
        if os.environ.get(key)
    ]
    return next(
        (location for location in locations
         if (location / "AI Playground.exe").is_file()),
        locations[0] if locations else Path.home() / "AppData/Local/Programs/AI Playground",
    )


PLAYGROUND = find_playground()
COMFY = PLAYGROUND / "resources/ComfyUI"
MODELS = PLAYGROUND / "resources/models/ComfyUI"
WORKFLOWS = ASSETS / "workflows"
FLOW_FILES = {
    "mage": "mage-edit-turbo-local-fp8te-keep-aspect-025mp",
    "klein": "flux",
    "upscale": "upscale",
}
QWEN_ENCODER = "Comfy-Org---Qwen-Image/qwen_2.5_vl_7b_fp8_scaled.safetensors"
QWEN_VAE = "Comfy-Org---Qwen-Image/qwen_image_vae.safetensors"
QWEN_MODEL = "Comfy-Org---Qwen-Image-Edit/qwen_image_edit_2511_int8_convrot.safetensors"
QWEN_MERGED = QWEN_MODEL.removesuffix(".safetensors") + "_lightning4_merged.safetensors"
QWEN_LORA = "lightx2v---Qwen-Image-Edit-2511-Lightning/Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors"
POSE_DETECTOR = "Comfy-Org---SDPose/rt_detr_v4-x-hgnet_fp16.safetensors"
POSE_MODEL = "Comfy-Org---SDPose/sdpose_wholebody_fp16.safetensors"
MODEL_FOLDERS = {
    "diffusion_models": ("diffusion_models", "unet"),
    "text_encoders": ("text_encoders", "clip"),
    "loras": ("loras", "lora"),
    "upscale_models": ("upscale_models", "latent_upscale_models"),
}
LOADER_MODELS = {
    "UNETLoader": ("diffusion_models", "unet_name"),
    "CLIPLoader": ("text_encoders", "clip_name"),
    "VAELoader": ("vae", "vae_name"),
    "UpscaleModelLoader": ("upscale_models", "model_name"),
}
DOWNLOAD = {
    "mage": "Mage Flow Edit Turbo, its FP8 Qwen3-VL encoder, its VAE, and the safety detector",
    "klein": "FLUX.2 Klein 4B FP8, its encoder and VAE, and the safety detector",
    "upscale": "Real-ESRGAN x4plus",
    "qwen-ref": "Qwen Image Edit 2511 INT8, its Qwen2.5-VL encoder, its VAE, and the 4-step Lightning LoRA",
    "qwen-pose": "the Advanced Edit models, SDPose Wholebody, and its RT-DETR detector",
}


def comfy_python():
    return COMFY / ".venv/Scripts/python.exe"


def read_workflow(stem):
    return json.loads((WORKFLOWS / f"{stem}.json").read_text(encoding="utf-8"))


def model_path(category, name):
    names = MODEL_FOLDERS.get(category, (category,))
    candidates = [
        root / folder / name
        for root in (MODELS, COMFY / "models")
        for folder in names
    ]
    return next((path for path in candidates if path.is_file()), candidates[0])


def merged_available():
    checkpoint = model_path("diffusion_models", QWEN_MERGED)
    return checkpoint.is_file() and checkpoint.with_suffix(".json").is_file()


def missing_for(engine):
    if engine in ("qwen-ref", "qwen-pose", "pose-preview"):
        models = []
        if engine != "pose-preview":
            models.extend((("text_encoders", QWEN_ENCODER), ("vae", QWEN_VAE)))
            if not merged_available():
                models.extend((("diffusion_models", QWEN_MODEL), ("loras", QWEN_LORA)))
        if engine in ("qwen-pose", "pose-preview"):
            models.extend((("diffusion_models", POSE_DETECTOR), ("checkpoints", POSE_MODEL)))
        return [name for category, name in models if not model_path(category, name).is_file()]

    graph = read_workflow(FLOW_FILES[engine])
    missing = []
    for node in graph.values():
        loader = LOADER_MODELS.get(node["class_type"])
        if loader:
            category, field = loader
            name = node["inputs"][field]
            if not model_path(category, name).is_file():
                missing.append(name)
        if node["class_type"] == "SafetyChecker":
            for name in ("config.json", "model.safetensors", "preprocessor_config.json"):
                relative = f"vit-base-nsfw-detector/{name}"
                if not (MODELS / "nsfw_detector" / relative).is_file():
                    missing.append(relative)
    return missing


def setup_guide(engine="mage"):
    """Return actionable local setup instructions, or None when files are ready."""
    issues = []
    if not (PLAYGROUND / "AI Playground.exe").is_file():
        issues.append("Intel AI Playground was not found in its standard installation folders.")
    if not (COMFY / "main.py").is_file() or not comfy_python().is_file():
        issues.append("The bundled ComfyUI backend or its Python runtime is missing.")
    if not issues:
        if engine in FLOW_FILES:
            nodes = ["aipg-auth"]
            if engine != "upscale":
                nodes.append("SafetyChecker")
            if engine == "mage":
                nodes.append("ComfyMath")
            missing_nodes = [name for name in nodes if not (COMFY / "custom_nodes" / name / "__init__.py").is_file()]
            if missing_nodes:
                issues.append("Missing ComfyUI extensions: " + ", ".join(missing_nodes))
        missing = missing_for(engine)
        if missing:
            issues.append("Missing model files:\n" + "\n".join(missing))
    if not issues:
        return None

    model_description = DOWNLOAD.get(engine, "SDPose Wholebody and its RT-DETR detector")
    return (
        "\n\n".join(issues) + "\n\n"
        "1. Install or repair Intel AI Playground with its ComfyUI backend enabled.\n"
        "2. Open AI Playground and finish ComfyUI setup there.\n"
        f"3. Install {model_description} with AI Playground. Match the filenames above if listed.\n"
        "4. Close AI Playground and retry in My Studio. All downloads are handled separately by AI Playground."
    )
