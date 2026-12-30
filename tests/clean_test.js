// Clean up, on made sounds. Run by test_clean.py, or: node tests/clean_test.js
"use strict";
const assert = require("assert");
const { findPieces, noiseOf, cutPiece } = require("../ui/clean-dsp.js");

const RATE = 48000;
let seed = 1;
const random = () => ((seed = (seed * 16807) % 2147483647) / 2147483647) * 2 - 1;
const db = (x, a, b) => { let s = 0; for (let i = a; i < b; i++) s += x[i] * x[i]; return 10 * Math.log10(s / (b - a) + 1e-12); };

function recording(noise) {
  const x = new Float32Array(2 * RATE);
  for (let i = 0; i < x.length; i++) x[i] = noise * random();
  for (const [at, level] of [[0.4, 0.05], [0.7, 0.5], [1.4, 0.45]]) {
    for (let i = 0; i < 0.15 * RATE; i++) x[Math.round(at * RATE) + i] += level * Math.exp(-i / (0.02 * RATE)) * Math.sin((2 * Math.PI * 900 * i) / RATE);
  }
  return [x];
}

const quiet = recording(0.0001), found = findPieces(quiet, RATE, 35).pieces;
assert.strictEqual(found.length, 3, "the soft click and the two hits");
assert.deepStrictEqual(found.map((p) => p.main), [false, true, true], "the soft click is not chosen");
found.forEach((p, i) => assert(Math.abs(p.start - [0.4, 0.7, 1.4][i]) < 0.02, "each starts at its hit"));
assert.strictEqual(findPieces(quiet, RATE, 15).pieces.length, 2, "less depth leaves the soft click out");
assert.strictEqual(findPieces(quiet, RATE, 35, 0.8).pieces.length, 2, "close hits join, and the soft click before stays apart");

const noisy = recording(0.01), pieces = findPieces(noisy, RATE, 30).pieces, noise = noiseOf(noisy, RATE, pieces);
assert(noise && Math.abs(noise.db - 20 * Math.log10(0.01 / Math.sqrt(3))) < 2, "the level of the noise");
const raw = cutPiece(noisy, RATE, 0.69, 1.2, { fadeOut: 0.003 })[0], clean = cutPiece(noisy, RATE, 0.69, 1.2, { noise, amount: 0.7, fadeOut: 0.003 })[0];
const s = (t) => Math.round(t * RATE);
assert.strictEqual(clean.length, s(1.2) - s(0.69));
assert(db(clean, s(0.3), s(0.45)) < db(raw, s(0.3), s(0.45)) - 10, "the noise after the hit goes down");
assert(Math.abs(db(clean, s(0.01), s(0.05)) - db(raw, s(0.01), s(0.05))) < 1, "the hit keeps its level");
assert(Math.abs(clean[0]) < 1e-4 && Math.abs(clean[clean.length - 1]) < 1e-4, "no click at the edges");
assert.strictEqual(noiseOf(noisy, RATE, [{ start: 0, end: 2 }]), null, "no free moment, no noise to learn");
console.log("clean up: ok");
