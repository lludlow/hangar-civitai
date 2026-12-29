"""Per-file ComfyUI hints. Only bounded SafeTensors headers are inspected."""

import json
import re

FOLDERS = {
    "Checkpoint": "checkpoints",
    "LoRA": "loras",
    "LoCon": "loras",
    "DoRA": "loras",
    "LyCORIS": "loras",
    "Diffusion model": "diffusion_models",
    "VAE": "vae",
    "ControlNet": "controlnet",
    "Text encoder": "text_encoders",
    "Embedding": "embeddings",
    "Upscaler": "upscale_models",
    "Hypernetwork": "hypernetworks",
    "CLIP vision": "clip_vision",
}
KINDS = {re.sub("[^a-z0-9]", "", k.lower()): k for k in FOLDERS}
KINDS.update(
    unet="Diffusion model",
    textualinversion="Embedding",
    negative="Embedding",
    controlnetmodel="ControlNet",
    prunedmodel="Checkpoint",
)


def kind(value):
    return KINDS.get(re.sub("[^a-z0-9]", "", value.lower()))


def header_kind(path):
    if path.suffix.lower() != ".safetensors":
        return None
    with path.open("rb") as stream:
        n = int.from_bytes(stream.read(8), "little")
        if not 2 <= n <= 16 * 1024 * 1024 or n + 8 > path.stat().st_size:
            return None
        try:
            obj = json.loads(stream.read(n))
        except (ValueError, RecursionError):
            return None
    if not isinstance(obj, dict):
        return None
    keys = [
        k.lower()
        for k, v in obj.items()
        if k != "__metadata__"
        and isinstance(v, dict)
        and "shape" in v
        and "data_offsets" in v
    ]

    def has(*parts):
        return any(k.startswith(parts) for k in keys)

    if any(re.search(r"lora_(up|down|a|b)\.|\.lora\.(up|down)\.", k) for k in keys):
        return "LoRA"
    if has(
        "control_model.",
        "controlnet_cond_embedding.",
        "controlnet_blocks.",
        "zero_convs.",
        "controlnet_down_blocks.",
    ):
        return "ControlNet"
    vae = has("first_stage_model.", "vae.") or (has("encoder.") and has("decoder."))
    text = has(
        "cond_stage_model.",
        "conditioner.embedders.",
        "text_encoder.",
        "text_encoders.",
        "text_model.",
        "clip_l.",
        "clip_g.",
    )
    diffusion = has(
        "model.diffusion_model.",
        "diffusion_model.",
        "unet.",
        "double_blocks.",
        "single_blocks.",
        "joint_blocks.",
        "input_blocks.",
        "transformer_blocks.",
        "single_transformer_blocks.",
        "down_blocks.",
        "patch_embedding.",
    )
    if diffusion:
        return "Checkpoint" if vae or text else "Diffusion model"
    if vae:
        return "VAE"
    if has(
        "text_model.encoder.",
        "text_model.embeddings.",
        "encoder.block.",
        "model.layers.",
    ):
        return "Text encoder"
    return None


def classify(model, file, path=None):
    declared = kind(file["type"]) or kind(model) or "Unknown"
    detected = header_kind(path) if path else None
    if detected == "LoRA" and declared in ("LoCon", "DoRA", "LyCORIS"):
        detected = declared
    if declared == "ControlNet" and detected == "Diffusion model":
        detected = None
    artifact = detected or declared
    return dict(
        artifact=artifact,
        comfyFolder=FOLDERS.get(artifact),
        evidence="SafeTensors header" if detected else "Civitai metadata",
    )


def summary(files):
    return " · ".join(
        dict.fromkeys(
            f["artifact"]
            + (
                " → " + f["comfyFolder"] + "/"
                if f["comfyFolder"]
                else " (review manually)"
            )
            for f in files
        )
    )
