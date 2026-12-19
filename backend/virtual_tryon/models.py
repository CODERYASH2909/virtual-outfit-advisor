from django.conf import settings
from django.db import models


class UserTryOnPhoto(models.Model):
    """The user's full-body photo used as the base for Virtual Try-On previews.

    Each user may have at most one photo stored at a time. Uploading a new
    photo replaces the previous one.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="tryon_photo",
    )
    photo = models.ImageField(upload_to="tryon_photos/")
    processed_photo = models.ImageField(
        upload_to="tryon_processed/", null=True, blank=True
    )
    uploaded_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "User Try-On Photo"
        verbose_name_plural = "User Try-On Photos"

    def __str__(self):
        return f"Try-On Photo for {self.user.email}"


class TryOnResult(models.Model):
    """A generated Virtual Try-On preview image.

    Stores the AI-generated result keyed by exact person image hash,
    garment image hash, resolved category, and model version so changing
    the person photo, garment, or model always invalidates the cache.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="tryon_results",
    )
    recommendation = models.ForeignKey(
        "recommendations.Recommendation",
        on_delete=models.CASCADE,
        related_name="tryon_results",
        null=True,
        blank=True,
    )
    wardrobe_item = models.ForeignKey(
        "wardrobe.WardrobeItem",
        on_delete=models.CASCADE,
        related_name="tryon_results",
        null=True,
        blank=True,
    )
    person_image_hash = models.CharField(max_length=64, blank=True, default="", db_index=True)
    garment_image_hash = models.CharField(max_length=64, blank=True, default="", db_index=True)
    category = models.CharField(max_length=64, blank=True, default="")
    model_version = models.CharField(max_length=64, blank=True, default="")
    result_image = models.ImageField(upload_to="tryon_results/")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Try-On Result"
        verbose_name_plural = "Try-On Results"
        indexes = [
            models.Index(
                fields=["user", "person_image_hash", "garment_image_hash", "category", "model_version"],
                name="tryon_cache_lookup_idx",
            ),
        ]

    def __str__(self):
        return f"Try-On #{self.pk} ({self.model_version or 'legacy'}) for {self.user.email}"
