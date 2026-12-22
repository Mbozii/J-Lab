(function attachPitchReference(root) {
  const NOTE_NAMES = Object.freeze(['C', 'C#', 'D', 'Eb', 'E', 'F', 'F#', 'G', 'Ab', 'A', 'Bb', 'B']);
  const NOTE_SHARPS = Object.freeze(['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B']);
  const PITCH_CLASS = new Map(NOTE_NAMES.map((note, index) => [note, index]));
  NOTE_SHARPS.forEach((note, index) => PITCH_CLASS.set(note, index));

  function frequencyForPitch(noteName, octave) {
    const pitchClass = PITCH_CLASS.get(noteName);
    if (pitchClass === undefined || !Number.isInteger(octave) || octave < 2 || octave > 6) {
      throw new RangeError('Choose a chromatic note and an octave from 2 to 6.');
    }
    const midiNote = (octave + 1) * 12 + pitchClass;
    return 440 * (2 ** ((midiNote - 69) / 12));
  }

  const api = Object.freeze({ NOTE_NAMES, NOTE_SHARPS, frequencyForPitch });
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  root.JLabPitch = api;
})(globalThis);
