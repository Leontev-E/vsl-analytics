/*!
 * Inline EARLY, before landing player scripts; no network dependency.
 * Passive hls.js provenance: binds a successfully observed loadSource/attachMedia
 * pair to that exact HTMLMediaElement. No player commands, request interception,
 * URL rewriting, constructor replacement, or page event interception.
 */
(function () {
  'use strict';
  try {
    if (window.VSLHlsProvenance || typeof WeakMap !== 'function') { return; }
    var stopped = false;
    var records = new WeakMap();
    var mediaRecords = new WeakMap();
    var patches = [];
    var sequence = 0;
    var originalGlobal = Object.getOwnPropertyDescriptor(window, 'Hls');
    var assigned = originalGlobal && 'value' in originalGlobal ? originalGlobal.value : undefined;
    var assignedOnce = !!originalGlobal;
    var ownsGlobal = false;
    var stopTimer = null;

    function url(value) {
      if (typeof value !== 'string' || !value || value.length > 4096) { return null; }
      try { return new URL(value, document.baseURI).href; } catch (e) { return null; }
    }
    function blobOf(media) {
      try {
        var src = media.currentSrc || media.getAttribute('src') || media.src;
        return typeof src === 'string' && src.indexOf('blob:') === 0 ? src : null;
      } catch (e) { return null; }
    }
    function record(instance) {
      var rec = records.get(instance);
      if (!rec) {
        rec = { instance: instance, source: null, media: null, blob: null, generation: ++sequence };
        records.set(instance, rec);
      }
      return rec;
    }
    function unlink(rec) {
      if (rec.media) {
        var list = mediaRecords.get(rec.media);
        if (list) { var at = list.indexOf(rec); if (at !== -1) { list.splice(at, 1); } }
      }
      rec.media = null; rec.blob = null;
    }
    function link(rec, media) {
      if (!media || typeof media.addEventListener !== 'function') { return; }
      var list = mediaRecords.get(media);
      if (!list) { list = []; mediaRecords.set(media, list); }
      if (list.length >= 8) { return; } // unknown excess owners => no evidence
      rec.media = media; rec.blob = blobOf(media); list.push(rec);
    }
    function patch(Hls) {
      if (stopped || typeof Hls !== 'function' || !Hls.prototype || patches.length >= 32) { return; }
      var proto = Hls.prototype;
      for (var k = 0; k < patches.length; k++) { if (patches[k].proto === proto) { return; } }
      var load = Object.getOwnPropertyDescriptor(proto, 'loadSource');
      var attach = Object.getOwnPropertyDescriptor(proto, 'attachMedia');
      if (!load || typeof load.value !== 'function' || !attach || typeof attach.value !== 'function') { return; }
      if ((!load.configurable && !load.writable) || (!attach.configurable && !attach.writable)) { return; }
      var entry = { proto: proto, methods: [] };
      patches.push(entry);
      ['loadSource', 'attachMedia', 'detachMedia', 'destroy'].forEach(function (name) {
        var descriptor = Object.getOwnPropertyDescriptor(proto, name);
        if (!descriptor || typeof descriptor.value !== 'function' || (!descriptor.configurable && !descriptor.writable)) { return; }
        var original = descriptor.value;
        var wrapped = function () {
          var rec = null;
          if (!stopped) {
            try {
              rec = record(this); rec.generation = ++sequence;
              if (name === 'loadSource') { rec.source = null; }
              else { unlink(rec); }
              if (name === 'destroy') { rec.source = null; }
            } catch (e) { rec = null; }
          }
          // Deliberately outside try/catch: identical landing exceptions propagate.
          var result = original.apply(this, arguments);
          if (rec && !stopped && result !== false) {
            try {
              if (name === 'loadSource') {
                var requested = url(arguments[0]);
                if (requested && requested === url(this.url)) { rec.source = requested; }
              } else if (name === 'attachMedia') {
                var target = arguments[0] && arguments[0].media || arguments[0];
                if (target && this.media === target) { link(rec, target); }
              }
            } catch (e) { /* absent evidence is preferable to guessed attribution */ }
          }
          return result;
        };
        var replacement = {};
        Object.keys(descriptor).forEach(function (key) { replacement[key] = descriptor[key]; });
        replacement.value = wrapped;
        try { Object.defineProperty(proto, name, replacement); entry.methods.push({ name: name, original: descriptor, wrapped: wrapped }); } catch (e) {}
      });
    }
    function forMedia(media) {
      if (stopped || !media) { return null; }
      try {
        var list = mediaRecords.get(media);
        if (!list || list.length !== 1) { return null; }
        var rec = list[0];
        if (rec.media !== media || rec.instance.media !== media || !rec.source || url(rec.instance.url) !== rec.source) { return null; }
        var blob = blobOf(media);
        if (!blob) { return null; }
        if (!rec.blob) { rec.blob = blob; }
        if (blob !== rec.blob) { return null; }
        return { source: rec.source, media: media, blob: blob, instance: rec.instance, generation: rec.generation };
      } catch (e) { return null; }
    }
    function getHls() { return assigned; }
    function setHls(value) { assigned = value; assignedOnce = true; try { patch(value); } catch (e) {} }
    // Do not invoke or replace a page-owned accessor/nonconfigurable property.
    if (!originalGlobal || (originalGlobal.configurable && 'value' in originalGlobal && originalGlobal.writable)) {
      try {
        Object.defineProperty(window, 'Hls', { get: getHls, set: setHls, configurable: true,
          enumerable: originalGlobal ? originalGlobal.enumerable : true });
        ownsGlobal = true;
        patch(assigned);
      } catch (e) {}
    }
    function stop() {
      if (stopped) { return; }
      stopped = true;
      try { clearTimeout(stopTimer); window.removeEventListener('pagehide', stop); } catch (e) {}
      records = new WeakMap(); mediaRecords = new WeakMap();
      for (var i = 0; i < patches.length; i++) {
        var entry = patches[i];
        for (var j = 0; j < entry.methods.length; j++) {
          var method = entry.methods[j];
          try {
            var current = Object.getOwnPropertyDescriptor(entry.proto, method.name);
            if (current && current.value === method.wrapped) { Object.defineProperty(entry.proto, method.name, method.original); }
          } catch (e) {}
        }
      }
      patches = [];
      try {
        var descriptor = Object.getOwnPropertyDescriptor(window, 'Hls');
        if (ownsGlobal && descriptor && descriptor.get === getHls && descriptor.set === setHls) {
          if (!assignedOnce) { delete window.Hls; }
          else { Object.defineProperty(window, 'Hls', { value: assigned, writable: true, configurable: true,
            enumerable: originalGlobal ? originalGlobal.enumerable : true }); }
        }
      } catch (e) {}
    }
    window.VSLHlsProvenance = { version: 1, forMedia: forMedia, stop: stop };
    // The deferred client normally stops this sooner. Also bound an unbooted
    // include (invalid config, blocked defer, etc.) without persistent observers.
    stopTimer = setTimeout(stop, 7200000);
    window.addEventListener('pagehide', stop);
  } catch (e) { /* instrumentation must never prevent the landing from running */ }
}());
