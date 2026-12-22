"""Lightweight, local vocal measurements and rule-based coaching."""
from __future__ import annotations

import io
import math
from typing import Any

import av
import librosa
import numpy as np

SAMPLE_RATE = 22050
HOP_LENGTH = 512
FRAME_LENGTH = 2048


def decode_audio(data: bytes) -> np.ndarray:
    """Decode browser audio containers with PyAV and resample to mono PCM."""
    try:
        with av.open(io.BytesIO(data)) as container:
            stream = next((item for item in container.streams if item.type == "audio"), None)
            if stream is None:
                raise ValueError("No audio stream")
            resampler = av.AudioResampler(format="fltp", layout="mono", rate=SAMPLE_RATE)
            chunks: list[np.ndarray] = []
            for frame in container.decode(stream):
                chunks.extend(part.to_ndarray().reshape(-1) for part in resampler.resample(frame))
            chunks.extend(part.to_ndarray().reshape(-1) for part in resampler.resample(None))
        if not chunks:
            raise ValueError("No audio samples")
        return np.concatenate(chunks).astype(np.float32, copy=False)
    except Exception as exc:
        raise ValueError("I couldn’t decode that recording. Please make a new take and try again.") from exc


def _segments(mask: np.ndarray) -> list[tuple[int, int]]:
    edges = np.diff(np.r_[False, mask, False].astype(np.int8))
    starts = np.flatnonzero(edges == 1)
    ends = np.flatnonzero(edges == -1)
    return list(zip(starts.tolist(), ends.tolist()))


def _lilly_quip(measurements: dict[str, Any]) -> str | None:
    """Return an occasional light line, only for a clear and non-serious result."""
    offset = measurements["target_offset_semitones"]
    movement = measurements["sustain_pitch_variation_cents_p90"]
    interval_cv = measurements["onset_interval_variation"]
    serious = (
        (offset is not None and abs(offset) > 1.5)
        or (movement is not None and movement > 120)
        or (interval_cv is not None and interval_cv > 0.65)
    )
    if serious:
        return None
    if offset is not None and 0.45 <= abs(offset) <= 1.5:
        return "That note took a little detour. Let’s walk it back to the reference."
    if movement is not None and 45 <= movement <= 120:
        return "That note wandered a little. Let’s give it a calmer landing."
    if offset is not None and abs(offset) <= 0.3 and movement is not None and movement < 25:
        return "You held that one neatly. See? We can behave when we want to."
    if interval_cv is not None and 0.25 <= interval_cv <= 0.65:
        return "The beat and the notes are still negotiating. Let’s get them on speaking terms."
    return None


def analyze_audio(samples: np.ndarray, sample_rate: int = SAMPLE_RATE, target_hz: float | None = None) -> dict[str, Any]:
    samples = np.asarray(samples, dtype=np.float32).reshape(-1)
    samples = samples[np.isfinite(samples)]
    duration = len(samples) / sample_rate
    if duration < 2.0:
        raise ValueError("That take is too short to analyse. Try recording for at least 3 seconds.")
    peak = float(np.max(np.abs(samples))) if len(samples) else 0.0
    rms_all = float(np.sqrt(np.mean(np.square(samples)))) if len(samples) else 0.0
    if peak < 0.012 or rms_all < 0.003:
        raise ValueError("I could barely hear a voice in that take. Move a little closer to the mic and try again.")

    rms = librosa.feature.rms(y=samples, frame_length=FRAME_LENGTH, hop_length=HOP_LENGTH, center=True)[0]
    active_threshold = max(0.006, float(np.max(rms)) * 0.05)
    active = rms >= active_threshold
    active_frames = int(active.sum())
    if active_frames < max(8, int(0.35 * sample_rate / HOP_LENGTH)):
        raise ValueError("There isn’t enough clear vocal sound to analyse. Try a slightly longer take in a quiet room.")

    f0 = librosa.yin(
        samples,
        fmin=50,
        fmax=2100,
        sr=sample_rate,
        frame_length=FRAME_LENGTH,
        hop_length=HOP_LENGTH,
    )
    flatness = librosa.feature.spectral_flatness(
        y=samples, n_fft=FRAME_LENGTH, hop_length=HOP_LENGTH, center=True
    )[0]
    usable = min(len(f0), len(active))
    f0 = f0[:usable]
    active = active[:usable]
    tonal = flatness[:usable] < 0.45
    pitch_valid = active & tonal & np.isfinite(f0) & (f0 >= 50) & (f0 <= 2000)
    voiced_f0 = f0[pitch_valid]
    frame_seconds = HOP_LENGTH / sample_rate
    pitch_median = float(np.median(voiced_f0)) if len(voiced_f0) else None
    pitch_spread = None
    pitch_transition_jumps = None
    longest_sustain = 0.0
    sustain_stability_cents = None
    if len(voiced_f0) >= 6:
        midi = 69 + 12 * np.log2(np.maximum(f0, 1e-6) / 440.0)
        runs: list[tuple[int, int]] = []
        run_start = None
        for index, valid in enumerate(pitch_valid):
            if valid and run_start is None:
                run_start = index
            elif not valid and run_start is not None:
                runs.append((run_start, index)); run_start = None
        if run_start is not None:
            runs.append((run_start, len(pitch_valid)))
        candidates = []
        for start, end in runs:
            if end - start < 10:
                continue
            section = midi[start:end]
            split = np.flatnonzero(np.abs(np.diff(section)) > 0.8) + 1
            for held in np.split(section, split):
                if len(held) >= 10:
                    candidates.append(held)
        if candidates:
            held = max(candidates, key=len)
            longest_sustain = float(len(held) * frame_seconds)
            center = float(np.median(held))
            sustain_stability_cents = float(np.percentile(np.abs(held - center), 90) * 100)
        pitch_spread = float(np.percentile(voiced_f0, 90) - np.percentile(voiced_f0, 10))
        adjacent_valid = pitch_valid[1:] & pitch_valid[:-1]
        jumps = np.abs(np.diff(midi))
        pitch_transition_jumps = int(np.sum(adjacent_valid & (jumps > 3.0)))

    target_offset = None
    if target_hz is not None and 50 <= target_hz <= 2000 and pitch_median is not None:
        target_offset = float(12 * math.log2(pitch_median / target_hz))

    active_runs = _segments(active)
    longest_phrase = max((end - start for start, end in active_runs), default=0) * frame_seconds
    active_rms = rms[active]
    loudness_range_db = None
    if len(active_rms) > 2:
        low = max(float(np.percentile(active_rms, 10)), 1e-6)
        high = max(float(np.percentile(active_rms, 90)), low)
        loudness_range_db = float(20 * math.log10(high / low))

    onset_frames = librosa.onset.onset_detect(y=samples, sr=sample_rate, hop_length=HOP_LENGTH, backtrack=False)
    onset_times = librosa.frames_to_time(onset_frames, sr=sample_rate, hop_length=HOP_LENGTH)
    onset_count = int(len(onset_times))
    interval_cv = None
    if onset_count >= 4:
        intervals = np.diff(onset_times)
        if float(np.mean(intervals)) > 0:
            interval_cv = float(np.std(intervals) / np.mean(intervals))

    return {
        "duration_seconds": round(duration, 2),
        "active_voice_seconds": round(active_frames * frame_seconds, 2),
        "median_pitch_hz": round(pitch_median, 1) if pitch_median else None,
        "tonal_frame_ratio": round(float(np.sum(pitch_valid) / max(1, active_frames)), 2),
        "pitch_range_hz_p10_p90": round(pitch_spread, 1) if pitch_spread is not None else None,
        "large_pitch_transitions": pitch_transition_jumps,
        "longest_sustain_seconds": round(longest_sustain, 2),
        "sustain_pitch_variation_cents_p90": round(sustain_stability_cents, 1) if sustain_stability_cents is not None else None,
        "target_pitch_hz": round(target_hz, 1) if target_hz else None,
        "target_offset_semitones": round(target_offset, 2) if target_offset is not None else None,
        "longest_active_phrase_seconds": round(longest_phrase, 2),
        "loudness_range_db_p10_p90": round(loudness_range_db, 1) if loudness_range_db is not None else None,
        "detected_onsets": onset_count,
        "onset_interval_variation": round(interval_cv, 2) if interval_cv is not None else None,
        "sample_rate_hz": sample_rate,
    }


def coach_feedback(exercise: str, measurements: dict[str, Any], focus: str = "") -> dict[str, Any]:
    title = f"{exercise} {focus}".strip().lower()
    pitch = measurements["median_pitch_hz"]
    sustain = measurements["sustain_pitch_variation_cents_p90"]
    sustain_seconds = measurements["longest_sustain_seconds"]
    target_offset = measurements["target_offset_semitones"]
    interval_cv = measurements["onset_interval_variation"]
    strengths: list[str] = []
    areas: list[str] = []

    if pitch is None:
        verdict = "I can’t give you a reliable pitch assessment from this take. I heard sound, but not a clear pitched vocal line."
        areas.append("Give me a comfortable sung or hummed note for a few seconds, close to the microphone and away from background noise.")
        advice = "Try one easy ‘mmm’ at a comfortable pitch. Keep it relaxed and let the note ring for three seconds; don’t push for volume or range."
        assignment = {"name": "Gentle humming", "duration_minutes": 2, "repetitions": 4,
                      "instructions": "Hum one comfortable ‘mmm’ for 3 seconds, rest for 2 seconds, and repeat 4 times."}
        return {"feedback": f"{verdict} {advice}", "verdict": verdict, "strengths": [],
                "improvement_areas": areas, "advice": advice, "next_assignment": assignment,
                "suggested_exercise": assignment}

    if target_offset is not None:
        if abs(target_offset) <= 0.5:
            strengths.append("You brought the center of the note close to the reference you entered.")
        else:
            direction = "above" if target_offset > 0 else "below"
            amount = abs(target_offset)
            size = "a little" if amount <= 1.5 else "clearly"
            areas.append(f"The center of your note sat {size} {direction} the reference. That gives us a specific direction to correct, though one short take can’t tell us how every note landed.")

    if sustain_seconds >= 0.45 and sustain is not None:
        if sustain < 40:
            strengths.append("Your longest held note stayed centered in this take.")
        else:
            extent = "quite a bit" if sustain > 120 else "some"
            areas.append(f"Your voice moved {extent} while you held the note. The movement can include natural vibrato, and this analysis can’t reliably separate vibrato from unsteadiness. For this exercise, aim for a comfortable center without forcing the note still.")

    rhythm_exercise = "rhythm" in title or "timing" in title
    if rhythm_exercise and interval_cv is not None and measurements["detected_onsets"] >= 4:
        if interval_cv <= 0.25:
            strengths.append("The note starts in this short phrase were spaced fairly evenly.")
        else:
            areas.append("The note starts didn’t land evenly in this phrase. This is a rough timing estimate, not a comparison with a beat track, but it suggests slowing the pattern down before building speed.")

    if not strengths and not areas:
        verdict = "Nothing in this short take gives me a clear correction to make yet. I’m not going to invent one."
        advice = "Repeat the same exercise once with a steady microphone position. If you want pitch-accuracy feedback, enter a reference note first."
        assignment = {"name": exercise or "Gentle humming", "duration_minutes": 2, "repetitions": 4,
                      "instructions": "Repeat the exercise for 5 to 8 seconds at an easy volume, rest, and do 4 rounds."}
        return {"feedback": f"{verdict} {advice}", "verdict": verdict, "strengths": [],
                "improvement_areas": [], "advice": advice, "next_assignment": assignment,
                "suggested_exercise": assignment}

    # Only these exercise measurements support a coaching correction. Loudness
    # and phrase duration stay available for review, not as assumed vocal faults.
    if target_offset is not None and abs(target_offset) > 0.5:
        direction = "above" if target_offset > 0 else "below"
        distance = "a little" if abs(target_offset) <= 1.5 else "clearly"
        verdict = f"The center of your note landed {distance} {direction} the reference you entered. That’s the clearest thing to work on in this take."
        advice = "Listen to the reference, pause, then hum it back without sliding up or down to find it. Repeat five times, leaving a breath between tries. Keep the sound easy; accuracy comes before volume."
        if sustain_seconds >= 0.45 and sustain is not None and sustain >= 40:
            verdict += " The held part also moved around; some of that may be natural vibrato, so I’m not calling every movement a mistake."
            advice += " After each match, hold the note comfortably for three seconds and notice its center without clamping down on natural vibrato."
        assignment = {"name": "Pitch matching", "duration_minutes": 3, "repetitions": 5,
                      "instructions": "Listen to your reference note, pause, and hum it back cleanly 5 times. Rest briefly between attempts."}
    elif rhythm_exercise and interval_cv is not None and measurements["detected_onsets"] >= 4 and interval_cv > 0.25:
        verdict = "Your notes weren’t landing consistently in this phrase. The timing estimate is rough, but slowing the pattern down should make the pulse easier to control."
        advice = "Tap four even beats first. Speak ‘la’ once on each tap, then sing the same pattern. Keep the tempo slow until the notes line up comfortably."
        assignment = {"name": "Steady four-beat phrase", "duration_minutes": 3, "repetitions": 4,
                      "instructions": "Tap four even beats, speak ‘la’ on each beat, then sing the pattern. Repeat 4 rounds at a slow tempo."}
    elif rhythm_exercise and interval_cv is not None and measurements["detected_onsets"] >= 4:
        verdict = "The note starts in this phrase were spaced fairly evenly. That’s a useful pulse; keep it clean before you try singing faster."
        advice = "Tap the same four-beat pattern, then sing one comfortable syllable on each tap. Keep the tempo steady for four rounds."
        assignment = {"name": "Steady four-beat phrase", "duration_minutes": 3, "repetitions": 4,
                      "instructions": "Tap four even beats and sing one comfortable syllable on each beat. Repeat 4 rounds at the same tempo."}
    elif sustain_seconds >= 0.45 and sustain is not None and sustain >= 40:
        verdict = "Your held note didn’t stay centered through the whole phrase. There is noticeable movement, although some of it may be natural vibrato."
        advice = "Use a comfortable middle note at an easy, medium-soft volume. Hold it for three seconds and listen for a steady center; don’t clamp down on gentle vibrato or force the sound."
        assignment = {"name": "Centered sustained note", "duration_minutes": 3, "repetitions": 5,
                      "instructions": "Hold one comfortable note for 3 seconds, rest for 2 seconds, and repeat 5 times. Keep the sound easy; allow natural vibrato."}
    else:
        if target_offset is not None:
            if sustain_seconds >= 0.45 and sustain is not None and sustain < 40:
                verdict = "You matched the reference closely, and the clearest held section stayed centered. Keep that controlled, easy sound."
            else:
                verdict = "You brought the center of the note close to your reference. I can’t judge steadiness from a held section that wasn’t clear in this take."
        elif sustain_seconds >= 0.45 and sustain is not None and sustain < 40:
            verdict = "Your held note stayed centered in the clearest part of this take. That’s useful control. I can’t judge note accuracy without a reference pitch."
        elif rhythm_exercise and interval_cv is None:
            verdict = "I couldn’t detect enough clear note starts to assess your timing. I won’t guess at your rhythm from this take."
            areas.append("Try a slightly longer phrase with at least four distinct notes so there is enough timing information to compare.")
        else:
            verdict = "There’s a useful start here, but this take doesn’t give me enough evidence to judge the exercise more closely."
        advice = "Keep the same relaxed setup and repeat the exercise once. For a pitch-accuracy check, enter a reference note before recording; otherwise I can comment on steadiness, not whether the note is right."
        assignment = {"name": "Focused repeat", "duration_minutes": 2, "repetitions": 4,
                      "instructions": "Repeat the selected exercise for 5 to 8 seconds, rest briefly, and do 4 easy rounds."}

    quip = _lilly_quip(measurements)
    if quip and areas and not any(word in verdict.lower() for word in ("didn’t", "weren’t", "noticeable")):
        verdict += " " + quip
    feedback = f"{verdict} {advice}"
    return {
        "feedback": feedback,
        "verdict": verdict,
        "strengths": strengths[:3],
        "improvement_areas": areas[:3],
        "advice": advice,
        "next_assignment": assignment,
        "suggested_exercise": assignment,
    }
