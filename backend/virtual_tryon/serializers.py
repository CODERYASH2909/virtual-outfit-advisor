from rest_framework import serializers
from .models import UserTryOnPhoto, TryOnResult


class UserTryOnPhotoSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserTryOnPhoto
        fields = ["id", "photo", "processed_photo", "uploaded_at"]
        read_only_fields = ["id", "processed_photo", "uploaded_at"]


class TryOnResultSerializer(serializers.ModelSerializer):
    class Meta:
        model = TryOnResult
        fields = [
            "id",
            "recommendation",
            "wardrobe_item",
            "person_image_hash",
            "garment_image_hash",
            "category",
            "model_version",
            "result_image",
            "created_at",
        ]
        read_only_fields = fields


class GenerateTryOnRequestSerializer(serializers.Serializer):
    recommendation_id = serializers.IntegerField(
        required=False,
        help_text="ID of the recommendation whose outfit should be tried on."
    )
    wardrobe_item_id = serializers.IntegerField(
        required=False,
        help_text="ID of a specific wardrobe item to try on."
    )
    force_refresh = serializers.BooleanField(
        required=False,
        default=False,
        help_text="Bypass cached TryOnResult and regenerate.",
    )

    def validate(self, data):
        if not data.get("recommendation_id") and not data.get("wardrobe_item_id"):
            raise serializers.ValidationError("Must provide either recommendation_id or wardrobe_item_id.")
        return data
