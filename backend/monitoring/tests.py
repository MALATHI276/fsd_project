"""Tests for the TerraGuard prototype backend.

Covers: threshold boundary classification, ingestion pipeline,
prediction persistence, alert creation, scenario control, API
endpoints, and simulator value generation.
"""

import json

from django.test import TestCase, override_settings

from . import risk
from .models import (
    Alert, Prediction, SensorNode, SensorReading, SimulationState,
)
from .prototype_thresholds import SCENARIOS, THRESHOLDS
from .services import ingest_reading
from .simulator import ensure_default_nodes, generate_reading

NORMAL_VALUES = {
    "tilt": 2.0, "vibration": 0.3,
    "displacement": 8.0, "crack_width": 1.0,
}


def make_node(node_id="T01"):
    return SensorNode.objects.create(
        node_id=node_id, zone="Zone T", lat=0.0, lng=0.0
    )


class BoundaryClassificationTests(TestCase):
    """Values immediately below / at / above each threshold must be
    classified consistently (>= rule: equal counts as higher band)."""

    def test_boundary_rule_all_metrics(self):
        for field, cfg in THRESHOLDS.items():
            base = dict(NORMAL_VALUES)

            # Just below warning -> NORMAL
            below_warn = dict(base)
            below_warn[field] = cfg["warning"] - 0.001
            self.assertEqual(
                risk.predict(below_warn)["metrics"][field]["level"],
                "NORMAL", f"{field} below warning",
            )

            # Exactly at warning -> WARNING
            at_warn = dict(base)
            at_warn[field] = cfg["warning"]
            self.assertEqual(
                risk.predict(at_warn)["metrics"][field]["level"],
                "WARNING", f"{field} at warning",
            )

            # Just above warning (still below critical) -> WARNING
            above_warn = dict(base)
            above_warn[field] = cfg["warning"] + 0.001
            self.assertEqual(
                risk.predict(above_warn)["metrics"][field]["level"],
                "WARNING", f"{field} above warning",
            )

            # Exactly at critical -> CRITICAL
            at_crit = dict(base)
            at_crit[field] = cfg["critical"]
            self.assertEqual(
                risk.predict(at_crit)["metrics"][field]["level"],
                "CRITICAL", f"{field} at critical",
            )

            # Just above critical -> CRITICAL
            above_crit = dict(base)
            above_crit[field] = cfg["critical"] + 0.001
            self.assertEqual(
                risk.predict(above_crit)["metrics"][field]["level"],
                "CRITICAL", f"{field} above critical",
            )

    def test_overall_is_worst_metric(self):
        values = dict(NORMAL_VALUES)
        values["crack_width"] = THRESHOLDS["crack_width"]["critical"]
        result = risk.predict(values)
        self.assertEqual(result["risk_level"], "CRITICAL")
        self.assertEqual(
            result["metrics"]["tilt"]["level"], "NORMAL"
        )

    def test_prediction_is_labeled_prototype(self):
        result = risk.predict(NORMAL_VALUES)
        self.assertIn("prototype", result["model_version"])
        self.assertEqual(result["risk_level"], "NORMAL")


class IngestionPipelineTests(TestCase):
    def setUp(self):
        self.node = make_node()

    def test_reading_prediction_and_persistence(self):
        reading, prediction = ingest_reading(
            node=self.node, source="esp32", **NORMAL_VALUES
        )
        self.assertEqual(prediction.risk_level, "NORMAL")
        self.assertEqual(reading.source, "esp32")
        # Everything persisted in SQLite
        self.assertEqual(SensorReading.objects.count(), 1)
        self.assertEqual(Prediction.objects.count(), 1)
        self.assertEqual(
            Prediction.objects.get().reading, reading
        )
        self.assertEqual(prediction.model_version,
                         risk.BASELINE_MODEL_VERSION)

    def test_alert_created_on_escalation_only(self):
        # NORMAL -> no alert
        ingest_reading(node=self.node, source="simulator",
                       **NORMAL_VALUES)
        self.assertEqual(Alert.objects.count(), 0)

        # WARNING (escalation) -> alert
        warn = dict(NORMAL_VALUES)
        warn["tilt"] = THRESHOLDS["tilt"]["warning"]
        _, pred = ingest_reading(node=self.node, source="simulator",
                                 **warn)
        self.assertEqual(pred.risk_level, "WARNING")
        self.assertEqual(Alert.objects.count(), 1)
        self.assertEqual(Alert.objects.first().level, "WARNING")

        # Still WARNING (no escalation) -> no new alert
        ingest_reading(node=self.node, source="simulator", **warn)
        self.assertEqual(Alert.objects.count(), 1)

        # CRITICAL (escalation) -> new alert
        crit = dict(NORMAL_VALUES)
        crit["vibration"] = THRESHOLDS["vibration"]["critical"]
        _, pred = ingest_reading(node=self.node, source="simulator",
                                 **crit)
        self.assertEqual(pred.risk_level, "CRITICAL")
        self.assertEqual(Alert.objects.count(), 2)

        # Back to NORMAL -> no alert
        ingest_reading(node=self.node, source="simulator",
                       **NORMAL_VALUES)
        self.assertEqual(Alert.objects.count(), 2)


@override_settings(SIMULATOR_ENABLED=False)
class APITests(TestCase):
    def setUp(self):
        ensure_default_nodes()

    def test_ingest_endpoint(self):
        resp = self.client.post(
            "/api/ingest/",
            data=json.dumps({
                "node_id": "N01", **NORMAL_VALUES,
            }),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["prediction"]["risk_level"], "NORMAL")
        self.assertEqual(body["values"]["tilt"], NORMAL_VALUES["tilt"])

    def test_ingest_rejects_bad_data(self):
        resp = self.client.post(
            "/api/ingest/",
            data=json.dumps({"node_id": "N01", "tilt": -1}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)

        resp = self.client.post(
            "/api/ingest/",
            data=json.dumps({"node_id": "NOPE", **NORMAL_VALUES}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 404)

    def test_scenario_control(self):
        resp = self.client.post(
            "/api/simulator/scenario/",
            data=json.dumps({"scenario": "critical"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            SimulationState.get_scenario(), "critical"
        )

        resp = self.client.post(
            "/api/simulator/scenario/",
            data=json.dumps({"scenario": "bogus"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_read_endpoints(self):
        ingest_reading(node=SensorNode.objects.get(node_id="N01"),
                       source="simulator", **NORMAL_VALUES)
        self.assertEqual(self.client.get("/api/latest/").status_code, 200)
        self.assertEqual(
            self.client.get("/api/history/").status_code, 200
        )
        nodes = self.client.get("/api/nodes/").json()["nodes"]
        self.assertEqual(len(nodes), 4)
        summary = self.client.get("/api/summary/").json()
        self.assertEqual(summary["normal"], 1)
        self.assertEqual(summary["active_sensors"], 1)
        self.assertEqual(self.client.get("/api/alerts/").status_code, 200)
        self.assertEqual(
            self.client.get("/api/thresholds/").status_code, 200
        )

    def test_frontend_served(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"TERRAGUARD", resp.content)


class SimulatorGenerationTests(TestCase):
    def test_scenarios_stay_in_intended_bands(self):
        """Generated values should classify as intended for every
        metric, allowing small boundary bleed from jitter."""
        import random

        node = make_node("S01")
        rng = random.Random(42)
        for scenario, expected in (
            ("normal", "NORMAL"),
            ("warning", "WARNING"),
            ("critical", "CRITICAL"),
        ):
            for _ in range(20):
                values = generate_reading(node, scenario, rng)
                level = risk.predict(values)["risk_level"]
                # Allow a single metric to jitter across a boundary,
                # but the dominant scenario band must hold overall.
                self.assertEqual(level, expected,
                                 f"{scenario}: {values}")

    def test_scenario_profiles_cover_all_metrics(self):
        for name in ("normal", "warning", "critical"):
            self.assertIn(name, SCENARIOS)
            for field in ("tilt", "vibration", "displacement",
                          "crack_width"):
                self.assertIn(field, SCENARIOS[name])
