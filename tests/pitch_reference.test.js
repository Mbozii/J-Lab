const test = require('node:test');
const assert = require('node:assert/strict');
const { NOTE_NAMES, NOTE_SHARPS, frequencyForPitch } = require('../pitch_reference.js');

test('selector keeps the flat note spellings and exposes all required sharp names', () => {
  assert.deepEqual(NOTE_NAMES, ['C', 'C#', 'D', 'Eb', 'E', 'F', 'F#', 'G', 'Ab', 'A', 'Bb', 'B']);
  assert.deepEqual(NOTE_SHARPS, ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B']);
  assert.equal(new Set(NOTE_NAMES).size, 12);
});

test('reference frequencies match standard equal temperament', () => {
  assert.equal(frequencyForPitch('A', 4), 440);
  assert.ok(Math.abs(frequencyForPitch('C', 4) - 261.625565) < 0.001);
  assert.ok(Math.abs(frequencyForPitch('C#', 4) - 277.182631) < 0.001);
  assert.equal(frequencyForPitch('D#', 4), frequencyForPitch('Eb', 4));
  assert.ok(Math.abs(frequencyForPitch('C', 5) - frequencyForPitch('C', 4) * 2) < 0.001);
});

test('selector frequency range stays inside the analyser target range', () => {
  assert.ok(frequencyForPitch('C', 2) >= 50);
  assert.ok(frequencyForPitch('B', 6) <= 2000);
});

test('invalid pitch choices are rejected', () => {
  assert.throws(() => frequencyForPitch('H', 4), RangeError);
  assert.throws(() => frequencyForPitch('C', 7), RangeError);
});
