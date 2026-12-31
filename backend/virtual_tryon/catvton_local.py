
"""
Local GPU CatVTON Virtual Try-On Runner (no Hugging Face ZeroGPU quota required).

Uses:
- Official CatVTONPipeline (zhengchong/CatVTON `mix-48k-1024/attention/model.safetensors`)
- SD Inpainting backbone (booksforcharlie/stable-diffusion-inpainting) + SD VAE (stabilityai/sd-vae-ft-mse)
- Local DeepFashion2 YOLOv8s-seg (`best.pt`) for category-accurate body mask generation
  (upper_body, lower_body, dresses) — avoiding detectron2 compilation issues on Windows/Python 3.14.
- Feathered repaint blending so face, neck, hair, hands, shoes, and background remain identical.

Multi-garment improvements:
- Unified masking strategy for combined outfits (e.g., top + bottom) eliminates artificial gaps
- Adaptive garment boundary handling allows natural overlap (e.g., shirt tucked into pants)
- Reduced dilation prevents shirt distortion and visibility issues in sequential processing

Memory tuning:
- Automatically selects fp16 + 576x768 on <= 6 GB VRAM GPUs (e.g. RTX 3050 6GB),
  or fp16 + 768x1024 on >= 8 GB VRAM GPUs.
- Lazy-loaded thread-safe singleton; clears CUDA cache after inference.
"""

from __future__ import annotations

import logging
import os
import threading
import uuid
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import torch
from PIL import Image, ImageFilter
from django.conf import settings

from clothing_detection.detector import ClothingDetector
from clothing_detection.isolation import detector_category_to_vton_group

logger = logging.getLogger(__name__)

_BASE_CKPT = "booksforcharlie/stable-diffusion-inpainting"
_ATTN_CKPT = "zhengchong/CatVTON"
_ATTN_VERSION = "mix"

_pipeline = None
_pipeline_lock = threading.Lock()


def is_local_catvton_available() -> tuple[bool, str]:
    """Check whether local CUDA GPU inference is available for CatVTON."""
    if not torch.cuda.is_available():
        return False, "CUDA GPU not available in current PyTorch build."
    try:
        vram_gb = torch.cuda.get_device_properties(0).total_memory / (1024 ** 3)
        name = torch.cuda.get_device_name(0)
        return True, f"{name} ({vram_gb:.1f} GB VRAM)"
    except Exception as exc:
        return False, f"CUDA check failed: {exc}"


def _select_resolution() -> tuple[int, int]:
    """Choose VRAM-safe resolution (multiple of 8) based on GPU memory."""
    env_w = os.environ.get("CATVTON_WIDTH")
    env_h = os.environ.get("CATVTON_HEIGHT")
    if env_w and env_h:
        return int(env_w), int(env_h)
    if torch.cuda.is_available():
        vram_gb = torch.cuda.get_device_properties(0).total_memory / (1024 ** 3)
        if vram_gb < 7.5:
            return 576, 768
    return 768, 1024


def get_local_catvton_pipeline():
    """Lazy-load and cache the official CatVTONPipeline on CUDA in fp16."""
    global _pipeline
    if _pipeline is not None:
        return _pipeline

    with _pipeline_lock:
        if _pipeline is not None:
            return _pipeline

        if not torch.cuda.is_available():
            raise RuntimeError("Local CatVTON requires a CUDA-enabled PyTorch build.")

        from virtual_tryon.catvton_model.pipeline import CatVTONPipeline

        device = "cuda"
        weight_dtype = torch.float16
        logger.info(
            "Loading local CatVTONPipeline (%s + %s/%s) on %s (%s)...",
            _BASE_CKPT, _ATTN_CKPT, _ATTN_VERSION, device, weight_dtype,
        )
        _pipeline = CatVTONPipeline(
            base_ckpt=_BASE_CKPT,
            attn_ckpt=_ATTN_CKPT,
            attn_ckpt_version=_ATTN_VERSION,
            weight_dtype=weight_dtype,
            device=device,
            skip_safety_check=True,
            use_tf32=True,
        )
        logger.info("Local CatVTONPipeline loaded successfully.")
        return _pipeline


def _build_body_mask_pil(person_img: Image.Image, vton_category: str) -> Image.Image:
    """Build a clean grayscale ('L') binary mask for the target garment region using YOLO seg.

    For single-garment try-on, builds an isolated mask with minimal dilation.
    For multi-garment outfits, uses a unified masking strategy that respects all garment regions.
    """
    w, h = person_img.size
    mask_binary = np.zeros((h, w), dtype=np.uint8)

    # Run DeepFashion2 YOLOv8s-seg on a temporary RGB image
    temp_dir = Path(settings.MEDIA_ROOT) / "tryon_temp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    tmp_person = temp_dir / f"mask_src_{uuid.uuid4().hex[:8]}.png"
    person_img.save(tmp_person, "PNG")

    detections: list[dict[str, Any]] = []
    try:
        detections = ClothingDetector.get_instance().detect(str(tmp_person))
    except Exception as exc:
        logger.warning("YOLO mask detection failed (%s); falling back to anatomical mask.", exc)
    finally:
        try:
            tmp_person.unlink(missing_ok=True)
        except Exception:
            pass

    def _collect(group: str) -> np.ndarray:
        combined = np.zeros((h, w), dtype=np.uint8)
        for det in detections:
            if det.get("confidence", 0) < 0.25:
                continue
            if detector_category_to_vton_group(det.get("category")) != group:
                continue
            m = det.get("mask_data")
            if m is None:
                continue
            if m.shape[:2] != (h, w):
                m = cv2.resize(m.astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST)
            combined = np.maximum(combined, (m > 0).astype(np.uint8))
        return combined

    # Estimate person vertical bounds from non-background pixels
    arr = np.array(person_img.convert("RGB"))
    edge_bg = np.median(
        np.concatenate([arr[0, :], arr[-1, :], arr[:, 0], arr[:, -1]], axis=0), axis=0
    )
    fg = np.abs(arr.astype(int) - edge_bg.astype(int)).sum(axis=2) > 28
    rows = np.any(fg, axis=1)
    cols = np.any(fg, axis=0)
    if rows.any() and cols.any():
        r_idx = np.where(rows)[0]
        c_idx = np.where(cols)[0]
        p_top, p_bottom = int(r_idx[0]), int(r_idx[-1]) + 1
        p_left, p_right = int(c_idx[0]), int(c_idx[-1]) + 1
    else:
        p_top, p_bottom = int(h * 0.05), int(h * 0.95)
        p_left, p_right = int(w * 0.18), int(w * 0.82)

    p_h = max(1, p_bottom - p_top)
    p_w = max(1, p_right - p_left)
    upper_m = _collect("upper_body")
    lower_m = _collect("lower_body")
    dress_m = _collect("dresses")

    # Determine if this is part of a multi-garment outfit by checking detection confidence
    # If both upper and lower are detected with good confidence, assume multi-garment try-on
    has_upper = upper_m.sum() > 500
    has_lower = lower_m.sum() > 500
    is_multi_garment = has_upper and has_lower and vton_category in ("upper_body", "lower_body")

    if vton_category == "upper_body":
        src = np.maximum(upper_m, dress_m)
        if src.sum() > 500:
            # Increase dilation to ensure top garment is fully visible and not clipped
            # Use 21x21 for better coverage of shirt edges and sleeves
            dil = cv2.dilate(src * 255, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (21, 21)), iterations=1)

            # Always protect head/face region with generous cutoff
            head_cut = max(0, p_top + int(p_h * 0.18))
            dil[:head_cut, :] = 0

            # For multi-garment: ensure top garment extends slightly over pants for proper layering
            # The top should be visible and not get clipped by the bottom garment region
            if is_multi_garment and has_lower:
                # Create a smaller protection zone for lower body to allow top to overlap naturally
                # Use erosion to keep only the core lower region protected
                lower_core = cv2.erode(lower_m * 255, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15)), iterations=1)

                # Only protect the lower core, but allow the top garment to extend down
                # This ensures the top is visible and doesn't get hidden by the bottom
                dil[lower_core > 127] = 0

                # Ensure top garment extends at least to the waist line
                # Find the waist boundary (roughly middle of person height)
                waist_y = p_top + int(p_h * 0.48)

                # If the top mask doesn't reach the waist, extend it
                if dil[waist_y-20:waist_y+20, :].sum() < 1000:
                    # Extend top mask downward to ensure visibility
                    extension_region = np.zeros_like(dil)
                    x1_ext = max(0, p_left + int(p_w * 0.1))
                    x2_ext = min(w, p_right - int(p_w * 0.1))
                    y1_ext = max(0, waist_y - 30)
                    y2_ext = min(h, waist_y + 30)
                    extension_region[y1_ext:y2_ext, x1_ext:x2_ext] = 255

                    # Merge with existing mask, but don't overwrite lower body protection
                    dil = np.maximum(dil, extension_region)
                    dil[lower_core > 127] = 0  # Re-apply lower protection

            mask_binary = (dil > 127).astype(np.uint8)
            logger.info("[CatVTON Mask] upper_body: %d px (multi=%s, extended=%s)",
                       int(mask_binary.sum()), is_multi_garment, is_multi_garment and has_lower)
        if mask_binary.sum() < 500:
            # Anatomical fallback for upper body - make it more generous
            x1 = max(0, p_left + int(p_w * 0.08))
            x2 = min(w, p_right - int(p_w * 0.08))
            y1 = max(0, p_top + int(p_h * 0.18))
            y2 = min(h, p_top + int(p_h * 0.55))  # Extended from 0.52 to 0.55 for better coverage

            if is_multi_garment and has_lower:
                lower_core = cv2.erode(lower_m * 255, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15)), iterations=1)
                mask_region = np.zeros_like(mask_binary)
                mask_region[y1:y2, x1:x2] = 1
                mask_region[lower_core > 127] = 0

                # Ensure anatomical fallback also extends to waist
                waist_y = p_top + int(p_h * 0.48)
                extension = np.zeros_like(mask_binary)
                ext_x1 = max(0, p_left + int(p_w * 0.1))
                ext_x2 = min(w, p_right - int(p_w * 0.1))
                extension[max(0, waist_y-20):min(h, waist_y+20), ext_x1:ext_x2] = 1
                extension[lower_core > 127] = 0
                mask_region = np.maximum(mask_region, extension)

                mask_binary = np.maximum(mask_binary, mask_region)
            else:
                mask_binary[y1:y2, x1:x2] = 1
            logger.info("[CatVTON Mask] upper_body anatomical fallback: %d px", int(mask_binary.sum()))

    elif vton_category == "lower_body":
        if lower_m.sum() > 500:
            # Use moderate dilation for lower body
            dil = cv2.dilate(lower_m * 255, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (19, 19)), iterations=1)

            # For multi-garment: ensure lower body doesn't overlap with top garment
            # The bottom should start below the top garment's hem
            if is_multi_garment and has_upper:
                # Protect the upper garment core region more aggressively
                # This ensures the bottom doesn't bleed into the top area
                upper_core = cv2.erode(upper_m * 255, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (13, 13)), iterations=1)

                # Also create a waist-line protection zone
                # Bottom should not extend above the waist into the top garment area
                waist_y = p_top + int(p_h * 0.48)
                waist_protection = np.zeros_like(dil)
                waist_protection[:waist_y + 10, :] = 255  # Protect everything above waist+10px

                # Apply both protections
                dil[upper_core > 127] = 0
                dil[waist_protection > 127] = 0

            shoe_cut = int(p_bottom - p_h * 0.05)
            dil[shoe_cut:, :] = 0
            mask_binary = (dil > 127).astype(np.uint8)
            logger.info("[CatVTON Mask] lower_body: %d px (multi=%s, waist_protected=%s)",
                       int(mask_binary.sum()), is_multi_garment, is_multi_garment and has_upper)
        if mask_binary.sum() < 500:
            # Anatomical fallback for lower body - start below waist to avoid top overlap
            x1 = max(0, p_left + int(p_w * 0.12))
            x2 = min(w, p_right - int(p_w * 0.12))
            y1 = max(0, p_top + int(p_h * 0.50))  # Start slightly below waist (was 0.48)
            y2 = min(h, int(p_bottom - p_h * 0.05))

            if is_multi_garment and has_upper:
                upper_core = cv2.erode(upper_m * 255, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (13, 13)), iterations=1)
                mask_region = np.zeros_like(mask_binary)
                mask_region[y1:y2, x1:x2] = 1
                mask_region[upper_core > 127] = 0

                # Ensure waist-line protection
                waist_y = p_top + int(p_h * 0.48)
                mask_region[:waist_y + 10, :] = 0

                mask_binary = np.maximum(mask_binary, mask_region)
            else:
                mask_binary[y1:y2, x1:x2] = 1
            logger.info("[CatVTON Mask] lower_body anatomical fallback: %d px", int(mask_binary.sum()))

    else:  # dresses
        # Dresses cover both upper and lower, so combine all regions
        combined = np.maximum(dress_m, np.maximum(upper_m, lower_m))
        if combined.sum() > 500:
            dil = cv2.dilate(combined * 255, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (19, 19)), iterations=1)
            dil = cv2.morphologyEx(dil, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (31, 31)))
            head_cut = max(0, p_top + int(p_h * 0.17))
            shoe_cut = int(p_bottom - p_h * 0.05)
            dil[:head_cut, :] = 0
            dil[shoe_cut:, :] = 0
            mask_binary = (dil > 127).astype(np.uint8)
            logger.info("[CatVTON Mask] dresses: %d px", int(mask_binary.sum()))
        if mask_binary.sum() < 500:
            x1 = max(0, p_left + int(p_w * 0.08))
            x2 = min(w, p_right - int(p_w * 0.08))
            y1 = max(0, p_top + int(p_h * 0.18))
            y2 = min(h, int(p_bottom - p_h * 0.05))
            mask_binary[y1:y2, x1:x2] = 1
            logger.info("[CatVTON Mask] dresses anatomical fallback: %d px", int(mask_binary.sum()))

    return Image.fromarray(mask_binary * 255, mode="L")


def _repaint_blend(original: Image.Image, generated: Image.Image, mask: Image.Image) -> Image.Image:
    """Soft-feathered blend preserving original unmasked regions (face, hair, hands, shoes, bg).

    Uses moderate feathering (radius=5) for cleaner garment boundaries while maintaining
    smooth transitions. For multi-garment outfits, ensures the top garment remains fully
    visible without being clipped by blending artifacts.
    """
    gen_resized = generated.resize(original.size, Image.Resampling.LANCZOS).convert("RGB")
    # Use radius=5 for a good balance between sharp boundaries and smooth transitions
    # This ensures the top garment edges remain visible and don't get lost in blending
    soft_mask = mask.convert("L").filter(ImageFilter.GaussianBlur(radius=5))
    return Image.composite(gen_resized, original.convert("RGB"), soft_mask)


def run_local_catvton(
    person_img_path: str,
    garment_img_path: str,
    vton_category: str,
    num_inference_steps: int = 20,
    guidance_scale: float = 2.5,
    seed: int = 42,
) -> str:
    """Run local CatVTON GPU inference and return path to generated PNG."""
    width, height = _select_resolution()
    pipe = get_local_catvton_pipeline()

    with Image.open(person_img_path) as p_raw:
        person_img = p_raw.convert("RGB").resize((width, height), Image.Resampling.LANCZOS)
    with Image.open(garment_img_path) as g_raw:
        garm_img = g_raw.convert("RGB")

    mask_img = _build_body_mask_pil(person_img, vton_category)

    # Save debug mask so we can inspect what region CatVTON inpainted
    debug_dir = Path(settings.MEDIA_ROOT) / "tryon_debug"
    debug_dir.mkdir(parents=True, exist_ok=True)
    mask_img.save(debug_dir / f"catvton_mask_{vton_category}.png", "PNG")

    generator = torch.Generator(device="cuda").manual_seed(seed)
    logger.info(
        "[CatVTON Local] Running inference | category=%s | res=%dx%d | steps=%d | cfg=%.1f",
        vton_category, width, height, num_inference_steps, guidance_scale,
    )

    try:
        with torch.inference_mode():
            outputs = pipe(
                image=person_img,
                condition_image=garm_img,
                mask=mask_img,
                num_inference_steps=num_inference_steps,
                guidance_scale=guidance_scale,
                height=height,
                width=width,
                generator=generator,
            )
    finally:
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    gen_img = outputs[0]
    blended = _repaint_blend(person_img, gen_img, mask_img)

    results_dir = Path(settings.MEDIA_ROOT) / "tryon_results"
    results_dir.mkdir(parents=True, exist_ok=True)
    final_path = results_dir / f"catvton_local_{uuid.uuid4().hex[:10]}.png"
    blended.save(final_path, "PNG")
    logger.info("[CatVTON Local] Saved try-on result -> %s", final_path)
    return str(final_path)
