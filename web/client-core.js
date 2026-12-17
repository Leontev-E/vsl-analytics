/*!
 * VSL passive analytics core (client-core.js)
 * Pure logic: playback interval validation, conscious-activation window,
 * bounded event queue with sequence-dedup retries. No DOM, no playerjs,
 * no network - the environment is injected. Browser: window.VSLCore,
 * Node (tests): module.exports.
 *
 * Backend event contract (collector accepts ONLY these):
 *   types: page, player_ready, play, pause, time, seek, ended,
 *          form_dom, form_visible, form_focus, form_submit, cta
 *   fields: seq, type, player, form, t, delta, muted, visible, conscious
 *   time = {t: end, delta: end-start, player, muted, visible, conscious},
 *          split into chunks of <= 10 s; runs drained at bounded <= 5 s.
 *   preview: true on play/time while the media is known muted and no
 *          playback with sound happened yet (muted autoplay teaser).
 *          Sent only when true.
 *   conscious signal = play {player, conscious: true} once.
 * No ts/start/end/via in serialized events. No URLs/refs/IP/IDs anywhere.
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory();
  } else {
    root.VSLCore = factory();
  }
}(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  var VERSION = '1.2.0';

  function num(v, dflt) {
    return (typeof v === 'number' && isFinite(v)) ? v : dflt;
  }

  // ------------------------------------------------------------------
  // Playback tracker. Accepts media-time samples only while playing was
  // actually observed (play event). Each sample delta must satisfy
  //   dt > 0, dt <= wallDt * rate * 1.5 + 0.5, dt <= 10 (hard cap).
  // Backward time or an inconsistent forward jump resets the anchor and
  // is reported via onSeek(t) - never counted as playback. Pause / seek /
  // ended / visibility change cut the current run. Contiguous playback is
  // drained as bounded chunks: at most 10 s per emitted interval and a
  // background drain cadence (drainEveryMs, default 5000) so a long
  // watched run reaches the queue as successive <=10 s time events.
  // muted unknown => assumed true; rate unknown => 1; visible = !hidden.
  // Known-muted playback before any playback with sound is a preview
  // (muted autoplay teaser under a "tap to listen" overlay): intervals get
  // preview:true. Once sound was heard, later muted playback is watching.
  // ------------------------------------------------------------------
  function createPlaybackTracker(opts) {
    opts = opts || {};
    var now = typeof opts.now === 'function' ? opts.now : Date.now;
    var onInterval = typeof opts.onInterval === 'function' ? opts.onInterval : function () {};
    var onSeek = typeof opts.onSeek === 'function' ? opts.onSeek : function () {};
    var drainEveryMs = num(opts.drainEveryMs, 5000);
    var maxChunk = num(opts.maxChunk, 10);

    var muted = (opts.muted === true || opts.muted === false) ? opts.muted : null; // null = unknown
    var rate = (typeof opts.rate === 'number' && opts.rate > 0 && isFinite(opts.rate)) ? opts.rate : null;
    var hidden = false;
    var heard = false; // playback with sound observed at least once

    var playing = false;
    var anchorT = null;    // media seconds of last sample
    var anchorWall = null; // wall ms of last sample
    var emitFrom = null;   // media seconds already emitted for this run
    var lastEmitWall = null;
    var pendingSeek = false; // explicit seeked(): next sample reports the seek target

    function effMuted() { return muted === null ? true : muted; }
    function previewing() { return muted === true && !heard; }

    function allowedDt(wallSec) {
      var r = (rate === null) ? 1 : rate;
      var a = wallSec * r * 1.5 + 0.5;
      return a > maxChunk ? maxChunk : a;
    }

    // Emit accumulated playback up to anchorT with current flags, in
    // <= maxChunk pieces: {t: end, delta, muted, visible}.
    function emitUpTo() {
      if (anchorT === null || emitFrom === null) { return; }
      var from = emitFrom;
      var preview = previewing();
      while (anchorT - from > 0) {
        var chunk = anchorT - from;
        if (chunk > maxChunk) { chunk = maxChunk; }
        var iv = {
          t: round2(from + chunk),
          delta: round2(chunk),
          muted: effMuted(),
          visible: !hidden,
        };
        if (preview) { iv.preview = true; }
        onInterval(iv);
        from += chunk;
        if (muted === false) { heard = true; }
      }
      emitFrom = anchorT;
      lastEmitWall = now();
    }

    function round2(v) { return Math.round(v * 100) / 100; }

    function resetAnchor(s) {
      anchorT = s;
      anchorWall = now();
      emitFrom = s;
      lastEmitWall = anchorWall;
    }

    function cut() {
      emitUpTo();
      anchorT = null;
      anchorWall = null;
      emitFrom = null;
      lastEmitWall = null;
    }

    function backgroundDrain() {
      if (playing && anchorT !== null && lastEmitWall !== null &&
          (now() - lastEmitWall) >= drainEveryMs) {
        emitUpTo();
      }
    }

    return {
      play: function () { playing = true; },
      pause: function () {
        if (playing) { cut(); playing = false; }
      },
      ended: function () {
        if (playing) { cut(); playing = false; }
      },
      seeked: function () { cut(); pendingSeek = true; }, // run cut; next sample anchors fresh and reports the seek target
      timeupdate: function (seconds) {
        var s = num(seconds, NaN);
        if (!isFinite(s) || s < 0) { return; }
        if (!playing) { return; }
        backgroundDrain();
        if (pendingSeek) { // first sample after an observed seek reports its target
          onSeek(round2(s));
          resetAnchor(s);
          pendingSeek = false;
          return;
        }
        if (anchorT === null) { resetAnchor(s); return; }
        var dt = s - anchorT;
        var wall = (now() - anchorWall) / 1000;
        if (wall < 0) { wall = 0; }
        if (dt <= 0) { // backward => seek, never count
          emitUpTo();
          onSeek(round2(s));
          resetAnchor(s);
          return;
        }
        if (dt > allowedDt(wall)) { // inconsistent forward jump => seek, never count
          emitUpTo();
          onSeek(round2(s));
          resetAnchor(s);
          return;
        }
        anchorT = s;
        anchorWall = now();
      },
      setMuted: function (v) {
        var nv = (v === true || v === false) ? v : null;
        if (nv === muted) { return; }
        emitUpTo(); // cut with old flag before applying the new one
        muted = nv;
      },
      setRate: function (v) {
        rate = (typeof v === 'number' && v > 0 && isFinite(v)) ? v : null;
      },
      setHidden: function (h) {
        var nh = !!h;
        if (nh === hidden) { return; }
        emitUpTo(); // page visibility change resets the sample run
        hidden = nh;
      },
      drain: function () { emitUpTo(); },
      reset: function () { cut(); },
      playing: function () { return playing; },
      currentMuted: function () { return effMuted(); },
      previewing: function () { return previewing(); },
    };
  }

  // ------------------------------------------------------------------
  // Conscious-activation monitor. A trusted user activation arms a 3s
  // window; the next observed play, unmute, or unmuted playing sample
  // inside the window marks playback conscious (once per page). The
  // signal is carried by the backend `play` event (player, conscious).
  // ------------------------------------------------------------------
  function createActivationMonitor(opts) {
    opts = opts || {};
    var now = typeof opts.now === 'function' ? opts.now : Date.now;
    var windowMs = num(opts.windowMs, 3000);
    var onConscious = typeof opts.onConscious === 'function' ? opts.onConscious : function () {};

    var armedAt = null;
    var fired = false;

    function inWindow(ts) {
      return armedAt !== null && ts >= armedAt && (ts - armedAt) <= windowMs;
    }

    function fire(via, ts) {
      if (!fired && inWindow(ts)) {
        fired = true;
        armedAt = null;
        onConscious({ via: via });
      }
    }

    return {
      activation: function (ts) {
        if (!fired) { armedAt = num(ts, now()); }
      },
      notePlay: function (ts) { fire('play', num(ts, now())); },
      noteUnmute: function (ts) { fire('unmute', num(ts, now())); },
      notePlaybackSample: function (ts, unmuted) {
        if (unmuted) { fire('sample', num(ts, now())); }
      },
      fired: function () { return fired; },
    };
  }

  // ------------------------------------------------------------------
  // Event queue. Sequential per-page seq numbers, max 1000 events/page,
  // max 50 pending; flush every flushMs (aggregate 5 s default) and on
  // pagehide. Failed sends retry the SAME batch (same seqs) a bounded
  // number of times so the collector can dedup; then the batch is
  // dropped. Serialized events carry ONLY contract fields (no ts).
  // ------------------------------------------------------------------
  function createEventQueue(opts) {
    opts = opts || {};
    var now = typeof opts.now === 'function' ? opts.now : Date.now;
    var send = typeof opts.send === 'function' ? opts.send : function () { return true; };
    // Default timers wrap the natives: calling a copied native directly as
    // an object method binds this to that object, which Chromium rejects
    // with TypeError "Illegal invocation". The wrapper invokes the bare
    // global so the receiver stays the global object.
    var timers = opts.timers || (function () {
      function setInt(fn, ms) { return setInterval(fn, ms); }
      function clearInt(id) { return clearInterval(id); }
      return {
        setInterval: (typeof setInterval === 'function') ? setInt : null,
        clearInterval: (typeof clearInterval === 'function') ? clearInt : null,
      };
    }());
    var token = String(opts.token == null ? '' : opts.token);
    var maxEvents = num(opts.maxEvents, 1000);
    var maxQueue = num(opts.maxQueue, 50);
    var flushMs = num(opts.flushMs, 5000);
    var maxAttempts = num(opts.maxAttempts, 5);
    var autoFlush = opts.autoFlush !== false;

    var seq = 0;
    var total = 0;
    var dropped = 0;
    var pending = [];
    var attempts = 0;
    var inFlight = false;
    var activeBatch = null;
    var timerId = null;

    function finishBatch(batch, ok, isFinal) {
      if (ok) {
        attempts = 0;
      } else if (isFinal || ++attempts >= maxAttempts) {
        dropped += batch.length; // bounded: give up on this batch
        attempts = 0;
      } else {
        var merged = batch.concat(pending); // retain original retry seqs, oldest first
        if (merged.length > maxQueue) { dropped += merged.length - maxQueue; }
        pending = merged.slice(0, maxQueue); // deliberate bounded newest-drop policy
      }
      inFlight = false;
      activeBatch = null;
    }

    function flush(transport, flushOpts) {
      var isFinal = !!(flushOpts && flushOpts.final);
      if (isFinal) {
        // pagehide can arrive while a keepalive fetch is still unresolved.
        // Replay that batch together with the tail via bounded final beacons;
        // the collector deduplicates seqs. Do not let these parallel sends
        // mutate the ordinary fetch's retry/inFlight state.
        var tail = pending.splice(0, pending.length);
        var replay = (activeBatch || []).concat(tail);
        var finalSend = typeof transport === 'function' ? transport : send;
        if (!replay.length) { return false; }
        for (var offset = 0; offset < replay.length; offset += 50) {
          (function (batch) {
            var owned = batch.filter(function (event) { return tail.indexOf(event) !== -1; }).length;
            var result;
            try { result = finalSend({ token: token, events: batch }); } catch (e) { result = false; }
            if (result && typeof result.then === 'function') {
              result.then(function (ok) { if (!ok) { dropped += owned; } }, function () { dropped += owned; });
            } else if (!result) { dropped += owned; }
          }(replay.slice(offset, offset + 50)));
        }
        return true;
      }
      if (inFlight || pending.length === 0) { return false; }
      var batch = pending.splice(0, Math.min(50, maxQueue)); // backend hard cap, all retry paths
      var payload = { token: token, events: batch };
      var s = (typeof transport === 'function') ? transport : send;
      var ret;
      try { ret = s(payload); } catch (e) { ret = false; }
      if (ret && typeof ret.then === 'function') {
        inFlight = true;
        activeBatch = batch;
        ret.then(
          function (ok) { finishBatch(batch, !!ok, isFinal); },
          function () { finishBatch(batch, false, isFinal); }
        );
        return true;
      }
      finishBatch(batch, !!ret, isFinal);
      return true;
    }

    return {
      push: function (type, fields) {
        if (total >= maxEvents) { return null; }
        total++;
        seq++;
        var ev = { seq: seq, type: String(type) };
        if (fields) {
          for (var k in fields) {
            if (Object.prototype.hasOwnProperty.call(fields, k)) { ev[k] = fields[k]; }
          }
        }
        if (pending.length < maxQueue) {
          pending.push(ev);
        } else {
          dropped++; // bounded queue: drop the newest
        }
        if (autoFlush && pending.length >= maxQueue) { flush(); }
        return seq;
      },
      flush: flush,
      start: function () {
        if (timerId !== null || !timers || typeof timers.setInterval !== 'function') { return; }
        timerId = timers.setInterval(function () { flush(); }, flushMs);
      },
      stop: function () {
        if (timerId !== null && timers && typeof timers.clearInterval === 'function') {
          timers.clearInterval(timerId);
        }
        timerId = null;
      },
      stats: function () {
        return {
          total: total,
          pending: pending.length,
          dropped: dropped,
          seq: seq,
          attempts: attempts,
        };
      },
    };
  }

  return {
    version: VERSION,
    createPlaybackTracker: createPlaybackTracker,
    createActivationMonitor: createActivationMonitor,
    createEventQueue: createEventQueue,
  };
}));
