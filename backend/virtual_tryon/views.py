import logging
import os
from pathlib import Path

from django.conf import settings
from rest_framework import permissions, status
from rest_framework.parsers import MultiPartParser, FormParser
from rest_framework.response import Response
from rest_framework.views import APIView

from recommendations.models import Recommendation
from wardrobe.models import WardrobeItem
from .models import UserTryOnPhoto, TryOnResult
from .serializers import (
    UserTryOnPhotoSerializer,
    TryOnResultSerializer,
    GenerateTryOnRequestSerializer,
)
from .services import (
    GarmentValidationError,
    MODEL_VERSION,
    TryOnInferenceError,
    compute_category_signature,
    compute_file_sha256,
    compute_garments_hash,
    get_or_create_processed_photo,
    map_category_to_cloth_type,
    run_virtual_tryon,
    validate_and_resolve_garment,
)

logger = logging.getLogger(__name__)


class UserTryOnPhotoView(APIView):
    """Manage the user's full-body photo for Virtual Try-On.

    GET    → retrieve current photo (or 404)
    POST   → upload / replace photo (triggers single-time base character preprocessing)
    DELETE → delete photo
    """

    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def get(self, request):
        try:
            photo = UserTryOnPhoto.objects.get(user=request.user)
            return Response(UserTryOnPhotoSerializer(photo).data)
        except UserTryOnPhoto.DoesNotExist:
            return Response(
                {"detail": "No photo uploaded yet."},
                status=status.HTTP_404_NOT_FOUND,
            )

    def post(self, request):
        photo_file = request.FILES.get("photo")
        if not photo_file:
            return Response(
                {"detail": "No photo file provided."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Validate file type.
        allowed_types = {"image/jpeg", "image/png", "image/webp"}
        if photo_file.content_type not in allowed_types:
            return Response(
                {"detail": "Only JPEG, PNG, and WebP images are accepted."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Validate file size (max 10 MB).
        max_size = 10 * 1024 * 1024
        if photo_file.size > max_size:
            return Response(
                {"detail": "Photo must be smaller than 10 MB."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Remove previous processed photo file before saving the new upload
        existing_photo = UserTryOnPhoto.objects.filter(user=request.user).first()
        if existing_photo and existing_photo.processed_photo:
            try:
                old_proc_path = existing_photo.processed_photo.path
                existing_photo.processed_photo.delete(save=False)
                if os.path.exists(old_proc_path):
                    os.remove(old_proc_path)
            except Exception as exc:
                logger.warning("Could not delete previous processed photo (%s)", exc)

        # Remove old raw photo file as well so stale files never linger
        if existing_photo and existing_photo.photo:
            try:
                old_raw_path = existing_photo.photo.path
                existing_photo.photo.delete(save=False)
                if os.path.exists(old_raw_path):
                    os.remove(old_raw_path)
            except Exception as exc:
                logger.warning("Could not delete previous raw photo (%s)", exc)

        photo_obj, created = UserTryOnPhoto.objects.update_or_create(
            user=request.user,
            defaults={"photo": photo_file, "processed_photo": None},
        )

        # Build hash-verified normalized person photo ONCE upon upload
        try:
            get_or_create_processed_photo(photo_obj)
            photo_obj.refresh_from_db()
        except Exception as exc:
            logger.warning("Person photo preprocessing failed on upload (%s)", exc)

        return Response(
            UserTryOnPhotoSerializer(photo_obj).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    def delete(self, request):
        try:
            photo = UserTryOnPhoto.objects.get(user=request.user)
            if photo.photo:
                photo.photo.delete(save=False)
            if photo.processed_photo:
                photo.processed_photo.delete(save=False)
            photo.delete()
            return Response(status=status.HTTP_204_NO_CONTENT)
        except UserTryOnPhoto.DoesNotExist:
            return Response(
                {"detail": "No photo to delete."},
                status=status.HTTP_404_NOT_FOUND,
            )


class GenerateTryOnView(APIView):
    """Generate a Virtual Try-On preview for a recommendation.

    POST  body: { "recommendation_id": <int> }

    Flow:
      1. Validate that the user has an uploaded photo.
      2. Fetch the recommendation and its clothing items.
      3. Reuse the saved permanent base character photo.
      4. Call CatVTON for each garment item in priority order.
      5. Save and return composite result.
    """

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        serializer = GenerateTryOnRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        rec_id = serializer.validated_data.get("recommendation_id")
        item_id = serializer.validated_data.get("wardrobe_item_id")
        item_ids = serializer.validated_data.get("wardrobe_item_ids", [])

        # 1. Check user photo (always fetch fresh from DB, never rely on cached OneToOne descriptor).
        try:
            photo_obj = UserTryOnPhoto.objects.get(user=request.user)
        except UserTryOnPhoto.DoesNotExist:
            return Response(
                {
                    "success": False,
                    "message": "Please upload your photo first to use Virtual Try-On.",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # 2. Fetch recommendation or wardrobe item(s).
        recommendation = None
        wardrobe_item_obj = None
        garment_items = []

        if rec_id:
            try:
                recommendation = Recommendation.objects.get(id=rec_id, user=request.user)
                items = list(recommendation.items.all())
                for item in items:
                    cloth_type = map_category_to_cloth_type(item.category)
                    # Only include items that both have an image AND a supported VTON category
                    if cloth_type and item.image:
                        garment_items.append({
                            "name": item.name,
                            "category": item.category,
                            "tags": item.tags,
                            "image_path": item.image.path,
                            "updated_at": item.updated_at,
                        })
            except Recommendation.DoesNotExist:
                return Response(
                    {"success": False, "message": "Recommendation not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )

            if not garment_items:
                return Response(
                    {
                        "success": False,
                        "message": (
                            "None of the items in this outfit have images or belong to a "
                            "VTON-supported category (tops, bottoms, dresses, outerwear). "
                            "Please ensure your wardrobe items have photos uploaded."
                        ),
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

        elif item_id or item_ids:
            # Handle both single item_id and multiple item_ids
            ids_to_process = [item_id] if item_id else item_ids

            for wid in ids_to_process:
                try:
                    wardrobe_item_obj = WardrobeItem.objects.get(id=wid, user=request.user)
                except WardrobeItem.DoesNotExist:
                    return Response(
                        {"success": False, "message": f"Wardrobe item {wid} not found."},
                        status=status.HTTP_404_NOT_FOUND,
                    )

                # Validate the item has a stored image
                if not wardrobe_item_obj.image:
                    return Response(
                        {
                            "success": False,
                            "message": (
                                f'"{wardrobe_item_obj.name}" has no image uploaded. '
                                "Please edit this wardrobe item and upload a photo first."
                            ),
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )

                if not os.path.exists(wardrobe_item_obj.image.path):
                    return Response(
                        {
                            "success": False,
                            "message": (
                                f'The image file for "{wardrobe_item_obj.name}" could not be found on disk. '
                                "Please re-upload the garment photo."
                            ),
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )

                # Check supported VTON category
                cloth_type = map_category_to_cloth_type(wardrobe_item_obj.category)
                if not cloth_type:
                    cat_display = dict(WardrobeItem.CATEGORY_CHOICES).get(wardrobe_item_obj.category, wardrobe_item_obj.category)
                    return Response(
                        {
                            "success": False,
                            "message": (
                                f'"{wardrobe_item_obj.name}" is categorised as "{cat_display}", '
                                "which is not currently supported by Virtual Try-On. "
                                "Supported categories: Tops, Bottoms, Dresses, Outerwear, Sportswear."
                            ),
                            "unsupported_category": True,
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )

                # Use the stored wardrobe image as-is — never modify the wardrobe record
                garment_items.append({
                    "name": wardrobe_item_obj.name,
                    "category": wardrobe_item_obj.category,
                    "tags": wardrobe_item_obj.tags,
                    "image_path": wardrobe_item_obj.image.path,
                    "updated_at": wardrobe_item_obj.updated_at,
                })

        if not garment_items:
            return Response(
                {
                    "success": False,
                    "message": "No garment items could be prepared for Virtual Try-On.",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # 3. Validate garments & compute deterministic cache key
        #    (user + person_image_hash + garment_image_hash + category + model_version)
        if not photo_obj.photo or not os.path.exists(photo_obj.photo.path):
            return Response(
                {
                    "success": False,
                    "message": "Your uploaded Try-On photo could not be found on disk. Please re-upload it.",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        person_image_hash = compute_file_sha256(photo_obj.photo.path)

        validated_for_cache = []
        is_single = len(garment_items) == 1
        try:
            for item in garment_items:
                try:
                    validated_for_cache.append(validate_and_resolve_garment(item))
                except GarmentValidationError:
                    if is_single or map_category_to_cloth_type(item.get("category", "")) is not None:
                        raise
        except GarmentValidationError as exc:
            logger.warning("Virtual Try-On rejected due to garment validation: %s", exc)
            return Response(
                {"success": False, "message": str(exc), "validation_error": True},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not validated_for_cache:
            return Response(
                {
                    "success": False,
                    "message": "None of the selected items are valid clothing garments for Virtual Try-On.",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        garment_image_hash = compute_garments_hash(validated_for_cache)
        category_sig = compute_category_signature(validated_for_cache)
        force_refresh = bool(request.data.get("force_refresh", False))

        if not force_refresh:
            existing = (
                TryOnResult.objects.filter(
                    user=request.user,
                    person_image_hash=person_image_hash,
                    garment_image_hash=garment_image_hash,
                    category=category_sig,
                    model_version=MODEL_VERSION,
                )
                .order_by("-created_at")
                .first()
            )
            if existing and existing.result_image:
                try:
                    res_path = existing.result_image.path
                    is_legacy_paste = "tryon_avatar_" in Path(res_path).name
                    if os.path.exists(res_path) and not is_legacy_paste:
                        logger.info(
                            "Serving hash-verified cached TryOnResult %d (person=%s, garm=%s, cat=%s, model=%s)",
                            existing.id, person_image_hash[:12], garment_image_hash[:12], category_sig, MODEL_VERSION,
                        )
                        return Response(
                            {
                                "success": True,
                                "cached": True,
                                "result": TryOnResultSerializer(existing).data,
                                "items_processed": [
                                    {
                                        "name": item.get("name", "garment"),
                                        "category": item.get("category"),
                                        "cloth_type": item["cloth_type"],
                                        "vton_category": item["vton_category"],
                                        "model_version": MODEL_VERSION,
                                        "status": "applied",
                                    }
                                    for item in validated_for_cache
                                ],
                            },
                            status=status.HTTP_200_OK,
                        )
                except Exception as exc:
                    logger.warning("Cache lookup failed: %s", exc)

        # 4. Run AI-only Virtual Try-On using the exact uploaded person photo & garment(s).
        try:
            result_path, items_processed = run_virtual_tryon(photo_obj, garment_items)
        except GarmentValidationError as exc:
            logger.warning("Virtual Try-On rejected due to garment validation: %s", exc)
            return Response(
                {"success": False, "message": str(exc), "validation_error": True},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except TryOnInferenceError as exc:
            logger.error("AI Virtual Try-On unavailable: %s | attempts=%s", exc, exc.attempts)
            return Response(
                {
                    "success": False,
                    "error_type": "ai_unavailable",
                    "message": str(exc),
                    "attempts": exc.attempts,
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except (ValueError, RuntimeError) as exc:
            logger.error("Virtual Try-On failed: %s", exc)
            return Response(
                {"success": False, "message": str(exc)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        # 5. Save the result keyed by exact hashes, category, and model version.
        relative_path = Path(result_path).relative_to(settings.MEDIA_ROOT)
        result_obj = TryOnResult.objects.create(
            user=request.user,
            recommendation=recommendation,
            wardrobe_item=wardrobe_item_obj,
            person_image_hash=person_image_hash,
            garment_image_hash=garment_image_hash,
            category=category_sig,
            model_version=MODEL_VERSION,
            result_image=str(relative_path),
        )

        return Response(
            {
                "success": True,
                "cached": False,
                "result": TryOnResultSerializer(result_obj).data,
                "items_processed": items_processed,
            },
            status=status.HTTP_201_CREATED,
        )


class TryOnResultListView(APIView):
    """List past try-on results for the authenticated user."""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        results = TryOnResult.objects.filter(user=request.user)[:20]
        return Response(TryOnResultSerializer(results, many=True).data)
