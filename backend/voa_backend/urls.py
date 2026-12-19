from django.contrib import admin
from django.urls import path, include, re_path
from django.conf import settings
from django.views.static import serve

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/auth/", include("accounts.urls")),
    path("api/wardrobe/", include("wardrobe.urls")),
    path("api/recommendations/", include("recommendations.urls")),
    path("api/travel/", include("travel.urls")),
    path("api/favorites/", include("favorites.urls")),
    path("api/clothing/", include("clothing_detection.urls")),
    path("api/tryon/", include("virtual_tryon.urls")),
    re_path(r"^media/(?P<path>.*)$", serve, {"document_root": settings.MEDIA_ROOT}),
]

