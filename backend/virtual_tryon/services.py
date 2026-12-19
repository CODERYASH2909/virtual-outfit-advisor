"""
AI Virtual Try-On Pipeline for Virtual Fashion Assistant (VOA).

Model selection:
- Primary: Official OOTDiffusion Full-Body (levihsu/OOTDiffusion, /process_dc)
  * Supports Upper-body, Lower-body, and Dress natively.
  * Runs OpenPose, human parsing, and body mask generation inside the model pipeline.
  * License: CC BY-NC-SA 4.0 (non-commercial).
- Secondary AI fallback: yisol/IDM-VTON (/tryon)
  * upper_body uses built-in auto-masking (is_checked=True).
  * lower_body / dresses use explicit YOLO-segmented (or anatomical) person masks.
- Tertiary AI fallback: franciszzj/Leffa (/leffa_predict_vt)
  * Native viton_hd / dress_code with explicit vt_garment_type.

Design guarantees:
- Exact uploaded user photo and clean garment image are always hashed (SHA-256) and passed to AI.
- Stale processed_photo files are never reused across different uploaded person photos.
- Never silently falls back to 2D OpenCV/PIL garment pasting when AI inference fails;
  raises TryOnInferenceError with structured diagnostics instead.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageOps
from django.conf import settings
from gradio_client import Client, handle_file

from clothing_detection.detector import ClothingDetector
from clothing_detection.isolation import (
    detector_category_to_vton_group,
    extract_matching_garment_image,
)

logger = logging.getLogger(__name__)

# Increment this whenever the primary VTON model, preprocessing, or masking logic changes
MODEL_VERSION = "catvton-local-mix-v1"

OOTD_CATEGORY_MAP: dict[str, str] = {
    "upper_body": "Upper-body",
    "lower_body": "Lower-body",
    "dresses": "Dress",
}


class GarmentValidationError(ValueError):
    """Raised when a garment is unsupported or fails category cross-validation."""


class TryOnInferenceError(RuntimeError):
    """Raised when AI Virtual Try-On inference fails across all configured AI models."""

    def __init__(self, message: str, attempts: list[dict[str, str]] | None = None):
        super().__init__(message)
        self.attempts = attempts or []


# ---------------------------------------------------------------------------
# Deterministic Hashing Helpers (Cache Identity)
# ---------------------------------------------------------------------------

def compute_file_sha256(file_path: str) -> str:
    """Compute SHA-256 hex digest of a file on disk."""
    digest = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def compute_garments_hash(garment_items: list[dict[str, Any]]) -> str:
    """Compute a combined deterministic SHA-256 hash over garment image contents and categories."""
    digest = hashlib.sha256()
    entries = []
    for item in garment_items:
        img_path = item.get("image_path") or ""
        cat = (item.get("vton_category") or item.get("category") or "").strip().lower()
        file_hash = compute_file_sha256(img_path) if img_path and os.path.exists(img_path) else "missing"
        entries.append(f"{cat}:{file_hash}")
    for entry in sorted(entries):
        digest.update(entry.encode("utf-8"))
        digest.update(b"|")
    return digest.hexdigest()


def compute_category_signature(garment_items: list[dict[str, Any]]) -> str:
    """Canonical sorted comma-separated category string for cache keying."""
    cats = sorted(
        (item.get("vton_category") or item.get("category") or "").strip().lower()
        for item in garment_items
        if (item.get("vton_category") or item.get("category"))
    )
    return ",".join(cats)[:64]


# ---------------------------------------------------------------------------
# Canonical Garment Category & VTON Group Mapping
# ---------------------------------------------------------------------------

CATEGORY_TO_CLOTH_TYPE: dict[str, str] = {
    # Upper body
    "top": "upper",
    "shirt": "upper",
    "t-shirt": "upper",
    "tshirt": "upper",
    "tee": "upper",
    "blouse": "upper",
    "polo": "upper",
    "outerwear": "upper",
    "jacket": "upper",
    "blazer": "upper",
    "coat": "upper",
    "sweater": "upper",
    "hoodie": "upper",
    "sweatshirt": "upper",
    "cardigan": "upper",
    "pullover": "upper",
    "vest": "upper",
    "knitwear": "upper",
    "jersey": "upper",
    # Lower body
    "bottom": "lower",
    "jeans": "lower",
    "denim": "lower",
    "pants": "lower",
    "trousers": "lower",
    "chinos": "lower",
    "slacks": "lower",
    "shorts": "lower",
    "skirt": "lower",
    "leggings": "lower",
    "joggers": "lower",
    "sweatpants": "lower",
    "cargo": "lower",
    # Full body (dresses / jumpsuits)
    "dress": "overall",
    "gown": "overall",
    "sundress": "overall",
    "maxi dress": "overall",
    "midi dress": "overall",
    "mini dress": "overall",
    "jumpsuit": "overall",
    "romper": "overall",
    "overall": "overall",
    "overalls": "overall",
    "dungarees": "overall",
    "bodysuit": "overall",
    "tracksuit": "overall",
    # Ambiguous — resolved from detection / item name
    "sportswear": "ambiguous",
}

CLOTH_TYPE_TO_VTON_CATEGORY: dict[str, str] = {
    "upper": "upper_body",
    "lower": "lower_body",
    "overall": "dresses",
}

VTON_CATEGORY_TO_CLOTH_TYPE: dict[str, str] = {
    "upper_body": "upper",
    "lower_body": "lower",
    "dresses": "overall",
}

UNSUPPORTED_WARDROBE_CATEGORIES = {
    "footwear", "shoes", "sneakers", "sandals", "boots",
    "headwear", "hat", "cap", "beanie",
    "accessory", "belt", "tie",
    "bag", "handbag", "backpack",
    "innerwear", "underwear", "socks",
}

CLOTH_TYPE_ORDER = ["lower", "overall", "upper"]

_LOWER_KEYWORDS = (
    r"\b(jeans?|trousers?|pants?|shorts?|skirt|chinos?|slacks|leggings?|joggers?|sweatpants?|denim|cargo)\b"
)
_UPPER_KEYWORDS = (
    r"\b(shirts?|t-?shirts?|tees?|hoodies?|sweaters?|jackets?|blazers?|coats?|tops?|blouses?|polos?|cardigans?|pullovers?|sweatshirts?|jerseys?|vests?|parkas?)\b"
)
_DRESS_KEYWORDS = (
    r"\b(dress(?:es)?|gowns?|sundress(?:es)?|jumpsuits?|rompers?|overalls?|dungarees|bodysuits?|tracksuits?|one-?piece)\b"
)
_UNSUPPORTED_KEYWORDS = (
    r"\b(shoes?|sneakers?|sandals?|boots?|loafers?|heels?|hats?|caps?|beanies?|belts?|ties?|bags?|handbags?|backpacks?|socks?|underwear)\b"
)
_OUTERWEAR_KEYWORDS = (
    r"\b(jackets?|blazers?|coats?|trench|parkas?|cardigans?|outerwear|windbreaker)\b"
)


def map_category_to_cloth_type(category: str) -> str | None:
    """Map wardrobe category or item name to cloth_type ('upper', 'lower', 'overall', or 'ambiguous')."""
    if not category:
        return None
    normalized = category.strip().lower()
    if normalized in UNSUPPORTED_WARDROBE_CATEGORIES:
        return None
    return CATEGORY_TO_CLOTH_TYPE.get(normalized)


def infer_vton_category_from_text(name: str = "", tags: str = "") -> str | None:
    """Infer expected VTON group ('upper_body', 'lower_body', 'dresses', 'unsupported') from item text."""
    text = f"{name or ''} {tags or ''}".lower()
    if not text.strip():
        return None

    has_dress = bool(re.search(_DRESS_KEYWORDS, text))
    has_lower = bool(re.search(_LOWER_KEYWORDS, text))
    has_upper = bool(re.search(_UPPER_KEYWORDS, text))
    has_unsupported = bool(re.search(_UNSUPPORTED_KEYWORDS, text))

    if "dress shirt" in text:
        has_dress = False
        has_upper = True

    matches = [
        grp for grp, matched in (
            ("dresses", has_dress),
            ("lower_body", has_lower),
            ("upper_body", has_upper),
            ("unsupported", has_unsupported),
        )
        if matched
    ]
    if len(matches) == 1:
        return matches[0]
    return None


def _normalize_vton_category(category_or_type: str | None) -> str | None:
    """Normalize a cloth_type, wardrobe category, or VTON category into 'upper_body' | 'lower_body' | 'dresses'."""
    if not category_or_type:
        return None
    norm = category_or_type.strip().lower()
    if norm in VTON_CATEGORY_TO_CLOTH_TYPE:
        return norm
    ct = map_category_to_cloth_type(norm)
    if ct in CLOTH_TYPE_TO_VTON_CATEGORY:
        return CLOTH_TYPE_TO_VTON_CATEGORY[ct]
    return None


def validate_and_resolve_garment(item: dict[str, Any]) -> dict[str, Any]:
    """Validate wardrobe category against item metadata and YOLO image detections."""
    name = (item.get("name") or "garment").strip()
    tags = (item.get("tags") or "").strip()
    selected_category = (item.get("category") or "").strip().lower()
    image_path = item.get("image_path") or ""

    selected_ct = map_category_to_cloth_type(selected_category)
    if selected_ct is None:
        raise GarmentValidationError(
            f'"{name}" has category "{selected_category or "unknown"}", '
            "which is not supported by Virtual Try-On. "
            "Supported categories: Top, Bottom, Dress, Outerwear, Sportswear."
        )

    selected_vton = (
        "ambiguous" if selected_ct == "ambiguous"
        else CLOTH_TYPE_TO_VTON_CATEGORY[selected_ct]
    )
    name_hint = infer_vton_category_from_text(name, tags)

    detections: list[dict[str, Any]] = []
    if image_path and os.path.exists(image_path):
        try:
            detections = ClothingDetector.get_instance().detect(image_path)
        except Exception as exc:
            logger.warning("YOLO validation skipped for %r (%s)", name, exc)

    valid_dets = [d for d in detections if d.get("confidence", 0) >= 0.25]
    group_best_conf: dict[str, float] = {}
    group_best_label: dict[str, str] = {}
    detected_summary: list[str] = []

    for det in valid_dets:
        det_cat = det.get("category", "")
        conf = float(det.get("confidence", 0.0))
        raw_lbl = det.get("raw_label", det_cat)
        grp = detector_category_to_vton_group(det_cat) or "unsupported"
        detected_summary.append(f"{raw_lbl}->{det_cat}({grp}:{conf:.2f})")
        if conf > group_best_conf.get(grp, 0.0):
            group_best_conf[grp] = conf
            group_best_label[grp] = det_cat

    if selected_vton == "ambiguous":
        clothing_groups = {
            g: c for g, c in group_best_conf.items()
            if g in ("upper_body", "lower_body", "dresses")
        }
        if name_hint in ("upper_body", "lower_body", "dresses") and (
            not clothing_groups or name_hint in clothing_groups
        ):
            resolved_vton = name_hint
        elif len(clothing_groups) == 1:
            resolved_vton = next(iter(clothing_groups))
        elif clothing_groups:
            resolved_vton = max(clothing_groups, key=clothing_groups.get)
        elif name_hint == "unsupported" or group_best_conf.get("unsupported", 0.0) >= 0.55:
            raise GarmentValidationError(
                f'"{name}" appears to be an unsupported sportswear item (e.g. footwear/accessory) '
                "and cannot be used for clothing Virtual Try-On."
            )
        else:
            raise GarmentValidationError(
                f'Could not determine whether sportswear item "{name}" is upper body, lower body, or full body. '
                "Please set its category to Top, Bottom, or Dress."
            )

        resolved_ct = VTON_CATEGORY_TO_CLOTH_TYPE[resolved_vton]
        logger.info(
            "[VTON Validation] item=%r | selected_category=%r | name_hint=%r | detected=%s | resolved=%s (%s)",
            name, selected_category, name_hint, detected_summary or ["none"], resolved_vton, resolved_ct,
        )
        return {
            **item,
            "vton_category": resolved_vton,
            "cloth_type": resolved_ct,
            "detected_categories": detected_summary,
            "is_outerwear": bool(re.search(_OUTERWEAR_KEYWORDS, f"{name} {tags}".lower())),
        }

    matching_conf = group_best_conf.get(selected_vton, 0.0)
    other_clothing_groups = {
        g: c for g, c in group_best_conf.items()
        if g in ("upper_body", "lower_body", "dresses") and g != selected_vton
    }
    unsupported_conf = group_best_conf.get("unsupported", 0.0)

    if not group_best_conf.get("upper_body") and not group_best_conf.get("lower_body") and not group_best_conf.get("dresses"):
        if unsupported_conf >= 0.55:
            raise GarmentValidationError(
                f'"{name}" was detected as "{group_best_label.get("unsupported")}" ({unsupported_conf:.0%}), '
                "which is not supported by Virtual Try-On."
            )

    if matching_conf < 0.25 and other_clothing_groups:
        top_other_group = max(other_clothing_groups, key=other_clothing_groups.get)
        top_other_conf = other_clothing_groups[top_other_group]
        top_other_label = group_best_label[top_other_group]

        is_long_outerwear_mistaken_as_dress = (
            selected_category == "outerwear"
            and top_other_group == "dresses"
            and (name_hint == "upper_body" or bool(re.search(_OUTERWEAR_KEYWORDS, f"{name} {tags}".lower())))
        )
        is_dress_confirmed_by_name = (
            selected_vton == "dresses" and name_hint == "dresses"
        )

        if (
            top_other_conf >= 0.55
            and not is_long_outerwear_mistaken_as_dress
            and not is_dress_confirmed_by_name
        ):
            logger.warning(
                "[VTON Validation REJECTED] item=%r | selected=%s (%s) | name_hint=%r | detected=%s",
                name, selected_category, selected_vton, name_hint, detected_summary,
            )
            raise GarmentValidationError(
                f'Category mismatch for "{name}": stored as "{selected_category}" ({selected_vton}), '
                f'but image detection identified "{top_other_label}" ({top_other_group}, {top_other_conf:.0%}). '
                "Please update the item's category in your wardrobe or upload a matching garment image."
            )

    if not valid_dets and name_hint and name_hint != selected_vton:
        if not (selected_category == "outerwear" and name_hint == "upper_body"):
            logger.warning(
                "[VTON Validation REJECTED] item=%r | selected=%s (%s) contradicts name_hint=%s (no YOLO detections)",
                name, selected_category, selected_vton, name_hint,
            )
            raise GarmentValidationError(
                f'Category mismatch for "{name}": stored as "{selected_category}" ({selected_vton}), '
                f'but item name indicates "{name_hint}". Please update the category before trying on.'
            )

    is_outerwear = selected_category == "outerwear" or bool(
        re.search(_OUTERWEAR_KEYWORDS, f"{name} {tags}".lower())
    )

    logger.info(
        "[VTON Validation] item=%r | selected_category=%r | name_hint=%r | detected=%s | resolved=%s (%s)",
        name, selected_category, name_hint, detected_summary or ["none"], selected_vton, selected_ct,
    )

    return {
        **item,
        "vton_category": selected_vton,
        "cloth_type": selected_ct,
        "detected_categories": detected_summary,
        "is_outerwear": is_outerwear,
    }


def save_debug_image(img: Image.Image | str | Path, debug_filename: str) -> str:
    """Save an intermediate debug image to media/tryon_debug/ for inspection."""
    try:
        debug_dir = Path(settings.MEDIA_ROOT) / "tryon_debug"
        debug_dir.mkdir(parents=True, exist_ok=True)
        target_path = debug_dir / debug_filename

        if isinstance(img, (str, Path)):
            img_str = str(img)
            if os.path.exists(img_str):
                shutil.copy2(img_str, target_path)
        else:
            img.save(target_path, "PNG", quality=95)

        return str(target_path)
    except Exception as exc:
        logger.warning("Could not save debug image %s: %s", debug_filename, exc)
        return ""


def log_body_continuity(img_path: str, stage_name: str) -> None:
    """Inspect and log image dimensions and content coverage."""
    if not os.path.exists(img_path):
        return
    try:
        with Image.open(img_path) as img:
            w, h = img.size
            logger.info("[%s] Image size: %dx%d | mode=%s | path=%s", stage_name, w, h, img.mode, img_path)
    except Exception as exc:
        logger.warning("[%s] Failed inspecting image: %s", stage_name, exc)


# ---------------------------------------------------------------------------
# Person Photo Preprocessing (Hash-keyed, identity-preserving)
# ---------------------------------------------------------------------------

def validate_person_photo(image_path: str) -> tuple[bool, str]:
    """Validate user photo readability and dimensions."""
    if not os.path.exists(image_path):
        return False, "Uploaded photo file does not exist."
    try:
        with Image.open(image_path) as img:
            w, h = img.size
            if w < 200 or h < 200:
                return False, f"Photo resolution ({w}x{h}) is too small. Minimum is 200x200."
            if w > 6000 or h > 6000:
                return False, "Photo dimensions are excessively large."
            return True, ""
    except Exception as exc:
        logger.error("Failed reading image %s: %s", image_path, exc)
        return False, "Invalid image format. Please upload a clear JPG, PNG, or WebP photo."


def preprocess_person_photo(image_path: str, person_hash: str | None = None) -> str:
    """Normalize the EXACT uploaded user photo to 768x1024 RGB for VTON models.

    Preserves the full person, natural lighting, pose, hands, feet, and background
    so OOTDiffusion / IDM-VTON / Leffa OpenPose and human parsing operate faithfully
    without destructive cropping or stale background removal artifacts.
    """
    valid, err = validate_person_photo(image_path)
    if not valid:
        raise ValueError(err)

    p_hash = person_hash or compute_file_sha256(image_path)
    processed_dir = Path(settings.MEDIA_ROOT) / "tryon_processed"
    processed_dir.mkdir(parents=True, exist_ok=True)
    target_path = processed_dir / f"person_{p_hash[:12]}.png"

    with Image.open(image_path) as orig_img:
        img = ImageOps.exif_transpose(orig_img).convert("RGB")
        canvas_w, canvas_h = 768, 1024

        # Sample edge median color so padding blends naturally with the uploaded photo
        arr = np.array(img)
        edge_pixels = np.concatenate([arr[0, :], arr[-1, :], arr[:, 0], arr[:, -1]], axis=0)
        bg_color = tuple(int(v) for v in np.median(edge_pixels, axis=0))

        # Fit entire image inside 768x1024 preserving aspect ratio (no cropping of head/feet)
        aspect = img.width / img.height
        if aspect > (canvas_w / canvas_h):
            new_w = canvas_w
            new_h = max(1, int(round(canvas_w / aspect)))
        else:
            new_h = canvas_h
            new_w = max(1, int(round(canvas_h * aspect)))

        resized = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
        canvas = Image.new("RGB", (canvas_w, canvas_h), bg_color)
        ox = (canvas_w - new_w) // 2
        oy = (canvas_h - new_h) // 2
        canvas.paste(resized, (ox, oy))
        canvas.save(target_path, "PNG")

    logger.info(
        "[VTON Person Preprocess] source=%s | sha256=%s | saved=%s (768x1024, bg=%s)",
        image_path, p_hash[:12], target_path, bg_color,
    )
    save_debug_image(str(target_path), f"02_person_{p_hash[:12]}.png")
    log_body_continuity(str(target_path), "Processed Person Photo")
    return str(target_path)


def get_or_create_processed_photo(photo_obj) -> str:
    """Return the normalized person photo strictly matching photo_obj.photo's SHA-256 hash.

    Never reuses a stale processed_photo from a previously uploaded person image.
    """
    original_path = photo_obj.photo.path
    valid, err = validate_person_photo(original_path)
    if not valid:
        raise ValueError(err)

    person_hash = compute_file_sha256(original_path)
    expected_prefix = f"person_{person_hash[:12]}.png"

    if (
        photo_obj.processed_photo
        and os.path.exists(photo_obj.processed_photo.path)
        and Path(photo_obj.processed_photo.path).name == expected_prefix
    ):
        logger.info(
            "Reusing hash-verified person photo: %s (sha256=%s)",
            photo_obj.processed_photo.path, person_hash[:12],
        )
        return photo_obj.processed_photo.path

    # Remove stale processed photo file if it belongs to a previous upload
    if photo_obj.processed_photo:
        old_name = photo_obj.processed_photo.name
        try:
            old_path = photo_obj.processed_photo.path
            if os.path.exists(old_path) and Path(old_path).name != expected_prefix:
                os.remove(old_path)
                logger.info("Deleted stale processed person photo: %s", old_name)
        except Exception as exc:
            logger.warning("Could not delete stale processed photo %s: %s", old_name, exc)

    proc_path = preprocess_person_photo(original_path, person_hash=person_hash)
    try:
        rel = Path(proc_path).relative_to(settings.MEDIA_ROOT)
        photo_obj.processed_photo = str(rel)
        photo_obj.save(update_fields=["processed_photo"])
    except Exception as exc:
        logger.warning("Could not persist processed_photo path (%s)", exc)

    return proc_path


# ---------------------------------------------------------------------------
# Garment Preparation (Non-destructive, white background for diffusion models)
# ---------------------------------------------------------------------------

def _flatten_rgba_to_white(image_path: str) -> str:
    """Flatten transparent RGBA garment PNG onto a clean white RGB canvas for diffusion VTON."""
    with Image.open(image_path) as img:
        if img.mode != "RGBA" or img.split()[-1].getextrema()[0] >= 250:
            return image_path
        bg = Image.new("RGB", img.size, (255, 255, 255))
        bg.paste(img, mask=img.split()[-1])
        temp_dir = Path(settings.MEDIA_ROOT) / "tryon_temp"
        temp_dir.mkdir(parents=True, exist_ok=True)
        out_path = temp_dir / f"garm_rgb_{uuid.uuid4().hex[:10]}.png"
        bg.save(out_path, "PNG")
        return str(out_path)


def prepare_clean_garment(
    garment_image_path: str,
    garment_name: str,
    target_vton_group: str | None = None,
) -> str:
    """Prepare a clean RGB garment image for diffusion VTON without modifying the stored file.

    - If the stored image is an un-isolated multi-garment photo, extracts only the matching
      garment into a temporary PNG in media/tryon_temp/.
    - Flattens transparent RGBA backgrounds onto pure white (OOTDiffusion/IDM-VTON expect
      white/clean backgrounds rather than unpremultiplied black alpha).
    """
    if not garment_image_path or not os.path.exists(garment_image_path):
        logger.warning("Garment image path does not exist: %s", garment_image_path)
        return garment_image_path

    candidate_path = garment_image_path
    if target_vton_group in ("upper_body", "lower_body", "dresses"):
        temp_isolated = extract_matching_garment_image(
            garment_image_path, target_vton_group=target_vton_group
        )
        if temp_isolated:
            candidate_path = temp_isolated

    final_path = _flatten_rgba_to_white(candidate_path)
    logger.info(
        "[VTON Preprocess] item=%r | group=%s | source=%s | prepared=%s",
        garment_name, target_vton_group, garment_image_path, final_path,
    )
    return final_path


# ---------------------------------------------------------------------------
# Person Region Masking (used only for IDM-VTON secondary fallback on lower/dress)
# ---------------------------------------------------------------------------

def _detect_person_regions(base_img: Image.Image) -> dict:
    """Detect person bounds on the canvas for anatomical fallback masks."""
    canvas_w, canvas_h = base_img.size
    arr = np.array(base_img.convert("RGB"))
    bg = np.median(
        np.concatenate([arr[0, :], arr[-1, :], arr[:, 0], arr[:, -1]], axis=0), axis=0
    )
    diff = np.abs(arr.astype(int) - bg.astype(int)).sum(axis=2)
    mask = diff > 30
    rows = np.any(mask, axis=1)
    cols = np.any(mask, axis=0)
    if rows.any() and cols.any():
        row_indices = np.where(rows)[0]
        col_indices = np.where(cols)[0]
        bbox = (
            int(col_indices[0]), int(row_indices[0]),
            int(col_indices[-1]) + 1, int(row_indices[-1]) + 1,
        )
    else:
        bbox = (int(canvas_w * 0.15), int(canvas_h * 0.05), int(canvas_w * 0.85), int(canvas_h * 0.95))

    p_left, p_top, p_right, p_bottom = bbox
    p_height = p_bottom - p_top
    return {
        "person_top": p_top,
        "person_bottom": p_bottom,
        "person_left": p_left,
        "person_right": p_right,
        "person_height": p_height,
        "shoulder_y": p_top + int(p_height * 0.22),
        "waist_y": p_top + int(p_height * 0.48),
    }


def _build_person_region_mask(person_img_path: str, vton_category: str) -> tuple[str, str]:
    """Build an explicit RGBA mask layer + composite image for IDM-VTON (is_checked=False)."""
    with Image.open(person_img_path) as p_img:
        person_rgba = p_img.convert("RGBA")
        w, h = person_rgba.size

    regions = _detect_person_regions(person_rgba)
    mask_binary = np.zeros((h, w), dtype=np.uint8)

    detections: list[dict[str, Any]] = []
    try:
        detections = ClothingDetector.get_instance().detect(person_img_path)
    except Exception as exc:
        logger.debug("YOLO person mask detection unavailable (%s); using anatomical mask.", exc)

    def _collect_group_mask(target_group: str) -> np.ndarray:
        combined = np.zeros((h, w), dtype=np.uint8)
        for det in detections:
            if det.get("confidence", 0) < 0.25:
                continue
            if detector_category_to_vton_group(det.get("category")) != target_group:
                continue
            m = det.get("mask_data")
            if m is None:
                continue
            if m.shape[:2] != (h, w):
                m = cv2.resize(m.astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST)
            combined = np.maximum(combined, (m > 0).astype(np.uint8))
        return combined

    if vton_category == "lower_body":
        lower_mask = _collect_group_mask("lower_body")
        upper_mask = _collect_group_mask("upper_body")
        if lower_mask.sum() > 500:
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (35, 35))
            dilated = cv2.dilate(lower_mask * 255, kernel, iterations=1)
            if upper_mask.sum() > 0:
                dilated[upper_mask > 0] = 0
            shoe_cutoff = int(regions["person_bottom"] - regions["person_height"] * 0.05)
            dilated[shoe_cutoff:, :] = 0
            mask_binary = (dilated > 127).astype(np.uint8)
        if mask_binary.sum() < 500:
            p_w = regions["person_right"] - regions["person_left"]
            x1 = max(0, regions["person_left"] + int(p_w * 0.12))
            x2 = min(w, regions["person_right"] - int(p_w * 0.12))
            y1 = max(0, regions["waist_y"])
            y2 = min(h, int(regions["person_bottom"] - regions["person_height"] * 0.05))
            mask_binary[y1:y2, x1:x2] = 1
    else:
        dress_mask = _collect_group_mask("dresses")
        upper_mask = _collect_group_mask("upper_body")
        lower_mask = _collect_group_mask("lower_body")
        combined = np.maximum(dress_mask, np.maximum(upper_mask, lower_mask))
        if combined.sum() > 500:
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (29, 29))
            dilated = cv2.dilate(combined * 255, kernel, iterations=1)
            close_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (55, 55))
            dilated = cv2.morphologyEx(dilated, cv2.MORPH_CLOSE, close_kernel)
            head_cutoff = max(0, regions["shoulder_y"] - int(regions["person_height"] * 0.06))
            shoe_cutoff = int(regions["person_bottom"] - regions["person_height"] * 0.05)
            dilated[:head_cutoff, :] = 0
            dilated[shoe_cutoff:, :] = 0
            mask_binary = (dilated > 127).astype(np.uint8)
        if mask_binary.sum() < 500:
            p_w = regions["person_right"] - regions["person_left"]
            x1 = max(0, regions["person_left"] + int(p_w * 0.08))
            x2 = min(w, regions["person_right"] - int(p_w * 0.08))
            y1 = max(0, regions["shoulder_y"])
            y2 = min(h, int(regions["person_bottom"] - regions["person_height"] * 0.05))
            mask_binary[y1:y2, x1:x2] = 1

    temp_dir = Path(settings.MEDIA_ROOT) / "tryon_temp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    tag = uuid.uuid4().hex[:8]

    layer_arr = np.zeros((h, w, 4), dtype=np.uint8)
    layer_arr[mask_binary > 0] = [255, 255, 255, 255]
    layer_img = Image.fromarray(layer_arr, mode="RGBA")
    layer_path = temp_dir / f"mask_layer_{vton_category}_{tag}.png"
    layer_img.save(layer_path, "PNG")

    comp_img = person_rgba.copy()
    comp_img.alpha_composite(layer_img)
    comp_path = temp_dir / f"mask_comp_{vton_category}_{tag}.png"
    comp_img.save(comp_path, "PNG")
    return str(layer_path), str(comp_path)


# ---------------------------------------------------------------------------
# AI Virtual Try-On Clients (OOTDiffusion primary, IDM-VTON, Leffa)
# ---------------------------------------------------------------------------

_ootd_client: Client | None = None
_idm_client: Client | None = None
_leffa_client: Client | None = None


def _get_hf_token() -> str | None:
    token = getattr(settings, "HUGGINGFACE_TOKEN", "") or ""
    return token.strip() or None


def get_ootd_client() -> Client:
    """Get or initialize cached Gradio client for official OOTDiffusion full-body Space."""
    global _ootd_client
    if _ootd_client is None:
        logger.info("Connecting to OOTDiffusion Gradio client (levihsu/OOTDiffusion)...")
        _ootd_client = Client("levihsu/OOTDiffusion", token=_get_hf_token())
    return _ootd_client


def get_vton_client() -> Client:
    """Get or initialize cached Gradio client for IDM-VTON Space."""
    global _idm_client
    if _idm_client is None:
        logger.info("Connecting to IDM-VTON Gradio client (yisol/IDM-VTON)...")
        _idm_client = Client("yisol/IDM-VTON", token=_get_hf_token())
    return _idm_client


def get_leffa_client() -> Client:
    """Get or initialize cached Gradio client for Leffa Space."""
    global _leffa_client
    if _leffa_client is None:
        logger.info("Connecting to Leffa Gradio client (franciszzj/Leffa)...")
        _leffa_client = Client("franciszzj/Leffa", token=_get_hf_token())
    return _leffa_client


def _build_garment_description(vton_category: str, garment_name: str = "") -> str:
    clean_name = (garment_name or "").strip()
    if vton_category == "upper_body":
        return f"{clean_name}, upper body garment" if clean_name else "upper body shirt or jacket"
    if vton_category == "lower_body":
        return f"{clean_name}, lower body trousers or jeans" if clean_name else "lower body trousers or jeans"
    return f"{clean_name}, full body dress" if clean_name else "full body dress"


def _extract_gradio_image_path(item: Any) -> str:
    """Extract local filepath from various Gradio output formats (str, dict, Gallery list)."""
    if isinstance(item, list):
        if not item:
            raise ValueError("AI model returned an empty gallery.")
        item = item[0]
    if isinstance(item, dict):
        if "image" in item:
            return _extract_gradio_image_path(item["image"])
        if "path" in item and item["path"]:
            return str(item["path"])
    if isinstance(item, (str, Path)):
        return str(item)
    raise ValueError(f"Unsupported Gradio output format: {type(item).__name__}")


def _save_tryon_output(src_path: str, prefix: str = "ai_tryon") -> str:
    results_dir = Path(settings.MEDIA_ROOT) / "tryon_results"
    results_dir.mkdir(parents=True, exist_ok=True)
    final_path = results_dir / f"{prefix}_{uuid.uuid4().hex[:10]}.png"
    shutil.copy2(src_path, str(final_path))
    return str(final_path)


def call_ai_vton_api(
    person_img_path: str,
    garment_img_path: str,
    category: str,
    garment_name: str = "",
) -> tuple[str, str]:
    """Call pretrained diffusion Virtual Try-On models in priority order.

    Priority:
      1. levihsu/OOTDiffusion (/process_dc) — official full-body Dress Code model
         with built-in OpenPose, human parsing, and Upper-body / Lower-body / Dress support.
      2. yisol/IDM-VTON (/tryon) — auto-mask for upper_body, YOLO mask for lower/dresses.
      3. franciszzj/Leffa (/leffa_predict_vt) — native Dress Code / VITON-HD fallback.

    Returns (output_image_path, engine_name).
    Raises TryOnInferenceError if ALL AI diffusion backends fail (never returns pasted fallback).
    """
    global _ootd_client, _idm_client, _leffa_client

    vton_category = _normalize_vton_category(category)
    if vton_category is None:
        raise GarmentValidationError(
            f'Category "{category}" is not supported for AI Virtual Try-On.'
        )

    ootd_cat = OOTD_CATEGORY_MAP[vton_category]
    garment_des = _build_garment_description(vton_category, garment_name)
    person_sha = compute_file_sha256(person_img_path)[:12]
    garm_sha = compute_file_sha256(garment_img_path)[:12]
    attempts: list[dict[str, str]] = []

    save_debug_image(person_img_path, f"03_input_person_{person_sha}.png")
    save_debug_image(garment_img_path, f"04_input_garment_{garm_sha}.png")

    # ── 0. Primary (Zero Quota): Local GPU CatVTON (mix-48k-1024, fp16) ──────
    try:
        from virtual_tryon.catvton_local import is_local_catvton_available, run_local_catvton

        cuda_ok, cuda_info = is_local_catvton_available()
        if cuda_ok:
            logger.info(
                "[VTON Model Input] engine=CatVTON-Local | device=%s | category=%s | "
                "person=%s (sha256=%s) | garment=%s (sha256=%s)",
                cuda_info, vton_category, person_img_path, person_sha, garment_img_path, garm_sha,
            )
            final_path = run_local_catvton(
                person_img_path=person_img_path,
                garment_img_path=garment_img_path,
                vton_category=vton_category,
            )
            logger.info(
                "[VTON Model Output] engine=CatVTON-Local | category=%s | output=%s",
                vton_category, final_path,
            )
            return final_path, "catvton_local"
        logger.info("Local CatVTON skipped: %s", cuda_info)
    except Exception as exc:
        err_msg = str(exc)
        logger.warning("Local CatVTON failed for %s: %s", vton_category, err_msg)
        attempts.append({"engine": "catvton_local", "error": err_msg})

    # ── 1. Fallback: Official OOTDiffusion Full-Body (/process_dc) ───────────
    try:
        logger.info(
            "[VTON Model Input] engine=OOTDiffusion-DC | category=%s | person=%s (sha256=%s) | garment=%s (sha256=%s)",
            ootd_cat, person_img_path, person_sha, garment_img_path, garm_sha,
        )
        ootd = get_ootd_client()
        result = ootd.predict(
            vton_img=handle_file(person_img_path),
            garm_img=handle_file(garment_img_path),
            category=ootd_cat,
            n_samples=1,
            n_steps=20,
            image_scale=2.0,
            seed=42,
            api_name="/process_dc",
        )
        raw_out = _extract_gradio_image_path(result)
        final_path = _save_tryon_output(raw_out, prefix="ootd_tryon")
        logger.info(
            "[VTON Model Output] engine=OOTDiffusion-DC | category=%s | output=%s",
            ootd_cat, final_path,
        )
        return final_path, "ootdiffusion_dc"
    except Exception as exc:
        err_msg = str(exc)
        logger.warning("OOTDiffusion-DC failed for %s: %s", vton_category, err_msg)
        attempts.append({"engine": "levihsu/OOTDiffusion", "error": err_msg})
        _ootd_client = None

    # ── 2. Secondary AI Fallback: yisol/IDM-VTON (/tryon) ────────────────────
    try:
        use_auto_mask = vton_category == "upper_body"
        if use_auto_mask:
            person_dict = {
                "background": handle_file(person_img_path),
                "layers": [],
                "composite": None,
            }
            mask_info = "auto_upper_body"
        else:
            layer_path, comp_path = _build_person_region_mask(person_img_path, vton_category)
            person_dict = {
                "background": handle_file(person_img_path),
                "layers": [handle_file(layer_path)],
                "composite": handle_file(comp_path),
            }
            mask_info = f"explicit_region_mask:{Path(layer_path).name}"

        logger.info(
            "[VTON Model Input] engine=IDM-VTON | vton_category=%s | is_checked=%s | mask=%s | "
            "person=%s (sha256=%s) | garment=%s (sha256=%s) | garment_des=%r",
            vton_category, use_auto_mask, mask_info,
            person_img_path, person_sha, garment_img_path, garm_sha, garment_des,
        )
        idm = get_vton_client()
        result = idm.predict(
            dict=person_dict,
            garm_img=handle_file(garment_img_path),
            garment_des=garment_des,
            is_checked=use_auto_mask,
            is_checked_crop=False,
            denoise_steps=30,
            seed=42,
            api_name="/tryon",
        )
        raw_out = _extract_gradio_image_path(result[0] if isinstance(result, (tuple, list)) else result)
        final_path = _save_tryon_output(raw_out, prefix="idm_tryon")
        logger.info(
            "[VTON Model Output] engine=IDM-VTON | vton_category=%s | output=%s",
            vton_category, final_path,
        )
        return final_path, "idm_vton"
    except Exception as exc:
        err_msg = str(exc)
        logger.warning("IDM-VTON failed for %s: %s", vton_category, err_msg)
        attempts.append({"engine": "yisol/IDM-VTON", "error": err_msg})
        _idm_client = None

    # ── 3. Tertiary AI Fallback: franciszzj/Leffa (/leffa_predict_vt) ────────
    try:
        vt_model_type = "viton_hd" if vton_category == "upper_body" else "dress_code"
        logger.info(
            "[VTON Model Input] engine=Leffa | vt_model_type=%s | vt_garment_type=%s | "
            "person=%s (sha256=%s) | garment=%s (sha256=%s)",
            vt_model_type, vton_category,
            person_img_path, person_sha, garment_img_path, garm_sha,
        )
        leffa = get_leffa_client()
        result = leffa.predict(
            src_image_path=handle_file(person_img_path),
            ref_image_path=handle_file(garment_img_path),
            ref_acceleration=False,
            step=30,
            scale=2.5,
            seed=42,
            vt_model_type=vt_model_type,
            vt_garment_type=vton_category,
            vt_repaint=False,
            api_name="/leffa_predict_vt",
        )
        raw_out = _extract_gradio_image_path(result[0] if isinstance(result, (tuple, list)) else result)
        final_path = _save_tryon_output(raw_out, prefix="leffa_tryon")
        logger.info(
            "[VTON Model Output] engine=Leffa | vton_category=%s | output=%s",
            vton_category, final_path,
        )
        return final_path, "leffa"
    except Exception as exc:
        err_msg = str(exc)
        logger.error("Leffa fallback failed for %s: %s", vton_category, err_msg)
        attempts.append({"engine": "franciszzj/Leffa", "error": err_msg})
        _leffa_client = None

    # All real AI VTON models failed — NEVER silently paste a floating garment!
    is_quota = any("quota" in a["error"].lower() or "limit" in a["error"].lower() for a in attempts)
    if is_quota:
        user_msg = (
            f"AI Virtual Try-On could not process '{garment_name or 'garment'}' because "
            "the Hugging Face ZeroGPU quota is currently exhausted. "
            "Configure a valid HUGGINGFACE_TOKEN in backend/.env or try again after quota resets."
        )
    else:
        user_msg = (
            f"AI Virtual Try-On could not process '{garment_name or 'garment'}' because "
            "all pretrained AI try-on services (OOTDiffusion, IDM-VTON, Leffa) are currently unavailable. "
            "Please try again shortly."
        )
    raise TryOnInferenceError(user_msg, attempts=attempts)


# ---------------------------------------------------------------------------
# Main Pipeline Entrypoint
# ---------------------------------------------------------------------------

def _sort_garments_for_layering(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Order garments anatomically: lower -> overall -> upper (inner) -> upper (outerwear)."""
    def _sort_key(item: dict[str, Any]) -> tuple[int, int]:
        ct = item.get("cloth_type", "")
        base_rank = CLOTH_TYPE_ORDER.index(ct) if ct in CLOTH_TYPE_ORDER else 99
        outer_rank = 1 if item.get("is_outerwear") else 0
        return (base_rank, outer_rank)

    return sorted(items, key=_sort_key)


def run_virtual_tryon(photo_obj, garment_items: list[dict]) -> tuple[str, list[dict[str, Any]]]:
    """Run AI-only Virtual Try-On pipeline with hash verification and sequential layering.

    Never returns a pasted 2D overlay fallback. Raises TryOnInferenceError if AI fails.
    """
    base_person = get_or_create_processed_photo(photo_obj)
    is_single_item = len(garment_items) == 1

    processable: list[dict[str, Any]] = []
    skipped_summary: list[dict[str, Any]] = []

    for item in garment_items:
        img_path = item.get("image_path", "")
        if not img_path or not os.path.exists(img_path):
            logger.warning("Skipping garment %r — image path missing: %s", item.get("name"), img_path)
            if is_single_item:
                raise GarmentValidationError(f'Image file for "{item.get("name", "garment")}" is missing.')
            skipped_summary.append({
                "name": item.get("name", "garment"),
                "category": item.get("category"),
                "cloth_type": None,
                "vton_category": None,
                "status": "skipped",
                "reason": "missing_image",
            })
            continue

        try:
            validated = validate_and_resolve_garment(item)
        except GarmentValidationError as exc:
            if is_single_item:
                raise
            cat_ct = map_category_to_cloth_type((item.get("category") or "").strip().lower())
            if cat_ct is None:
                logger.info("Skipping unsupported outfit accessory %r: %s", item.get("name"), exc)
                skipped_summary.append({
                    "name": item.get("name", "garment"),
                    "category": item.get("category"),
                    "cloth_type": None,
                    "vton_category": None,
                    "status": "skipped",
                    "reason": str(exc),
                })
                continue
            raise

        clean_p = prepare_clean_garment(
            img_path,
            validated.get("name", "garment"),
            target_vton_group=validated["vton_category"],
        )
        processable.append({**validated, "clean_path": clean_p})

    if not processable:
        raise GarmentValidationError(
            "None of the selected items are valid clothing garments with images for Virtual Try-On."
        )

    ordered_items = _sort_garments_for_layering(processable)
    current_person_path = base_person
    applied_summary: list[dict[str, Any]] = []

    logger.info(
        "[VTON Pipeline] model_version=%s | starting sequential AI try-on for %d item(s): %s",
        MODEL_VERSION,
        len(ordered_items),
        [(i.get("name"), i["vton_category"]) for i in ordered_items],
    )

    for idx, item in enumerate(ordered_items, start=1):
        vton_cat = item["vton_category"]
        garm_name = item.get("name", "garment")
        garm_img = item["clean_path"]

        next_person_path, step_engine = call_ai_vton_api(
            current_person_path,
            garm_img,
            vton_cat,
            garment_name=garm_name,
        )

        logger.info(
            "[VTON Pipeline] Step %d/%d complete | item=%r | vton_category=%s | engine=%s | %s -> %s",
            idx, len(ordered_items), garm_name, vton_cat, step_engine, current_person_path, next_person_path,
        )
        current_person_path = next_person_path
        applied_summary.append({
            "name": garm_name,
            "category": item.get("category"),
            "cloth_type": item["cloth_type"],
            "vton_category": vton_cat,
            "detected_categories": item.get("detected_categories", []),
            "engine": step_engine,
            "model_version": MODEL_VERSION,
            "status": "applied",
        })

    return str(current_person_path), applied_summary + skipped_summary
