/* =========================================================
   TERRAGUARD — STATUS NORMALIZATION (shared, pure functions)

   Single source of truth mapping any backend risk_level value
   to a normalized status + colour. Used by every part of the UI
   (badges, alert cards, sensor cards, table, map, charts,
   summary) so colours can never drift apart.

   Supported inputs:
     NORMAL, ANOMALY          -> live AI predictions
     WARNING, CRITICAL        -> historical threshold-era rows
     null / missing / unknown -> UNKNOWN (gray) — NEVER treated
                                 as NORMAL.

   No DOM access here — this file is also loadable in Node for
   the frontend test-suite (frontend/tests/).
========================================================= */

var TG_STATUS = (function () {
    "use strict";

    var KNOWN = ["NORMAL", "ANOMALY", "WARNING", "CRITICAL"];

    // Marker / chart colours (hex).
    var COLORS = {
        NORMAL: "#22c55e",   // green
        ANOMALY: "#ef4444",  // red
        WARNING: "#eab308",  // amber
        CRITICAL: "#dc2626", // red (darker, distinguishes legacy)
        UNKNOWN: "#9ca3af",  // gray
    };

    /**
     * Normalize any level value to one of the five statuses.
     * Anything unrecognized (null, "", "NO_ANALYSIS", garbage)
     * becomes "UNKNOWN" — never silently NORMAL.
     */
    function normalizeStatus(level) {
        var lvl = String(level === null || level === undefined
            ? "" : level).toUpperCase();
        return KNOWN.indexOf(lvl) !== -1 ? lvl : "UNKNOWN";
    }

    /** Lowercase CSS suffix: "status-normal", "badge.critical"… */
    function statusKey(level) {
        return normalizeStatus(level).toLowerCase();
    }

    /** Hex colour for charts / map markers. */
    function statusColor(level) {
        return COLORS[normalizeStatus(level)];
    }

    /** class="…" attribute value for status-bearing elements. */
    function statusClass(prefix, level) {
        return prefix + " " + statusKey(level);
    }

    return {
        KNOWN: KNOWN,
        COLORS: COLORS,
        normalizeStatus: normalizeStatus,
        statusKey: statusKey,
        statusColor: statusColor,
        statusClass: statusClass,
    };
})();

if (typeof module !== "undefined" && module.exports) {
    module.exports = TG_STATUS;
}
