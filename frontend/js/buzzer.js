/* =========================================================
   TERRAGUARD — RISK BUZZER (Web Audio API, episode-based)

   Audible alarm for CONFIRMED worker-safety risk only:
   Worker Safety = RISK DETECTED (>= 2 anomalous nodes).

   Episode semantics (exactly as specified):
     SAFE -> RISK DETECTED            : buzzer starts automatically
     user presses "Stop Buzzer"       : sound stops IMMEDIATELY,
                                        risk state stays red,
                                        ONLY this episode is acked
     same risk episode continues      : polling NEVER restarts it
     count changes 2 -> 3 anomalies   : still same episode -> silent
     risk recovers below 2 anomalies  : SAFE -> ack state RESET
     later SAFE -> RISK DETECTED      : NEW episode -> buzzer again

   The acknowledgement lives in sessionStorage
   ("terraguard_buzzer_ack") so a page REFRESH during an active
   acknowledged episode does not restart the buzzer — while a
   genuine recovery to SAFE clears it so the next episode sounds.
   No passwords or credentials are stored.

   Audio: short repeating tone synthesized with the Web Audio API
   — no external URLs/files, no physical buzzer hardware.
   Browsers require a user gesture before audio; the first click
   anywhere unlocks the AudioContext. All audio calls are wrapped
   so a missing/blocked AudioContext can NEVER break polling,
   Worker Safety, predictions, alerts or navigation.
========================================================= */

var TG_BUZZER = (function () {
    "use strict";

    var ACK_KEY = "terraguard_buzzer_ack";
    var BUZZ_MS = 900;          // one buzzer pattern period

    var ctx = null;
    var loopTimer = null;
    var sounding = false;

    /* ---------- session-scoped acknowledgement ---------- */

    function storage() {
        try { return window.sessionStorage; }
        catch (e) { return null; }
    }

    function isAcked() {
        var s = storage();
        return !!(s && s.getItem(ACK_KEY) === "1");
    }

    function setAcked(v) {
        var s = storage();
        if (!s) return;
        if (v) s.setItem(ACK_KEY, "1");
        else s.removeItem(ACK_KEY);
    }

    /* ---------- Web Audio ---------- */

    function audioCtx() {
        if (ctx) return ctx;
        if (typeof window === "undefined") return null;
        var AC = window.AudioContext || window.webkitAudioContext;
        if (!AC) return null;
        try { ctx = new AC(); } catch (e) { return null; }
        return ctx;
    }

    function unlock() {
        var c = audioCtx();
        if (c && c.state === "suspended") {
            c.resume().catch(function () {});
        }
    }

    function tone(freq, startOffset, duration, peak) {
        var c = audioCtx();
        if (!c) return;
        var t0 = c.currentTime + startOffset;
        var osc = c.createOscillator();
        var gain = c.createGain();
        osc.type = "square";
        osc.frequency.value = freq;
        gain.gain.setValueAtTime(0.0001, t0);
        gain.gain.exponentialRampToValueAtTime(peak || 0.14, t0 + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, t0 + duration);
        osc.connect(gain).connect(c.destination);
        osc.start(t0);
        osc.stop(t0 + duration + 0.05);
    }

    // Short repeating warning pattern (~0.9 s): two quick beeps.
    function buzzOnce() {
        tone(980, 0.00, 0.14, 0.13);
        tone(980, 0.24, 0.14, 0.13);
    }

    /* ---------- Sound control ---------- */

    function startSound() {
        stopSound();
        unlock();
        buzzOnce();
        loopTimer = setInterval(buzzOnce, BUZZ_MS);
        sounding = true;
    }

    function stopSound() {
        if (loopTimer !== null) {
            clearInterval(loopTimer);
            loopTimer = null;
        }
        sounding = false;
    }

    /* ---------- Episode evaluation (called every poll) ---------- */

    /**
     * Feed the latest /api/worker-safety/ payload.
     * Only transitions matter; repeated identical polls are no-ops.
     */
    function evaluate(safety) {
        try {
            var risk = !!(safety && safety.status === "RISK DETECTED");

            if (!risk) {
                // Recovery (SAFE or UNKNOWN): reset the episode ack
                // so a FUTURE risk event can sound again.
                stopSound();
                setAcked(false);
                return;
            }

            // Confirmed risk episode active.
            if (sounding) return;          // already alarming
            if (isAcked()) return;         // this episode was stopped

            startSound();                  // new/continuing episode
        } catch (e) {
            // Audio must never break the dashboard.
            try { stopSound(); } catch (e2) {}
        }
    }

    /** "Stop Buzzer" / Acknowledge — silences ONLY this episode. */
    function acknowledge() {
        stopSound();
        setAcked(true);
    }

    /** Hard stop (logout / page hide). Does NOT set the ack flag,
        so an unacknowledged episode may sound again after return. */
    function silence() {
        stopSound();
    }

    /* ---------- UI helpers ---------- */

    function isSounding() { return sounding; }
    function isAcknowledged() { return isAcked(); }

    // Unlock audio on the first real user gesture anywhere.
    if (typeof window !== "undefined" && window.addEventListener) {
        var unlockOnce = function () {
            unlock();
            window.removeEventListener("pointerdown", unlockOnce);
            window.removeEventListener("keydown", unlockOnce);
        };
        window.addEventListener("pointerdown", unlockOnce);
        window.addEventListener("keydown", unlockOnce);
    }

    return {
        evaluate: evaluate,
        acknowledge: acknowledge,
        silence: silence,
        isSounding: isSounding,
        isAcknowledged: isAcknowledged,
        // exposed for tests
        _stopSound: stopSound,
        _startSound: startSound,
        _buzzOnce: buzzOnce,
    };
})();

if (typeof module !== "undefined" && module.exports) {
    module.exports = TG_BUZZER;
}
