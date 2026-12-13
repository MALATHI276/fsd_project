"""Tests for the TerraGuard backend.

Covers: sensor-reading ingestion (temperature + 4 metrics),
persistence, the continuous simulator stream, the AI anomaly
analysis pipeline (Prediction/Alert creation, failure resilience),
API endpoints, and frontend serving.
"""

import json
from unittest import mock

from django.test import TestCase, override_settings

from .models import (
    Alert, Prediction, SensorNode, SensorReading,
)
from .services import ingest_reading
from .simulator import ensure_default_nodes, generate_reading
from .stream_config import METRIC_FIELDS, STREAM_LIMITS

NORMAL_VALUES = {
    "temperature": 30.0,
    "tilt": 2.0, "vibration": 0.3,
    "displacement": 8.0, "crack_width": 1.0,
}


def make_node(node_id="T01"):
    return SensorNode.objects.create(
        node_id=node_id, zone="Zone T", lat=0.0, lng=0.0
    )


class IngestionPipelineTests(TestCase):
    def setUp(self):
        self.node = make_node()

    def test_reading_and_ai_prediction_persisted(self):
        """Ingest stores the reading AND the AI analyser writes
        exactly one Prediction with confidence + metadata."""
        reading = ingest_reading(
            node=self.node, source="esp32", **NORMAL_VALUES
        )
        self.assertEqual(reading.source, "esp32")
        self.assertEqual(reading.temperature, NORMAL_VALUES["temperature"])
        self.assertEqual(reading.tilt, NORMAL_VALUES["tilt"])
        self.assertEqual(SensorReading.objects.count(), 1)

        self.assertEqual(Prediction.objects.count(), 1)
        pred = Prediction.objects.get()
        self.assertEqual(pred.reading, reading)
        self.assertIn(pred.risk_level, ("NORMAL", "ANOMALY"))
        self.assertIsNotNone(pred.confidence)
        self.assertEqual(pred.model_version, "jcf-knn-v2")
        self.assertIn("features", pred.factors)

    def test_one_prediction_per_reading(self):
        for _ in range(3):
            ingest_reading(node=self.node, source="simulator",
                           **NORMAL_VALUES)
        self.assertEqual(SensorReading.objects.count(), 3)
        self.assertEqual(Prediction.objects.count(), 3)

    def test_ai_failure_does_not_stop_ingestion(self):
        """If the model/artifact is unavailable, the reading is
        still stored and no Prediction is created."""
        with mock.patch(
            "monitoring.analyzer._get_artifact", return_value=None
        ):
            reading = ingest_reading(
                node=self.node, source="esp32", **NORMAL_VALUES
            )
        self.assertEqual(SensorReading.objects.count(), 1)
        self.assertEqual(Prediction.objects.count(), 0)
        self.assertEqual(reading.temperature, 30.0)

    def test_ai_exception_does_not_stop_ingestion(self):
        with mock.patch(
            "monitoring.analyzer.analyze_reading",
            side_effect=RuntimeError("boom"),
        ):
            ingest_reading(node=self.node, source="esp32",
                           **NORMAL_VALUES)
        self.assertEqual(SensorReading.objects.count(), 1)
        self.assertEqual(Prediction.objects.count(), 0)

    def test_alert_created_on_anomaly_onset(self):
        """An alert is created when a node transitions INTO
        ANOMALY, and not repeated while it stays anomalous."""
        # Drive the node into an anomalous regime: displacement
        # alternating between extremes produces huge series
        # volatility + incoherent trend.
        alerts_before = Alert.objects.count()
        preds = []
        for i in range(6):
            vals = dict(NORMAL_VALUES)
            vals["displacement"] = 400.0 if i % 2 == 0 else 5.0
            ingest_reading(node=self.node, source="simulator", **vals)
            preds.append(
                Prediction.objects.order_by("-id").first()
            )
        levels = [p.risk_level for p in preds]
        # The wild sequence should eventually flag ANOMALY.
        self.assertIn("ANOMALY", levels)
        # Exactly one alert per onset transition.
        new_alerts = Alert.objects.count() - alerts_before
        anomaly_runs = sum(
            1 for i, lv in enumerate(levels)
            if lv == "ANOMALY" and (i == 0 or levels[i-1] != "ANOMALY")
        )
        self.assertEqual(new_alerts, anomaly_runs)

    def test_alert_onset_recovery_reonset(self):
        """ANOMALY -> NORMAL produces no alert; a later
        NORMAL -> ANOMALY transition creates a NEW alert."""
        def disp(i):
            # calm / wild / calm / wild phases
            if 12 <= i < 20 or 32 <= i < 40:
                return 400.0 if i % 2 == 0 else 5.0
            return 8.0

        alerts_before = Alert.objects.count()
        levels = []
        for i in range(40):
            vals = dict(NORMAL_VALUES)
            vals["displacement"] = disp(i)
            r = ingest_reading(node=self.node, source="simulator",
                               **vals)
            levels.append(Prediction.objects.get(reading=r).risk_level)

        expected_onsets = sum(
            1 for i, lv in enumerate(levels)
            if lv == "ANOMALY" and (i == 0 or levels[i-1] != "ANOMALY")
        )
        self.assertEqual(
            Alert.objects.count() - alerts_before, expected_onsets
        )
        # The wild phases must actually have produced anomalies,
        # otherwise the test proves nothing.
        self.assertGreater(expected_onsets, 0)


class AIModelPipelineTests(TestCase):
    """Verifies the live inference pipeline end-to-end: features
    evolve per reading, scores are compared against the saved
    model threshold, and every reading gets exactly one
    Prediction with full factor metadata."""

    def setUp(self):
        self.node = make_node()

    def _ingest_series(self, n, disp_fn):
        preds = []
        for i in range(n):
            vals = dict(NORMAL_VALUES)
            vals["displacement"] = disp_fn(i)
            r = ingest_reading(node=self.node, source="simulator",
                               **vals)
            preds.append(Prediction.objects.get(reading=r))
        return preds

    def test_exactly_one_prediction_per_reading(self):
        self._ingest_series(5, lambda i: 8.0 + i)
        self.assertEqual(SensorReading.objects.count(), 5)
        self.assertEqual(Prediction.objects.count(), 5)

    def test_model_scores_vary_across_readings(self):
        """KNN distances must change as the input pattern changes —
        a constant score would mean features are static/broken."""
        preds = self._ingest_series(15, lambda i: 8.0 + i * 0.37)
        scores = {p.factors["model_score"] for p in preds}
        self.assertGreater(len(scores), 1,
                           "model_score identical for all readings")

    def test_factors_contain_model_metadata(self):
        preds = self._ingest_series(3, lambda i: 8.0)
        expected_q = {
            "displacement_level", "displacement_trend",
            "series_volatility",
        }
        for p in preds:
            f = p.factors
            self.assertEqual(set(f["quantiles"].keys()), expected_q)
            self.assertIn("model_score", f)
            self.assertIn("threshold", f)
            self.assertEqual(
                set(f["features"].keys()), expected_q
            )
            self.assertEqual(p.model_version, "jcf-knn-v2")
            self.assertIn(p.risk_level, ("NORMAL", "ANOMALY"))

    def test_score_threshold_direction(self):
        """predict() flags ANOMALY iff score >= threshold_ — verify
        stored labels agree with the saved threshold."""
        preds = self._ingest_series(10, lambda i: 8.0 + i * 0.5)
        for p in preds:
            score = p.factors["model_score"]
            thr = p.factors["threshold"]
            expected = "ANOMALY" if score >= thr else "NORMAL"
            self.assertEqual(p.risk_level, expected,
                             f"score={score} thr={thr}")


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
        self.assertEqual(body["values"]["temperature"], 30.0)
        self.assertEqual(body["values"]["tilt"], NORMAL_VALUES["tilt"])
        # AI prediction is returned inline when the model ran.
        self.assertIsNotNone(body["prediction"])
        self.assertIn(
            body["prediction"]["risk_level"], ("NORMAL", "ANOMALY")
        )
        self.assertIsNotNone(body["prediction"]["confidence"])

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

    def test_removed_endpoints_are_gone(self):
        """Scenario + threshold endpoints were removed in cleanup."""
        self.assertEqual(
            self.client.get("/api/thresholds/").status_code, 404
        )
        self.assertEqual(
            self.client.get("/api/simulator/state/").status_code, 404
        )
        self.assertEqual(
            self.client.post(
                "/api/simulator/scenario/",
                data=json.dumps({"scenario": "critical"}),
                content_type="application/json",
            ).status_code,
            404,
        )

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
        # One node produced a reading -> active; its AI prediction
        # lands in exactly one of the level counters.
        self.assertEqual(summary["active_sensors"], 1)
        total = (summary["normal"] + summary["anomaly"] +
                 summary["warning"] + summary["critical"])
        self.assertEqual(total, 1)
        self.assertEqual(self.client.get("/api/alerts/").status_code, 200)

    def test_history_includes_temperature_and_prediction(self):
        ingest_reading(node=SensorNode.objects.get(node_id="N01"),
                       source="simulator", **NORMAL_VALUES)
        readings = self.client.get(
            "/api/history/?node_id=N01"
        ).json()["readings"]
        self.assertEqual(len(readings), 1)
        r = readings[0]
        self.assertEqual(r["temperature"], NORMAL_VALUES["temperature"])
        self.assertEqual(r["tilt"], NORMAL_VALUES["tilt"])
        self.assertIsNotNone(r["prediction"])
        self.assertIn(
            r["prediction"]["risk_level"], ("NORMAL", "ANOMALY")
        )
        self.assertIsNotNone(r["prediction"]["confidence"])

    def test_frontend_served(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"TERRAGUARD", resp.content)


class SimulatorStreamTests(TestCase):
    """The simulator produces a continuous autonomous stream —
    values evolve smoothly, stay in physical bounds, and vary
    between consecutive ticks. It must NOT target any risk band."""

    def setUp(self):
        import monitoring.simulator as sim
        sim._stream_state.clear()

    def test_values_within_physical_bounds(self):
        import random

        node = make_node("S01")
        rng = random.Random(7)
        for _ in range(50):
            values = generate_reading(node, rng)
            for field in METRIC_FIELDS:
                self.assertIn(field, values)
                self.assertGreaterEqual(values[field], 0.0)
                self.assertLessEqual(
                    values[field], STREAM_LIMITS[field]
                )
                self.assertTrue(
                    values[field] == values[field]  # not NaN
                )

    def test_all_five_metrics_generated(self):
        import random

        node = make_node("S02")
        values = generate_reading(node, random.Random(3))
        for field in [
            "temperature", "tilt", "vibration",
            "displacement", "crack_width",
        ]:
            self.assertIn(field, values)

    def test_consecutive_readings_vary(self):
        import random

        node = make_node("S03")
        rng = random.Random(11)
        prev = generate_reading(node, rng)
        changed = False
        for _ in range(10):
            cur = generate_reading(node, rng)
            if any(
                abs(cur[f] - prev[f]) > 1e-9 for f in METRIC_FIELDS
            ):
                changed = True
            prev = cur
        self.assertTrue(changed, "stream produced identical readings")

    def test_stream_is_smooth_not_jumpy(self):
        """Mean-reverting walk: typical per-tick deltas stay within
        noise scale; only rare deviation impulses exceed it."""
        import random

        from .stream_config import STREAM_NOISE_SIGMA

        node = make_node("S04")
        rng = random.Random(13)
        prev = generate_reading(node, rng)
        deltas = {f: [] for f in METRIC_FIELDS}
        for _ in range(60):
            cur = generate_reading(node, rng)
            for f in METRIC_FIELDS:
                deltas[f].append(abs(cur[f] - prev[f]))
            prev = cur

        for f in METRIC_FIELDS:
            sigma = STREAM_NOISE_SIGMA[f]
            ds = sorted(deltas[f])
            median = ds[len(ds) // 2]
            self.assertLess(median, sigma,
                            f"{f} median delta {median} vs sigma {sigma}")
            jumps = sum(1 for d in ds if d > 5 * sigma)
            self.assertLess(
                jumps / len(ds), 0.10,
                f"{f}: {jumps}/{len(ds)} large jumps",
            )

    def test_nodes_have_distinct_streams(self):
        import random

        n1, n2 = make_node("D01"), make_node("D02")
        rng = random.Random(17)
        v1 = generate_reading(n1, rng)
        v2 = generate_reading(n2, rng)
        self.assertNotEqual(v1, v2)


class CumulativeDisplacementTests(TestCase):
    """The displacement stream is a CUMULATIVE integrated-drift
    process (JCF CUMUL.DISP. semantics), not the old mean-reverting
    jitter. Rare temporary events perturb the RAW stream only —
    the simulator never assigns AI labels."""

    def setUp(self):
        import monitoring.simulator as sim
        sim._stream_state.clear()
        sim._event_state.clear()

    def _series(self, node, n, seed=3, **overrides):
        import random
        import monitoring.simulator as sim
        for k, v in overrides.items():
            setattr(sim, k, v)
        rng = random.Random(seed)
        return [
            generate_reading(node, rng)["displacement"]
            for _ in range(n)
        ]

    def tearDown(self):
        import monitoring.simulator as sim
        import monitoring.stream_config as sc
        sim._stream_state.clear()
        sim._event_state.clear()
        # restore production event config after overrides
        sim.STREAM_EVENT_PROBABILITY = sc.STREAM_EVENT_PROBABILITY
        sim.STREAM_EVENT_KINDS = sc.STREAM_EVENT_KINDS
        sim.STREAM_EVENT_DURATION = sc.STREAM_EVENT_DURATION
        sim.STREAM_EVENT_STALL_RATE = sc.STREAM_EVENT_STALL_RATE
        sim.STREAM_EVENT_REVERSAL_RATE = (
            sc.STREAM_EVENT_REVERSAL_RATE)
        sim.STREAM_EVENT_VOL_MULT = sc.STREAM_EVENT_VOL_MULT

    def test_displacement_is_cumulative_not_jitter(self):
        """Ordinary stream: displacement trends upward steadily
        (sustained subsidence), not oscillating around a baseline."""
        node = make_node("C01")
        series = self._series(node, 60, seed=5,
                              STREAM_EVENT_PROBABILITY=0.0)
        # net growth over the run is large and positive
        self.assertGreater(series[-1] - series[0], 20.0)
        # and it is NOT a tight mean-reverting jitter: the series
        # std is dominated by the drift ramp, values keep rising
        self.assertGreater(series[-1], series[0] + 15.0)

    def test_displacement_stays_in_bounds(self):
        node = make_node("C02")
        series = self._series(node, 80, seed=9,
                              STREAM_EVENT_PROBABILITY=0.0)
        for v in series:
            self.assertGreaterEqual(v, 0.0)
            self.assertLessEqual(v, STREAM_LIMITS["displacement"])

    def test_simulator_never_assigns_ai_labels(self):
        """generate_reading returns raw metric values only — no
        risk_level / prediction / label keys anywhere."""
        import random
        node = make_node("C03")
        rng = random.Random(1)
        for _ in range(10):
            values = generate_reading(node, rng)
            self.assertEqual(
                set(values.keys()), set(METRIC_FIELDS)
            )
            for k in values:
                self.assertNotIn("risk", k)
                self.assertNotIn("label", k)
                self.assertNotIn("anomal", k)

    def test_no_scenario_system(self):
        """The removed scenario machinery must not exist."""
        import monitoring.simulator as sim
        import monitoring.stream_config as sc
        self.assertFalse(
            hasattr(sim, "SCENARIOS") or hasattr(sc, "SCENARIOS")
        )
        import inspect
        src = inspect.getsource(sim) + inspect.getsource(sc)
        self.assertNotIn("scenario", src.lower())

    def test_no_threshold_classifier(self):
        """The old threshold classifier must not exist: no
        monitoring.risk module, no THRESHOLDS table, no baseline
        predictor classes."""
        import importlib.util
        import monitoring.services as services
        import monitoring.analyzer as analyzer
        self.assertIsNone(
            importlib.util.find_spec("monitoring.risk")
        )
        for mod in (services, analyzer):
            src = open(mod.__file__).read()
            self.assertNotIn("THRESHOLDS", src)
            self.assertNotIn("ThresholdBaseline", src)
            self.assertNotIn("MLModelPredictor", src)
            self.assertNotIn("from .risk import", src)
            self.assertNotIn("import risk", src)

    def test_temporary_event_changes_raw_pattern(self):
        """A forced stall event flattens the displacement increments
        (raw stream change) — it does NOT set any label."""
        import random
        import monitoring.simulator as sim
        node = make_node("C04")
        # ordinary phase
        ordinary = self._series(node, 30, seed=11,
                                STREAM_EVENT_PROBABILITY=0.0)
        # now force stall events every tick-check
        sim.STREAM_EVENT_PROBABILITY = 1.0
        sim.STREAM_EVENT_KINDS = ("stall",)
        sim.STREAM_EVENT_STALL_RATE = 0.02
        stall = self._series(node, 30, seed=11,
                             STREAM_EVENT_PROBABILITY=1.0)
        # during stall the cumulative curve flattens: last-10
        # increments near zero vs ordinary sustained growth
        d_ord = ordinary[-1] - ordinary[-10]
        d_stall = stall[-1] - stall[-10]
        self.assertLess(d_stall, d_ord * 0.4)

    def test_event_recovers_after_end(self):
        """After an event ends the OU pulls the rate back to drift
        — displacement resumes growing (natural recovery)."""
        import random
        import monitoring.simulator as sim
        node = make_node("C05")
        sim._stream_state.clear()
        sim._event_state.clear()
        sim.STREAM_EVENT_PROBABILITY = 1.0
        sim.STREAM_EVENT_KINDS = ("stall",)
        sim.STREAM_EVENT_DURATION = (5, 5)
        sim.STREAM_EVENT_STALL_RATE = 0.02
        rng = random.Random(21)
        # burn-in then let events stop (prob back to 0 via direct
        # state clear + probability restore inside loop is messy;
        # instead: run stall ticks, then clear event state and run
        # ordinary ticks)
        for _ in range(25):
            generate_reading(node, rng)
        sim._event_state.clear()
        sim.STREAM_EVENT_PROBABILITY = 0.0
        post = [
            generate_reading(node, rng)["displacement"]
            for _ in range(30)
        ]
        # recovery: displacement grows again on average
        self.assertGreater(post[-1] - post[0], 5.0)


class WorkerSafetyTests(TestCase):
    """GET /api/worker-safety/ — computed ONLY from each active
    node's LATEST reading -> Prediction. Historical alerts must
    never influence the current status."""

    def _node_with_reading(self, node_id, level=None, age=None):
        """Create node + one SensorReading; optionally attach a
        Prediction with the given risk_level."""
        node = SensorNode.objects.create(
            node_id=node_id, zone="Zone " + node_id,
            lat=0.0, lng=0.0,
        )
        reading = SensorReading.objects.create(
            node=node, **NORMAL_VALUES,
        )
        if level is not None:
            Prediction.objects.create(
                reading=reading, risk_level=level,
                confidence=0.5, factors={},
                model_version="test",
            )
        return node, reading

    def _get(self):
        return self.client.get("/api/worker-safety/").json()

    def test_safe_when_all_latest_normal(self):
        for nid in ("W01", "W02"):
            self._node_with_reading(nid, "NORMAL")
        body = self._get()
        self.assertEqual(body["status"], "SAFE")
        self.assertEqual(body["at_risk"], [])
        self.assertEqual(len(body["nodes"]), 2)
        self.assertEqual(body["anomaly_count"], 0)
        self.assertEqual(body["node_count"], 2)

    def test_single_anomaly_is_safe_not_risk(self):
        """Confirmed risk needs >= 2 anomalous nodes: exactly one
        anomalous node must stay SAFE."""
        self._node_with_reading("W01", "NORMAL")
        self._node_with_reading("W02", "ANOMALY")
        self._node_with_reading("W03", "NORMAL")
        body = self._get()
        self.assertEqual(body["status"], "SAFE")
        self.assertEqual(body["anomaly_count"], 1)
        self.assertEqual(body["node_count"], 3)
        # the single anomalous node is still reported for display
        self.assertEqual(len(body["at_risk"]), 1)
        self.assertEqual(body["at_risk"][0]["node_id"], "W02")

    def test_risk_when_two_or_more_anomalous(self):
        self._node_with_reading("W01", "NORMAL")
        self._node_with_reading("W02", "ANOMALY")
        self._node_with_reading("W03", "ANOMALY")
        body = self._get()
        self.assertEqual(body["status"], "RISK DETECTED")
        self.assertEqual(body["anomaly_count"], 2)
        self.assertEqual(body["node_count"], 3)
        self.assertEqual(len(body["at_risk"]), 2)
        ids = {n["node_id"] for n in body["at_risk"]}
        self.assertEqual(ids, {"W02", "W03"})
        zones = {n["zone"] for n in body["at_risk"]}
        self.assertEqual(zones, {"Zone W02", "Zone W03"})

    def _add_reading(self, node, level):
        """Append a newer reading (+prediction) to an existing node
        so it becomes the node's LATEST state."""
        reading = SensorReading.objects.create(node=node, **NORMAL_VALUES)
        if level is not None:
            Prediction.objects.create(
                reading=reading, risk_level=level, confidence=0.5,
                factors={}, model_version="test",
            )
        return reading

    def test_risk_escalates_and_deescalates(self):
        """2 -> 3 anomalous nodes stays RISK (same episode); one
        recovering below 2 -> SAFE. The buzzer episode logic lives
        in the frontend — the API just reports confirmed state."""
        n1 = self._node_with_reading("W01", "ANOMALY")[0]
        n2 = self._node_with_reading("W02", "ANOMALY")[0]
        n3 = self._node_with_reading("W03", "NORMAL")[0]

        body = self._get()
        self.assertEqual(body["status"], "RISK DETECTED")
        self.assertEqual(body["anomaly_count"], 2)

        # third node turns anomalous -> still RISK, count grows
        self._add_reading(n3, "ANOMALY")
        body = self._get()
        self.assertEqual(body["status"], "RISK DETECTED")
        self.assertEqual(body["anomaly_count"], 3)

        # W03 recovers -> back to 2 anomalies -> still RISK
        self._add_reading(n3, "NORMAL")
        body = self._get()
        self.assertEqual(body["status"], "RISK DETECTED")
        self.assertEqual(body["anomaly_count"], 2)

        # W02 recovers -> only 1 anomaly -> SAFE
        self._add_reading(n2, "NORMAL")
        body = self._get()
        self.assertEqual(body["status"], "SAFE")
        self.assertEqual(body["anomaly_count"], 1)


    def test_unknown_when_analysis_missing(self):
        # reading exists but AI produced no prediction
        self._node_with_reading("W01", None)
        self._node_with_reading("W02", "NORMAL")
        body = self._get()
        self.assertEqual(body["status"], "STATUS UNKNOWN")
        self.assertEqual(len(body["unknown"]), 1)
        self.assertEqual(body["unknown"][0]["node_id"], "W01")

    def test_no_nodes_is_unknown_not_safe(self):
        body = self._get()
        self.assertEqual(body["status"], "STATUS UNKNOWN")

    def test_historical_anomaly_does_not_keep_risk(self):
        """An old ANOMALY prediction + alert on an OLDER reading
        must not affect current state once the latest is NORMAL."""
        node = SensorNode.objects.create(
            node_id="W09", zone="Zone W09", lat=0.0, lng=0.0,
        )
        old = SensorReading.objects.create(
            node=node, **NORMAL_VALUES,
        )
        Prediction.objects.create(
            reading=old, risk_level="ANOMALY", confidence=0.9,
            factors={}, model_version="test",
        )
        Alert.objects.create(
            node=node, reading=old, level="ANOMALY",
            message="old anomaly",
        )
        # now the LATEST reading is NORMAL
        new = SensorReading.objects.create(
            node=node, **NORMAL_VALUES,
        )
        Prediction.objects.create(
            reading=new, risk_level="NORMAL", confidence=0.1,
            factors={}, model_version="test",
        )
        body = self._get()
        self.assertEqual(body["status"], "SAFE")
        # the historical alert still exists (alerts are history)
        self.assertEqual(Alert.objects.count(), 1)

    def test_latest_prediction_wins_over_older_anomaly(self):
        node = SensorNode.objects.create(
            node_id="W10", zone="Zone W10", lat=0.0, lng=0.0,
        )
        r1 = SensorReading.objects.create(node=node, **NORMAL_VALUES)
        Prediction.objects.create(
            reading=r1, risk_level="ANOMALY", confidence=0.9,
            factors={}, model_version="test",
        )
        r2 = SensorReading.objects.create(node=node, **NORMAL_VALUES)
        Prediction.objects.create(
            reading=r2, risk_level="NORMAL", confidence=0.1,
            factors={}, model_version="test",
        )
        body = self._get()
        self.assertEqual(body["status"], "SAFE")

    def test_risk_returns_after_new_anomaly_onset(self):
        """ANOMALY -> NORMAL -> ANOMALY cycle on TWO nodes: safety
        flips back to RISK DETECTED on the new simultaneous
        anomalies (a NEW confirmed-risk episode)."""
        nodes = []
        for nid in ("W11", "W12"):
            nodes.append(SensorNode.objects.create(
                node_id=nid, zone="Zone " + nid, lat=0.0, lng=0.0,
            ))
        for node in nodes:
            for lvl in ("ANOMALY", "NORMAL", "ANOMALY"):
                r = SensorReading.objects.create(
                    node=node, **NORMAL_VALUES,
                )
                Prediction.objects.create(
                    reading=r, risk_level=lvl, confidence=0.5,
                    factors={}, model_version="test",
                )
        body = self._get()
        self.assertEqual(body["status"], "RISK DETECTED")
        self.assertEqual(body["anomaly_count"], 2)
        ids = {n["node_id"] for n in body["at_risk"]}
        self.assertEqual(ids, {"W11", "W12"})
