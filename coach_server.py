"""J-Lab local vocal analysis API."""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.staticfiles import StaticFiles

from coach_analysis import SAMPLE_RATE, analyze_audio, coach_feedback, decode_audio

ROOT = Path(__file__).resolve().parent
DATABASE_PATH = Path(os.environ.get("JLAB_DATABASE_PATH", ROOT / "jlab_history.sqlite3"))
MAX_AUDIO_BYTES = 20 * 1024 * 1024
app = FastAPI(title="J-Lab · Lilly’s vocal coaching")


def connect_db() -> sqlite3.Connection:
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("""CREATE TABLE IF NOT EXISTS sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL,
        exercise TEXT NOT NULL,
        measurements_json TEXT NOT NULL,
        strengths_json TEXT NOT NULL,
        improvement_areas_json TEXT NOT NULL,
        suggested_exercise_json TEXT NOT NULL
    )""")
    return connection


@contextmanager
def db_session():
    connection = connect_db()
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


@app.get("/api/status")
def status() -> dict[str, Any]:
    return {"ready": True, "engine": "local signal analysis", "model": None, "device": "local CPU"}


@app.get("/api/history")
def history(limit: int = 20) -> dict[str, Any]:
    with db_session() as connection:
        rows = connection.execute(
            "SELECT * FROM sessions ORDER BY id DESC LIMIT ?", (max(1, min(limit, 100)),)
        ).fetchall()
    sessions = []
    for row in rows:
        sessions.append({
            "id": row["id"], "created_at": row["created_at"], "exercise": row["exercise"],
            "measurements": json.loads(row["measurements_json"]),
            "strengths": json.loads(row["strengths_json"]),
            "improvement_areas": json.loads(row["improvement_areas_json"]),
            "suggested_exercise": json.loads(row["suggested_exercise_json"]),
        })
    return {"sessions": sessions, "total": len(sessions)}


@app.post("/api/feedback")
async def feedback(
    audio: UploadFile = File(...),
    exercise: str = Form("vocal practice"),
    exercise_tip: str = Form(""),
    exercise_focus: str = Form("general vocal practice"),
    target_hz: float | None = Form(None),
) -> dict[str, Any]:
    del exercise_tip  # Kept for compatibility with the existing frontend request.
    contents = await audio.read(MAX_AUDIO_BYTES + 1)
    if not contents:
        raise HTTPException(status_code=400, detail="The recording is empty. Please record a short take first.")
    if len(contents) > MAX_AUDIO_BYTES:
        raise HTTPException(status_code=413, detail="That recording is over 20 MB. Try a shorter practice take.")
    if target_hz is not None and not 50 <= target_hz <= 2000:
        raise HTTPException(status_code=422, detail="Reference pitch must be between 50 and 2000 Hz.")
    try:
        samples = decode_audio(contents)
        measurements = analyze_audio(samples, SAMPLE_RATE, target_hz)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    coaching = coach_feedback(exercise, measurements, exercise_focus)
    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with db_session() as connection:
        previous = connection.execute(
            "SELECT created_at, measurements_json FROM sessions WHERE exercise = ? ORDER BY id DESC LIMIT 1",
            (exercise,),
        ).fetchone()
        cursor = connection.execute(
            "INSERT INTO sessions (created_at, exercise, measurements_json, strengths_json, improvement_areas_json, suggested_exercise_json) VALUES (?, ?, ?, ?, ?, ?)",
            (created_at, exercise, json.dumps(measurements), json.dumps(coaching["strengths"]),
             json.dumps(coaching["improvement_areas"]), json.dumps(coaching["suggested_exercise"])),
        )
        session_id = cursor.lastrowid

    comparison = None
    if previous:
        old = json.loads(previous["measurements_json"])
        comparisons = []
        for key, label, lower_is_better in (
            ("sustain_pitch_variation_cents_p90", "pitch movement during the longest held section", True),
            ("target_offset_semitones", "distance from the reference pitch", True),
            ("onset_interval_variation", "variation in detected onset spacing", True),
        ):
            now_value, old_value = measurements.get(key), old.get(key)
            if now_value is not None and old_value is not None:
                delta = round(now_value - old_value, 2)
                if abs(delta) < 0.05:
                    summary = f"About the same {label} as last time"
                    trend = "steady"
                else:
                    improved = (delta < 0) == lower_is_better
                    trend = "lower" if delta < 0 else "higher"
                    summary = f"{abs(delta)} {label} {'less' if delta < 0 else 'more'} than last time"
                    if not improved:
                        summary += " (not necessarily worse; check the exercise and recording conditions)"
                comparisons.append({"measurement": key, "label": label, "previous": old_value, "current": now_value,
                                    "change": delta, "trend": trend, "summary": summary})
        comparison = {"previous_session_at": previous["created_at"], "changes": comparisons}

    return {
        "feedback": coaching["feedback"],
        "verdict": coaching["verdict"],
        "strengths": coaching["strengths"],
        "improvement_areas": coaching["improvement_areas"],
        "advice": coaching["advice"],
        "next_assignment": coaching["next_assignment"],
        "suggested_exercise": coaching["suggested_exercise"],
        "measurements": measurements,
        "session": {"id": session_id, "created_at": created_at, "exercise": exercise},
        "comparison": comparison,
        "engine": "local signal analysis",
        "local": True,
    }


app.mount("/", StaticFiles(directory=ROOT, html=True), name="site")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
