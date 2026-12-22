# J-Lab

J-Lab is a beginner-friendly vocal practice site with Lilly, a lightweight local vocal coach. Lilly is direct, warm, and specific; she adds an occasional playful line only when the measured take supports it. She does not joke about unclear recordings or serious difficulties. J-Lab does not use a model, cloud API, API key, or subscription. Record or upload a take for preview and local analysis. Audio is not stored; structured measurements and coaching results are kept in a local SQLite database.

Pitch matching uses a local Web Audio reference keyboard with all 12 chromatic notes and octaves 2–6 (octave 4 by default). The selected note’s exact frequency is sent as `target_hz`. **Play reference note** makes a longer piano-like tone; **Sustain note** holds it until stopped, with a 10-second safety limit. The mic is unavailable while either tone plays and briefly afterward.

## Start J-Lab

Use Python 3.12 on Intel macOS. From this folder:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python coach_server.py
```

Open <http://127.0.0.1:8000>. Leave the terminal open while practising. Microphone recording works on localhost. No model files are downloaded.

The analysis uses YIN pitch estimates, a pitch-hold movement measure, RMS loudness, active phrase duration, and detected onset spacing. Pitch matching against a target is only reported when a reference frequency is entered. These are lightweight acoustic estimates, not a professional vocal assessment: microphone position and background sounds can affect results, and the engine cannot directly measure airflow or reliably separate natural vibrato from all other pitch movement.

Practice analysis history is saved in `jlab_history.sqlite3` beside the server. To store it elsewhere, set `JLAB_DATABASE_PATH` before launching.

## Tests

```sh
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
node --test tests/pitch_reference.test.js
```

The tests cover synthetic known-frequency pitch, reference matching, sustained pitch, loudness changes, onset timing, silence and short-take handling, audio decoding, feedback content, and the API/history flow.
