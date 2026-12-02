"""
Tests for the lesson routes. Uses a separate, temporary database,
so running it never touches your real users.db.

Run with:  uv run python test_lessons.py
"""
import os
import sys
import tempfile

backend_dir = os.path.dirname(os.path.abspath(__file__))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

# Keep test recordings in a temporary folder (must be set before the app is imported)
_tmp_dir = tempfile.mkdtemp()
os.environ["LESSONLINK_UPLOAD_DIR"] = os.path.join(_tmp_dir, "uploads")

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import database
from main import app

import storage

# --- Point the app at a throwaway test database ---
test_engine = create_engine(
    f"sqlite:///{os.path.join(_tmp_dir, 'test.db')}", connect_args={"check_same_thread": False}
)
TestSession = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
database.Base.metadata.create_all(bind=test_engine)


def override_get_db():
    db = TestSession()
    try:
        yield db
    finally:
        db.close()


app.dependency_overrides[database.get_db] = override_get_db
client = TestClient(app)

SAMPLE_LESSON = {
    "title": "Deep Learning: Backpropagation",
    "subject": "Computer Science",
    "subjectColor": "indigo",
    "professor": "Prof. Ng",
    "date": "2026-11-18",
    "duration": "46:12",
    "durationMinutes": 46,
    "summary": {"headline": "Chain rule all the way down.", "keyPoints": ["Backprop = chain rule"], "coreTerms": []},
    "cornellNotes": {"cues": [{"cue": "What is backprop?", "note": "Gradients via chain rule."}], "summary": "..."},
    "flashcards": [{"question": "Backprop relies on?", "answer": "The chain rule."}],
    "quiz": [{"question": "Max sigmoid derivative?", "options": ["1", "0.5", "0.25"], "correctIndex": 2, "explanation": "0.5 * 0.5"}],
    "transcript": [{"time": "00:00", "speaker": "Prof. Ng", "text": "Welcome everyone."}],
}


def register_and_login(username: str) -> dict:
    client.post("/auth/register", json={
        "username": username, "email": f"{username}@test.com", "password": "password123",
    })
    res = client.post("/auth/login", json={"username": username, "password": "password123"})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def test_lessons_flow():
    alice = register_and_login("alice")
    bob = register_and_login("bob")

    print("\n--- 1. Lessons require login ---")
    assert client.get("/lessons").status_code in (401, 403)
    assert client.post("/lessons", json=SAMPLE_LESSON).status_code in (401, 403)
    print(" Blocked without a token")

    print("\n--- 2. New user starts with no lessons ---")
    res = client.get("/lessons", headers=alice)
    assert res.status_code == 200 and res.json() == []
    print(" Empty list")

    print("\n--- 3. Create a lesson ---")
    res = client.post("/lessons", json=SAMPLE_LESSON, headers=alice)
    assert res.status_code == 201, res.text
    lesson = res.json()
    lesson_id = lesson["id"]
    for key in ("title", "subjectColor", "durationMinutes", "cornellNotes", "flashcards", "quiz", "transcript"):
        assert lesson[key] == SAMPLE_LESSON[key], key
    assert lesson["date"] == "2026-11-18"
    assert "createdAt" in lesson and "updatedAt" in lesson
    assert "ownerId" not in lesson and "owner_id" not in lesson
    print(" Created lesson", lesson_id, "- camelCase fields round-trip correctly")

    print("\n--- 4. Minimal lesson (title only) gets defaults ---")
    res = client.post("/lessons", json={"title": "Quick note"}, headers=alice)
    assert res.status_code == 201, res.text
    minimal = res.json()
    assert minimal["subject"] == "General"
    assert minimal["flashcards"] == [] and minimal["quiz"] == [] and minimal["transcript"] == []
    print(" Defaults applied")

    print("\n--- 5. Validation ---")
    assert client.post("/lessons", json={"title": ""}, headers=alice).status_code == 422
    assert client.post("/lessons", json={}, headers=alice).status_code == 422
    assert client.post("/lessons", json={"title": "x", "date": "not-a-date"}, headers=alice).status_code == 422
    print(" Bad input rejected (422)")

    print("\n--- 6. List is newest first ---")
    ids = [l["id"] for l in client.get("/lessons", headers=alice).json()]
    assert ids == [minimal["id"], lesson_id], ids
    print(" Order:", ids)

    print("\n--- 7. Get one lesson ---")
    res = client.get(f"/lessons/{lesson_id}", headers=alice)
    assert res.status_code == 200 and res.json()["title"] == SAMPLE_LESSON["title"]
    print(" Fetched")

    print("\n--- 8. Edit only the title ---")
    res = client.patch(f"/lessons/{lesson_id}", json={"title": "Backprop (edited)"}, headers=alice)
    assert res.status_code == 200, res.text
    edited = res.json()
    assert edited["title"] == "Backprop (edited)"
    assert edited["flashcards"] == SAMPLE_LESSON["flashcards"]  # untouched fields kept
    assert client.patch(f"/lessons/{lesson_id}", json={"title": None}, headers=alice).status_code == 422
    print(" Partial update works; can't null out the title")

    print("\n--- 9. Other users can't see or change it ---")
    assert client.get("/lessons", headers=bob).json() == []
    assert client.get(f"/lessons/{lesson_id}", headers=bob).status_code == 404
    assert client.patch(f"/lessons/{lesson_id}", json={"title": "hacked"}, headers=bob).status_code == 404
    assert client.delete(f"/lessons/{lesson_id}", headers=bob).status_code == 404
    assert client.get(f"/lessons/{lesson_id}", headers=alice).json()["title"] == "Backprop (edited)"
    print(" Bob gets 404 everywhere; Alice's lesson unchanged")

    print("\n--- 10. /api prefix works too ---")
    assert client.get("/api/lessons", headers=alice).status_code == 200
    print(" /api/lessons OK")

    print("\n--- 11. Delete ---")
    assert client.delete(f"/lessons/{lesson_id}", headers=alice).status_code == 204
    assert client.get(f"/lessons/{lesson_id}", headers=alice).status_code == 404
    assert client.delete(f"/lessons/{lesson_id}", headers=alice).status_code == 404
    assert [l["id"] for l in client.get("/lessons", headers=alice).json()] == [minimal["id"]]
    print(" Deleted")

    print("\n ALL LESSON TESTS PASSED! \n")


def test_audio_flow():
    carol = register_and_login("carol")
    dave = register_and_login("dave")
    lesson = client.post("/lessons", json={"title": "Recorded lecture"}, headers=carol).json()
    lid = lesson["id"]
    assert lesson["hasAudio"] is False

    fake_audio = b"\x1aE\xdf\xa3" + b"0123456789" * 5000  # 50 KB of pretend webm

    print("\n--- A1. Upload needs login and an audio type ---")
    files = {"file": ("rec.webm", fake_audio, "audio/webm;codecs=opus")}
    assert client.put(f"/lessons/{lid}/audio", files=files).status_code in (401, 403)
    bad = client.put(f"/lessons/{lid}/audio", files={"file": ("x.txt", b"hello", "text/plain")}, headers=carol)
    assert bad.status_code == 415, bad.text
    empty = client.put(f"/lessons/{lid}/audio", files={"file": ("e.webm", b"", "audio/webm")}, headers=carol)
    assert empty.status_code == 400, empty.text
    print(" Rejected: no login, wrong type, empty file")

    print("\n--- A2. Upload ---")
    res = client.put(f"/lessons/{lid}/audio", files=files, headers=carol)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["hasAudio"] is True and body["audioMimeType"] == "audio/webm" and body["audioSize"] == len(fake_audio)
    assert "audioFilename" not in body  # the file location stays private
    user_id = client.get("/auth/me", headers=carol).json()["id"]
    on_disk = storage.audio_path(user_id, f"lesson_{lid}.webm")
    assert on_disk.is_file() and on_disk.read_bytes() == fake_audio
    leftovers = [p.name for p in on_disk.parent.iterdir() if p.name.endswith(".tmp")]
    assert leftovers == [], leftovers
    print(" Saved to", on_disk.relative_to(_tmp_dir))

    print("\n--- A3. Download, including skipping ahead (Range) ---")
    res = client.get(f"/lessons/{lid}/audio", headers=carol)
    assert res.status_code == 200 and res.content == fake_audio
    assert res.headers["content-type"].startswith("audio/webm")
    part = client.get(f"/lessons/{lid}/audio", headers={**carol, "Range": "bytes=100-199"})
    assert part.status_code == 206 and part.content == fake_audio[100:200], part.status_code
    print(" Full download and partial (206) both work")

    print("\n--- A4. Other users can't get it ---")
    assert client.get(f"/lessons/{lid}/audio", headers=dave).status_code == 404
    assert client.put(f"/lessons/{lid}/audio", files=files, headers=dave).status_code == 404
    print(" 404 for Dave")

    print("\n--- A5. Replacing with a different format removes the old file ---")
    res = client.put(f"/lessons/{lid}/audio", files={"file": ("r.m4a", b"m4a-data", "audio/mp4")}, headers=carol)
    assert res.status_code == 200 and res.json()["audioMimeType"] == "audio/mp4"
    assert not on_disk.exists()
    new_file = storage.audio_path(user_id, f"lesson_{lid}.m4a")
    assert new_file.read_bytes() == b"m4a-data"
    print(" Old .webm gone, new .m4a saved")

    print("\n--- A6. Too-large files are refused ---")
    old_limit = storage.MAX_AUDIO_BYTES
    storage.MAX_AUDIO_BYTES = 1000
    try:
        res = client.put(f"/lessons/{lid}/audio", files=files, headers=carol)
        assert res.status_code == 413, res.text
    finally:
        storage.MAX_AUDIO_BYTES = old_limit
    assert new_file.read_bytes() == b"m4a-data"  # the existing recording is untouched
    assert [p.name for p in new_file.parent.iterdir() if p.name.endswith(".tmp")] == []
    print(" 413, and the previous recording survived")

    print("\n--- A7. Lesson without audio -> 404; deleting a lesson deletes its file ---")
    other = client.post("/lessons", json={"title": "No audio"}, headers=carol).json()
    assert client.get(f"/lessons/{other['id']}/audio", headers=carol).status_code == 404
    assert client.delete(f"/lessons/{lid}", headers=carol).status_code == 204
    assert not new_file.exists()
    print(" File removed with the lesson")

    print("\n ALL AUDIO TESTS PASSED! \n")


def test_old_database_upgrade():
    """An old users.db made before the audio columns existed should be upgraded automatically."""
    import sqlite3
    from database import add_missing_columns
    path = os.path.join(_tmp_dir, "old.db")
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR NOT NULL, email VARCHAR NOT NULL, hashed_password VARCHAR NOT NULL, role VARCHAR NOT NULL)")
    con.execute("CREATE TABLE lessons (id INTEGER PRIMARY KEY, owner_id INTEGER NOT NULL, title VARCHAR NOT NULL, subject VARCHAR NOT NULL, audio_url VARCHAR, flashcards JSON NOT NULL, quiz JSON NOT NULL, transcript JSON NOT NULL, created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL)")
    con.execute("INSERT INTO users VALUES (1, 'old', 'old@x.com', 'h', 'student')")
    con.commit(); con.close()

    old_engine = create_engine(f"sqlite:///{path}")
    database.Base.metadata.create_all(bind=old_engine)
    add_missing_columns(old_engine)
    add_missing_columns(old_engine)  # running twice is harmless
    con = sqlite3.connect(path)
    cols = {r[1] for r in con.execute("PRAGMA table_info(lessons)")}
    assert {"audio_filename", "audio_mime_type", "audio_size", "duration_seconds"} <= cols, cols
    assert con.execute("SELECT username FROM users").fetchone()[0] == "old"
    print("\n Old database upgraded, existing users kept\n")


if __name__ == "__main__":
    test_lessons_flow()
    test_audio_flow()
    test_old_database_upgrade()
