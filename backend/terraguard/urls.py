"""TerraGuard URL configuration."""

from django.urls import include, path

from monitoring import views as monitoring_views

urlpatterns = [
    path("api/", include("monitoring.urls")),
    # Frontend (prototype single-page app)
    path("", monitoring_views.index, name="index"),
    path("<path:path>", monitoring_views.frontend_file, name="frontend_file"),
]
