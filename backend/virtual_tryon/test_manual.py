#!/usr/bin/env python
"""
Manual test script for Virtual Try-On multi-garment improvements.

Usage:
    python test_manual.py --person path/to/person.jpg --top path/to/shirt.png --bottom path/to/jeans.png

This script will:
1. Run single-garment try-on for top only
2. Run single-garment try-on for bottom only
3. Run combined try-on with both garments
4. Save all results for comparison

Requires: CUDA GPU, Django settings configured
"""

import argparse
import os
import sys
import django

# Setup Django
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'voa_backend.settings')
django.setup()

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.conf import settings
from PIL import Image

from virtual_tryon.models import UserTryOnPhoto
from virtual_tryon.services import run_virtual_tryon

User = get_user_model()


def create_temp_user_and_photo(person_path: str):
    """Create a temporary user and upload person photo."""
    user = User.objects.create_user(
        username="manual_test_user",
        email="manual_test@example.com",
        password="test_pw_123"
    )

    with open(person_path, "rb") as f:
        photo_obj = UserTryOnPhoto.objects.create(
            user=user,
            photo=SimpleUploadedFile("person.jpg", f.read(), content_type="image/jpeg"),
        )

    return user, photo_obj


def run_test(person_path: str, garment_items: list, test_name: str):
    """Run a try-on test and save results."""
    print(f"\n{'='*60}")
    print(f"Test: {test_name}")
    print(f"{'='*60}")

    user, photo_obj = create_temp_user_and_photo(person_path)

    try:
        result_path, summary = run_virtual_tryon(photo_obj, garment_items)

        # Save result with descriptive name
        output_dir = os.path.join(settings.MEDIA_ROOT, "tryon_results")
        os.makedirs(output_dir, exist_ok=True)

        output_path = os.path.join(output_dir, f"test_{test_name.replace(' ', '_')}.png")

        # Copy result to descriptive location
        import shutil
        shutil.copy2(result_path, output_path)

        print(f"✅ Success! Result saved to: {output_path}")
        print(f"Processed items: {len(summary)}")
        for item in summary:
            print(f"  - {item['name']} ({item['vton_category']})")

        return output_path

    except Exception as e:
        print(f"❌ Failed: {e}")
        import traceback
        traceback.print_exc()
        return None

    finally:
        # Cleanup test user
        user.delete()


def main():
    parser = argparse.ArgumentParser(description="Manual test for Virtual Try-On improvements")
    parser.add_argument("--person", required=True, help="Path to person photo")
    parser.add_argument("--top", help="Path to top/shirt garment image")
    parser.add_argument("--bottom", help="Path to bottom/jeans garment image")
    parser.add_argument("--dress", help="Path to dress garment image")

    args = parser.parse_args()

    if not os.path.exists(args.person):
        print(f"❌ Person photo not found: {args.person}")
        sys.exit(1)

    print("\n" + "="*60)
    print("Virtual Try-On Manual Test Script")
    print("="*60)

    results = {}

    # Test 1: Single top only
    if args.top and os.path.exists(args.top):
        results["top_only"] = run_test(
            args.person,
            [{"name": "Test Top", "category": "top", "image_path": args.top}],
            "Top Only"
        )

    # Test 2: Single bottom only
    if args.bottom and os.path.exists(args.bottom):
        results["bottom_only"] = run_test(
            args.person,
            [{"name": "Test Bottom", "category": "bottom", "image_path": args.bottom}],
            "Bottom Only"
        )

    # Test 3: Combined top + bottom
    if args.top and args.bottom and os.path.exists(args.top) and os.path.exists(args.bottom):
        results["combined"] = run_test(
            args.person,
            [
                {"name": "Test Top", "category": "top", "image_path": args.top},
                {"name": "Test Bottom", "category": "bottom", "image_path": args.bottom},
            ],
            "Combined Top and Bottom"
        )

    # Test 4: Dress only
    if args.dress and os.path.exists(args.dress):
        results["dress_only"] = run_test(
            args.person,
            [{"name": "Test Dress", "category": "dress", "image_path": args.dress}],
            "Dress Only"
        )

    # Print summary
    print("\n" + "="*60)
    print("Test Summary")
    print("="*60)

    successful = sum(1 for r in results.values() if r is not None)
    total = len(results)

    print(f"\nSuccessful: {successful}/{total}")

    for test_name, result_path in results.items():
        status = "✅" if result_path else "❌"
        print(f"{status} {test_name}: {result_path or 'FAILED'}")

    print("\n" + "="*60)
    print("Check the results in: media/tryon_results/")
    print("="*60)


if __name__ == "__main__":
    main()