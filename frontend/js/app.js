/* =========================================================
   TERRAGUARD FRONTEND
   JavaScript — API-driven prototype

   ALL sensor data comes from the Django backend:
       data source -> /api/ingest/ -> SQLite -> AI analyser
       (monitoring/analyzer.py, jcf-knn-v2) -> Prediction/Alert
       -> this frontend polls /api/* endpoints every 3 s.

   The frontend NEVER generates sensor values itself and NEVER
   calculates risk — it displays whatever classification the
   backend provides (NORMAL / ANOMALY, or nothing yet).
========================================================= */

const API = ""; // same origin as the Django server
const POLL_MS = 3000;

let selectedNode = "N01";


/* =========================================================
   1. LOGIN — prototype client-side session persistence.

   DEMO ONLY: there is no backend authentication. On successful
   login we store a single boolean flag in sessionStorage so a
   page refresh inside the same tab keeps the dashboard open.
   The PASSWORD IS NEVER STORED — only the flag
   "terraguard_authenticated" = "1". sessionStorage dies with the
   tab, so closing the tab logs the user out. This is NOT real
   auth and must be replaced before any deployment.
========================================================= */

const SESSION_KEY = "terraguard_authenticated";
const SESSION_VALUE = "1";

const loginForm = document.getElementById("loginForm");
const loginScreen = document.getElementById("loginScreen");
const app = document.getElementById("app");
const loginError = document.getElementById("loginError");

function hasSession() {
    try {
        return sessionStorage.getItem(SESSION_KEY) === SESSION_VALUE;
    } catch (e) {
        return false; // storage unavailable -> require login
    }
}

function setSession() {
    try {
        sessionStorage.setItem(SESSION_KEY, SESSION_VALUE);
    } catch (e) { /* storage unavailable — session just won't persist */ }
}

function clearSession() {
    try {
        sessionStorage.removeItem(SESSION_KEY);
    } catch (e) { /* ignore */ }
}

loginForm.addEventListener("submit", function (event) {
    event.preventDefault();

    const username = document.getElementById("username").value.trim();
    const password = document.getElementById("password").value.trim();

    /* Demo login (prototype — Django auth not wired yet). */
    if (username === "operator" && password === "terraguard") {
        setSession();
        loginScreen.classList.add("hidden");
        app.classList.remove("hidden");
        initializeDashboard();
    } else {
        // Failed login must NOT create a session flag.
        loginError.textContent = "Incorrect username or password.";
    }
});


/* =========================================================
   2. LOGOUT
========================================================= */

document.getElementById("logoutButton").addEventListener("click", function () {
    clearSession();
    stopPolling();               // halt the 3 s poll loop
    if (typeof TG_BUZZER !== "undefined") TG_BUZZER.silence();  // stop buzzer
    app.classList.add("hidden");
    loginScreen.classList.remove("hidden");
    document.getElementById("loginForm").reset();
});

/* Wire the "Stop Buzzer" buttons once — they acknowledge ONLY
   the current confirmed-risk episode (see buzzer.js). */
(function bindBuzzerButtons() {
    ["workerStopBuzzer", "workerLargeStopBuzzer"].forEach(function (id) {
        var btn = document.getElementById(id);
        if (btn && typeof TG_BUZZER !== "undefined") {
            btn.addEventListener("click", function () {
                TG_BUZZER.acknowledge();
                updateWorkerSafety(lastSafety);
            });
        }
    });
})();


/* =========================================================
   3. NAVIGATION
========================================================= */

const navigationButtons = document.querySelectorAll(".nav-button");
const viewButtons = document.querySelectorAll(".view-button");

navigationButtons.forEach(function (button) {
    button.addEventListener("click", function () {
        showSection(button.getAttribute("data-section"));
    });
});

viewButtons.forEach(function (button) {
    button.addEventListener("click", function () {
        showSection(button.getAttribute("data-section"));
    });
});

function showSection(sectionId) {
    document.querySelectorAll(".page-section").forEach(function (section) {
        section.classList.remove("active-section");
    });

    const selectedSection = document.getElementById(sectionId);
    if (selectedSection) {
        selectedSection.classList.add("active-section");
    }

    navigationButtons.forEach(function (button) {
        button.classList.remove("active");
        if (button.getAttribute("data-section") === sectionId) {
            button.classList.add("active");
        }
    });

    if (sectionId === "mapSection" && mineMap) {
        setTimeout(function () { mineMap.invalidateSize(); }, 200);
    }
}


/* =========================================================
   4. API HELPERS
========================================================= */

async function apiGet(path) {
    const response = await fetch(API + path);
    if (!response.ok) {
        throw new Error("GET " + path + " -> " + response.status);
    }
    return response.json();
}

function fmtTime(iso) {
    if (!iso) return "--:--";
    const d = new Date(iso);
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function fmtDateTime(iso) {
    if (!iso) return "--:--:--";
    const d = new Date(iso);
    return d.toLocaleTimeString([], {
        hour: "2-digit", minute: "2-digit", second: "2-digit",
    });
}


/* =========================================================
   5. CURRENT TIME
========================================================= */

function updateTime() {
    document.getElementById("currentTime").textContent =
        new Date().toLocaleTimeString();
}
setInterval(updateTime, 1000);
updateTime();


/* =========================================================
   6. CHART.JS
========================================================= */

let displacementChart;
let vibrationChart;

function createCharts() {
    displacementChart = new Chart(
        document.getElementById("displacementChart"),
        {
            type: "line",
            data: {
                labels: [],
                datasets: [{
                    label: "Displacement (mm)",
                    data: [],
                    borderWidth: 2,
                    tension: 0.3,
                    fill: false,
                }],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                scales: { y: { beginAtZero: true } },
            },
        }
    );

    vibrationChart = new Chart(
        document.getElementById("vibrationChart"),
        {
            type: "line",
            data: {
                labels: [],
                datasets: [{
                    label: "Vibration (g)",
                    data: [],
                    borderWidth: 2,
                    tension: 0.3,
                    fill: false,
                }],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                scales: { y: { beginAtZero: true } },
            },
        }
    );
}

// Status colours come from the shared normalizer (status.js) so
// every UI element agrees: NORMAL green, ANOMALY red, WARNING
// amber, CRITICAL red, UNKNOWN/missing gray.
function statusColor(level) {
    return TG_STATUS.statusColor(level);
}

function updateCharts(readings) {
    if (!displacementChart || !vibrationChart) return;

    const labels = readings.map(function (r) { return fmtTime(r.timestamp); });
    displacementChart.data.labels = labels;
    displacementChart.data.datasets[0].data =
        readings.map(function (r) { return r.displacement; });
    vibrationChart.data.labels = labels;
    vibrationChart.data.datasets[0].data =
        readings.map(function (r) { return r.vibration; });

    const lastPred = readings.length
        ? readings[readings.length - 1].prediction
        : null;
    const color = statusColor(lastPred ? lastPred.risk_level : null);
    displacementChart.data.datasets[0].borderColor = color;
    vibrationChart.data.datasets[0].borderColor = color;

    displacementChart.update();
    vibrationChart.update();
}


/* =========================================================
   7. SENSOR CARDS (values + backend-returned classification)
========================================================= */

const METRIC_UI = {
    temperature: { value: "temperatureValue", status: "temperatureStatus", unit: " °C" },
    tilt: { value: "tiltValue", status: "tiltStatus", unit: "°" },
    vibration: { value: "vibrationValue", status: "vibrationStatus", unit: " g" },
    displacement: { value: "displacementValue", status: "displacementStatus", unit: " mm" },
    crack_width: { value: "crackValue", status: "crackStatus", unit: " mm" },
};

function updateSensorCards(reading) {
    if (!reading) return;

    const pred = reading.prediction;
    let aiText = "awaiting AI analysis";
    if (pred) {
        aiText = "AI: " + pred.risk_level;
        if (pred.confidence !== null && pred.confidence !== undefined) {
            aiText += " (rarity " + Number(pred.confidence).toFixed(2) + ")";
        }
        if (pred.model_version) {
            aiText += " • " + pred.model_version;
        }
    }

    const label = document.getElementById("nodeReadingLabel");
    label.textContent =
        "Latest readings from sensor node " + reading.node_id +
        " (" + reading.zone + ") — " + aiText +
        " • source: " + reading.source;

    // The AI emits ONE prediction per reading (not per metric), so
    // every metric card shows the node's overall AI status. With
    // no prediction the chips stay gray "—" (UNKNOWN), never green.
    const nodeStatus = pred ? pred.risk_level : null;
    const statusText = pred ? TG_STATUS.normalizeStatus(nodeStatus)
                            : "—";
    const statusCls = "status-" + TG_STATUS.statusKey(nodeStatus);

    Object.keys(METRIC_UI).forEach(function (field) {
        const ui = METRIC_UI[field];
        const raw = reading[field];
        document.getElementById(ui.value).textContent =
            (raw === null || raw === undefined)
                ? "—"
                : Number(raw).toFixed(2) + ui.unit;

        const statusEl = document.getElementById(ui.status);
        statusEl.textContent = statusText;
        statusEl.className = pred ? statusCls : "status-unknown";
    });
}


/* =========================================================
   8. SUMMARY / TABLE / ALERTS / MAP updates from API data
========================================================= */

function updateSummary(summary) {
    document.getElementById("normalZones").textContent = summary.normal || 0;
    document.getElementById("anomalyZones").textContent = summary.anomaly || 0;
    document.getElementById("criticalZones").textContent = summary.critical || 0;
    document.getElementById("activeSensors").textContent = summary.active_sensors || 0;
}

function updateSensorTable(nodes) {
    const tbody = document.getElementById("sensorTableBody");
    tbody.innerHTML = "";

    nodes.forEach(function (n) {
        const status = TG_STATUS.normalizeStatus(n.latest_level);
        const badgeText = n.latest_level || "No analysis";
        const lastData = n.latest_reading
            ? fmtDateTime(n.latest_reading.timestamp)
            : "—";

        const tr = document.createElement("tr");
        tr.innerHTML =
            "<td>" + n.node_id + "</td>" +
            "<td>" + n.zone + "</td>" +
            '<td><span class="badge ' + status.toLowerCase() + '">' +
            escapeHtml(badgeText) + "</span></td>" +
            "<td>—</td><td>—</td>" +
            "<td>" + lastData + "</td>";
        tbody.appendChild(tr);
    });
}

/* Alert rendering — clean, professional cards.
   Values come from the API (`values`, rounded server-side);
   `message` is only a fallback for older payloads. */

const METRIC_LABELS = {
    tilt: { label: "Tilt", unit: "°" },
    vibration: { label: "Vibration", unit: "g" },
    displacement: { label: "Displacement", unit: "mm" },
    crack_width: { label: "Crack width", unit: "mm" },
};

function formatMetrics(values) {
    if (!values) return "";
    return Object.keys(METRIC_LABELS).map(function (field) {
        const v = values[field];
        if (v === undefined || v === null) return null;
        const m = METRIC_LABELS[field];
        return m.label + ": " + Number(v).toFixed(2) + " " + m.unit;
    }).filter(Boolean).join("  ·  ");
}

function levelBadge(level) {
    // Missing/unknown levels render a gray UNKNOWN badge —
    // never silently NORMAL.
    const s = TG_STATUS.normalizeStatus(level);
    return '<span class="alert-badge ' + s.toLowerCase() + '">' +
        s + "</span>";
}

function alertItemHtml(a) {
    const level = TG_STATUS.statusKey(a.level);
    return (
        '<div class="alert-item ' + level + '">' +
        levelBadge(a.level) +
        '<div class="alert-body">' +
        "<strong>" + escapeHtml(a.node_id) + " • " +
        escapeHtml(a.zone) + "</strong>" +
        '<p class="alert-metrics">' +
        escapeHtml(formatMetrics(a.values) || a.message) +
        "</p></div>" +
        "<time>" + fmtTime(a.created_at) + "</time></div>"
    );
}

function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
        return {
            "&": "&amp;", "<": "&lt;", ">": "&gt;",
            '"': "&quot;", "'": "&#39;",
        }[c];
    });
}

function updateAlerts(alerts) {
    const emptyItem =
        '<div class="alert-item unknown">' + levelBadge(null) +
        '<div class="alert-body"><strong>No alerts</strong>' +
        '<p class="alert-metrics">No alert records</p></div>' +
        "<time>—</time></div>";

    const recent = document.getElementById("recentAlerts");
    recent.innerHTML = alerts.length
        ? alerts.slice(0, 5).map(alertItemHtml).join("")
        : emptyItem;

    const emptyBig =
        '<div class="big-alert unknown">' + levelBadge(null) +
        '<div class="alert-body"><h3>No alerts</h3>' +
        '<p class="alert-metrics">No alert records.</p>' +
        "<strong>Status: UNKNOWN</strong></div>" +
        "<time>—</time></div>";

    const page = document.getElementById("alertsPage");
    page.innerHTML = alerts.length
        ? alerts.map(function (a) {
            const level = TG_STATUS.statusKey(a.level);
            return (
                '<div class="big-alert ' + level + '">' +
                levelBadge(a.level) +
                '<div class="alert-body">' +
                "<h3>" + escapeHtml(a.node_id) + " • " +
                escapeHtml(a.zone) + "</h3>" +
                '<p class="alert-metrics">' +
                escapeHtml(formatMetrics(a.values) || a.message) +
                "</p>" +
                "<strong>Recorded alert</strong></div>" +
                "<time>" + fmtTime(a.created_at) + "</time></div>"
            );
        }).join("")
        : emptyBig;
}


/* =========================================================
   9. LEAFLET MAP — markers driven by /api/nodes/
========================================================= */

/* =========================================================
   MAP TILE PROVIDER — single place to change later.

   OpenStreetMap's standard tile servers (tile.openstreetmap.org)
   returned "403 Access blocked" because this app's traffic did
   not comply with the OSM Tile Usage Policy. CARTO basemaps
   (basemaps.cartocdn.com) now require an API key. We do NOT work
   around either restriction.

   Instead we use Esri's ArcGIS Online "World Street Map" tile
   service — a legitimate, free basemap intended for development
   and light use, with NO API key or registration required.
   Requirements followed:
     - the required Esri/data-provider attribution is rendered on
       the map by Leaflet's attribution control,
     - usage stays within Esri's free dev/light-use terms.

   To switch providers later, change ONLY this object. Any
   Leaflet-compatible XYZ template works, e.g.:
     "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
         (OSM tile policy applies — heavy/automated use is blocked)
     "https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png"
         (OpenTopoMap — free dev use, attribution required)
     "https://server.arcgisonline.com/ArcGIS/rest/services/
      World_Imagery/MapServer/tile/{z}/{y}/{x}"
         (Esri World Imagery — satellite view, same terms)
   Always keep a valid `attribution` string — it is a licence
   requirement, not decoration.
========================================================= */

const MAP_TILE_LAYER = {
    // Esri World Street Map — keyless, free for development use.
    // Endpoint verified: returns HTTP 200 image/jpeg tiles.
    url: "https://server.arcgisonline.com/ArcGIS/rest/services/" +
         "World_Street_Map/MapServer/tile/{z}/{y}/{x}",
    options: {
        attribution:
            "Tiles &copy; Esri &mdash; Esri, DeLorme, NAVTEQ, USGS, " +
            "Intermap, iPC, NRCAN, Esri Japan, METI, Esri China " +
            "(Hong Kong), Esri (Thailand), TomTom, 2012",
        maxZoom: 19,
    },
};

let mineMap;
let mapMarkers = {}; // node_id -> L.circleMarker

function createMineMap() {
    mineMap = L.map("mineMap").setView([20.5937, 78.9629], 5);

    L.tileLayer(MAP_TILE_LAYER.url, MAP_TILE_LAYER.options)
        .addTo(mineMap);

    L.marker([20.5950, 78.9600]).addTo(mineMap)
        .bindPopup("<strong>LoRa Gateway</strong><br>Status: Prototype");
}

function updateMap(nodes) {
    if (!mineMap) return;

    nodes.forEach(function (n) {
        const status = TG_STATUS.normalizeStatus(n.latest_level);
        const color = TG_STATUS.statusColor(n.latest_level);
        let marker = mapMarkers[n.node_id];

        if (!marker) {
            marker = L.circleMarker([n.lat, n.lng], {
                radius: 10, color: color, weight: 2,
                fillColor: color, fillOpacity: 0.6,
            }).addTo(mineMap);
            marker.bindPopup(
                "<strong>Sensor " + n.node_id + "</strong><br>" +
                "Zone: " + n.zone + "<br>" +
                "Status: " + status
            );
            mapMarkers[n.node_id] = marker;
        } else {
            marker.setStyle({ color: color, fillColor: color });
            marker.setPopupContent(
                "<strong>Sensor " + n.node_id + "</strong><br>" +
                "Zone: " + n.zone + "<br>" +
                "Status: " + status
            );
        }
    });
}


/* =========================================================
   10. NODE SELECTION + POLLING
========================================================= */

const nodeSelect = document.getElementById("nodeSelect");

nodeSelect.addEventListener("change", function () {
    selectedNode = nodeSelect.value;
    poll(); // refresh immediately for the newly selected node
});

/* Worker Safety — driven ONLY by /api/worker-safety/, which is
   computed from each active node's LATEST prediction (never the
   Alerts table, so historical anomalies cannot keep it red).
   API status strings: "SAFE" | "RISK DETECTED" | "STATUS UNKNOWN". */

const WORKER_STATUS = {
    "SAFE": { key: "normal", label: "SAFE", icon: "✓" },
    "RISK DETECTED": { key: "anomaly", label: "RISK DETECTED", icon: "!" },
    "STATUS UNKNOWN": { key: "unknown", label: "STATUS UNKNOWN", icon: "?" },
};

function workerStatusMeta(status) {
    return WORKER_STATUS[status] || WORKER_STATUS["STATUS UNKNOWN"];
}

function workerSafetyMessage(data) {
    const meta = workerStatusMeta(data.status);
    if (data.status === "RISK DETECTED") {
        const total = data.node_count !== undefined
            ? data.node_count : (data.nodes || []).length;
        const count = data.anomaly_count !== undefined
            ? data.anomaly_count : (data.at_risk || []).length;
        const nodes = (data.at_risk || []).map(function (n) {
            return n.node_id + " (" + n.zone + ")";
        }).join(", ");
        return count + " of " + total +
            " nodes currently showing ANOMALY" +
            (nodes ? " — affected: " + nodes : "");
    }
    if (data.status === "STATUS UNKNOWN") {
        const missing = (data.unknown || []).length;
        return missing
            ? missing + " node(s) lack current AI analysis."
            : "No active sensor analysis available.";
    }
    return "All " + (data.nodes || []).length +
        " active nodes report NORMAL — no evacuation alert active.";
}

let lastSafety = null;   // latest /api/worker-safety/ payload

function updateWorkerSafety(data) {
    lastSafety = data;
    const meta = workerStatusMeta(data.status);
    const color = TG_STATUS.statusColor(meta.key);
    const msg = workerSafetyMessage(data);

    // Dashboard panel
    const box = document.getElementById("workerStatusBox");
    if (box) {
        box.className = "worker-status " + meta.key;
        document.getElementById("workerStatusIcon").textContent =
            meta.icon;
        document.getElementById("workerStatusTitle").textContent =
            meta.label;
        document.getElementById("workerStatusTitle").style.color = color;
        document.getElementById("workerStatusIcon").style.background =
            color;
        document.getElementById("workerStatusMsg").textContent = msg;
    }

    // Dedicated Worker Safety page
    const card = document.getElementById("workerLargeCard");
    if (card) {
        card.className = "worker-large-card " + meta.key;
        const face = document.getElementById("workerWatchFace");
        face.style.background = color + "22";
        face.style.borderColor = color;
        const check = document.getElementById("workerWatchCheck");
        check.textContent = meta.icon;
        check.style.color = color;
        const title = document.getElementById("workerLargeTitle");
        title.textContent = meta.label;
        title.style.color = color;
        document.getElementById("workerLargeMsg").textContent = msg;
        document.getElementById("workerNodesCount").textContent =
            data.node_count !== undefined
                ? data.node_count : (data.nodes || []).length;
        document.getElementById("workerAtRiskCount").textContent =
            data.anomaly_count !== undefined
                ? data.anomaly_count : (data.at_risk || []).length;
        document.getElementById("workerUnknownCount").textContent =
            (data.unknown || []).length;

        const affected = document.getElementById("workerAffected");
        const list = (data.at_risk || []).concat(data.unknown || []);
        affected.innerHTML = list.length
            ? '<div class="worker-affected-list">' + list.map(function (n) {
                const s = TG_STATUS.normalizeStatus(n.risk_level);
                return '<span class="badge ' + s.toLowerCase() + '">' +
                    escapeHtml(n.node_id) + " • " + escapeHtml(n.zone) +
                    " — " + s + "</span>";
            }).join("") + "</div>"
            : "";
    }

    /* Buzzer panel — visible only during a confirmed-risk episode.
       "Stop Buzzer" acknowledges ONLY this episode; once acked the
       panel shows "Buzzer acknowledged" until recovery resets it. */
    const risk = data.status === "RISK DETECTED";
    const acked = typeof TG_BUZZER !== "undefined" &&
        TG_BUZZER.isAcknowledged();
    [
        ["workerBuzzerPanel", "workerStopBuzzer", "workerBuzzerAck"],
        ["workerLargeBuzzerPanel", "workerLargeStopBuzzer",
         "workerLargeBuzzerAck"],
    ].forEach(function (ids) {
        const panel = document.getElementById(ids[0]);
        const btn = document.getElementById(ids[1]);
        const ack = document.getElementById(ids[2]);
        if (!panel) return;
        panel.classList.toggle("hidden", !risk);
        if (btn) btn.classList.toggle("hidden", !risk || acked);
        if (ack) {
            ack.textContent = "Buzzer acknowledged";
            ack.classList.toggle("hidden", !risk || !acked);
        }
    });
}

async function poll() {
    try {
        const [latest, history, summary, alerts, nodes, safety] =
            await Promise.all([
                apiGet("/api/latest/?node_id=" + selectedNode),
                apiGet("/api/history/?node_id=" + selectedNode + "&limit=12"),
                apiGet("/api/summary/"),
                apiGet("/api/alerts/?limit=10"),
                apiGet("/api/nodes/"),
                apiGet("/api/worker-safety/"),
            ]);

        if (latest.reading) {
            updateSensorCards(latest.reading);
        }
        updateCharts(history.readings || []);
        updateSummary(summary);
        updateAlerts(alerts.alerts || []);
        updateSensorTable(nodes.nodes || []);
        updateMap(nodes.nodes || []);
        updateWorkerSafety(safety);

        // Risk buzzer: episode-based. SAFE -> RISK DETECTED starts
        // it; "Stop Buzzer" acknowledges only this episode; polls
        // never restart an acknowledged/sounding episode; recovery
        // to SAFE resets the ack so a new episode sounds again.
        if (typeof TG_BUZZER !== "undefined") {
            TG_BUZZER.evaluate(safety);
        }
    } catch (e) {
        console.error("Poll failed", e);
    }
}


/* =========================================================
   11. INITIALIZE DASHBOARD + POLLING LIFECYCLE

   Exactly ONE poll interval may exist at any time:
   startPolling() is idempotent, stopPolling() clears it.
   Charts/map are created once (dashboardInitialized) — they
   survive logout because the DOM nodes persist; re-login just
   restarts polling.
========================================================= */

let dashboardInitialized = false;
let pollTimer = null;

function startPolling() {
    if (pollTimer !== null) return; // never duplicate intervals
    poll();
    pollTimer = setInterval(poll, POLL_MS);
}

function stopPolling() {
    if (pollTimer !== null) {
        clearInterval(pollTimer);
        pollTimer = null;
    }
}

function initializeDashboard() {
    if (!dashboardInitialized) {
        createCharts();
        createMineMap();
        dashboardInitialized = true;
    }
    startPolling();
}

/* =========================================================
   12. SESSION RESTORE — prototype client-side persistence.

   If the sessionStorage flag exists (same tab, still open),
   skip the login screen and boot the dashboard directly.
   Refreshing the page therefore keeps the user logged in.
   The flag holds NO credentials — only "authenticated"=1.
========================================================= */

if (hasSession()) {
    loginScreen.classList.add("hidden");
    app.classList.remove("hidden");
    initializeDashboard();
}
