"""Garment Isolation & Preprocessing Engine for Digital Wardrobe.

Isolates clothing items from user-uploaded images containing human models or complex backgrounds.
Produces a clean garment-only image on a transparent background for Virtual Try-On, preserving
all original garment colors, shapes, patterns, sleeves, hoods, collars, buttons, and hems.

Pipeline:
    1. Run YOLO segmentation → pixel-accurate mask at original resolution
    2. Light mask cleanup (fill tiny holes, remove tiny blobs)
    3. Apply mask to original image → RGBA with transparent background
    4. Validate mask integrity (not fragmented, covers reasonable area)
    5. Crop to garment bounding box with padding → save clean transparent PNG
"""

from __future__ import annotations

import os
import logging
import uuid
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageOps
from django.conf import settings

from .detector import ClothingDetector

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Category mapping: detector canonical label → WardrobeItem.CATEGORY_CHOICES
# ---------------------------------------------------------------------------
DETECTOR_CATEGORY_TO_WARDROBE_CATEGORY: dict[str, str] = {
    # Tops
    "Shirt": "top",
    "T-Shirt": "top",
    "Hoodie": "top",
    "Sweater": "top",
    # Outerwear (treated as separate category)
    "Jacket": "outerwear",
    "Blazer": "outerwear",
    # Bottoms
    "Jeans": "bottom",
    "Pants": "bottom",
    "Shorts": "bottom",
    # Skirt
    "Skirt": "bottom",
    # Full body
    "Dress": "dress",
    "Jumpsuit": "dress",
    # Footwear
    "Shoes": "footwear",
    "Sneakers": "footwear",
    "Sandals": "footwear",
    # Headwear
    "Cap": "headwear",
    "Hat": "headwear",
    # Accessories
    "Belt": "accessory",
    "Bag": "bag",
}

# Categories grouped by body region / VTON role
TOP_CATEGORIES = {"Shirt", "T-Shirt", "Hoodie", "Sweater"}
BOTTOM_CATEGORIES = {"Jeans", "Pants", "Shorts", "Skirt"}
DRESS_CATEGORIES = {"Dress", "Jumpsuit"}
OUTERWEAR_CATEGORIES = {"Jacket", "Blazer"}

WARDROBE_CATEGORY_TO_VTON_GROUP: dict[str, str] = {
    "top": "upper_body",
    "outerwear": "upper_body",
    "bottom": "lower_body",
    "dress": "dresses",
}


def detector_category_to_vton_group(category: str | None) -> str | None:
    """Map a detector canonical category (e.g. 'Pants', 'Shirt', 'Dress') to VTON group."""
    if not category:
        return None
    if category in TOP_CATEGORIES or category in OUTERWEAR_CATEGORIES:
        return "upper_body"
    if category in BOTTOM_CATEGORIES:
        return "lower_body"
    if category in DRESS_CATEGORIES:
        return "dresses"
    return None


def _cleanup_mask(mask: np.ndarray, min_blob_ratio: float = 0.01) -> np.ndarray:
    """Light mask cleanup: fill small holes and remove tiny disconnected blobs.

    Args:
        mask: Binary mask (uint8, 0 or 1).
        min_blob_ratio: Blobs smaller than this fraction of the largest blob are removed.

    Returns:
        Cleaned binary mask (uint8, 0 or 1).
    """
    if mask.sum() == 0:
        return mask

    # 1. Morphological close to fill tiny aliasing gaps (3×3 kernel, 1 iteration)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    closed = cv2.morphologyEx(mask * 255, cv2.MORPH_CLOSE, kernel, iterations=1)

    # 2. Fill small interior holes using flood-fill approach
    # Invert, find external contours (these are holes), fill small ones
    filled = closed.copy()
    contours_holes, _ = cv2.findContours(
        255 - filled, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
    )
    total_mask_area = float(np.count_nonzero(filled))
    if total_mask_area > 0:
        for cnt in contours_holes:
            hole_area = cv2.contourArea(cnt)
            if hole_area < total_mask_area * 0.05:  # fill holes < 5% of mask
                cv2.drawContours(filled, [cnt], -1, 255, cv2.FILLED)

    # 3. Remove tiny disconnected blobs
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(filled, connectivity=8)
    if num_labels <= 1:
        return (filled > 127).astype(np.uint8)

    # Find the largest component (excluding background label 0)
    areas = stats[1:, cv2.CC_STAT_AREA]
    max_area = areas.max()
    threshold_area = max_area * min_blob_ratio

    clean = np.zeros_like(filled)
    for label_id in range(1, num_labels):
        if stats[label_id, cv2.CC_STAT_AREA] >= threshold_area:
            clean[labels == label_id] = 255

    result = (clean > 127).astype(np.uint8)
    logger.debug(
        "Mask cleanup: %d components found, %d kept (threshold=%d px)",
        num_labels - 1,
        np.count_nonzero(np.unique(labels[clean > 127])),
        int(threshold_area),
    )
    return result


def _validate_mask(
    mask: np.ndarray,
    bbox: list[float],
    category: str,
    min_coverage: float = 0.15,
    max_components: int = 5,
) -> tuple[bool, str]:
    """Validate that the segmentation mask is not fragmented or too small.

    Args:
        mask: Binary mask (uint8, 0 or 1).
        bbox: [x1, y1, x2, y2] bounding box from YOLO.
        category: Detected canonical category name.
        min_coverage: Minimum fraction of bbox area that mask must cover.
        max_components: Maximum allowed connected components.

    Returns:
        (is_valid, reason_if_invalid)
    """
    mask_pixels = int(mask.sum())
    if mask_pixels < 500:
        return False, f"Segmentation mask too small ({mask_pixels} pixels)"

    # Check coverage relative to bounding box
    x1, y1, x2, y2 = bbox
    bbox_area = (x2 - x1) * (y2 - y1)
    if bbox_area > 0:
        coverage = mask_pixels / bbox_area
        if coverage < min_coverage:
            return False, (
                f"Garment mask covers only {coverage:.1%} of the detection bounding box "
                f"(minimum {min_coverage:.0%} required). The garment may be fragmented."
            )
        logger.info("  Mask coverage: %.1f%% of bbox area", coverage * 100)

    # Check connected components
    mask_255 = (mask * 255).astype(np.uint8)
    num_labels, _, _, _ = cv2.connectedComponentsWithStats(mask_255, connectivity=8)
    num_components = num_labels - 1  # exclude background
    if num_components > max_components:
        return False, (
            f"Garment mask is severely fragmented ({num_components} disconnected pieces). "
            f"Please upload a clearer image."
        )
    logger.info("  Mask components: %d (max allowed: %d)", num_components, max_components)

    return True, ""


def _select_primary_detection(
    valid_detections: list[dict[str, Any]],
    expected_category: str | None = None,
) -> dict[str, Any]:
    """Choose the primary garment detection, respecting expected_category when present."""
    expected_group = WARDROBE_CATEGORY_TO_VTON_GROUP.get((expected_category or "").strip().lower())
    if expected_group:
        matching = [
            d for d in valid_detections
            if detector_category_to_vton_group(d.get("category")) == expected_group
        ]
        if matching:
            chosen = max(matching, key=lambda x: x["confidence"])
            logger.info(
                "Selected detection matching expected_category=%r (%s): raw_label=%r conf=%.4f",
                expected_category, expected_group, chosen.get("raw_label"), chosen["confidence"],
            )
            return chosen

    return max(valid_detections, key=lambda x: x["confidence"])


def _apply_mask_and_crop(
    image_path: str,
    mask_data: np.ndarray,
) -> tuple[bool, str, Image.Image | None]:
    """Apply a YOLO binary mask to an image and crop cleanly to the garment bbox."""
    try:
        with Image.open(image_path) as orig_img:
            img = ImageOps.exif_transpose(orig_img).convert("RGBA")
            orig_w, orig_h = img.size
            img_array = np.array(img)
    except Exception as exc:
        logger.error("Failed to open image %s: %s", image_path, exc)
        return False, "Could not process the uploaded image. Please ensure it is a valid image file.", None

    mask_h, mask_w = mask_data.shape[:2]
    if (mask_h, mask_w) != (orig_h, orig_w):
        logger.info(
            "Resizing mask from %dx%d to %dx%d to match image",
            mask_w, mask_h, orig_w, orig_h,
        )
        mask_data = cv2.resize(
            mask_data.astype(np.uint8), (orig_w, orig_h),
            interpolation=cv2.INTER_NEAREST,
        )

    clean_mask = _cleanup_mask(mask_data, min_blob_ratio=0.01)
    logger.info(
        "Mask after cleanup: %d garment pixels (was %d)",
        int(clean_mask.sum()), int(mask_data.sum()),
    )

    result_array = img_array.copy()
    result_array[:, :, 3] = clean_mask * 255
    result_img = Image.fromarray(result_array, mode="RGBA")

    alpha_channel = result_img.split()[-1]
    bbox = alpha_channel.getbbox()
    if not bbox:
        return (
            False,
            "Could not isolate the garment — the resulting image was empty. "
            "Please try a different photo.",
            None,
        )

    pad = 10
    final_crop_box = (
        max(0, bbox[0] - pad),
        max(0, bbox[1] - pad),
        min(orig_w, bbox[2] + pad),
        min(orig_h, bbox[3] + pad),
    )
    final_garment = result_img.crop(final_crop_box)
    crop_w = final_crop_box[2] - final_crop_box[0]
    crop_h = final_crop_box[3] - final_crop_box[1]
    logger.info(
        "Final garment crop: %dx%d (from bbox [%d,%d,%d,%d] + %dpx padding)",
        crop_w, crop_h, bbox[0], bbox[1], bbox[2], bbox[3], pad,
    )

    final_alpha = np.array(final_garment.split()[-1])
    solid_pixels = np.count_nonzero(final_alpha > 0)
    if solid_pixels < 1000:
        return (
            False,
            "The isolated garment is too small or incomplete. "
            "Please upload a clearer, larger image of the clothing item.",
            None,
        )

    return True, "ok", final_garment


def isolate_garment(
    image_input: str | Path | Any,
    expected_category: str | None = None,
    item_name: str | None = None,
) -> tuple[bool, str, str | None, str | None]:
    """Isolate garment from uploaded image, removing person body & background.

    Uses YOLO segmentation mask as the primary garment boundary. When multiple
    garments appear in a photo, prefers detections matching expected_category.

    Args:
        image_input: Path to uploaded image file.
        expected_category: Optional user-selected wardrobe category hint.
        item_name: Optional item name for diagnostic logging.

    Returns:
        tuple of (success, message, clean_image_path, detected_wardrobe_category)
    """
    image_path = str(image_input)
    if not os.path.exists(image_path):
        return (
            False,
            "Could not process the uploaded image. File does not exist.",
            None,
            None,
        )

    # ── 1. Run YOLO clothing detector ────────────────────────────────
    detector = ClothingDetector.get_instance()
    try:
        detections = detector.detect(image_path)
    except Exception as exc:
        logger.warning("YOLO detection failed on %s: %s", image_path, exc)
        return (
            False,
            "Clothing detection failed. Please try again with a different image.",
            None,
            None,
        )

    # Filter by minimum confidence
    min_confidence = 0.30
    valid_detections = [d for d in detections if d.get("confidence", 0) >= min_confidence]

    if not valid_detections:
        logger.warning(
            "No clothing detected with confidence >= %.2f in %s (raw detections: %d)",
            min_confidence, image_path, len(detections),
        )
        return (
            False,
            "Could not detect any clothing item in the uploaded photo. "
            "Please upload a clear image of a single garment.",
            None,
            None,
        )

    # Pick the best matching detection (respecting expected_category when multi-garment)
    primary_det = _select_primary_detection(valid_detections, expected_category=expected_category)
    detected_category = primary_det["category"]
    raw_label = primary_det.get("raw_label", "unknown")
    confidence = primary_det["confidence"]
    wardrobe_category = DETECTOR_CATEGORY_TO_WARDROBE_CATEGORY.get(detected_category)

    logger.info(
        "Primary detection for %r (expected=%r): raw_label=%r → category=%s → wardrobe=%s (conf=%.4f)",
        item_name or os.path.basename(image_path),
        expected_category,
        raw_label,
        detected_category,
        wardrobe_category,
        confidence,
    )

    # ── 2. Verify we have a segmentation mask ────────────────────────
    mask_data = primary_det.get("mask_data")
    if mask_data is None:
        logger.warning("No segmentation mask available for detection in %s", image_path)
        return (
            False,
            "The clothing detection model could not produce a segmentation mask. "
            "Please try a different image.",
            None,
            wardrobe_category,
        )

    # ── 3. Validate mask integrity before cropping ───────────────────
    with Image.open(image_path) as orig_img:
        orig_w, orig_h = ImageOps.exif_transpose(orig_img).size
    mask_h, mask_w = mask_data.shape[:2]
    resized_mask = (
        cv2.resize(mask_data.astype(np.uint8), (orig_w, orig_h), interpolation=cv2.INTER_NEAREST)
        if (mask_h, mask_w) != (orig_h, orig_w)
        else mask_data
    )
    clean_mask = _cleanup_mask(resized_mask, min_blob_ratio=0.01)
    is_valid, reason = _validate_mask(
        clean_mask, primary_det["bounding_box"], detected_category,
    )
    if not is_valid:
        logger.warning("Mask validation failed for %s: %s", image_path, reason)
        return (False, reason, None, wardrobe_category)

    # ── 4. Apply mask & crop ─────────────────────────────────────────
    ok, msg, final_garment = _apply_mask_and_crop(image_path, clean_mask)
    if not ok or final_garment is None:
        return (False, msg, None, wardrobe_category)

    # ── 5. Save clean transparent PNG ────────────────────────────────
    clean_dir = Path(settings.MEDIA_ROOT) / "wardrobe" / "clean"
    clean_dir.mkdir(parents=True, exist_ok=True)
    filename = f"garment_clean_{uuid.uuid4().hex[:12]}.png"
    target_path = clean_dir / filename

    final_garment.save(target_path, "PNG")
    rel_path = f"wardrobe/clean/{filename}"

    logger.info(
        "✓ Garment isolated successfully: path=%s, category=%s→%s, confidence=%.4f, raw_label=%r",
        rel_path, detected_category, wardrobe_category, confidence, raw_label,
    )

    return True, "Garment successfully isolated.", rel_path, wardrobe_category


def extract_matching_garment_image(
    image_path: str,
    target_vton_group: str,
    output_dir: Path | str | None = None,
) -> str | None:
    """Extract only the garment matching target_vton_group into a temporary PNG.

    Used when a stored wardrobe image is an un-isolated photo containing multiple
    garments (e.g. model wearing both a t-shirt and jeans). Never modifies the
    original stored file. Returns the temp file path, or None if not needed/unavailable.
    """
    if not image_path or not os.path.exists(image_path):
        return None

    detector = ClothingDetector.get_instance()
    try:
        detections = detector.detect(image_path)
    except Exception as exc:
        logger.debug("Temporary garment extraction skipped (%s)", exc)
        return None

    matching = [
        d for d in detections
        if d.get("confidence", 0) >= 0.30
        and detector_category_to_vton_group(d.get("category")) == target_vton_group
        and d.get("mask_data") is not None
    ]
    if not matching:
        return None

    conflicting = [
        d for d in detections
        if d.get("confidence", 0) >= 0.30
        and detector_category_to_vton_group(d.get("category")) not in (None, target_vton_group)
    ]

    # If image already has transparent background and the strongest detection matches target_vton_group,
    # it is already cleanly isolated — no need to re-crop.
    with Image.open(image_path) as img:
        has_transparency = (
            img.mode == "RGBA" and img.split()[-1].getextrema()[0] < 250
        )
    valid_all = [d for d in detections if d.get("confidence", 0) >= 0.30]
    top_overall = max(valid_all, key=lambda x: x["confidence"]) if valid_all else None
    top_matches = top_overall is not None and detector_category_to_vton_group(top_overall.get("category")) == target_vton_group
    if has_transparency and (not conflicting or top_matches):
        return None

    best = max(matching, key=lambda x: x["confidence"])
    ok, _msg, cropped = _apply_mask_and_crop(image_path, best["mask_data"])
    if not ok or cropped is None:
        return None

    target_dir = Path(output_dir) if output_dir else (Path(settings.MEDIA_ROOT) / "tryon_temp")
    target_dir.mkdir(parents=True, exist_ok=True)
    temp_path = target_dir / f"vton_garm_{uuid.uuid4().hex[:10]}.png"
    cropped.save(temp_path, "PNG")
    logger.info(
        "Isolated %s garment (%s, conf=%.4f) into temp VTON image: %s",
        target_vton_group, best.get("raw_label"), best["confidence"], temp_path,
    )
    return str(temp_path)
