/* Frontend tests — runnable with plain Node, no deps:
   node frontend/tests/run_tests.js

   status.test.js  : TG_STATUS normalization -> CSS class/colour
   app.test.js     : login session persistence, logout, polling
*/

"use strict";

const path = require("path");
const fs = require("fs");
const assert = require("assert");

let passed = 0;
let failed = 0;

function test(name, fn) {
    try {
        fn();
        passed++;
        console.log("  PASS", name);
    } catch (e) {
        failed++;
        console.log("  FAIL", name, "-", e.message);
    }
}

/* ------------------------------------------------------------------
   1. STATUS NORMALIZATION (status.js — pure functions)
------------------------------------------------------------------- */

const TG_STATUS = require(path.join(
    __dirname, "..", "js", "status.js"
));

console.log("status.js:");

test("NORMAL -> normal/green", () => {
    assert.strictEqual(TG_STATUS.normalizeStatus("NORMAL"), "NORMAL");
    assert.strictEqual(TG_STATUS.statusKey("NORMAL"), "normal");
    assert.strictEqual(TG_STATUS.statusColor("NORMAL"), "#22c55e");
});

test("ANOMALY -> anomaly/red", () => {
    assert.strictEqual(TG_STATUS.normalizeStatus("ANOMALY"), "ANOMALY");
    assert.strictEqual(TG_STATUS.statusKey("ANOMALY"), "anomaly");
    assert.strictEqual(TG_STATUS.statusColor("ANOMALY"), "#ef4444");
});

test("WARNING -> warning/amber (historical)", () => {
    assert.strictEqual(TG_STATUS.normalizeStatus("WARNING"), "WARNING");
    assert.strictEqual(TG_STATUS.statusKey("WARNING"), "warning");
    assert.strictEqual(TG_STATUS.statusColor("WARNING"), "#eab308");
});

test("CRITICAL -> critical/red (historical)", () => {
    assert.strictEqual(TG_STATUS.normalizeStatus("CRITICAL"), "CRITICAL");
    assert.strictEqual(TG_STATUS.statusKey("CRITICAL"), "critical");
    assert.strictEqual(
        TG_STATUS.statusColor("CRITICAL"), "#dc2626");
});

test("null / missing / garbage -> UNKNOWN gray, NEVER NORMAL", () => {
    for (const bad of [null, undefined, "", "  ", "NO_ANALYSIS",
                       "unknown", "garbage", 0, {}]) {
        assert.strictEqual(
            TG_STATUS.normalizeStatus(bad), "UNKNOWN",
            "input " + JSON.stringify(bad) + " should be UNKNOWN");
        assert.strictEqual(TG_STATUS.statusKey(bad), "unknown");
        assert.strictEqual(
            TG_STATUS.statusColor(bad), "#9ca3af");
    }
});

test("case-insensitive levels normalize correctly", () => {
    assert.strictEqual(TG_STATUS.statusKey("anomaly"), "anomaly");
    assert.strictEqual(TG_STATUS.statusKey("Critical"), "critical");
    assert.strictEqual(TG_STATUS.statusKey(" normal "), "unknown");
});

test("statusClass builds prefixed classes", () => {
    assert.strictEqual(
        TG_STATUS.statusClass("badge", "ANOMALY"), "badge anomaly");
    assert.strictEqual(
        TG_STATUS.statusClass("alert-item", null),
        "alert-item unknown");
});

/* ------------------------------------------------------------------
   2. APP.JS — session persistence + polling lifecycle
   Minimal DOM/browser shim; app.js is eval'd fresh per scenario.
------------------------------------------------------------------- */

console.log("app.js (session + polling):");

const APP_JS = path.join(__dirname, "..", "js", "app.js");

function makeEl(id) {
    const classes = new Set();
    const el = {
        id: id || "",
        style: {},
        dataset: {},
        value: "",
        textContent: "",
        innerHTML: "",
        children: [],
        classList: {
            add: (c) => classes.add(c),
            remove: (c) => classes.delete(c),
            contains: (c) => classes.has(c),
            toggle: (c, force) => {
                const want = force === undefined
                    ? !classes.has(c) : !!force;
                if (want) classes.add(c); else classes.delete(c);
                return want;
            },
        },
        _classes: classes,
        listeners: {},
        addEventListener(type, fn) {
            (this.listeners[type] = this.listeners[type] || []).push(fn);
        },
        dispatch(type, ev) {
            (this.listeners[type] || []).forEach((f) => f(ev || {}));
        },
        reset() { this.value = ""; },
        appendChild(c) { this.children.push(c); },
        setAttribute() {}, getAttribute() { return null; },
        // Leaflet / Chart stubs
        bindPopup() { return this; },
        addTo() { return this; },
        setStyle() {}, setPopupContent() {},
        invalidateSize() {},
    };
    // className setter mirrors real DOM: replaces all classes.
    Object.defineProperty(el, "className", {
        get() { return Array.from(classes).join(" "); },
        set(v) {
            classes.clear();
            String(v).split(/\s+/).filter(Boolean)
                .forEach((c) => classes.add(c));
        },
    });
    return el;
}

function installBrowser(sessionStore) {
    const elements = {};
    const intervals = [];   // {fn, ms, id, cleared}
    let nextId = 1;

    global.document = {
        getElementById(id) {
            return elements[id] || (elements[id] = makeEl(id));
        },
        querySelectorAll() { return []; },
        createElement() { return makeEl("tr"); },
    };

    global.sessionStorage = sessionStore;

    global.fetch = () => Promise.resolve({
        ok: true,
        json: () => Promise.resolve({
            reading: null, readings: [], nodes: [], alerts: [],
            normal: 0, anomaly: 0, warning: 0, critical: 0,
            active_sensors: 0,
            status: "SAFE", at_risk: [], unknown: [], nodes: [],
            anomaly_count: 0, node_count: 0,
        }),
    });

    global.Chart = class {
        constructor(el, cfg) { this.data = cfg.data; this.el = el; }
        update() {}
    };

    global.L = {
        map: () => ({ setView: () => ({ invalidateSize() {} }) }),
        tileLayer: () => ({ addTo() {} }),
        marker: () => ({ addTo: () => ({ bindPopup() {} }) }),
        circleMarker: () => ({
            addTo: () => ({
                bindPopup() {}, setStyle() {}, setPopupContent() {},
            }),
        }),
    };

    const realSetInterval = global.setInterval;
    const realClearInterval = global.clearInterval;
    global.setInterval = (fn, ms) => {
        const rec = { fn, ms, id: nextId++, cleared: false };
        intervals.push(rec);
        return rec.id;
    };
    global.clearInterval = (id) => {
        const rec = intervals.find((r) => r.id === id);
        if (rec) rec.cleared = true;
    };

    // Mirror the initial HTML state: #app starts hidden,
    // #loginScreen visible (no "hidden" class).
    const appEl = global.document.getElementById("app");
    appEl.classList.add("hidden");

    // status.js is a separate <script> in the browser — expose its
    // global here so app.js sees the same TG_STATUS object.
    global.TG_STATUS = TG_STATUS;

    return {
        elements,
        getEl: (id) => global.document.getElementById(id),
        pollIntervals: () => intervals.filter((r) => r.ms === 3000),
        activePolls: () =>
            intervals.filter((r) => r.ms === 3000 && !r.cleared).length,
        restore() {
            global.setInterval = realSetInterval;
            global.clearInterval = realClearInterval;
        },
    };
}

function loadApp() {
    const src = fs.readFileSync(APP_JS, "utf8");
    const exports_ = {};
    const factory = new Function(
        "module", "exports",
        src + "\n;module.exports = {" +
        "hasSession, setSession, clearSession," +
        "initializeDashboard, startPolling, stopPolling," +
        "updateWorkerSafety, workerStatusMeta, workerSafetyMessage," +
        "get pollTimer() { return pollTimer; }," +
        "get dashboardInitialized() { return dashboardInitialized; }," +
        "loginForm: loginForm," +
        "};"
    );
    const mod = { exports: exports_ };
    factory(mod, mod.exports);
    return mod.exports;
}

function memStorage() {
    const m = {};
    return {
        getItem: (k) => (k in m ? m[k] : null),
        setItem: (k, v) => { m[k] = String(v); },
        removeItem: (k) => { delete m[k]; },
        _map: m,
    };
}

function flush() {
    return new Promise((r) => setImmediate(r));
}

async function scenarioFreshLogin() {
    const store = memStorage();
    const env = installBrowser(store);
    const app = loadApp();

    test("fresh load: login screen shown, app hidden, no polling",
        () => {
            assert.strictEqual(env.elements.loginScreen._classes.has("hidden"), false);
            assert.strictEqual(env.elements.app._classes.has("hidden"), true);
            assert.strictEqual(env.activePolls(), 0);
        });

    test("failed login does NOT set session flag", () => {
        env.getEl("username").value = "operator";
        env.getEl("password").value = "wrong";
        env.getEl("loginForm").dispatch("submit", { preventDefault() {} });
        assert.strictEqual(store.getItem("terraguard_authenticated"), null);
        assert.strictEqual(env.elements.app._classes.has("hidden"), true);
    });

    test("successful login sets flag + starts ONE poll interval", () => {
        env.getEl("username").value = "operator";
        env.getEl("password").value = "terraguard";
        env.getEl("loginForm").dispatch("submit", { preventDefault() {} });
        assert.strictEqual(store.getItem("terraguard_authenticated"), "1");
        assert.strictEqual(env.elements.app._classes.has("hidden"), false);
        assert.strictEqual(env.activePolls(), 1);
    });

    test("re-initialize does not duplicate poll interval", () => {
        app.initializeDashboard();
        app.startPolling();
        assert.strictEqual(env.activePolls(), 1);
    });

    test("password is never written to sessionStorage", () => {
        assert.ok(!Object.keys(store._map).some((k) =>
            /pass/i.test(k)));
        assert.strictEqual(store._map.terraguard_authenticated, "1");
    });

    test("logout clears flag + stops polling + shows login", () => {
        env.elements.logoutButton.dispatch("click");
        assert.strictEqual(store.getItem("terraguard_authenticated"), null);
        assert.strictEqual(env.activePolls(), 0);
        assert.strictEqual(env.elements.app._classes.has("hidden"), true);
        assert.strictEqual(env.elements.loginScreen._classes.has("hidden"), false);
    });

    test("login again after logout -> exactly one active poll", () => {
        env.getEl("username").value = "operator";
        env.getEl("password").value = "terraguard";
        env.getEl("loginForm").dispatch("submit", { preventDefault() {} });
        assert.strictEqual(env.activePolls(), 1);
        assert.strictEqual(env.pollIntervals().length, 2); // 2 created, 1 cleared
    });

    env.restore();
}

async function scenarioRefreshRestore() {
    const store = memStorage();
    store.setItem("terraguard_authenticated", "1"); // simulate prior login
    const env = installBrowser(store);
    loadApp(); // "page reload" — app.js re-executes

    test("refresh with valid flag: skips login, boots dashboard", () => {
        assert.strictEqual(env.elements.loginScreen._classes.has("hidden"), true);
        assert.strictEqual(env.elements.app._classes.has("hidden"), false);
        assert.strictEqual(env.activePolls(), 1);
    });

    test("refresh does not stack poll intervals", () => {
        // poll() may have run once via startPolling; interval count stays 1
        assert.strictEqual(env.pollIntervals().length, 1);
    });

    env.restore();
}

async function scenarioWorkerSafety() {
    const store = memStorage();
    const env = installBrowser(store);
    const app = loadApp();

    console.log("worker safety:");

    test("workerStatusMeta maps all three API states", () => {
        assert.strictEqual(app.workerStatusMeta("SAFE").key, "normal");
        assert.strictEqual(
            app.workerStatusMeta("RISK DETECTED").key, "anomaly");
        assert.strictEqual(
            app.workerStatusMeta("STATUS UNKNOWN").key, "unknown");
        // unknown API strings fall back to UNKNOWN, never SAFE
        assert.strictEqual(
            app.workerStatusMeta("garbage").key, "unknown");
        assert.strictEqual(app.workerStatusMeta(null).key, "unknown");
    });

    test("SAFE renders green normal styling", () => {
        app.updateWorkerSafety({
            status: "SAFE", at_risk: [], unknown: [],
            anomaly_count: 0, node_count: 4,
            nodes: [{ node_id: "N01", zone: "Z1", risk_level: "NORMAL" }],
        });
        const box = env.getEl("workerStatusBox");
        assert.ok(box._classes.has("normal"));
        assert.strictEqual(
            env.getEl("workerStatusTitle").textContent, "SAFE");
        assert.strictEqual(
            env.getEl("workerLargeTitle").textContent, "SAFE");
        assert.strictEqual(String(env.getEl("workerNodesCount").textContent), "4");
        assert.strictEqual(String(env.getEl("workerAtRiskCount").textContent), "0");
        // no buzzer panel in SAFE
        assert.ok(env.getEl("workerBuzzerPanel")._classes.has("hidden"));
        assert.ok(env.getEl("workerLargeBuzzerPanel")._classes.has("hidden"));
    });

    test("RISK DETECTED renders red + X of Y + affected nodes", () => {
        app.updateWorkerSafety({
            status: "RISK DETECTED",
            anomaly_count: 2, node_count: 4,
            at_risk: [
                { node_id: "N01", zone: "Zone A", risk_level: "ANOMALY" },
                { node_id: "N03", zone: "Zone B", risk_level: "ANOMALY" },
            ],
            unknown: [],
            nodes: [
                { node_id: "N01", zone: "Zone A", risk_level: "ANOMALY" },
                { node_id: "N03", zone: "Zone B", risk_level: "ANOMALY" },
            ],
        });
        const box = env.getEl("workerStatusBox");
        assert.ok(box._classes.has("anomaly"));
        assert.ok(!box._classes.has("normal"));
        assert.strictEqual(
            env.getEl("workerStatusTitle").textContent, "RISK DETECTED");
        const msg = env.getEl("workerLargeMsg").textContent;
        assert.ok(msg.includes("2 of 4 nodes currently showing ANOMALY"));
        assert.ok(msg.includes("N01"));
        assert.ok(msg.includes("Zone A"));
        const affected = env.getEl("workerAffected").innerHTML;
        assert.ok(affected.includes("N01"));
        assert.ok(affected.includes("badge anomaly"));
        assert.strictEqual(String(env.getEl("workerAtRiskCount").textContent), "2");
        // buzzer panel visible with Stop Buzzer (not yet acked)
        assert.ok(!env.getEl("workerBuzzerPanel")._classes.has("hidden"));
        assert.ok(!env.getEl("workerStopBuzzer")._classes.has("hidden"));
        assert.ok(env.getEl("workerBuzzerAck")._classes.has("hidden"));
    });

    test("acknowledged episode shows 'Buzzer acknowledged'", () => {
        global.TG_BUZZER = { isAcknowledged: () => true };
        try {
            app.updateWorkerSafety({
                status: "RISK DETECTED", anomaly_count: 2, node_count: 4,
                at_risk: [
                    { node_id: "N01", zone: "Zone A", risk_level: "ANOMALY" },
                    { node_id: "N03", zone: "Zone B", risk_level: "ANOMALY" },
                ],
                unknown: [], nodes: [],
            });
            assert.ok(env.getEl("workerBuzzerAck").textContent.includes("acknowledged"));
            assert.ok(!env.getEl("workerBuzzerAck")._classes.has("hidden"));
            assert.ok(env.getEl("workerStopBuzzer")._classes.has("hidden"));
            // risk styling untouched by acknowledgement
            assert.ok(env.getEl("workerStatusBox")._classes.has("anomaly"));
            assert.strictEqual(
                env.getEl("workerStatusTitle").textContent, "RISK DETECTED");
        } finally {
            delete global.TG_BUZZER;
        }
    });

    test("STATUS UNKNOWN renders gray, never SAFE", () => {
        app.updateWorkerSafety({
            status: "STATUS UNKNOWN",
            at_risk: [],
            unknown: [{ node_id: "N02", zone: "Z2",
                        risk_level: "UNKNOWN" }],
            nodes: [
                { node_id: "N01", zone: "Z1", risk_level: "NORMAL" },
                { node_id: "N02", zone: "Z2", risk_level: "UNKNOWN" },
            ],
        });
        const box = env.getEl("workerStatusBox");
        assert.ok(box._classes.has("unknown"));
        assert.ok(!box._classes.has("normal"));
        assert.strictEqual(
            env.getEl("workerStatusTitle").textContent,
            "STATUS UNKNOWN");
        assert.strictEqual(String(env.getEl("workerUnknownCount").textContent), "1");
    });

    test("missing/garbage API status -> UNKNOWN styling", () => {
        app.updateWorkerSafety({});
        assert.ok(
            env.getEl("workerStatusBox")._classes.has("unknown"));
        assert.strictEqual(
            env.getEl("workerStatusTitle").textContent,
            "STATUS UNKNOWN");
    });

    env.restore();
}

/* ------------------------------------------------------------------
   3. BUZZER.JS — episode-based risk buzzer (Web Audio synth)
------------------------------------------------------------------- */

console.log("buzzer.js:");

const BUZZER_JS = path.join(__dirname, "..", "js", "buzzer.js");

function loadBuzzer(sessionStore) {
    const src = fs.readFileSync(BUZZER_JS, "utf8");
    const win = {
        sessionStorage: sessionStore,
        addEventListener() {},
        AudioContext: undefined,   // no real audio in tests
    };
    const intervals = [];
    const fakeSetInterval = (fn, ms) => {
        const r = { fn, ms, cleared: false };
        intervals.push(r);
        return r;
    };
    const fakeClearInterval = (id) => {
        const r = intervals.find((x) => x === id);
        if (r) r.cleared = true;
    };
    const factory = new Function(
        "window", "module", "exports",
        "setInterval", "clearInterval",
        src + "\n;return TG_BUZZER;"
    );
    const mod = { exports: {} };
    const buzzer = factory(
        win, mod, mod.exports, fakeSetInterval, fakeClearInterval);
    return { buzzer, intervals };
}

const SAFE_PAYLOAD = {
    status: "SAFE", anomaly_count: 0, node_count: 4,
    at_risk: [], unknown: [], nodes: [],
};
const RISK_PAYLOAD = {
    status: "RISK DETECTED", anomaly_count: 2, node_count: 4,
    at_risk: [
        { node_id: "N01", zone: "Zone A", risk_level: "ANOMALY" },
        { node_id: "N03", zone: "Zone B", risk_level: "ANOMALY" },
    ],
    unknown: [], nodes: [],
};

function buzzerScenario() {
    const store = memStorage();
    const { buzzer, intervals } = loadBuzzer(store);
    const activeIntervals = () =>
        intervals.filter((r) => !r.cleared).length;

    test("SAFE -> no buzzer", () => {
        buzzer.evaluate(SAFE_PAYLOAD);
        assert.strictEqual(buzzer.isSounding(), false);
        assert.strictEqual(activeIntervals(), 0);
    });

    test("1 anomaly still SAFE -> no buzzer", () => {
        buzzer.evaluate({
            ...SAFE_PAYLOAD, anomaly_count: 1,
        });
        assert.strictEqual(buzzer.isSounding(), false);
    });

    test("SAFE -> RISK DETECTED (2 anomalies): buzzer starts", () => {
        buzzer.evaluate(RISK_PAYLOAD);
        assert.strictEqual(buzzer.isSounding(), true);
        assert.strictEqual(activeIntervals(), 1);
    });

    test("repeated polls during risk NEVER restart buzzer", () => {
        for (let i = 0; i < 10; i++) buzzer.evaluate(RISK_PAYLOAD);
        assert.strictEqual(activeIntervals(), 1);
        assert.strictEqual(buzzer.isSounding(), true);
    });

    test("Stop Buzzer: sound stops, episode acked, risk untouched", () => {
        buzzer.acknowledge();
        assert.strictEqual(buzzer.isSounding(), false);
        assert.strictEqual(buzzer.isAcknowledged(), true);
        assert.strictEqual(activeIntervals(), 0);
        assert.strictEqual(
            store.getItem("terraguard_buzzer_ack"), "1");
        // risk state itself is not modified by acknowledge
        assert.strictEqual(RISK_PAYLOAD.status, "RISK DETECTED");
    });

    test("continued polls while acked stay silent (2 -> 3 anomalies)", () => {
        const risk3 = { ...RISK_PAYLOAD, anomaly_count: 3 };
        for (let i = 0; i < 5; i++) buzzer.evaluate(risk3);
        assert.strictEqual(buzzer.isSounding(), false);
        assert.strictEqual(activeIntervals(), 0);
    });

    test("recovery below 2 anomalies -> SAFE resets ack", () => {
        buzzer.evaluate(SAFE_PAYLOAD);
        assert.strictEqual(buzzer.isAcknowledged(), false);
        assert.strictEqual(
            store.getItem("terraguard_buzzer_ack"), null);
    });

    test("NEW risk episode -> buzzer sounds again automatically", () => {
        buzzer.evaluate(RISK_PAYLOAD);
        assert.strictEqual(buzzer.isSounding(), true);
        assert.strictEqual(buzzer.isAcknowledged(), false);
        buzzer.silence();   // cleanup for next checks
    });

    test("refresh during ACKED risk does not restart buzzer", () => {
        // simulate: risk active, user acked, then page reloads
        const { buzzer: b1 } = loadBuzzer(store);
        b1.evaluate(RISK_PAYLOAD);
        b1.acknowledge();
        // "reload": brand-new module instance, SAME sessionStorage
        const { buzzer: b2, intervals: iv2 } = loadBuzzer(store);
        b2.evaluate(RISK_PAYLOAD);
        b2.evaluate(RISK_PAYLOAD);
        assert.strictEqual(b2.isSounding(), false);
        assert.strictEqual(iv2.filter((r) => !r.cleared).length, 0);
        assert.strictEqual(b2.isAcknowledged(), true);
        b2.evaluate(SAFE_PAYLOAD);   // recover -> clears ack
    });

    test("refresh during UNACKED risk may sound again (still alarming)", () => {
        store.removeItem("terraguard_buzzer_ack");
        const { buzzer: b3 } = loadBuzzer(store);
        b3.evaluate(RISK_PAYLOAD);
        assert.strictEqual(b3.isSounding(), true);
        b3.evaluate(SAFE_PAYLOAD);
    });

    test("logout/silence stops audio without touching ack", () => {
        const { buzzer: b4 } = loadBuzzer(store);
        b4.evaluate(RISK_PAYLOAD);
        assert.strictEqual(b4.isSounding(), true);
        b4.acknowledge();
        b4._startSound();           // force sounding for the check
        b4.silence();
        assert.strictEqual(b4.isSounding(), false);
        // silence is not acknowledge: flag untouched (still acked)
        assert.strictEqual(b4.isAcknowledged(), true);
        b4.evaluate(SAFE_PAYLOAD);
    });

    test("missing/blocked audio never breaks evaluate", () => {
        const { buzzer: b5 } = loadBuzzer(memStorage());
        // no AudioContext, no window APIs beyond stubs — must not throw
        assert.doesNotThrow(() => {
            b5.evaluate(RISK_PAYLOAD);
            b5.evaluate(RISK_PAYLOAD);
            b5.evaluate(SAFE_PAYLOAD);
        });
    });
}

(async () => {
    await scenarioFreshLogin();
    await flush();
    await scenarioRefreshRestore();
    await flush();
    buzzerScenario();
    await scenarioWorkerSafety();
    await flush();
    console.log(`\n${passed} passed, ${failed} failed`);
    process.exit(failed ? 1 : 0);
})();
