from django.db import models


class SensorNode(models.Model):
    """A deployed (or simulated) sensor node."""

    node_id = models.CharField(max_length=16, unique=True)  # e.g. "N01"
    zone = models.CharField(max_length=32)
    lat = models.FloatField()
    lng = models.FloatField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["node_id"]

    def __str__(self):
        return f"{self.node_id} ({self.zone})"


class SensorReading(models.Model):
    """One raw sensor sample.

    ``source`` records where the sample came from: "simulator" for
    the backend prototype simulator, later "esp32" (or similar) for
    real hardware feeding the same ingestion pipeline.
    """

    SOURCE_SIMULATOR = "simulator"
    SOURCE_ESP32 = "esp32"
    SOURCES = [
        (SOURCE_SIMULATOR, "Simulator"),
        (SOURCE_ESP32, "ESP32"),
    ]

    node = models.ForeignKey(
        SensorNode, on_delete=models.CASCADE, related_name="readings"
    )
    tilt = models.FloatField()          # degrees
    vibration = models.FloatField()     # g
    displacement = models.FloatField()  # mm
    crack_width = models.FloatField()   # mm
    source = models.CharField(
        max_length=16, choices=SOURCES, default=SOURCE_SIMULATOR
    )
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-timestamp"]
        indexes = [models.Index(fields=["node", "-timestamp"])]

    def metric_values(self):
        return {
            "tilt": self.tilt,
            "vibration": self.vibration,
            "displacement": self.displacement,
            "crack_width": self.crack_width,
        }


class Prediction(models.Model):
    """Risk classification produced for a SensorReading.

    ``factors`` stores the per-metric breakdown returned by the
    predictor so the result is fully explainable.
    """

    LEVELS = [("NORMAL", "Normal"), ("WARNING", "Warning"),
              ("CRITICAL", "Critical")]

    reading = models.OneToOneField(
        SensorReading, on_delete=models.CASCADE, related_name="prediction"
    )
    risk_level = models.CharField(max_length=10, choices=LEVELS)
    factors = models.JSONField(default=dict)
    model_version = models.CharField(max_length=128)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class Alert(models.Model):
    """A notification generated when a node's risk escalates."""

    LEVELS = Prediction.LEVELS

    node = models.ForeignKey(
        SensorNode, on_delete=models.CASCADE, related_name="alerts"
    )
    reading = models.ForeignKey(
        SensorReading, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="alerts",
    )
    level = models.CharField(max_length=10, choices=LEVELS)
    message = models.TextField()
    acknowledged = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class SimulationState(models.Model):
    """Singleton holding the active simulator scenario.

    Persisted in SQLite so the chosen scenario survives a server
    restart (restart-persistence requirement).
    """

    scenario = models.CharField(max_length=16)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"SimulationState({self.scenario})"

    @classmethod
    def get_scenario(cls):
        from .prototype_thresholds import DEFAULT_SCENARIO

        state = cls.objects.first()
        if state is None:
            state = cls.objects.create(scenario=DEFAULT_SCENARIO)
        return state.scenario

    @classmethod
    def set_scenario(cls, scenario):
        state = cls.objects.first()
        if state is None:
            state = cls(scenario=scenario)
        else:
            state.scenario = scenario
        state.save()
        return state.scenario
