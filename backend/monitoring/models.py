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
    temperature = models.FloatField(null=True, blank=True)  # °C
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
            "temperature": self.temperature,
            "tilt": self.tilt,
            "vibration": self.vibration,
            "displacement": self.displacement,
            "crack_width": self.crack_width,
        }


class Prediction(models.Model):
    """AI analysis result produced for a SensorReading.

    The dedicated anomaly-detection model (``monitoring.analyzer``,
    trained offline on the Jharia Coalfield displacement dataset)
    writes one Prediction per reading. ``risk_level`` holds the
    neutral labels ``NORMAL`` / ``ANOMALY`` for new predictions;
    legacy ``WARNING`` / ``CRITICAL`` values remain on historical
    rows. ``confidence`` stores the model's anomaly rarity score.
    ``factors`` keeps the feature values and score metadata so
    results stay explainable.
    """

    LEVELS = [
        ("NORMAL", "Normal"),
        ("ANOMALY", "Anomaly"),
        # legacy labels kept so historical rows stay valid
        ("WARNING", "Warning"),
        ("CRITICAL", "Critical"),
    ]

    reading = models.OneToOneField(
        SensorReading, on_delete=models.CASCADE, related_name="prediction"
    )
    risk_level = models.CharField(max_length=10, choices=LEVELS)
    confidence = models.FloatField(null=True, blank=True)
    factors = models.JSONField(default=dict)
    model_version = models.CharField(max_length=128)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class Alert(models.Model):
    """A notification generated from an AI-detected anomaly.

    Created when a node's prediction transitions INTO ``ANOMALY``
    (onset only, so the feed is not spammed every tick). Historical
    threshold-era alerts are preserved.
    """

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
