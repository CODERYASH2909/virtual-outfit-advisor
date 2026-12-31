# Visual Comparison Guide: Before vs After Multi-Garment Fix

## How to Test the Improvements

### Option 1: Automated Tests (Recommended First)

Run the unit tests to verify masking logic:

```bash
cd voa/backend
python manage.py test virtual_tryon.test_multi_garment -v 2
```

Expected output:
```
test_upper_body_mask_single_garment ... ok
test_upper_body_mask_multi_garment ... ok
test_lower_body_mask_multi_garment ... ok
test_dress_mask_combines_all_regions ... ok
test_blend_preserves_unmasked_regions ... ok
test_garment_ordering_lower_then_upper ... ok
```

### Option 2: Manual Testing with Real Images

#### Prerequisites
- A full-body person photo (JPG/PNG, 200x200 minimum)
- At least one garment image (PNG with transparent background preferred)
- CUDA GPU available

#### Running the Test

```bash
cd voa/backend
python virtual_tryon/test_manual.py \
  --person path/to/person.jpg \
  --top path/to/shirt.png \
  --bottom path/to/jeans.png
```

This will generate:
- `media/tryon_results/test_Top_Only.png`
- `media/tryon_results/test_Bottom_Only.png`
- `media/tryon_results/test_Combined_Top_and_Bottom.png`

### Option 3: Web Interface Testing

1. **Upload person photo** via the app
2. **Add garments** to wardrobe (top and bottom)
3. **Create outfit** with both items
4. **Generate try-on** and compare results

## What to Look For

### ✅ Good Signs (Improvements Working)

#### Single Garment Try-On
- Garment fits naturally on body
- No artificial boundaries or cut-offs
- Colors and textures preserved
- Smooth blending at edges

#### Combined Outfit (Top + Bottom)
- **No distortion** in shirt where it meets pants
- **Natural overlap** where shirt tucks into pants
- **Smooth transitions** between garments
- **No gaps** or artificial boundaries
- Both garments maintain their original shape and design

#### Debug Masks (if available)
Check `media/tryon_debug/` for:
- `catvton_mask_upper_body.png` - should show upper body region
- `catvton_mask_lower_body.png` - should show lower body region
- Masks should have soft edges, not hard boundaries

### ❌ Bad Signs (Issues Persist)

- Shirt appears stretched or distorted at waist
- Visible gap between shirt and pants
- Garment colors bleed into wrong areas
- Sharp, unnatural boundaries between garments
- Garment details (patterns, logos) are blurred or lost

## Side-by-Side Comparison Method

### Step 1: Capture Before State
If you have old results or can temporarily revert:

```bash
# Save current results
mkdir before_results
cp media/tryon_results/*.png before_results/

# Revert to old code temporarily
git stash
python virtual_tryon/test_manual.py --person ... --top ... --bottom ...

# Save as "before"
mkdir before_results
cp media/tryon_results/*.png before_results/
```

### Step 2: Test After State
```bash
# Restore new code
git stash pop

# Run tests again
python virtual_tryon/test_manual.py --person ... --top ... --bottom ...

# Save as "after"
mkdir after_results
cp media/tryon_results/*.png after_results/
```

### Step 3: Visual Comparison
Use any image viewer to compare:
- `before_results/test_Combined_Top_and_Bottom.png`
- `after_results/test_Combined_Top_and_Bottom.png`

Look specifically at:
1. **Waist area**: Where shirt meets pants
2. **Shoulder area**: Where shirt sleeves meet arms
3. **Hem area**: Where pants meet shoes
4. **Overall garment shape**: Should look natural, not cut off

## Debug Mode

To see the actual masks being used:

```python
# In Django shell or Python console
from virtual_tryon.catvton_local import _build_body_mask_pil
from PIL import Image

# Load person image
person = Image.open("path/to/person.jpg")

# Generate mask
mask = _build_body_mask_pil(person, "upper_body")
mask.save("debug_upper_mask.png")

mask = _build_body_mask_pil(person, "lower_body")
mask.save("debug_lower_mask.png")
```

Inspect the masks to verify:
- Upper mask covers torso but not pants core
- Lower mask covers legs but not shirt core
- Both have soft, feathered edges
- No large black holes or artificial gaps

## Performance Comparison

### Memory Usage
Check GPU memory during inference:

```bash
# Watch GPU memory in another terminal
watch -n 1 nvidia-smi
```

Expected: Same memory usage as before (no increase)

### Speed
Time the inference:

```bash
time python virtual_tryon/test_manual.py --person ... --top ... --bottom ...
```

Expected: Same speed as before (±5%)

## Common Issues and Solutions

### Issue: "CUDA out of memory"
**Solution**: Reduce resolution via environment variable:
```bash
export CATVTON_WIDTH=512
export CATVTON_HEIGHT=683
python virtual_tryon/test_manual.py ...
```

### Issue: "No module named 'django'"
**Solution**: Ensure you're in the virtual environment:
```bash
source venv/bin/activate  # Linux/Mac
# or
venv\Scripts\activate  # Windows
```

### Issue: Results look worse than before
**Possible causes**:
1. Person photo is too small or low quality
2. Garment image has complex background
3. Extreme pose in person photo

**Solution**: Try with:
- Higher resolution person photo (1024x1024+)
- Garment images with clean white/transparent background
- Straight-on pose for best results

## Success Criteria

✅ **Multi-garment fix is working correctly if**:

1. All unit tests pass
2. Combined top+bottom try-on shows:
   - No distortion at waist
   - Natural shirt tucking
   - Smooth color transitions
   - Preserved garment details
3. Single-garment try-on quality is maintained
4. No performance degradation

## Next Steps After Testing

If tests pass:
1. ✅ Deploy to production
2. ✅ Monitor user feedback
3. ✅ Collect example images for documentation

If tests fail:
1. ❌ Check debug masks in `media/tryon_debug/`
2. ❌ Verify YOLO detection is working: `python manage.py shell` → test detector
3. ❌ Review logs for errors
4. ❌ Report issue with example images and logs

---

**Quick Test Command** (if you just want to verify it works):

```bash
cd voa/backend
python manage.py test virtual_tryon.test_multi_garment.MultiGarmentMaskingTests -v 2
```

If this passes, the core masking logic is correct!