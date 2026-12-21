import os
import shutil
import tempfile
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from PIL import Image, ImageDraw
from rest_framework import status
from rest_framework.test import APITestCase

from wardrobe.models import WardrobeItem
from .models import UserTryOnPhoto, TryOnResult
from .services import (
    GarmentValidationError,
    MODEL_VERSION,
    TryOnInferenceError,
    call_ai_vton_api,
    compute_file_sha256,
    get_or_create_processed_photo,
    map_category_to_cloth_type,
    preprocess_person_photo,
    run_virtual_tryon,
    validate_and_resolve_garment,
)

User = get_user_model()


class PersonPhotoHashAndIdentityTests(TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.person_a = os.path.join(self.temp_dir, "person_a.png")
        self.person_b = os.path.join(self.temp_dir, "person_b.png")

        img_a = Image.new("RGB", (400, 800), (200, 220, 240))
        ImageDraw.Draw(img_a).rectangle([120, 80, 280, 740], fill=(30, 50, 90))
        img_a.save(self.person_a, "PNG")

        img_b = Image.new("RGB", (400, 800), (240, 210, 200))
        ImageDraw.Draw(img_b).rectangle([100, 60, 300, 760], fill=(120, 40, 40))
        img_b.save(self.person_b, "PNG")

        self.user = User.objects.create_user(username="hashuser", email="hash@example.com", password="pw")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_preprocess_person_photo_uses_hash_filename(self):
        hash_a = compute_file_sha256(self.person_a)
        proc_a = preprocess_person_photo(self.person_a, person_hash=hash_a)
        self.assertTrue(os.path.exists(proc_a))
        self.assertEqual(Path(proc_a).name, f"person_{hash_a[:12]}.png")
        with Image.open(proc_a) as img:
            self.assertEqual(img.size, (768, 1024))
            self.assertEqual(img.mode, "RGB")

    def test_changing_person_photo_invalidates_stale_processed_photo(self):
        with open(self.person_a, "rb") as f:
            photo_obj = UserTryOnPhoto.objects.create(
                user=self.user,
                photo=SimpleUploadedFile("a.png", f.read(), content_type="image/png"),
            )
        proc_a = get_or_create_processed_photo(photo_obj)
        self.assertIn(compute_file_sha256(photo_obj.photo.path)[:12], Path(proc_a).name)

        # Swap uploaded photo to person B without clearing processed_photo manually
        with open(self.person_b, "rb") as f:
            photo_obj.photo.save("b.png", SimpleUploadedFile("b.png", f.read(), content_type="image/png"), save=True)
        proc_b = get_or_create_processed_photo(photo_obj)
        self.assertNotEqual(proc_a, proc_b)
        self.assertIn(compute_file_sha256(photo_obj.photo.path)[:12], Path(proc_b).name)


class GarmentClassificationAndValidationTests(TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.garm_path = os.path.join(self.temp_dir, "garment.png")
        Image.new("RGBA", (300, 400), (30, 60, 120, 255)).save(self.garm_path, "PNG")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_category_mapping_covers_all_garment_types(self):
        for cat in ("top", "shirt", "t-shirt", "jacket", "outerwear", "blazer", "hoodie", "sweater"):
            self.assertEqual(map_category_to_cloth_type(cat), "upper")
        for cat in ("bottom", "trousers", "jeans", "shorts", "skirt", "pants"):
            self.assertEqual(map_category_to_cloth_type(cat), "lower")
        for cat in ("dress", "jumpsuit", "romper", "overall", "gown"):
            self.assertEqual(map_category_to_cloth_type(cat), "overall")
        self.assertEqual(map_category_to_cloth_type("sportswear"), "ambiguous")
        for cat in ("footwear", "shoes", "headwear", "bag", "accessory", "innerwear"):
            self.assertIsNone(map_category_to_cloth_type(cat))

    @patch("virtual_tryon.services.ClothingDetector")
    def test_validates_shirt_jacket_trousers_jeans_shorts_dress(self, mock_detector_cls):
        cases = [
            ("Navy Dress Shirt", "top", "long_sleeved_shirt", "Shirt", "upper_body", "upper"),
            ("Leather Jacket", "outerwear", "long_sleeved_outwear", "Jacket", "upper_body", "upper"),
            ("Formal Trousers", "bottom", "trousers", "Pants", "lower_body", "lower"),
            ("Blue Denim Jeans", "bottom", "trousers", "Pants", "lower_body", "lower"),
            ("Summer Chino Shorts", "bottom", "shorts", "Shorts", "lower_body", "lower"),
            ("Floral Summer Dress", "dress", "short_sleeved_dress", "Dress", "dresses", "overall"),
        ]
        for name, cat, raw_lbl, det_cat, exp_vton, exp_ct in cases:
            mock_detector_cls.get_instance.return_value.detect.return_value = [
                {"raw_label": raw_lbl, "category": det_cat, "confidence": 0.92}
            ]
            resolved = validate_and_resolve_garment(
                {"name": name, "category": cat, "image_path": self.garm_path}
            )
            self.assertEqual(resolved["vton_category"], exp_vton, msg=name)
            self.assertEqual(resolved["cloth_type"], exp_ct, msg=name)

    @patch("virtual_tryon.services.ClothingDetector")
    def test_never_sends_trousers_as_top_or_shirt_as_bottom(self, mock_detector_cls):
        mock_detector_cls.get_instance.return_value.detect.return_value = [
            {"raw_label": "trousers", "category": "Pants", "confidence": 0.93}
        ]
        with self.assertRaises(GarmentValidationError):
            validate_and_resolve_garment(
                {"name": "Casual Top", "category": "top", "image_path": self.garm_path}
            )

        mock_detector_cls.get_instance.return_value.detect.return_value = [
            {"raw_label": "long_sleeved_shirt", "category": "Shirt", "confidence": 0.89}
        ]
        with self.assertRaises(GarmentValidationError):
            validate_and_resolve_garment(
                {"name": "My Pants", "category": "bottom", "image_path": self.garm_path}
            )

    @patch("virtual_tryon.services.ClothingDetector")
    def test_sportswear_disambiguates_shorts_vs_jersey(self, mock_detector_cls):
        mock_detector_cls.get_instance.return_value.detect.return_value = [
            {"raw_label": "shorts", "category": "Shorts", "confidence": 0.88}
        ]
        resolved_shorts = validate_and_resolve_garment(
            {"name": "Running Shorts", "category": "sportswear", "image_path": self.garm_path}
        )
        self.assertEqual(resolved_shorts["vton_category"], "lower_body")

        mock_detector_cls.get_instance.return_value.detect.return_value = [
            {"raw_label": "short_sleeved_shirt", "category": "T-Shirt", "confidence": 0.90}
        ]
        resolved_jersey = validate_and_resolve_garment(
            {"name": "Training Jersey", "category": "sportswear", "image_path": self.garm_path}
        )
        self.assertEqual(resolved_jersey["vton_category"], "upper_body")


class OOTDiffusionRoutingAndSequentialTests(TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.person_path = os.path.join(self.temp_dir, "person.png")
        self.top_path = os.path.join(self.temp_dir, "shirt.png")
        self.bottom_path = os.path.join(self.temp_dir, "jeans.png")
        self.dress_path = os.path.join(self.temp_dir, "dress.png")
        self.step1_out = os.path.join(self.temp_dir, "step1_out.png")
        self.step2_out = os.path.join(self.temp_dir, "step2_out.png")

        p = Image.new("RGB", (768, 1024), (240, 240, 240))
        ImageDraw.Draw(p).rectangle([250, 80, 518, 960], fill=(80, 80, 100))
        p.save(self.person_path, "PNG")
        p.save(self.step1_out, "PNG")
        p.save(self.step2_out, "PNG")

        for gp, color in (
            (self.top_path, (200, 40, 40, 255)),
            (self.bottom_path, (30, 50, 120, 255)),
            (self.dress_path, (180, 60, 140, 255)),
        ):
            Image.new("RGBA", (200, 300), color).save(gp, "PNG")

        self.user = User.objects.create_user(username="vtonuser", email="vton@example.com", password="pw")
        with open(self.person_path, "rb") as f:
            self.photo_obj = UserTryOnPhoto.objects.create(
                user=self.user,
                photo=SimpleUploadedFile("p.png", f.read(), content_type="image/png"),
            )

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    @patch("virtual_tryon.catvton_local.is_local_catvton_available", return_value=(False, "mocked off"))
    @patch("virtual_tryon.services.handle_file", side_effect=lambda p: p)
    @patch("virtual_tryon.services.get_ootd_client")
    def test_ootdiffusion_primary_routes_upper_lower_and_dress(self, mock_get_ootd, _mock_hf, _mock_local):
        mock_client = MagicMock()
        mock_client.predict.return_value = [{"image": {"path": self.step1_out}, "caption": None}]
        mock_get_ootd.return_value = mock_client

        for cat, path, expected_arg in (
            ("upper_body", self.top_path, "Upper-body"),
            ("lower_body", self.bottom_path, "Lower-body"),
            ("dresses", self.dress_path, "Dress"),
        ):
            out_path, engine = call_ai_vton_api(self.person_path, path, cat, garment_name="Test")
            self.assertEqual(engine, "ootdiffusion_dc")
            self.assertTrue(os.path.exists(out_path))
            kwargs = mock_client.predict.call_args.kwargs
            self.assertEqual(kwargs["category"], expected_arg)
            self.assertEqual(kwargs["api_name"], "/process_dc")
            self.assertEqual(kwargs["vton_img"], self.person_path)
            self.assertEqual(kwargs["garm_img"], path)

    @patch("virtual_tryon.catvton_local.is_local_catvton_available", return_value=(False, "mocked off"))
    @patch("virtual_tryon.services.get_leffa_client", side_effect=RuntimeError("quota exceeded"))
    @patch("virtual_tryon.services.get_vton_client", side_effect=RuntimeError("quota exceeded"))
    @patch("virtual_tryon.services.get_ootd_client", side_effect=RuntimeError("quota exceeded"))
    def test_never_silently_falls_back_to_2d_paste(self, _m1, _m2, _m3, _m4):
        with self.assertRaises(TryOnInferenceError) as ctx:
            call_ai_vton_api(self.person_path, self.top_path, "upper_body", garment_name="White Shirt")
        self.assertIn("quota", str(ctx.exception).lower())
        self.assertEqual(len(ctx.exception.attempts), 3)

    @patch("virtual_tryon.services.ClothingDetector")
    @patch("virtual_tryon.services.call_ai_vton_api")
    def test_sequential_outfit_processes_lower_then_upper_preserving_previous(
        self, mock_ai_call, mock_detector_cls
    ):
        def detect_side_effect(path):
            if path == self.bottom_path:
                return [{"raw_label": "trousers", "category": "Pants", "confidence": 0.92}]
            if path == self.top_path:
                return [{"raw_label": "long_sleeved_shirt", "category": "Shirt", "confidence": 0.91}]
            return []

        mock_detector_cls.get_instance.return_value.detect.side_effect = detect_side_effect
        mock_ai_call.side_effect = [(self.step1_out, "ootdiffusion_dc"), (self.step2_out, "ootdiffusion_dc")]

        final_path, summary = run_virtual_tryon(
            self.photo_obj,
            [
                {"name": "White Shirt", "category": "top", "image_path": self.top_path},
                {"name": "Black Trousers", "category": "bottom", "image_path": self.bottom_path},
            ],
        )

        self.assertEqual(final_path, self.step2_out)
        self.assertEqual(mock_ai_call.call_count, 2)
        self.assertEqual(mock_ai_call.call_args_list[0].args[2], "lower_body")
        self.assertEqual(mock_ai_call.call_args_list[1].args[2], "upper_body")
        self.assertEqual(mock_ai_call.call_args_list[1].args[0], self.step1_out)
        self.assertEqual([s["vton_category"] for s in summary], ["lower_body", "upper_body"])


class GenerateTryOnAPITests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="apiuser", email="api@example.com", password="pw")
        self.client.force_authenticate(user=self.user)

        buf = BytesIO()
        Image.new("RGB", (300, 600), (120, 120, 120)).save(buf, "PNG")
        buf.seek(0)
        self.photo_obj = UserTryOnPhoto.objects.create(
            user=self.user,
            photo=SimpleUploadedFile("u.png", buf.read(), content_type="image/png"),
        )

        gbuf = BytesIO()
        Image.new("RGBA", (200, 300), (30, 40, 80, 255)).save(gbuf, "PNG")
        gbuf.seek(0)
        self.item = WardrobeItem.objects.create(
            user=self.user,
            name="Casual Shirt",
            category="top",
            color="Blue",
            image=SimpleUploadedFile("g.png", gbuf.read(), content_type="image/png"),
        )

    @patch("virtual_tryon.services.ClothingDetector")
    def test_mismatched_item_returns_400_gracefully(self, mock_detector_cls):
        mock_detector_cls.get_instance.return_value.detect.return_value = [
            {"raw_label": "trousers", "category": "Pants", "confidence": 0.94}
        ]
        res = self.client.post("/api/tryon/generate/", {"wardrobe_item_id": self.item.id}, format="json")
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(res.data["success"])
        self.assertTrue(res.data.get("validation_error"))

    @patch("virtual_tryon.services.ClothingDetector")
    @patch("virtual_tryon.views.run_virtual_tryon")
    def test_selected_outfit_supports_single_and_two_items(self, mock_run, mock_detector_cls):
        bottom_buf = BytesIO()
        Image.new("RGBA", (200, 300), (30, 80, 40, 255)).save(bottom_buf, "PNG")
        bottom_buf.seek(0)
        bottom = WardrobeItem.objects.create(
            user=self.user,
            name="Everyday Jeans",
            category="bottom",
            color="Green",
            image=SimpleUploadedFile("jeans.png", bottom_buf.read(), content_type="image/png"),
        )

        def detect_garment(path):
            if path == self.item.image.path:
                return [{"raw_label": "long_sleeved_shirt", "category": "Shirt", "confidence": 0.94}]
            return [{"raw_label": "trousers", "category": "Pants", "confidence": 0.92}]

        mock_detector_cls.get_instance.return_value.detect.side_effect = detect_garment
        result_path = Path(self.item.image.path).parent / "mock_selected_outfit.png"
        Image.new("RGB", (768, 1024), (10, 20, 30)).save(result_path, "PNG")
        mock_run.return_value = (
            str(result_path),
            [{"name": "selected outfit", "status": "applied"}],
        )

        try:
            for selected_items in ([self.item], [self.item, bottom]):
                with self.subTest(item_count=len(selected_items)):
                    response = self.client.post(
                        "/api/tryon/generate/",
                        {"wardrobe_item_ids": [item.id for item in selected_items]},
                        format="json",
                    )
                    self.assertEqual(response.status_code, status.HTTP_201_CREATED)
                    self.assertTrue(response.data["success"])
                    self.assertEqual(
                        [item["name"] for item in mock_run.call_args.args[1]],
                        [item.name for item in selected_items],
                    )
        finally:
            if result_path.exists():
                result_path.unlink()

    @patch("django.utils.log.AdminEmailHandler.emit")
    @patch("virtual_tryon.services.ClothingDetector")
    @patch("virtual_tryon.services.call_ai_vton_api", side_effect=TryOnInferenceError("ZeroGPU quota exceeded"))
    def test_ai_failure_returns_503_not_pasted_image(self, _mock_ai, mock_detector_cls, _mock_email):
        mock_detector_cls.get_instance.return_value.detect.return_value = [
            {"raw_label": "long_sleeved_shirt", "category": "Shirt", "confidence": 0.94}
        ]
        res = self.client.post("/api/tryon/generate/", {"wardrobe_item_id": self.item.id}, format="json")
        self.assertEqual(res.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertFalse(res.data["success"])
        self.assertEqual(res.data.get("error_type"), "ai_unavailable")
        self.assertEqual(TryOnResult.objects.count(), 0)

    @patch("virtual_tryon.services.ClothingDetector")
    @patch("virtual_tryon.views.run_virtual_tryon")
    def test_changing_person_photo_invalidates_hash_cache(self, mock_run, mock_detector_cls):
        mock_detector_cls.get_instance.return_value.detect.return_value = [
            {"raw_label": "long_sleeved_shirt", "category": "Shirt", "confidence": 0.94}
        ]
        temp_out = Path(self.item.image.path).parent / "mock_ai_out.png"
        Image.new("RGB", (768, 1024), (10, 20, 30)).save(temp_out, "PNG")
        mock_run.return_value = (str(temp_out), [{"name": "Casual Shirt", "category": "top", "vton_category": "upper_body", "status": "applied"}])

        # 1st call generates and caches
        r1 = self.client.post("/api/tryon/generate/", {"wardrobe_item_id": self.item.id}, format="json")
        self.assertEqual(r1.status_code, status.HTTP_201_CREATED)
        self.assertFalse(r1.data["cached"])
        self.assertEqual(r1.data["result"]["model_version"], MODEL_VERSION)
        self.assertEqual(mock_run.call_count, 1)

        # 2nd call with same photo & garment hits hash cache
        r2 = self.client.post("/api/tryon/generate/", {"wardrobe_item_id": self.item.id}, format="json")
        self.assertEqual(r2.status_code, status.HTTP_200_OK)
        self.assertTrue(r2.data["cached"])
        self.assertEqual(mock_run.call_count, 1)

        # 3rd call after uploading a DIFFERENT person photo MUST regenerate (not serve old person)
        buf2 = BytesIO()
        Image.new("RGB", (300, 600), (220, 180, 140)).save(buf2, "PNG")
        buf2.seek(0)
        self.client.post(
            "/api/tryon/photo/",
            {"photo": SimpleUploadedFile("u2.png", buf2.read(), content_type="image/png")},
            format="multipart",
        )
        r3 = self.client.post("/api/tryon/generate/", {"wardrobe_item_id": self.item.id}, format="json")
        self.assertEqual(r3.status_code, status.HTTP_201_CREATED)
        self.assertFalse(r3.data["cached"])
        self.assertEqual(mock_run.call_count, 2)
        self.assertNotEqual(r1.data["result"]["person_image_hash"], r3.data["result"]["person_image_hash"])
