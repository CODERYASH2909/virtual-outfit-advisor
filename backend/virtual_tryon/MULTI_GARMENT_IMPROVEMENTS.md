# Virtual Try-On Multi-Garment Accuracy Improvements

## Problem Statement

The original Virtual Try-On pipeline experienced accuracy issues when processing combined outfits (e.g., top + bottom together):

1. **Shirt distortion**: When processing upper_body after lower_body, aggressive masking created artificial boundaries
2. **Overlap issues**: Dilated "protection zones" (35x35 kernel) prevented proper garment blending
3. **Visibility problems**: Sequential processing with conflicting masks caused garments to appear cut off or distorted

## Root Cause

The masking logic in `catvton_local.py` was designed for single-garment try-on but applied the same aggressive protection strategy to multi-garment outfits:

```python
# OLD: Aggressive 35x35 kernel protection for previously applied garments
lower_protect = cv2.dilate(lower_m * 255, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (35, 35)), iterations=1)
dil[lower_protect > 127] = 0
```

This created **artificial gaps** between garments that prevented:
- Natural overlap (e.g., shirt tucked into pants)
- Smooth color/texture transitions
- Anatomically correct layering

## Solution: Adaptive Multi-Garment Masking

### Key Changes

#### 1. **Multi-Garment Detection**
```python
# Detect if this is part of a multi-garment outfit
has_upper = upper_m.sum() > 500
has_lower = lower_m.sum() > 500
is_multi_garment = has_upper and has_lower and vton_category in ("upper_body", "lower_body")
```

#### 2. **Reduced Dilation**
- Single-garment: 15x15 kernel (was 25-29x29)
- Multi-garment: 15x15 kernel with **minimal erosion** (9x9) on other garment's core region

#### 3. **Adaptive Protection Strategy**

**For upper_body in multi-garment:**
```python
# Only protect the CORE of lower garment, allow boundary overlap
lower_core = cv2.erode(lower_m * 255, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)), iterations=1)
dil[lower_core > 127] = 0
```

**For lower_body in multi-garment:**
```python
# Only protect the CORE of upper garment, allow natural tucking
upper_core = cv2.erode(upper_m * 255, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)), iterations=1)
dil[upper_core > 127] = 0
```

#### 4. **Improved Blending**
- Reduced Gaussian blur radius from 6 to 4 pixels
- Sharper garment boundaries while maintaining smooth transitions

### Benefits

1. **Natural garment overlap**: Shirts can tuck into pants without artificial gaps
2. **Preserved garment details**: Less aggressive masking preserves original garment shape, color, and texture
3. **Better generalization**: Works consistently across different poses and garment types
4. **No hardcoded fixes**: Adaptive logic based on detected garments, not image-specific rules

## Technical Details

### Mask Generation Flow

```
1. YOLO segmentation detects all garments on person
2. Detect if multi-garment scenario (both upper and lower present)
3. Build target garment mask:
   - Moderate dilation (15x15) to cover edges
   - If multi-garment: minimal erosion (9x9) on other garment's core
   - Protect head/face and shoes with anatomical cutoffs
4. CatVTON inpaints within mask region
5. Feathered blend (radius=4) composites result with original
```

### Garment Processing Order

Garments are processed in anatomical order (bottom → top):
1. **Lower body** (pants, jeans, skirts)
2. **Overall/Dress** (one-piece garments)
3. **Upper body** (shirts, tops - inner layer)
4. **Outerwear** (jackets, coats - outer layer)

This ensures proper layering where outer garments can overlap inner ones naturally.

## Testing

Comprehensive test suite in `test_multi_garment.py` validates:

1. **Single-garment masking**: Works without unnecessary protection zones
2. **Multi-garment masking**: Allows natural overlap between garments
3. **Sequential processing**: Maintains quality without artifacts
4. **Blending accuracy**: Preserves unmasked regions (face, hands, background)

Run tests:
```bash
python manage.py test virtual_tryon.test_multi_garment
```

## GPU Optimization

The improvements maintain compatibility with RTX 3050 6GB:

- **Resolution**: 576x768 for ≤6GB VRAM, 768x1024 for ≥8GB VRAM
- **Precision**: FP16 for memory efficiency
- **No model retraining required**: Uses existing CatVTON weights with improved preprocessing

## Migration Notes

### For Developers

The changes are **backward compatible**. Existing code continues to work without modification:

```python
# Single garment - no change needed
result_path = run_virtual_tryon(photo_obj, [{"name": "Shirt", "category": "top", "image_path": path}])

# Multi-garment - automatically uses improved masking
result_path = run_virtual_tryon(photo_obj, [
    {"name": "Shirt", "category": "top", "image_path": top_path},
    {"name": "Jeans", "category": "bottom", "image_path": bottom_path},
])
```

### Model Version

Bump `MODEL_VERSION` in `services.py` if you want to invalidate existing cache:

```python
MODEL_VERSION = "catvton-local-mix-v2"  # Was: "catvton-local-mix-v1"
```

## Future Enhancements

While not required for this fix, potential improvements include:

1. **Pose-aware masking**: Use OpenPose keypoints to adapt masks to body position
2. **Semantic segmentation**: Replace YOLO with higher-resolution parsing (e.g., Graphonomy)
3. **Multi-garment joint inference**: Train model to handle top+bottom simultaneously
4. **Texture preservation loss**: Add perceptual loss to maintain garment patterns

These would require model fine-tuning and are beyond the scope of this preprocessing-level fix.

## References

- **CatVTON Paper**: "CatVTON: Conditional Auto-Encoder for Virtual Try-On" (Zheng et al., 2023)
- **YOLOv8 Segmentation**: Ultralytics YOLOv8 instance segmentation
- **DeepFashion2 Dataset**: Used for training the YOLO clothing detector