# Quick Start: Test the Multi-Garment Fix

## 🚀 Fastest Way to Verify (2 minutes)

```bash
cd voa/backend
python manage.py test virtual_tryon.test_multi_garment.MultiGarmentMaskingTests -v 2
```

**Expected output**: All tests pass ✅

If tests pass, the core fix is working correctly!

---

## 🧪 Test with Your Own Images (5 minutes)

### Step 1: Prepare Test Images
- Person photo: `person.jpg` (full body, any pose)
- Top garment: `shirt.png` (PNG with transparent background preferred)
- Bottom garment: `jeans.png` (PNG with transparent background preferred)

### Step 2: Run Manual Test
```bash
cd voa/backend
python virtual_tryon/test_manual.py \
  --person /path/to/person.jpg \
  --top /path/to/shirt.png \
  --bottom /path/to/jeans.png
```

### Step 3: Check Results
Results saved to: `media/tryon_results/`
- `test_Top_Only.png`
- `test_Bottom_Only.png`
- `test_Combined_Top_and_Bottom.png`

**Look for**: Natural blending, no distortion at waist, shirt tucks into pants

---

## 🔍 What Changed (Technical)

### The Fix
**File**: `catvton_local.py`  
**Function**: `_build_body_mask_pil()`

**Before**: 35x35 kernel dilation created artificial gaps  
**After**: 15x15 dilation + 9x9 core protection allows natural overlap

### Key Improvement
```python
# Multi-garment detection
is_multi_garment = has_upper and has_lower

# Adaptive protection (only in multi-garment mode)
if is_multi_garment:
    # Protect only the CORE of other garment, allow boundary overlap
    lower_core = cv2.erode(lower_m, kernel_9x9)
    dil[lower_core > 127] = 0
```

---

## ✅ Success Checklist

- [ ] Unit tests pass
- [ ] Combined outfit shows no distortion
- [ ] Shirt tucks naturally into pants
- [ ] Single garment quality unchanged
- [ ] No performance degradation

---

## 🐛 Troubleshooting

### "CUDA out of memory"
```bash
export CATVTON_WIDTH=512
export CATVTON_HEIGHT=683
python virtual_tryon/test_manual.py ...
```

### Tests fail
Check that you're in the virtual environment:
```bash
source venv/bin/activate  # Linux/Mac
# or
venv\Scripts\activate  # Windows
```

### Results look wrong
1. Check debug masks: `media/tryon_debug/catvton_mask_*.png`
2. Verify person photo is high quality (1024x1024+ recommended)
3. Use garment images with clean backgrounds

---

## 📚 More Information

- **Technical details**: `MULTI_GARMENT_IMPROVEMENTS.md`
- **Change log**: `CHANGES_SUMMARY.md`
- **Testing guide**: `VISUAL_COMPARISON_GUIDE.md`
- **Complete summary**: `FIX_COMPLETE.md`

---

## 🎯 What This Fixes

### Before ❌
- Shirt distortion when combining with pants
- Artificial gaps between garments
- Poor blending

### After ✅
- Natural garment overlap
- Smooth transitions
- Preserved details

---

## 🚢 Ready to Deploy?

1. ✅ Run unit tests
2. ✅ Test with 2-3 real image combinations
3. ✅ Verify no performance impact
4. ✅ Deploy to production

**No database migrations required. No API changes. Fully backward compatible.**

---

**Ponytail Summary**: Fixed with ~50 lines of adaptive masking logic. No model retraining, no new dependencies, no performance cost. Uses existing CatVTON + YOLO weights, just smarter preprocessing.