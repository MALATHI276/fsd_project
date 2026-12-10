from django.apps import AppConfig


class MonitoringConfig(AppConfig):
    name = "monitoring"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        """Start the backend sensor simulator thread (prototype).

        The thread only runs when SIMULATOR_ENABLED is true and is a
        daemon, so it never blocks shutdown. When real ESP32 hardware
        is connected, disable it via TERRAGUARD_SIMULATOR=0 — the
        ingestion endpoint remains unchanged.
        """
        from django.conf import settings

        if settings.SIMULATOR_ENABLED:
            from .simulator import start_simulator

            start_simulator()
