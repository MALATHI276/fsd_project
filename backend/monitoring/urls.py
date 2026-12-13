from django.urls import path

from . import views

urlpatterns = [
    path("ingest/", views.ingest, name="ingest"),
    path("latest/", views.latest, name="latest"),
    path("history/", views.history, name="history"),
    path("nodes/", views.nodes, name="nodes"),
    path("summary/", views.summary, name="summary"),
    path("worker-safety/", views.worker_safety, name="worker_safety"),
    path("alerts/", views.alerts, name="alerts"),
]
