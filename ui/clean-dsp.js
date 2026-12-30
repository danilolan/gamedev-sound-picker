// Clean up (the sound part): finds the separate pieces of a recording, lowers its steady background noise and cuts a
// piece out with soft edges. No page and no audio device here, so Node can test it (tests/clean_test.js).
// Channels are arrays of Float32Array, one per channel; times are in seconds, levels in dB.
"use strict";

const CLEAN = {
  step: 0.005,         // the level is read this often
  preRoll: 0.008,      // kept before the first sound of a piece
  joinGap: 0.03,       // a shorter silence does not separate two pieces
  tailDb: 50,          // a piece ends this far below its own loudest moment
  dip: 12, rise: 12,   // inside a piece: after falling by dip, a rise of this much is a new hit
  softer: 15,          // a sound this much softer just before a hit is never joined to it: it is the unwanted click before
  mainDb: 12,          // pieces this close to the loudest one are chosen from the start
  fft: 1024, hop: 256,
  fadeIn: 0.003,
};

function levels(channels, rate) {
  const n = channels[0].length, size = Math.max(1, Math.round(rate * CLEAN.step));
  const out = new Float32Array(Math.ceil(n / size));
  for (let i = 0; i < out.length; i++) {
    let top = 0;
    const a = i * size, b = Math.min(n, a + size);
    for (const c of channels) {
      let sum = 0;
      for (let k = a; k < b; k++) sum += c[k] * c[k];
      top = Math.max(top, sum / (b - a));
    }
    out[i] = 10 * Math.log10(top + 1e-10);
  }
  return out;
}

// The pieces of a recording: {start, end, peak, main}. `depth`: how far below the loudest moment a sound still counts;
// `join`: hits whose loudest moments are closer than this (s) are one piece.
function findPieces(channels, rate, depth, join = 0.1) {
  const lv = levels(channels, rate), n = lv.length;
  if (!n) return { pieces: [], floor: -100, peak: -100 };
  const sorted = Float32Array.from(lv).sort();
  const floor = sorted[Math.floor(n * 0.1)], peak = sorted[n - 1];
  const enter = Math.max(peak - depth, Math.min(floor + 10, peak - 6));
  const spans = [];
  for (let i = 0; i < n; i++) {
    if (lv[i] < enter) continue;
    const last = spans[spans.length - 1];
    if (last && (i - last[1]) * CLEAN.step <= CLEAN.joinGap) last[1] = i + 1;
    else spans.push([i, i + 1]);
  }
  // hits that follow each other before the first one dies away
  const hits = [];
  for (const [a, b] of spans) {
    let from = a, top = lv[a], low = lv[a], lowAt = a;
    for (let i = a + 1; i < b; i++) {
      if (lv[i] < low) { low = lv[i]; lowAt = i; }
      if (top - low >= CLEAN.dip && lv[i] - low >= CLEAN.rise && (i - lowAt) * CLEAN.step <= 0.04) {
        hits.push([from, lowAt]);
        from = lowAt; top = lv[i]; low = lv[i]; lowAt = i;
      } else if (lv[i] > top) { top = lv[i]; low = lv[i]; lowAt = i; }
    }
    hits.push([from, b]);
  }
  const loudest = ([a, b]) => { let at = a; for (let i = a; i < b; i++) if (lv[i] > lv[at]) at = i; return at; };
  for (let k = 1; k < hits.length;) {
    const p = loudest(hits[k - 1]), q = loudest(hits[k]);
    if ((q - p) * CLEAN.step < join && lv[q] - lv[p] < CLEAN.softer) { hits[k - 1][1] = hits[k][1]; hits.splice(k, 1); } else k++;
  }
  const total = channels[0].length / rate;
  const pieces = hits.map(([a, b], k) => {
    let top = -200;
    for (let i = a; i < b; i++) top = Math.max(top, lv[i]);
    const stop = k + 1 < hits.length ? hits[k + 1][0] : n;
    const end = Math.max(floor + 6, top - CLEAN.tailDb);
    let e = b;
    while (e < stop && lv[e] > end) e++;
    const before = k ? hits[k - 1][1] * CLEAN.step : 0;
    return { start: Math.max(before, a * CLEAN.step - CLEAN.preRoll), end: Math.min(total, e * CLEAN.step), peak: top, main: top >= peak - CLEAN.mainDb };
  });
  for (let k = 1; k < pieces.length; k++) pieces[k].start = Math.max(pieces[k].start, Math.min(pieces[k - 1].end, hits[k][0] * CLEAN.step));
  return { pieces, floor, peak };
}

function fft(re, im, inverse) {
  const n = re.length;
  for (let i = 1, j = 0; i < n; i++) {
    let bit = n >> 1;
    for (; j & bit; bit >>= 1) j ^= bit;
    j ^= bit;
    if (i < j) { [re[i], re[j]] = [re[j], re[i]]; [im[i], im[j]] = [im[j], im[i]]; }
  }
  for (let len = 2; len <= n; len <<= 1) {
    const ang = ((inverse ? 2 : -2) * Math.PI) / len, half = len >> 1;
    for (let k = 0; k < half; k++) {
      const wr = Math.cos(ang * k), wi = Math.sin(ang * k);
      for (let i = k; i < n; i += len) {
        const j = i + half, xr = re[j] * wr - im[j] * wi, xi = re[j] * wi + im[j] * wr;
        re[j] = re[i] - xr; im[j] = im[i] - xi; re[i] += xr; im[i] += xi;
      }
    }
  }
  if (inverse) for (let i = 0; i < n; i++) { re[i] /= n; im[i] /= n; }
}

const hann = Float64Array.from({ length: CLEAN.fft }, (_, i) => 0.5 - 0.5 * Math.cos((2 * Math.PI * i) / CLEAN.fft));

// The power of the background at each pitch, from the quietest moments between the pieces; null when no moment is free
function noiseOf(channels, rate, pieces) {
  const N = CLEAN.fft, half = N / 2, x = channels[0], frames = [];
  for (let at = 0; at + N <= x.length; at += CLEAN.hop) {
    const a = at / rate, b = (at + N) / rate;
    if (pieces.some((p) => p.start < b && p.end > a)) continue;
    let sum = 0;
    for (let i = 0; i < N; i++) sum += x[at + i] * x[at + i];
    frames.push([sum, at]);
  }
  if (frames.length < 6) return null;
  frames.sort((p, q) => p[0] - q[0]);
  const used = frames.slice(0, Math.min(200, Math.max(6, Math.floor(frames.length / 2)))), power = new Float64Array(half + 1);
  let sum = 0;
  for (const [e, at] of used) {
    const re = new Float64Array(N), im = new Float64Array(N);
    for (let i = 0; i < N; i++) re[i] = x[at + i] * hann[i];
    fft(re, im);
    for (let k = 0; k <= half; k++) power[k] += (re[k] * re[k] + im[k] * im[k]) / used.length;
    sum += e / N / used.length;
  }
  return { power, db: 10 * Math.log10(sum + 1e-10) };
}

// amount 0 to 1: 1 lowers the background by 30 dB
function lowerNoise(x, noise, amount) {
  const N = CLEAN.fft, H = CLEAN.hop, half = N / 2, out = new Float64Array(x.length + 2 * N), sum = new Float64Array(x.length + 2 * N);
  const least = Math.pow(10, (-30 * amount) / 20), kept = new Float64Array(half + 1).fill(least), g = new Float64Array(half + 1);
  for (let at = -N + H; at < x.length; at += H) {
    const re = new Float64Array(N), im = new Float64Array(N);
    for (let i = 0; i < N; i++) { const v = x[at + i]; re[i] = v === undefined ? 0 : v * hann[i]; }
    fft(re, im);
    for (let k = 0; k <= half; k++) {
      const now = Math.max(least, 1 - (3 * noise.power[k]) / (re[k] * re[k] + im[k] * im[k] + 1e-12));
      kept[k] = now > kept[k] ? now : kept[k] * 0.6 + now * 0.4;       // opens at once, closes softly
    }
    for (let k = 0; k <= half; k++) g[k] = (kept[Math.max(0, k - 1)] + 2 * kept[k] + kept[Math.min(half, k + 1)]) / 4;
    for (let k = 0; k < N; k++) { const v = g[k <= half ? k : N - k]; re[k] *= v; im[k] *= v; }
    fft(re, im, true);
    for (let i = 0; i < N; i++) { out[at + i + N] += re[i] * hann[i]; sum[at + i + N] += hann[i] * hann[i]; }
  }
  return Float32Array.from(x, (_, i) => out[i + N] / Math.max(sum[i + N], 1e-3));
}

// second order high pass
function lowCut(x, rate, hz) {
  const w = (2 * Math.PI * hz) / rate, cos = Math.cos(w), alpha = Math.sin(w) / Math.SQRT2, a0 = 1 + alpha;
  const b0 = (1 + cos) / 2 / a0, b1 = -(1 + cos) / a0, a1 = (-2 * cos) / a0, a2 = (1 - alpha) / a0;
  const out = new Float32Array(x.length);
  let x1 = 0, x2 = 0, y1 = 0, y2 = 0;
  for (let i = 0; i < x.length; i++) {
    const y = b0 * x[i] + b1 * x1 + b0 * x2 - a1 * y1 - a2 * y2;
    x2 = x1; x1 = x[i]; y2 = y1; y1 = y; out[i] = y;
  }
  return out;
}

// One piece as it is saved. opts: {noise, amount, lowCut (Hz, 0 for none), fadeOut (s)}
function cutPiece(channels, rate, start, end, opts) {
  const pad = CLEAN.fft, from = Math.max(0, Math.round(start * rate)), to = Math.min(channels[0].length, Math.round(end * rate));
  const a = Math.max(0, from - pad), b = Math.min(channels[0].length, to + pad), n = to - from;
  const fadeIn = Math.min(Math.round(CLEAN.fadeIn * rate), n >> 1), fadeOut = Math.min(Math.round((opts.fadeOut || 0.003) * rate), n - fadeIn);
  return channels.map((c) => {
    let x = c.slice(a, b);
    if (opts.noise && opts.amount > 0) x = lowerNoise(x, opts.noise, opts.amount);
    if (opts.lowCut > 0) x = lowCut(x, rate, opts.lowCut);
    x = x.slice(from - a, to - a);
    for (let i = 0; i < fadeIn; i++) x[i] *= 0.5 - 0.5 * Math.cos((Math.PI * i) / fadeIn);
    for (let i = 0; i < fadeOut; i++) x[n - 1 - i] *= 0.5 - 0.5 * Math.cos((Math.PI * i) / fadeOut);
    return x;
  });
}

if (typeof module !== "undefined") module.exports = { CLEAN, levels, findPieces, noiseOf, lowerNoise, lowCut, cutPiece };
