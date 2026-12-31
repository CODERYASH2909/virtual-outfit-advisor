"""
Tests for top garment overlap fix in Virtual Try-On.

Validates that:
1. Top garment is fully visible and not clipped when combined with bottom
2. Proper layering ensures top extends over bottom naturally
3. Waist-line coordination prevents overlap conflicts
4. Single-garment try-on functionality is preserved
"""

import tempfile
import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
from django.test import TestCase
from PIL import Image, ImageDraw

from .catvton_local import _build_body_mask_pil, _repaint_blend


class TopGarmentOverlapTests(TestCase):
    """Test that top garment is properly visible when combined with bottom."""

    def setUp(self):
        """Create test images with clear upper and lower body regions."""
        self.temp_dir = tempfile.mkdtemp()

        # Create a 768x1024 person image
        self.person_img = Image.new("RGB", (768, 1024), (240, 240, 240))
        draw = ImageDraw.Draw(self.person_img)

        # Upper body region (shirt area) - y: 200-500
        draw.rectangle([250, 200, 520, 500], fill=(200, 50, 50))

        # Lower body region (pants area) - y: 500-900
        draw.rectangle([270, 500, 500, 900], fill=(50, 50, 200))

        self.person_path = os.path.join(self.temp_dir, "person.png")
        self.person_img.save(self.person_path, "PNG")

    def tearDown(self):
        """Clean up temp files."""
        import shutil
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    @patch("virtual_tryon.catvton_local.ClothingDetector")
    def test_upper_body_mask_extends_to_waist(self, mock_detector_cls):
        """Upper body mask should extend to waist line to ensure visibility."""
        # Simulate both upper and lower detected (multi-garment scenario)
        mock_detector_cls.get_instance.return_value.detect.return_value = [
            {
                "raw_label": "long_sleeved_shirt",
                "category": "Shirt",
                "confidence": 0.92,
                "mask_data": self._create_upper_mask(),
            },
            {
                "raw_label": "trousers",
                "category": "Pants",
                "confidence": 0.91,
                "mask_data": self._create_lower_mask(),
            },
        ]

        mask = _build_body_mask_pil(self.person_img, "upper_body")
        mask_arr = np.array(mask)

        # Check that mask extends to waist region (around y=480-520 for 1024 height)
        waist_y = 500  # Approximate waist position
        waist_region_coverage = mask_arr[waist_y-30:waist_y+30, :].sum()

        # Should have significant coverage at waist to ensure top is visible
        self.assertGreater(waist_region_coverage, 5000,
                          "Upper body mask should extend to waist for visibility")

    @patch("virtual_tryon.catvton_local.ClothingDetector")
    def test_upper_body_not_clipped_by_lower(self, mock_detector_cls):
        """Upper body mask should not be excessively clipped by lower body protection."""
        mock_detector_cls.get_instance.return_value.detect.return_value = [
            {
                "raw_label": "long_sleeved_shirt",
                "category": "Shirt",
                "confidence": 0.92,
                "mask_data": self._create_upper_mask(),
            },
            {
                "raw_label": "trousers",
                "category": "Pants",
                "confidence": 0.91,
                "mask_data": self._create_lower_mask(),
            },
        ]

        mask = _build_body_mask_pil(self.person_img, "upper_body")
        mask_arr = np.array(mask)

        # Upper region (200-450) should have good coverage
        upper_coverage = mask_arr[200:450, :].sum()
        self.assertGreater(upper_coverage, 50000,
                          "Upper body region should have substantial coverage")

        # Should not have zero coverage in upper-mid region (350-450)
        # This ensures the shirt isn't cut off before reaching the waist
        upper_mid_coverage = mask_arr[350:450, :].sum()
        self.assertGreater(upper_mid_coverage, 10000,
                          "Upper-mid body should have coverage to prevent clipping")

    @patch("virtual_tryon.catvton_local.ClothingDetector")
    def test_lower_body_respects_waist_boundary(self, mock_detector_cls):
        """Lower body mask should not extend above waist into top garment area."""
        mock_detector_cls.get_instance.return_value.detect.return_value = [
            {
                "raw_label": "long_sleeved_shirt",
                "category": "Shirt",
                "confidence": 0.92,
                "mask_data": self._create_upper_mask(),
            },
            {
                "raw_label": "trousers",
                "category": "Pants",
                "confidence": 0.91,
                "mask_data": self._create_lower_mask(),
            },
        ]

        mask = _build_body_mask_pil(self.person_img, "lower_body")
        mask_arr = np.array(mask)

        # Lower region should start around y=500 (waist)
        # Check that there's minimal coverage above waist (300-480)
        above_waist_coverage = mask_arr[300:480, :].sum()

        # Should have very little coverage above waist to avoid overlapping with top
        self.assertLess(above_waist_coverage, 10000,
                       "Lower body mask should not extend significantly above waist")

        # Should have good coverage in lower region (520-850)
        lower_coverage = mask_arr[520:850, :].sum()
        self.assertGreater(lower_coverage, 50000,
                          "Lower body region should have substantial coverage")

    @patch("virtual_tryon.catvton_local.ClothingDetector")
    def test_single_garment_upper_unaffected(self, mock_detector_cls):
        """Single garment upper try-on should work normally without lower interference."""
        # Only upper body detected (single garment scenario)
        mock_detector_cls.get_instance.return_value.detect.return_value = [
            {
                "raw_label": "long_sleeved_shirt",
                "category": "Shirt",
                "confidence": 0.92,
                "mask_data": self._create_upper_mask(),
            },
        ]

        mask = _build_body_mask_pil(self.person_img, "upper_body")
        mask_arr = np.array(mask)

        # Should have good coverage in upper region
        upper_coverage = mask_arr[200:500, :].sum()
        self.assertGreater(upper_coverage, 50000,
                          "Single garment upper should have full coverage")

    @patch("virtual_tryon.catvton_local.ClothingDetector")
    def test_single_garment_lower_unaffected(self, mock_detector_cls):
        """Single garment lower try-on should work normally without upper interference."""
        # Only lower body detected (single garment scenario)
        mock_detector_cls.get_instance.return_value.detect.return_value = [
            {
                "raw_label": "trousers",
                "category": "Pants",
                "confidence": 0.91,
                "mask_data": self._create_lower_mask(),
            },
        ]

        mask = _build_body_mask_pil(self.person_img, "lower_body")
        mask_arr = np.array(mask)

        # Should have good coverage in lower region
        lower_coverage = mask_arr[500:900, :].sum()
        self.assertGreater(lower_coverage, 50000,
                          "Single garment lower should have full coverage")

    @patch("virtual_tryon.catvton_local.ClothingDetector")
    def test_waist_coordination_prevents_overlap(self, mock_detector_cls):
        """Upper and lower masks should coordinate at waist to prevent conflicts."""
        mock_detector_cls.get_instance.return_value.detect.return_value = [
            {
                "raw_label": "long_sleeved_shirt",
                "category": "Shirt",
                "confidence": 0.92,
                "mask_data": self._create_upper_mask(),
            },
            {
                "raw_label": "trousers",
                "category": "Pants",
                "confidence": 0.91,
                "mask_data": self._create_lower_mask(),
            },
        ]

        upper_mask = _build_body_mask_pil(self.person_img, "upper_body")
        lower_mask = _build_body_mask_pil(self.person_img, "lower_body")

        upper_arr = np.array(upper_mask)
        lower_arr = np.array(lower_mask)

        # At waist region (480-520), both should have some coverage
        # but they should not completely overlap (which would cause confusion)
        waist_upper = upper_arr[480:520, :].sum()
        waist_lower = lower_arr[480:520, :].sum()

        # Both should have coverage at waist for natural transition
        self.assertGreater(waist_upper, 1000,
                          "Upper mask should have coverage at waist")
        self.assertGreater(waist_lower, 1000,
                          "Lower mask should have coverage at waist")

        # But their overlap should be limited (not both fully covering the same area)
        overlap = np.logical_and(upper_arr[480:520, :] > 127,
                                 lower_arr[480:520, :] > 127).sum()
        total_waist_area = 40 * 768  # height * width of waist region

        # Overlap should be less than 30% of waist area
        self.assertLess(overlap / total_waist_area, 0.3,
                       "Upper and lower masks should not heavily overlap at waist")

    def test_blend_preserves_top_visibility(self):
        """Blending should preserve top garment visibility without clipping."""
        # Create original and generated images
        original = Image.new("RGB", (768, 1024), (100, 100, 100))
        generated = Image.new("RGB", (768, 1024), (200, 200, 200))

        # Create mask covering upper body
        mask = Image.new("L", (768, 1024), 0)
        mask_arr = np.array(mask)
        mask_arr[200:500, 250:520] = 255  # Upper body region
        mask = Image.fromarray(mask_arr, mode="L")

        # Blend
        result = _repaint_blend(original, generated, mask)

        # Check that generated content appears in masked region
        result_arr = np.array(result)

        # Center of upper region should show generated color (200, 200, 200)
        center_upper = result_arr[350, 385]
        self.assertTrue(np.all(center_upper >= 180),
                       "Generated content should be visible in masked region")

        # Unmasked region should preserve original
        unmasked = result_arr[700, 385]
        self.assertTrue(np.all(unmasked <= 120),
                       "Unmasked region should preserve original")

    def _create_upper_mask(self) -> np.ndarray:
        """Create test mask for upper body."""
        mask = np.zeros((1024, 768), dtype=np.uint8)
        mask[200:480, 250:520] = 255  # Upper body region
        return mask

    def _create_lower_mask(self) -> np.ndarray:
        """Create test mask for lower body."""
        mask = np.zeros((1024, 768), dtype=np.uint8)
        mask[500:850, 270:500] = 255  # Lower body region
        return mask


class GarmentLayeringTests(TestCase):
    """Test proper layering of garments in multi-garment scenarios."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_upper_processed_after_lower(self):
        """Verify upper garment is processed after lower for proper layering."""
        from .services import _sort_garments_for_layering

        garments = [
            {"cloth_type": "upper", "is_outerwear": False, "name": "Shirt"},
            {"cloth_type": "lower", "is_outerwear": False, "name": "Jeans"},
        ]

        sorted_garments = _sort_garments_for_layering(garments)

        # Lower should be processed first
        self.assertEqual(sorted_garments[0]["name"], "Jeans")
        self.assertEqual(sorted_garments[1]["name"], "Shirt")

    @patch("virtual_tryon.catvton_local.ClothingDetector")
    def test_sequential_layering_maintains_quality(self, mock_detector):
        """Test that sequential processing maintains top garment visibility."""
        # This would be an integration test with actual inference
        # For now, we verify the masking logic supports proper layering

        # Create masks for both garments
        person_img = Image.new("RGB", (768, 1024), (200, 200, 200))

        mock_detector.get_instance.return_value.detect.return_value = [
            {
                "raw_label": "shirt",
                "category": "Shirt",
                "confidence": 0.92,
                "mask_data": np.zeros((1024, 768), dtype=np.uint8),
            },
            {
                "raw_label": "pants",
                "category": "Pants",
                "confidence": 0.91,
                "mask_data": np.zeros((1024, 768), dtype=np.uint8),
            },
        ]

        # Both masks should be generated successfully
        upper_mask = _build_body_mask_pil(person_img, "upper_body")
        lower_mask = _build_body_mask_pil(person_img, "lower_body")

        self.assertIsNotNone(upper_mask)
        self.assertIsNotNone(lower_mask)
        self.assertEqual(upper_mask.size, (768, 1024))
        self.assertEqual(lower_mask.size, (768, 1024))