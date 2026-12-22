import io
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np
import av
from fastapi.testclient import TestClient

import coach_server
from coach_analysis import SAMPLE_RATE, analyze_audio, coach_feedback, decode_audio


def tone(frequency=220.0, duration=4.0, envelope=None):
    time = np.arange(int(SAMPLE_RATE * duration), dtype=np.float32) / SAMPLE_RATE
    if envelope is None:
        envelope = np.full_like(time, 0.3)
    return (np.sin(2 * np.pi * frequency * time) * envelope).astype(np.float32)


def wav_bytes(samples):
    output = io.BytesIO()
    pcm = np.clip(samples * 32767, -32768, 32767).astype("<i2")
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(pcm.tobytes())
    return output.getvalue()


class AudioAnalysisTests(unittest.TestCase):
    def test_yin_pitch_is_close_to_synthetic_tone(self):
        result = analyze_audio(tone(220.0))
        self.assertIsNotNone(result["median_pitch_hz"])
        self.assertAlmostEqual(result["median_pitch_hz"], 220.0, delta=3.0)

    def test_reference_pitch_offset_is_measured(self):
        result = analyze_audio(tone(220.0), target_hz=220.0)
        self.assertAlmostEqual(result["target_offset_semitones"], 0.0, delta=0.2)
        feedback = coach_feedback("Pitch matching", result, "pitch accuracy")
        self.assertTrue(any("reference" in item.lower() for item in feedback["strengths"]))

    def test_pitch_analyser_accepts_keyboard_octave_range(self):
        for frequency in (440 * (2 ** ((36 - 69) / 12)), 440 * (2 ** ((95 - 69) / 12))):
            result = analyze_audio(tone(frequency, 4.0), target_hz=frequency)
            self.assertIsNotNone(result["target_offset_semitones"])
            self.assertAlmostEqual(result["target_offset_semitones"], 0.0, delta=0.25)

    def test_reference_feedback_reports_direction_when_supported(self):
        result = analyze_audio(tone(233.08), target_hz=220.0)
        self.assertAlmostEqual(result["target_offset_semitones"], 1.0, delta=0.2)
        feedback = coach_feedback("Pitch matching", result, "pitch accuracy")
        self.assertTrue(any("above the reference" in item for item in feedback["improvement_areas"]))

    def test_no_reference_does_not_claim_sharp_or_flat(self):
        result = analyze_audio(tone(220.0))
        feedback = coach_feedback("Gentle humming", result, "pitch stability")
        self.assertIsNone(result["target_offset_semitones"])
        self.assertIn("can’t judge note accuracy without a reference pitch", feedback["verdict"])

    def test_sustained_pitch_measurement_is_present(self):
        result = analyze_audio(tone(220.0, 5.0))
        self.assertGreater(result["longest_sustain_seconds"], 1.0)
        self.assertIsNotNone(result["sustain_pitch_variation_cents_p90"])

    def test_rms_loudness_tracks_amplitude_change(self):
        env = np.r_[np.full(SAMPLE_RATE * 2, 0.08), np.full(SAMPLE_RATE * 2, 0.6)].astype(np.float32)
        result = analyze_audio(tone(220.0, 4.0, env))
        self.assertGreater(result["loudness_range_db_p10_p90"], 10)

    def test_onset_analysis_detects_repeated_rhythm(self):
        time = np.arange(SAMPLE_RATE * 5, dtype=np.float32) / SAMPLE_RATE
        envelope = np.zeros_like(time)
        for onset in np.arange(0.25, 4.6, 0.5):
            envelope[(time >= onset) & (time < onset + 0.22)] = 0.35
        result = analyze_audio(tone(220.0, 5.0, envelope))
        self.assertGreaterEqual(result["detected_onsets"], 4)
        self.assertIsNotNone(result["onset_interval_variation"])

    def test_silence_requests_a_new_recording(self):
        with self.assertRaisesRegex(ValueError, "could barely hear"):
            analyze_audio(np.zeros(SAMPLE_RATE * 3, dtype=np.float32))

    def test_unpitched_noise_does_not_get_a_fabricated_pitch(self):
        noise = np.random.default_rng(23).normal(0, 0.12, SAMPLE_RATE * 3).astype(np.float32)
        result = analyze_audio(noise)
        self.assertIsNone(result["median_pitch_hz"])
        coaching = coach_feedback("Pitch matching", result, "pitch accuracy")
        self.assertIn("not a clear pitched vocal line", coaching["verdict"])

    def test_short_recording_requests_a_new_recording(self):
        with self.assertRaisesRegex(ValueError, "too short"):
            analyze_audio(tone(220.0, 1.0))

    def test_feedback_contains_strengths_areas_and_practice(self):
        coaching = coach_feedback("Sustained note", analyze_audio(tone(220.0)), "pitch stability")
        self.assertTrue(coaching["strengths"])
        self.assertEqual(coaching["improvement_areas"], [])
        self.assertTrue(coaching["verdict"])
        self.assertTrue(coaching["advice"])
        self.assertIn("instructions", coaching["next_assignment"])

    def test_large_pitch_transitions_are_not_automatically_called_errors(self):
        measurements = analyze_audio(tone(220.0))
        measurements["large_pitch_transitions"] = 14
        feedback = coach_feedback("Ascending and descending scale", measurements, "vocal control")
        self.assertFalse(any("transition" in area.lower() or "jump" in area.lower() for area in feedback["improvement_areas"]))

    def test_loudness_variation_is_not_assumed_to_be_vocal_dynamics(self):
        measurements = analyze_audio(tone(220.0))
        measurements["loudness_range_db_p10_p90"] = 24.0
        feedback = coach_feedback("Volume control", measurements, "vocal dynamics")
        self.assertFalse(any("volume" in area.lower() or "loud" in area.lower() for area in feedback["improvement_areas"]))

    def test_pitch_movement_is_qualified_as_possible_vibrato(self):
        measurements = analyze_audio(tone(220.0))
        measurements["sustain_pitch_variation_cents_p90"] = 160.0
        measurements["longest_sustain_seconds"] = 3.0
        feedback = coach_feedback("Sustained note", measurements, "pitch stability")
        joined = " ".join(feedback["improvement_areas"]).lower()
        self.assertIn("natural vibrato", joined)
        self.assertIn("can’t reliably separate", joined)

    def test_rhythm_feedback_is_exercise_specific_and_cautious(self):
        measurements = analyze_audio(tone(220.0))
        measurements["onset_interval_variation"] = 0.7
        measurements["detected_onsets"] = 6
        feedback = coach_feedback("Basic rhythmic singing", measurements, "timing and rhythm")
        self.assertIn("rough", feedback["verdict"].lower())
        self.assertEqual(feedback["next_assignment"]["name"], "Steady four-beat phrase")

    def test_pyav_decodes_wav_recording(self):
        decoded = decode_audio(wav_bytes(tone(220.0, 3.0)))
        self.assertAlmostEqual(len(decoded) / SAMPLE_RATE, 3.0, delta=0.03)
        self.assertGreater(float(np.max(np.abs(decoded))), 0.2)

    def test_pyav_decodes_browser_style_webm_opus(self):
        sample_rate = 48000
        time = np.arange(sample_rate * 3, dtype=np.float32) / sample_rate
        samples = (np.sin(2 * np.pi * 220.0 * time) * 0.3).astype(np.float32)
        output = io.BytesIO()
        with av.open(output, mode="w", format="webm") as container:
            stream = container.add_stream("libopus", rate=sample_rate)
            stream.codec_context.layout = "mono"
            for start in range(0, len(samples), 960):
                frame = av.AudioFrame.from_ndarray(samples[start:start + 960].reshape(1, -1), format="fltp", layout="mono")
                frame.sample_rate = sample_rate
                for packet in stream.encode(frame):
                    container.mux(packet)
            for packet in stream.encode(None):
                container.mux(packet)
        decoded = decode_audio(output.getvalue())
        self.assertGreater(len(decoded) / SAMPLE_RATE, 2.8)
        self.assertGreater(float(np.max(np.abs(decoded))), 0.2)


class ApiTests(unittest.TestCase):
    def test_status_feedback_history_and_comparison(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch.object(coach_server, "DATABASE_PATH", Path(temp) / "history.sqlite3"):
                client = TestClient(coach_server.app)
                self.assertEqual(client.get("/api/status").json()["engine"], "local signal analysis")
                page = client.get("/").text
                self.assertIn("J-Lab", page)
                self.assertIn("Lilly’s verdict", page)
                self.assertIn("Technical analysis", page)
                for note in ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]:
                    self.assertIn(f'data-note="{note}"', page)
                self.assertIn("Play reference note", page)
                self.assertIn("Sustain note", page)
                self.assertIn("Record this note", page)
                self.assertIn('value="4" selected', page)
                file_data = ("practice.wav", wav_bytes(tone(220.0)), "audio/wav")
                first = client.post("/api/feedback", files={"audio": file_data}, data={"exercise": "Sustained note", "exercise_focus": "pitch stability"})
                self.assertEqual(first.status_code, 200, first.text)
                result = first.json()
                self.assertIn("measurements", result)
                self.assertIn("session", result)
                self.assertIn("verdict", result)
                self.assertIn("advice", result)
                self.assertIn("next_assignment", result)
                second = client.post("/api/feedback", files={"audio": file_data}, data={"exercise": "Sustained note"})
                self.assertEqual(second.status_code, 200, second.text)
                self.assertIsNotNone(second.json()["comparison"])
                c4_hz = 440 * (2 ** ((60 - 69) / 12))
                c4_audio = ("c4.wav", wav_bytes(tone(c4_hz)), "audio/wav")
                pitch_match = client.post("/api/feedback", files={"audio": c4_audio}, data={
                    "exercise": "Pitch matching — C4", "exercise_focus": "pitch accuracy", "target_hz": str(c4_hz)
                })
                self.assertEqual(pitch_match.status_code, 200, pitch_match.text)
                self.assertAlmostEqual(pitch_match.json()["measurements"]["target_pitch_hz"], c4_hz, delta=0.1)
                self.assertAlmostEqual(pitch_match.json()["measurements"]["target_offset_semitones"], 0.0, delta=0.1)
                history = client.get("/api/history").json()
                self.assertEqual(history["total"], 3)


if __name__ == "__main__":
    unittest.main()
