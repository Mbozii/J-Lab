const exercises = [...document.querySelectorAll('.exercise')];
const timerDisplay = document.querySelector('#timer');
const startBtn = document.querySelector('#startBtn');
const timerLabel = document.querySelector('#timerLabel');
const recordBtn = document.querySelector('#recordBtn');
const micStatus = document.querySelector('#micStatus');
const playback = document.querySelector('#playback');
const audioUpload = document.querySelector('#audioUpload');
const feedbackBtn = document.querySelector('#feedbackBtn');
const feedbackCard = document.querySelector('#feedbackCard');
const verdictText = document.querySelector('#verdictText');
const adviceText = document.querySelector('#adviceText');
const analysisDetails = document.querySelector('#analysisDetails');
const targetControl = document.querySelector('#targetControl');
const octaveSelect = document.querySelector('#octaveSelect');
const selectedReferenceNameEl = document.querySelector('#selectedReferenceName');
const selectedReferenceHzEl = document.querySelector('#selectedReferenceHz');
const playReferenceBtn = document.querySelector('#playReferenceBtn');
const sustainReferenceBtn = document.querySelector('#sustainReferenceBtn');
const recordNoteBtn = document.querySelector('#recordNoteBtn');
const referenceStatus = document.querySelector('#referenceStatus');
const noteButtons = [...document.querySelectorAll('.note-key')];
const { NOTE_NAMES, NOTE_SHARPS, frequencyForPitch } = window.JLabPitch;
let remaining = 120;
let interval = null;
let recorder = null;
let stream = null;
let chunks = [];
let recordingUrl = null;
let latestTake = null;
let takeExercise = null;
let takeTargetHz = null;
let takeReferenceName = null;
let selectedPitchClass = 0;
let selectedOctave = 4;
let selectedReferenceHz = frequencyForPitch('C', 4);
let referenceIsPlaying = false;
let microphoneStarting = false;
let audioContext = null;
let activeReferencePlayback = null;
let referenceAutoStop = null;

function formatTime(seconds) {
  return `${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}`;
}
function paintTimer() { timerDisplay.textContent = formatTime(remaining); }
function prepareTake(blob, status) {
  latestTake = blob;
  if (recordingUrl) URL.revokeObjectURL(recordingUrl);
  recordingUrl = URL.createObjectURL(blob);
  playback.src = recordingUrl;
  playback.hidden = false;
  feedbackBtn.hidden = false;
  feedbackCard.hidden = true;
  micStatus.textContent = status;
}
function updateReferenceSelection() {
  selectedOctave = Number(octaveSelect.value);
  const noteName = NOTE_SHARPS[selectedPitchClass];
  const flatName = NOTE_NAMES[selectedPitchClass];
  const fullName = flatName === noteName ? `${noteName}${selectedOctave}` : `${noteName}${selectedOctave} / ${flatName}${selectedOctave}`;
  selectedReferenceHz = frequencyForPitch(noteName, selectedOctave);
  selectedReferenceNameEl.textContent = fullName;
  selectedReferenceHzEl.textContent = `${selectedReferenceHz.toFixed(2)} Hz`;
  noteButtons.forEach((button) => {
    const chosen = Number(button.dataset.pitch) === selectedPitchClass;
    const noteFrequency = frequencyForPitch(button.dataset.note, selectedOctave);
    button.classList.toggle('chosen', chosen);
    button.setAttribute('aria-pressed', String(chosen));
    button.dataset.frequency = String(noteFrequency);
    button.title = `${button.dataset.note}${selectedOctave} · ${noteFrequency.toFixed(2)} Hz`;
    button.setAttribute('aria-label', `${button.dataset.note}${selectedOctave}, ${noteFrequency.toFixed(2)} hertz`);
  });
}
noteButtons.forEach((button) => button.addEventListener('click', () => {
  selectedPitchClass = Number(button.dataset.pitch);
  updateReferenceSelection();
  referenceStatus.textContent = `${selectedReferenceNameEl.textContent} selected. Play it as often as you like, then record your note.`;
}));
octaveSelect.addEventListener('change', () => {
  updateReferenceSelection();
  referenceStatus.textContent = `${selectedReferenceNameEl.textContent} selected. Play it as often as you like, then record your note.`;
});
updateReferenceSelection();
async function playReferenceNote(sustain = false) {
  if (referenceIsPlaying || microphoneStarting || recorder?.state === 'recording') return;
  const AudioContextClass = window.AudioContext || window.webkitAudioContext;
  if (!AudioContextClass) {
    referenceStatus.textContent = 'This browser cannot play a generated reference tone. Try a recent Safari, Chrome, or Firefox.';
    return;
  }
  referenceIsPlaying = true;
  updateRecordingControls();
  referenceStatus.textContent = sustain
    ? `Sustaining ${selectedReferenceNameEl.textContent}. Select Stop sustained note when you’re ready; the mic stays off.`
    : `Playing ${selectedReferenceNameEl.textContent}. The mic stays off until the longer tone and its short tail finish.`;
  try {
    audioContext ||= new AudioContextClass();
    if (audioContext.state === 'suspended') await audioContext.resume();
    const startAt = audioContext.currentTime;
    const envelope = audioContext.createGain();
    envelope.gain.setValueAtTime(0.0001, startAt);
    envelope.gain.exponentialRampToValueAtTime(0.22, startAt + 0.012);
    if (!sustain) envelope.gain.exponentialRampToValueAtTime(0.0001, startAt + 1.75);
    envelope.connect(audioContext.destination);
    const partials = [[1, 0.78], [2, 0.17], [3, 0.05]];
    const oscillators = [];
    partials.forEach(([multiple, volume]) => {
      const oscillator = audioContext.createOscillator();
      const partialGain = audioContext.createGain();
      oscillator.type = 'sine';
      oscillator.frequency.setValueAtTime(selectedReferenceHz * multiple, startAt);
      partialGain.gain.value = volume;
      oscillator.connect(partialGain);
      partialGain.connect(envelope);
      oscillator.start(startAt);
      if (!sustain) oscillator.stop(startAt + 1.8);
      oscillators.push(oscillator);
    });
    activeReferencePlayback = { envelope, oscillators, sustain, stopping: false };
    referenceAutoStop = window.setTimeout(stopReferencePlayback, sustain ? 10000 : 1850);
    updateRecordingControls();
  } catch {
    referenceIsPlaying = false;
    activeReferencePlayback = null;
    lockReferenceSelection(false);
    updateRecordingControls();
    referenceStatus.textContent = 'Could not play the reference note. Tap Play reference note and try again.';
  }
}
function stopReferencePlayback() {
  if (!activeReferencePlayback || activeReferencePlayback.stopping) return;
  const playbackState = activeReferencePlayback;
  playbackState.stopping = true;
  clearTimeout(referenceAutoStop);
  const now = audioContext.currentTime;
  const envelope = playbackState.envelope.gain;
  envelope.cancelScheduledValues(now);
  envelope.setValueAtTime(Math.max(envelope.value, 0.0001), now);
  envelope.exponentialRampToValueAtTime(0.0001, now + 0.14);
  playbackState.oscillators.forEach((oscillator) => {
    try { oscillator.stop(now + 0.16); } catch { /* It may already have stopped. */ }
  });
  referenceStatus.textContent = 'Reference finished. Waiting briefly for the room tone to fade before recording.';
  updateRecordingControls();
  window.setTimeout(() => {
    if (activeReferencePlayback !== playbackState) return;
    referenceIsPlaying = false;
    activeReferencePlayback = null;
    updateRecordingControls();
    referenceStatus.textContent = `${selectedReferenceNameEl.textContent} finished. The mic is clear; record your note when ready.`;
  }, 800);
}
playReferenceBtn.addEventListener('click', () => playReferenceNote(false));
sustainReferenceBtn.addEventListener('click', () => {
  if (activeReferencePlayback?.sustain && !activeReferencePlayback.stopping) {
    stopReferencePlayback();
  } else if (!referenceIsPlaying) {
    playReferenceNote(true);
  }
});
function updateRecordingControls() {
  const pitchMode = document.querySelector('.exercise.selected')?.dataset.target === 'true';
  const recording = recorder?.state === 'recording';
  const sustaining = Boolean(activeReferencePlayback?.sustain);
  const canStopSustaining = sustaining && !activeReferencePlayback.stopping;
  recordBtn.hidden = pitchMode;
  recordNoteBtn.hidden = !pitchMode;
  recordBtn.innerHTML = recording ? '<span class="record-dot"></span> Stop recording' : '<span class="record-dot"></span> Start recording';
  recordNoteBtn.innerHTML = recording ? '■ &nbsp; Stop singing this note' : '● &nbsp; Record this note';
  recordBtn.classList.toggle('recording', recording);
  recordNoteBtn.classList.toggle('recording', recording);
  sustainReferenceBtn.innerHTML = canStopSustaining
    ? '■ &nbsp; Stop sustained note'
    : '♩ &nbsp; Sustain note';
  sustainReferenceBtn.classList.toggle('sustaining', canStopSustaining);
  lockReferenceSelection(microphoneStarting || referenceIsPlaying || recording);
  recordBtn.disabled = microphoneStarting || referenceIsPlaying || (pitchMode && recording);
  recordNoteBtn.disabled = microphoneStarting || referenceIsPlaying;
  playReferenceBtn.disabled = microphoneStarting || referenceIsPlaying || recording;
  sustainReferenceBtn.disabled = microphoneStarting || recording || (referenceIsPlaying && !canStopSustaining);
}
function lockReferenceSelection(locked) {
  noteButtons.forEach((button) => { button.disabled = locked; });
  octaveSelect.disabled = locked;
}
function stopTimer(completed = false) {
  clearInterval(interval); interval = null;
  startBtn.innerHTML = '<span>▶</span> Start exercise';
  if (completed) {
    timerLabel.textContent = 'LOVELY WORK — TAKE A BREATH';
    const count = Number(localStorage.getItem('vocalBloomSessions') || 0) + 1;
    localStorage.setItem('vocalBloomSessions', String(count));
    saveSessionDay();
    renderProgress();
  } else timerLabel.textContent = 'READY WHEN YOU ARE';
}
function renderProgress() {
  const count = Number(localStorage.getItem('vocalBloomSessions') || 0);
  document.querySelector('#streakCount').textContent = count;
  const days = JSON.parse(localStorage.getItem('vocalBloomDays') || '[]');
  document.querySelectorAll('.week-days b').forEach((node, index) => node.classList.toggle('done', days.includes(index)));
}
exercises.forEach((button) => button.addEventListener('click', () => {
  exercises.forEach((item) => item.classList.toggle('selected', item === button));
  document.querySelector('#activeName').textContent = button.dataset.name;
  document.querySelector('#activeTip').textContent = button.dataset.tip;
  targetControl.hidden = button.dataset.target !== 'true';
  updateRecordingControls();
  remaining = Number.parseInt(button.dataset.time, 10) * 60;
  paintTimer();
  clearInterval(interval); interval = null;
  startBtn.innerHTML = '<span>▶</span> Start exercise';
  timerLabel.textContent = 'READY WHEN YOU ARE';
}));
startBtn.addEventListener('click', () => {
  if (interval) { stopTimer(); return; }
  if (!remaining) remaining = Number.parseInt(document.querySelector('.exercise.selected').dataset.time, 10) * 60;
  timerLabel.textContent = 'TAKE IT AT YOUR OWN PACE';
  startBtn.innerHTML = '<span>Ⅱ</span> Pause';
  interval = setInterval(() => {
    remaining -= 1; paintTimer();
    if (remaining <= 0) stopTimer(true);
  }, 1000);
});
document.querySelector('#resetTimer').addEventListener('click', () => {
  clearInterval(interval); interval = null;
  remaining = Number.parseInt(document.querySelector('.exercise.selected').dataset.time, 10) * 60;
  paintTimer(); startBtn.innerHTML = '<span>▶</span> Start exercise'; timerLabel.textContent = 'READY WHEN YOU ARE';
});

function saveSessionDay() {
  const days = JSON.parse(localStorage.getItem('vocalBloomDays') || '[]');
  const today = (new Date().getDay() + 6) % 7;
  if (!days.includes(today)) days.push(today);
  localStorage.setItem('vocalBloomDays', JSON.stringify(days));
}
async function toggleRecording() {
  if (recorder?.state === 'recording') { recorder.stop(); return; }
  if (referenceIsPlaying || microphoneStarting) return;
  if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
    micStatus.textContent = 'This browser does not support recording. Try a recent Chrome, Safari, or Firefox.';
    return;
  }
  microphoneStarting = true;
  updateRecordingControls();
  try {
    takeExercise = document.querySelector('.exercise.selected');
    takeTargetHz = takeExercise?.dataset.target === 'true' ? selectedReferenceHz : null;
    takeReferenceName = takeExercise?.dataset.target === 'true' ? selectedReferenceNameEl.textContent : null;
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    chunks = [];
    recorder = new MediaRecorder(stream);
    recorder.addEventListener('dataavailable', (event) => { if (event.data.size) chunks.push(event.data); });
    recorder.addEventListener('stop', () => {
      const blob = new Blob(chunks, { type: recorder.mimeType || 'audio/webm' });
      prepareTake(blob, 'Recorded take ready. Listen back, then ask Lilly for feedback.');
      stream?.getTracks().forEach((track) => track.stop()); stream = null;
      updateRecordingControls();
    });
    recorder.start();
    microphoneStarting = false;
    updateRecordingControls();
    micStatus.textContent = 'Recording… take your time.';
  } catch (error) {
    microphoneStarting = false;
    updateRecordingControls();
    micStatus.textContent = error?.name === 'NotAllowedError' ? 'Microphone access was blocked. Allow it in your browser settings to record.' : 'Could not start the microphone. Check that it is connected and try again.';
  }
}
recordBtn.addEventListener('click', toggleRecording);
recordNoteBtn.addEventListener('click', toggleRecording);
updateRecordingControls();
audioUpload.addEventListener('change', () => {
  const file = audioUpload.files?.[0];
  if (!file) return;
  if (recorder?.state === 'recording') {
    micStatus.textContent = 'Stop the current recording before uploading a file.';
    audioUpload.value = '';
    return;
  }
  const supportedName = /\.(wav|mp3|m4a|ogg|webm|aac|flac|mp4)$/i.test(file.name);
  if (!file.type.startsWith('audio/') && !supportedName) {
    micStatus.textContent = 'Choose an audio recording such as WAV, MP3, M4A, OGG, or WebM.';
    audioUpload.value = '';
    return;
  }
  takeExercise = document.querySelector('.exercise.selected');
  takeTargetHz = takeExercise?.dataset.target === 'true' ? selectedReferenceHz : null;
  takeReferenceName = takeExercise?.dataset.target === 'true' ? selectedReferenceNameEl.textContent : null;
  prepareTake(file, `${file.name} is ready. Listen back, then ask Lilly for feedback.`);
  audioUpload.value = '';
});
feedbackBtn.addEventListener('click', async () => {
  if (!latestTake) return;
  const exercise = takeExercise || document.querySelector('.exercise.selected');
  const form = new FormData();
  const extension = latestTake.type.includes('mp4') ? 'm4a' : latestTake.type.includes('wav') ? 'wav' : latestTake.type.includes('mpeg') ? 'mp3' : 'webm';
  form.append('audio', latestTake, latestTake.name || `practice.${extension}`);
  const exerciseName = exercise?.dataset.target === 'true' && takeReferenceName
    ? `${exercise.dataset.name} — ${takeReferenceName}`
    : exercise?.dataset.name || 'vocal practice';
  form.append('exercise', exerciseName);
  form.append('exercise_tip', exercise?.dataset.tip || '');
  form.append('exercise_focus', exercise?.dataset.focus || 'general vocal practice');
  if (takeTargetHz !== null) form.append('target_hz', String(takeTargetHz));
  feedbackBtn.disabled = true;
  feedbackBtn.textContent = 'Lilly is listening…';
  feedbackCard.hidden = false;
  verdictText.textContent = 'Lilly is checking the measurements from your take.';
  try {
    const response = await fetch('/api/feedback', { method: 'POST', body: form });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || 'Feedback could not be generated.');
    renderAnalysis(result);
    loadHistory();
  } catch (error) {
    verdictText.textContent = error.message.includes('Failed to fetch')
      ? 'Could not reach Lilly’s local coaching engine. Start J-Lab with “python coach_server.py”, then refresh this page.'
      : error.message;
    document.querySelector('#strengthsBlock').hidden = true;
    document.querySelector('#areasBlock').hidden = true;
    adviceText.textContent = '';
  } finally {
    feedbackBtn.disabled = false;
    feedbackBtn.textContent = '✧ Ask Lilly for feedback';
  }
});
function renderAnalysis(result) {
  verdictText.textContent = result.verdict || result.feedback || 'Lilly couldn’t form a verdict for this take.';
  adviceText.textContent = result.advice || '';
  renderCoachList('strengthsBlock', 'strengthsList', result.strengths || []);
  renderCoachList('areasBlock', 'areasList', result.improvement_areas || []);
  const assignment = result.next_assignment || result.suggested_exercise;
  document.querySelector('#assignmentName').textContent = assignment?.name || '';
  document.querySelector('#assignmentInstructions').textContent = assignment?.instructions || '';
  document.querySelector('#assignmentDose').textContent = assignment
    ? `${assignment.duration_minutes} minutes · ${assignment.repetitions} repetitions`
    : '';
  analysisDetails.replaceChildren();
  const measurements = result.measurements || {};
  const measureLabels = [
    ['median_pitch_hz', 'Typical detected pitch', (v) => `${v} Hz · an estimate, not a score`],
    ['target_pitch_hz', 'Entered reference pitch', (v) => `${v} Hz`],
    ['target_offset_semitones', 'Distance from the entered reference', (v) => `${v} semitones`],
    ['longest_sustain_seconds', 'Longest detected held section', (v) => `${v} seconds`],
    ['sustain_pitch_variation_cents_p90', 'Pitch movement during that section', (v) => `${v} cents · natural vibrato may be included`],
    ['longest_active_phrase_seconds', 'Longest continuous active sound', (v) => `${v} seconds · not a measure of airflow`],
    ['loudness_range_db_p10_p90', 'Recorded loudness variation', (v) => `${v} dB · mic distance affects this`],
    ['detected_onsets', 'Detected sound starts', (v) => `${v} · rough estimate`],
    ['onset_interval_variation', 'Spacing variation between sound starts', (v) => `${v} · not compared with a beat track`],
    ['large_pitch_transitions', 'Larger pitch changes detected', (v) => `${v} · may be intentional note changes`],
  ];
  const measured = measureLabels.filter(([key]) => measurements[key] !== null && measurements[key] !== undefined);
  if (measured.length) {
    const section = document.createElement('section');
    const heading = document.createElement('strong'); heading.textContent = 'Measurements from this take';
    const list = document.createElement('ul');
    measured.forEach(([key, label, format]) => { const li = document.createElement('li'); li.textContent = `${label}: ${format(measurements[key])}`; list.append(li); });
    section.append(heading, list); analysisDetails.append(section);
  }
  if (result.comparison?.changes?.length) {
    const section = document.createElement('p'); section.className = 'session-comparison';
    section.textContent = `Compared with your previous ${result.session.exercise} take: ${result.comparison.changes.map((change) => change.summary).join('; ')}.`;
    analysisDetails.append(section);
  }
}
function renderCoachList(blockId, listId, items) {
  const block = document.querySelector(`#${blockId}`);
  const list = document.querySelector(`#${listId}`);
  list.replaceChildren();
  block.hidden = !items.length;
  items.forEach((item) => { const li = document.createElement('li'); li.textContent = item; list.append(li); });
}
async function loadHistory() {
  const target = document.querySelector('#historySummary');
  try {
    const response = await fetch('/api/history?limit=3');
    if (!response.ok) return;
    const result = await response.json();
    target.replaceChildren();
    if (!result.sessions.length) return;
    const heading = document.createElement('strong'); heading.textContent = 'Recent analysed takes'; target.append(heading);
    result.sessions.forEach((session) => {
      const row = document.createElement('div');
      row.className = 'history-row';
      const date = new Date(session.created_at).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
      const title = document.createElement('strong'); title.textContent = `${date} · ${session.exercise}`;
      const detail = document.createElement('small');
      const note = session.strengths?.[0] || session.improvement_areas?.[0] || 'Take analysed; Lilly had no clear correction to call out.';
      detail.textContent = `Lilly noticed: ${note}`;
      row.append(title, detail);
      target.append(row);
    });
  } catch { /* History is optional when the page is served without the API. */ }
}
window.addEventListener('beforeunload', () => {
  stream?.getTracks().forEach((track) => track.stop());
  if (recordingUrl) URL.revokeObjectURL(recordingUrl);
});
renderProgress(); paintTimer(); loadHistory();
