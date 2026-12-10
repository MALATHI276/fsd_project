/* =========================================================
   TERRAGUARD FRONTEND
   JavaScript — API-driven prototype

   ALL sensor data comes from the Django backend:
       simulator/ESP32 -> /api/ingest/ -> SQLite -> prediction
       -> this frontend polls /api/* endpoints.

   The frontend NEVER generates sensor values itself and NEVER
   calculates risk — it displays the classification returned by
   Django (prototype threshold baseline).
========================================================= */

const API = ""; // same origin as the Django server
const POLL_MS = 3000;

let selectedNode = "N01";
let thresholdsInfo = null;


/* =========================================================
   1. LOGIN
========================================================= */

const loginForm = document.getElementById("loginForm");
const loginScreen = document.getElementById("loginScreen");
const app = document.getElementById("app");
const loginError = document.getElementById("loginError");

loginForm.addEventListener("submit", function (event) {
    event.preventDefault();

    const username = document.getElementById("username").value.trim();
    const password = document.getElementById("password").value.trim();

    /* Demo login (prototype — Django auth not wired yet). */
    if (username === "operator" && password === "terraguard") {
        loginScreen.classList.add("hidden");
        app.classList.remove("hidden");
        initializeDashboard();
    } else {
        loginError.textContent = "Incorrect username or password.";
    }
});


/* =========================================================
   2. LOGOUT
========================================================= */

document.getElementById("logoutButton").addEventListener("click", function () {
    app.classList.add("hidden");
    loginScreen.classList.remove("hidden");
    document.getElementById("loginForm").reset();
});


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

async function apiPost(path, body) {
    const response = await fetch(API + path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
    });
    if (!response.ok) {
        throw new Error("POST " + path + " -> " + response.status);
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

const LEVEL_COLORS = {
    NORMAL: "#22c55e",
    WARNING: "#eab308",
    CRITICAL: "#ef4444",
};

function updateCharts(readings) {
    if (!displacementChart || !vibrationChart) return;

    const labels = readings.map(function (r) { return fmtTime(r.timestamp); });
    displacementChart.data.labels = labels;
    displacementChart.data.datasets[0].data =
        readings.map(function (r) { return r.displacement; });
    vibrationChart.data.labels = labels;
    vibrationChart.data.datasets[0].data =
        readings.map(function (r) { return r.vibration; });

    const level = readings.length
        ? readings[readings.length - 1].prediction.risk_level
        : "NORMAL";
    const color = LEVEL_COLORS[level] || LEVEL_COLORS.NORMAL;
    displacementChart.data.datasets[0].borderColor = color;
    vibrationChart.data.datasets[0].borderColor = color;

    displacementChart.update();
    vibrationChart.update();
}


/* =========================================================
   7. SENSOR CARDS (values + backend-returned classification)
========================================================= */

const METRIC_UI = {
    tilt: { value: "tiltValue", status: "tiltStatus", unit: "°" },
    vibration: { value: "vibrationValue", status: "vibrationStatus", unit: " g" },
    displacement: { value: "displacementValue", status: "displacementStatus", unit: " mm" },
    crack_width: { value: "crackValue", status: "crackStatus", unit: " mm" },
};

function updateSensorCards(reading) {
    if (!reading) return;

    const label = document.getElementById("nodeReadingLabel");
    label.textContent =
        "Latest readings from sensor node " + reading.node_id +
        " (" + reading.zone + ") — prototype risk: " +
        (reading.prediction ? reading.prediction.risk_level : "—") +
        " • source: " + reading.source;

    Object.keys(METRIC_UI).forEach(function (field) {
        const ui = METRIC_UI[field];
        const metric = reading.prediction.metrics[field];
        document.getElementById(ui.value).textContent =
            reading[field].toFixed(2) + ui.unit;

        const statusEl = document.getElementById(ui.status);
        if (metric) {
            statusEl.textContent = metric.level;
            statusEl.className = "status-" + metric.level.toLowerCase();
        }
    });
}


/* =========================================================
   8. SUMMARY / TABLE / ALERTS / MAP updates from API data
========================================================= */

function updateSummary(summary) {
    document.getElementById("normalZones").textContent = summary.normal;
    document.getElementById("warningZones").textContent = summary.warning;
    document.getElementById("criticalZones").textContent = summary.critical;
    document.getElementById("activeSensors").textContent = summary.active_sensors;
}

function updateSensorTable(nodes) {
    const tbody = document.getElementById("sensorTableBody");
    tbody.innerHTML = "";

    nodes.forEach(function (n) {
        const level = (n.latest_level || "NORMAL").toLowerCase();
        const badgeClass = level === "warning" ? "warning"
            : level === "critical" ? "critical" : "normal";
        const badgeText = n.latest_level || "No data";
        const lastData = n.latest_reading
            ? fmtDateTime(n.latest_reading.timestamp)
            : "—";

        const tr = document.createElement("tr");
        tr.innerHTML =
            "<td>" + n.node_id + "</td>" +
            "<td>" + n.zone + "</td>" +
            '<td><span class="badge ' + badgeClass + '">' +
            badgeText + "</span></td>" +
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
    const lvl = (level || "NORMAL").toUpperCase();
    return '<span class="alert-badge ' + lvl.toLowerCase() + '">' +
        lvl + "</span>";
}

function alertItemHtml(a) {
    const level = (a.level || "NORMAL").toLowerCase();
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
    const recent = document.getElementById("recentAlerts");
    recent.innerHTML = alerts.length
        ? alerts.slice(0, 5).map(alertItemHtml).join("")
        : '<div class="alert-item normal">' + levelBadge("NORMAL") +
          '<div class="alert-body"><strong>No alerts</strong>' +
          '<p class="alert-metrics">System operating normally</p></div>' +
          "<time>—</time></div>";

    const page = document.getElementById("alertsPage");
    page.innerHTML = alerts.length
        ? alerts.map(function (a) {
            const level = (a.level || "NORMAL").toLowerCase();
            return (
                '<div class="big-alert ' + level + '">' +
                levelBadge(a.level) +
                '<div class="alert-body">' +
                "<h3>" + escapeHtml(a.node_id) + " • " +
                escapeHtml(a.zone) + "</h3>" +
                '<p class="alert-metrics">' +
                escapeHtml(formatMetrics(a.values) || a.message) +
                "</p>" +
                "<strong>Prototype risk prediction</strong></div>" +
                "<time>" + fmtTime(a.created_at) + "</time></div>"
            );
        }).join("")
        : '<div class="big-alert normal">' + levelBadge("NORMAL") +
          '<div class="alert-body"><h3>System Normal</h3>' +
          '<p class="alert-metrics">No alerts recorded.</p>' +
          "<strong>Status: NORMAL</strong></div>" +
          "<time>—</time></div>";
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
        const level = n.latest_level || "NORMAL";
        const color = LEVEL_COLORS[level] || LEVEL_COLORS.NORMAL;
        let marker = mapMarkers[n.node_id];

        if (!marker) {
            marker = L.circleMarker([n.lat, n.lng], {
                radius: 10, color: color, weight: 2,
                fillColor: color, fillOpacity: 0.6,
            }).addTo(mineMap);
            marker.bindPopup(
                "<strong>Sensor " + n.node_id + "</strong><br>" +
                "Zone: " + n.zone + "<br>" +
                "Status: " + level + " (prototype)"
            );
            mapMarkers[n.node_id] = marker;
        } else {
            marker.setStyle({ color: color, fillColor: color });
            marker.setPopupContent(
                "<strong>Sensor " + n.node_id + "</strong><br>" +
                "Zone: " + n.zone + "<br>" +
                "Status: " + level + " (prototype)"
            );
        }
    });
}


/* =========================================================
   10. SIMULATOR CONTROLS
========================================================= */

const scenarioSelect = document.getElementById("scenarioSelect");

scenarioSelect.addEventListener("change", async function () {
    const scenario = scenarioSelect.value;
    try {
        await apiPost("/api/simulator/scenario/", { scenario: scenario });
    } catch (e) {
        console.error("Failed to set scenario", e);
    }
});

async function loadSimulatorInfo() {
    try {
        const info = await apiGet("/api/simulator/state/");
        scenarioSelect.value = info.scenario;
        if (!info.enabled) {
            scenarioSelect.disabled = true;
        }
    } catch (e) {
        console.error("Simulator status unavailable", e);
    }
}


/* =========================================================
   11. NODE SELECTION + POLLING
========================================================= */

const nodeSelect = document.getElementById("nodeSelect");

nodeSelect.addEventListener("change", function () {
    selectedNode = nodeSelect.value;
    poll(); // refresh immediately for the newly selected node
});

async function poll() {
    try {
        const [latest, history, summary, alerts, nodes] =
            await Promise.all([
                apiGet("/api/latest/?node_id=" + selectedNode),
                apiGet("/api/history/?node_id=" + selectedNode + "&limit=12"),
                apiGet("/api/summary/"),
                apiGet("/api/alerts/?limit=10"),
                apiGet("/api/nodes/"),
            ]);

        if (latest.reading) {
            updateSensorCards(latest.reading);
        }
        updateCharts(history.readings || []);
        updateSummary(summary);
        updateAlerts(alerts.alerts || []);
        updateSensorTable(nodes.nodes || []);
        updateMap(nodes.nodes || []);
    } catch (e) {
        console.error("Poll failed", e);
    }
}


/* =========================================================
   12. INITIALIZE DASHBOARD
========================================================= */

let dashboardInitialized = false;
let pollTimer = null;

function initializeDashboard() {
    if (dashboardInitialized) return;

    createCharts();
    createMineMap();
    loadSimulatorInfo();
    poll();
    pollTimer = setInterval(poll, POLL_MS);

    dashboardInitialized = true;
}
