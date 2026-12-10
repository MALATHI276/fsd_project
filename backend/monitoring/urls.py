from django.urls import path

from . import views

urlpatterns = [
    path("ingest/", views.ingest, name="ingest"),
    path("latest/", views.latest, name="latest"),
    path("history/", views.history, name="history"),
    path("nodes/", views.nodes, name="nodes"),
    path("summary/", views.summary, name="summary"),
    path("alerts/", views.alerts, name="alerts"),
    path("thresholds/", views.thresholds, name="thresholds"),
    path("simulator/state/", views.simulator_state, name="simulator_state"),
    path("simulator/scenario/", views.set_scenario, name="set_scenario"),
]
