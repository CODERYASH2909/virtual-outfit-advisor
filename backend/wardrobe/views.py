import logging

from django.utils import timezone
from rest_framework import viewsets, status, permissions, serializers
from rest_framework.decorators import action
from rest_framework.response import Response

from clothing_detection.isolation import isolate_garment, WARDROBE_CATEGORY_TO_VTON_GROUP
from core.mixins import OwnerQuerysetMixin
from .models import WardrobeItem, Outfit
from .serializers import WardrobeItemSerializer, OutfitSerializer
from .filters import WardrobeItemFilter

logger = logging.getLogger(__name__)


def _reconcile_upload_category(item: WardrobeItem, user_choice: str, auto_category: str | None) -> str:
    """Reconcile user-selected wardrobe category with YOLO-detected category without blind overrides."""
    if not auto_category:
        return user_choice

    user_group = WARDROBE_CATEGORY_TO_VTON_GROUP.get(user_choice)
    auto_group = WARDROBE_CATEGORY_TO_VTON_GROUP.get(auto_category)

    # Preserve user choice within the same body region (e.g. keep 'outerwear' when detector says 'top')
    # or when user explicitly chose 'sportswear'
    if user_choice == "sportswear" or (user_group and user_group == auto_group):
        return user_choice

    # Check item name/tags for lexical hints before overriding a cross-group user choice
    text = f"{item.name} {item.tags}".lower()
    if user_choice == "top" and any(kw in text for kw in ("jean", "trouser", "pant", "short", "skirt", "dress", "gown", "jumpsuit")):
        logger.info(
            "Category corrected from default 'top' via detection+name: user_choice=%r → detected=%r (%s)",
            user_choice, auto_category, item.name,
        )
        return auto_category

    logger.warning(
        "Upload category discrepancy kept as user_choice=%r (detected=%r for %r); "
        "will be cross-checked during Virtual Try-On.",
        user_choice, auto_category, item.name,
    )
    return user_choice


def _process_uploaded_garment_image(item: WardrobeItem, user_choice: str, update_category: bool = True) -> None:
    """Run garment isolation on an uploaded WardrobeItem image without blind category overwrites."""
    if not (item.image and item.image.storage.exists(item.image.name)):
        return

    raw_upload_path = item.image.path
    raw_upload_name = item.image.name

    logger.info(
        "Processing wardrobe upload: id=%s name=%r, user_category=%r, path=%s",
        item.id, item.name, user_choice, raw_upload_path,
    )

    success, message, clean_path, auto_category = isolate_garment(
        raw_upload_path,
        expected_category=user_choice,
        item_name=item.name,
    )

    if success:
        try:
            item.image.storage.delete(raw_upload_name)
        except Exception:
            pass

        item.image = clean_path
        update_fields = ["image"]
        if update_category and auto_category:
            reconciled = _reconcile_upload_category(item, user_choice, auto_category)
            if reconciled != item.category:
                item.category = reconciled
                update_fields.append("category")

        item.save(update_fields=update_fields)
        logger.info(
            "Wardrobe item saved (isolated): id=%d, name=%r, category=%r, detected=%r, image=%s",
            item.id, item.name, item.category, auto_category, item.image.name,
        )
    else:
        logger.warning(
            "Garment isolation failed for %r (keeping original image): %s",
            item.name, message,
        )


class WardrobeItemViewSet(OwnerQuerysetMixin, viewsets.ModelViewSet):
    serializer_class = WardrobeItemSerializer
    permission_classes = [permissions.IsAuthenticated]
    queryset = WardrobeItem.objects.all()
    filterset_class = WardrobeItemFilter
    search_fields = ["name", "brand", "color", "tags", "notes"]
    ordering_fields = ["created_at", "name", "times_worn", "last_worn_at"]

    def perform_create(self, serializer):
        item = serializer.save(user=self.request.user)
        user_choice = serializer.validated_data.get("category", item.category)
        _process_uploaded_garment_image(item, user_choice, update_category=True)

    def perform_update(self, serializer):
        item = serializer.save()
        if "image" in self.request.FILES:
            user_choice = serializer.validated_data.get("category", item.category)
            _process_uploaded_garment_image(item, user_choice, update_category=True)

    @action(detail=True, methods=["post"])
    def mark_worn(self, request, pk=None):
        item = self.get_object()
        item.times_worn += 1
        item.last_worn_at = timezone.now().date()
        item.save(update_fields=["times_worn", "last_worn_at"])
        return Response(self.get_serializer(item).data)

    @action(detail=True, methods=["post"])
    def toggle_favorite(self, request, pk=None):
        item = self.get_object()
        item.is_favorite = not item.is_favorite
        item.save(update_fields=["is_favorite"])
        return Response(self.get_serializer(item).data)

    @action(detail=False, methods=["get"])
    def stats(self, request):
        qs = self.get_queryset()
        by_category = {}
        for choice, label in WardrobeItem.CATEGORY_CHOICES:
            by_category[choice] = qs.filter(category=choice).count()
        return Response({
            "total_items": qs.count(),
            "favorites": qs.filter(is_favorite=True).count(),
            "by_category": by_category,
            "never_worn": qs.filter(times_worn=0).count(),
        })


class OutfitViewSet(OwnerQuerysetMixin, viewsets.ModelViewSet):
    serializer_class = OutfitSerializer
    permission_classes = [permissions.IsAuthenticated]
    queryset = Outfit.objects.all()
    search_fields = ["name", "notes"]
    ordering_fields = ["created_at", "name"]
