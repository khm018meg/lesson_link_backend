"""
Tests for AI notes. No real AI service is called: OpenAI and Claude are replaced by a
fake that answers like they do, so the tests are free and work offline.

Run with:  uv run python test_ai.py
"""
import io
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import wave

backend_dir = os.path.dirname(os.path.abspath(__file__))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

_tmp = tempfile.mkdtemp()
os.environ["LESSONLINK_UPLOAD_DIR"] = os.path.join(_tmp, "uploads")
os.environ["LESSONLINK_ENV_FILE"] = os.path.join(_tmp, ".env")  # never touch your real .env

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import ai
import config
import database
import models
import processing
from main import app

engine = create_engine(f"sqlite:///{os.path.join(_tmp, 'test.db')}", connect_args={"check_same_thread": False})
TestSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)
database.Base.metadata.create_all(bind=engine)
database.SessionLocal = TestSession  # background processing uses this too


def override_get_db():
    db = TestSession()
    try:
        yield db
    finally:
        db.close()


app.dependency_overrides[database.get_db] = override_get_db
client = TestClient(app)
processing.TEST_MODE_DELAY_SECONDS = 0


class FakeClock:
    """Waiting in tests takes no real time: sleeping just moves this clock forward."""
    def __init__(self):
        self.t = 1000.0
    def now(self):
        return self.t
    def sleep(self, seconds):
        self.t += seconds


fake_clock = FakeClock()
ai.clock, ai.sleep = fake_clock.now, fake_clock.sleep


def set_mode(mode):
    """mode: off, test, real (premium: OpenAI + Claude) or groq"""
    config.AI_TEST_MODE = mode == "test"
    config.AI_PROVIDER = "groq" if mode == "groq" else ""
    config.OPENAI_API_KEY = "sk-test-openai" if mode == "real" else ""
    config.ANTHROPIC_API_KEY = "sk-test-anthropic" if mode == "real" else ""
    config.GROQ_API_KEY = "gsk-test-groq" if mode == "groq" else ""
    ai._budget = None


def make_wav(seconds=3):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(i / 10))) for i in range(8000 * seconds)))
    return buf.getvalue()


def login(name):
    client.post("/auth/register", json={"username": name, "email": f"{name}@test.com", "password": "password123"})
    token = client.post("/auth/login", json={"username": name, "password": "password123"}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def new_lesson(headers, audio=None, mime="audio/wav", seconds=3, title="Photosynthesis basics"):
    lesson = client.post("/lessons", json={"title": title, "subject": "Biology", "durationSeconds": seconds}, headers=headers).json()
    res = client.put(f"/lessons/{lesson['id']}/audio", files={"file": ("rec", audio or make_wav(), mime)}, headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


GOOD_NOTES = {
    "summary": {"headline": "Plants turn light into chemical energy.", "keyPoints": ["Chlorophyll absorbs light"],
                "coreTerms": [{"term": "Chlorophyll", "definition": "Green pigment"}]},
    "cornellNotes": {"cues": [{"cue": "Where?", "note": "In chloroplasts"}], "summary": "Light to sugar."},
    "flashcards": [{"question": "Pigment?", "answer": "Chlorophyll"}],
    "quiz": [
        {"question": "Organelle?", "options": ["Nucleus", "Chloroplast", "Ribosome", "Vacuole"], "correctIndex": 1, "explanation": "Chloroplasts."},
        {"question": "Broken one", "options": ["A", "B"], "correctIndex": 7, "explanation": "x"},
    ],
    "report": {"overview": "An intro to photosynthesis.", "outline": [{"time": "0:00", "topic": "Intro", "summary": "Basics"}],
               "actionItems": ["Read chapter 4 by Friday"], "reviewTopics": ["Light reactions"], "furtherStudy": ["Calvin cycle"]},
}


class FakeAI:
    """Pretends to be OpenAI + Claude. Records every request it gets."""

    def __init__(self, openai_replies=None, claude_replies=None, on_openai=None, groq_audio_replies=None, groq_chat_replies=None):
        self.openai_replies = list(openai_replies or [])
        self.claude_replies = list(claude_replies or [])
        self.groq_audio_replies = list(groq_audio_replies or [])
        self.groq_chat_replies = list(groq_chat_replies or [])
        self.on_openai = on_openai
        self.openai_calls, self.claude_calls = [], []
        self.groq_audio_calls, self.groq_chat_calls = [], []
        self.groq_chat_log = []  # (fake time, estimated tokens) for checking the per-minute pacing

    def handler(self, request: httpx.Request):
        if request.url == httpx.URL(ai.OPENAI_TRANSCRIBE_URL):
            self.openai_calls.append(request)
            if self.on_openai:
                self.on_openai()
            reply = self.openai_replies.pop(0) if self.openai_replies else (200, {"text": f"Part {len(self.openai_calls)}. Plants use light. They make sugar."})
            return httpx.Response(reply[0], json=reply[1])
        if request.url == httpx.URL(ai.GROQ_TRANSCRIBE_URL):
            self.groq_audio_calls.append(request)
            n = len(self.groq_audio_calls)
            reply = self.groq_audio_replies.pop(0) if self.groq_audio_replies else (200, {"text": "ignored", "segments": [
                {"start": 0.0, "text": f"Part {n} begins.", "no_speech_prob": 0.01},
                {"start": 4.5, "text": "Chlorophyll absorbs light.", "no_speech_prob": 0.02},
                {"start": 9.0, "text": "Thank you.", "no_speech_prob": 0.95},
                {"start": 75.0, "text": "Homework: read chapter 4.", "no_speech_prob": 0.03},
            ]})
            return httpx.Response(reply[0], json=reply[1])
        if request.url == httpx.URL(ai.GROQ_CHAT_URL):
            self.groq_chat_calls.append(request)
            body = json.loads(request.content)
            estimate = sum(ai._tokens(m["content"]) for m in body["messages"]) + body["max_tokens"]
            self.groq_chat_log.append((fake_clock.now(), estimate))
            if self.groq_chat_replies:
                status, payload = self.groq_chat_replies.pop(0)
                return httpx.Response(status, json=payload)
            fmt = body.get("response_format")
            if not fmt:  # a condensing step: plain-text notes
                return httpx.Response(200, json=groq_ok("[0:00] Condensed notes. " + "Key idea. " * 60))
            wanted = fmt["json_schema"]["schema"]["properties"].keys()
            return httpx.Response(200, json=groq_ok(json.dumps({k: GOOD_NOTES[k] for k in wanted})))
        if request.url == httpx.URL(ai.ANTHROPIC_MESSAGES_URL):
            self.claude_calls.append(request)
            reply = self.claude_replies.pop(0) if self.claude_replies else (200, claude_ok(GOOD_NOTES))
            return httpx.Response(reply[0], json=reply[1])
        return httpx.Response(404)

    def install(self):
        ai.make_client = lambda: httpx.Client(transport=httpx.MockTransport(self.handler))
        return self


def groq_ok(content, finish="stop"):
    return {"choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": finish}]}


def claude_ok(notes, stop="end_turn"):
    return {"content": [{"type": "thinking", "thinking": "..."}, {"type": "text", "text": json.dumps(notes)}], "stop_reason": stop}


def get(headers, lesson_id):
    return client.get(f"/lessons/{lesson_id}", headers=headers).json()


def test_ai():
    h = login("student1")

    print("\n--- 1. AI off: nothing starts, and asking explains how to set it up ---")
    set_mode("off")
    assert client.get("/api/ai/status").json() == {"mode": "off", "provider": None, "transcribeModel": None, "notesModel": None}
    lesson = new_lesson(h)
    assert lesson["processingStatus"] is None
    res = client.post(f"/lessons/{lesson['id']}/notes", headers=h)
    assert res.status_code == 503 and "GROQ_API_KEY" in res.json()["detail"]
    print(" status=off, upload leaves notes alone, POST /notes -> 503 with instructions")

    print("\n--- 2. Test mode: labelled sample notes, no AI called ---")
    set_mode("test")
    fake = FakeAI().install()
    lesson = new_lesson(h)
    assert lesson["processingStatus"] == "queued"   # the upload reply comes before the work
    done = get(h, lesson["id"])                     # TestClient runs background work right after
    assert done["processingStatus"] == "ready" and done["notesTestMode"] is True
    assert done["summary"]["headline"].startswith("[Test mode]") and done["report"]["outline"]
    assert done["transcript"][0]["text"].startswith("Test mode")
    assert not fake.openai_calls and not fake.claude_calls
    print(" ready, clearly labelled [Test mode], zero AI requests")

    print("\n--- 3. Real mode (simulated services): transcript, notes and report saved ---")
    set_mode("real")
    fake = FakeAI().install()
    lesson = new_lesson(h, seconds=3)
    done = get(h, lesson["id"])
    assert done["processingStatus"] == "ready", done["processingError"]
    assert done["notesTestMode"] is False and done["notesGeneratedAt"]
    assert done["summary"] == GOOD_NOTES["summary"] and done["report"] == GOOD_NOTES["report"]
    assert [q["question"] for q in done["quiz"]] == ["Organelle?"], "broken quiz question should be dropped"
    assert done["transcript"][0]["time"] == "0:00" and "Plants use light" in done["transcript"][0]["text"]
    oa, cl = fake.openai_calls[0], fake.claude_calls[0]
    assert oa.headers["authorization"] == "Bearer sk-test-openai"
    assert b'name="model"\r\n\r\ngpt-transcribe' in oa.content and b"Photosynthesis basics" in oa.content
    body = json.loads(cl.content)
    assert cl.headers["x-api-key"] == "sk-test-anthropic" and cl.headers["anthropic-version"] == ai.ANTHROPIC_VERSION
    assert body["model"] == "claude-sonnet-5-5" and body["output_config"]["format"]["type"] == "json_schema"
    assert "[0:00]" in body["messages"][0]["content"] and "Lesson: Photosynthesis basics" in body["messages"][0]["content"]
    print(" correct keys, models, structured output request; broken quiz question dropped")

    print("\n--- 4. Long recording is cut into 10-minute pieces with matching times ---")
    if shutil.which("ffmpeg"):
        path = os.path.join(_tmp, "long.mp3")
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=300:duration=1500",
                        "-ac", "1", "-b:a", "16k", path], check=True)
        fake = FakeAI().install()
        lesson = new_lesson(h, audio=open(path, "rb").read(), mime="audio/mpeg", seconds=1500)
        done = get(h, lesson["id"])
        assert done["processingStatus"] == "ready", done["processingError"]
        assert len(fake.openai_calls) == 3, len(fake.openai_calls)
        times = [s["time"] for s in done["transcript"]]
        assert times[0] == "0:00" and "10:00" in times and "20:00" in times, times
        assert b"Previous part ended" in fake.openai_calls[1].content
        print(f" 25 minutes -> {len(fake.openai_calls)} pieces, times {times}")
    else:
        print(" (skipped: ffmpeg isn't installed on this computer)")

    print("\n--- 5. Without ffmpeg, big files fail with clear instructions ---")
    real_which = ai.shutil.which
    ai.shutil.which = lambda name: None
    sys.modules["imageio_ffmpeg"] = None  # act as if imageio-ffmpeg isn't installed either
    old_max = ai.OPENAI_MAX_BYTES
    ai.OPENAI_MAX_BYTES = 1000
    try:
        FakeAI().install()
        done = get(h, new_lesson(h)["id"])
        assert done["processingStatus"] == "failed" and "uv add imageio-ffmpeg" in done["processingError"]
    finally:
        ai.shutil.which, ai.OPENAI_MAX_BYTES = real_which, old_max
        del sys.modules["imageio_ffmpeg"]
    print(" failed:", done["processingError"][:70], "...")

    print("\n--- 5b. ffmpeg from the imageio-ffmpeg package works when none is installed ---")
    if real_which("ffmpeg"):
        import types
        bundled = types.ModuleType("imageio_ffmpeg")
        bundled.get_ffmpeg_exe = lambda: real_which("ffmpeg")  # stands in for the bundled copy
        sys.modules["imageio_ffmpeg"] = bundled
        ai.shutil.which = lambda name: None
        try:
            fake = FakeAI().install()
            done = get(h, new_lesson(h, audio=open(os.path.join(_tmp, "long.mp3"), "rb").read(), mime="audio/mpeg", seconds=1500)["id"])
            assert done["processingStatus"] == "ready" and len(fake.openai_calls) == 3, done["processingError"]
        finally:
            ai.shutil.which = real_which
            del sys.modules["imageio_ffmpeg"]
        print(" no system ffmpeg, bundled one used: 25 minutes -> 3 pieces")
    else:
        print(" (skipped: no ffmpeg on this computer to stand in for the bundled one)")

    print("\n--- 6. Errors become plain messages; temporary ones are retried ---")
    FakeAI(openai_replies=[(401, {"error": {"message": "Incorrect API key"}})]).install()
    done = get(h, new_lesson(h)["id"])
    assert done["processingStatus"] == "failed" and "OPENAI_API_KEY" in done["processingError"]

    FakeAI(claude_replies=[(200, {"content": [{"type": "text", "text": "not json"}], "stop_reason": "end_turn"})]).install()
    done = get(h, new_lesson(h)["id"])
    assert done["processingStatus"] == "failed" and "expected format" in done["processingError"]
    assert done["transcript"], "the transcript is kept even when notes fail"

    fake = FakeAI(claude_replies=[(529, {"error": {"message": "Overloaded"}}), (200, claude_ok(GOOD_NOTES))]).install()
    done = get(h, new_lesson(h)["id"])
    assert done["processingStatus"] == "ready" and len(fake.claude_calls) == 2

    FakeAI(claude_replies=[(200, claude_ok(GOOD_NOTES, stop="max_tokens"))]).install()
    assert "too long" in get(h, new_lesson(h)["id"])["processingError"]

    FakeAI(openai_replies=[(200, {"text": "   "})]).install()
    assert get(h, new_lesson(h)["id"])["processingError"] == "No speech was found in this recording."
    print(" bad key, bad format, overloaded-then-ok (retried), too long, silence: all handled")

    print("\n--- 7. Try again / regenerate, and no double-starts ---")
    FakeAI(openai_replies=[(200, {"text": ""})]).install()
    failed = new_lesson(h)
    assert get(h, failed["id"])["processingStatus"] == "failed"
    FakeAI().install()
    res = client.post(f"/lessons/{failed['id']}/notes", headers=h)
    assert res.status_code == 202 and res.json()["processingStatus"] == "queued"
    assert get(h, failed["id"])["processingStatus"] == "ready"
    with TestSession() as db:
        db.get(models.Lesson, failed["id"]).processing_status = "transcribing"; db.commit()
    assert client.post(f"/lessons/{failed['id']}/notes", headers=h).status_code == 409
    other = login("student2")
    assert client.post(f"/lessons/{failed['id']}/notes", headers=other).status_code == 404
    no_audio = client.post("/lessons", json={"title": "x"}, headers=h).json()
    assert client.post(f"/lessons/{no_audio['id']}/notes", headers=h).status_code == 400
    print(" retry works; 409 while busy; 404 for other users; 400 without a recording")

    print("\n--- 8. Server restart mid-way, and deleting a lesson mid-way ---")
    with TestSession() as db:
        assert processing.recover_interrupted(db) == 1
    stuck = get(h, failed["id"])
    assert stuck["processingStatus"] == "failed" and "restarted" in stuck["processingError"]

    doomed = client.post("/lessons", json={"title": "Deleted soon"}, headers=h).json()

    def delete_it():
        with TestSession() as db:
            db.delete(db.get(models.Lesson, doomed["id"])); db.commit()

    FakeAI(on_openai=delete_it).install()
    res = client.put(f"/lessons/{doomed['id']}/audio", files={"file": ("r", make_wav(), "audio/wav")}, headers=h)
    assert res.status_code == 200
    assert client.get(f"/lessons/{doomed['id']}", headers=h).status_code == 404
    print(" interrupted jobs marked failed; deleting during processing is harmless")

    print("\n--- 9. Groq (free): exact timestamps, notes in two requests ---")
    set_mode("groq")
    status_info = client.get("/ai/status").json()
    assert status_info == {"mode": "real", "provider": "groq", "transcribeModel": "whisper-large-v3-turbo", "notesModel": "openai/gpt-oss-120b"}
    fake = FakeAI().install()
    done = get(h, new_lesson(h, seconds=90)["id"])
    assert done["processingStatus"] == "ready", done["processingError"]
    assert not fake.openai_calls and not fake.claude_calls
    audio = fake.groq_audio_calls[0]
    assert audio.headers["authorization"] == "Bearer gsk-test-groq"
    assert b"whisper-large-v3-turbo" in audio.content and b"verbose_json" in audio.content
    texts = " ".join(seg["text"] for seg in done["transcript"])
    assert "Thank you." not in texts, "non-speech segment should be skipped"
    assert done["transcript"][0]["time"] == "0:00" and "Homework: read chapter 4." in texts
    assert len(fake.groq_chat_calls) == 2, "short lesson: no condensing, two notes requests"
    bodies = [json.loads(c.content) for c in fake.groq_chat_calls]
    for b in bodies:
        assert b["model"] == "openai/gpt-oss-120b" and b["reasoning_effort"] == "low"
        assert b["response_format"]["json_schema"]["strict"] is True
    assert set(bodies[0]["response_format"]["json_schema"]["schema"]["properties"]) == {"summary", "cornellNotes", "report"}
    assert set(bodies[1]["response_format"]["json_schema"]["schema"]["properties"]) == {"flashcards", "quiz"}
    assert done["report"] == GOOD_NOTES["report"] and [q["question"] for q in done["quiz"]] == ["Organelle?"]
    print(" exact times from Groq, silence filtered, 2 strict-JSON requests, notes merged")

    print("\n--- 10. Groq with a long lecture: condensed first, paced under 8,000 tokens/minute ---")
    long_segments = [{"start": i * 6.0, "text": f"Sentence {i} about photosynthesis and the light reactions in plants.", "no_speech_prob": 0.01} for i in range(900)]
    fake = FakeAI(groq_audio_replies=[(200, {"text": "x", "segments": long_segments})]).install()
    start_clock = fake_clock.now()
    done = get(h, new_lesson(h, seconds=5400)["id"])
    assert done["processingStatus"] == "ready", done["processingError"]
    condense_calls = [c for c in fake.groq_chat_calls if "response_format" not in json.loads(c.content)]
    assert len(condense_calls) >= 2, len(condense_calls)
    final_inputs = [json.loads(c.content)["messages"][1]["content"] for c in fake.groq_chat_calls if "response_format" in json.loads(c.content)]
    assert all("<lesson_notes>" in t for t in final_inputs), "final requests should use the condensed notes"
    log = fake.groq_chat_log
    for t0, _ in log:
        window = sum(n for t, n in log if t0 <= t < t0 + 60)
        assert window <= config.GROQ_TOKENS_PER_MINUTE, (window, log)
    waited = fake_clock.now() - start_clock
    print(f" {len(condense_calls)} condensing steps + 2 notes requests; every 60s window <= 8000 tokens; waited {waited:.0f}s (fake clock)")

    print("\n--- 11. Groq errors become plain messages ---")
    FakeAI(groq_audio_replies=[(401, {"error": {"message": "Invalid API Key"}})]).install()
    assert "GROQ_API_KEY" in get(h, new_lesson(h)["id"])["processingError"]
    FakeAI(groq_chat_replies=[(200, groq_ok("{", finish="length"))]).install()
    assert "cut off" in get(h, new_lesson(h)["id"])["processingError"]
    FakeAI(groq_chat_replies=[(429, {"error": {"message": "Rate limit reached"}})] * 3 + [(200, groq_ok(json.dumps({k: GOOD_NOTES[k] for k in ("summary", "cornellNotes", "report")})))]).install()
    assert get(h, new_lesson(h)["id"])["processingStatus"] == "ready", "429s are waited out and retried"
    FakeAI(groq_chat_replies=[(413, {"error": {"message": "Request too large"}})]).install()
    assert "too large" in get(h, new_lesson(h)["id"])["processingError"]
    print(" bad key, cut-off answer, rate limit (retried), request too large: all handled")

    print("\n--- 12. Course material: the pages the teacher names reach the AI ---")
    bio = client.post("/subjects", json={"name": "Biology"}, headers=h).json()
    with TestSession() as db:
        db.add(models.SubjectMaterial(subject_id=bio["id"], filename="Bio textbook.pdf", kind="pdf", page_count=3, pages=[
            {"label": "40", "text": "Cells are the basic unit of life."},
            {"label": "41", "text": "Chloroplasts capture light energy for photosynthesis."},
            {"label": "42", "text": "Mitochondria release energy in respiration."},
        ])); db.commit()
    teacher_says = "Open your books on page 42. Chloroplasts capture light energy."

    def lesson_in_subject():
        lesson = client.post("/lessons", json={"title": "Energy in cells", "subjectId": bio["id"], "durationSeconds": 3}, headers=h).json()
        client.put(f"/lessons/{lesson['id']}/audio", files={"file": ("r", make_wav(), "audio/wav")}, headers=h)
        return get(h, lesson["id"])

    set_mode("real")
    fake = FakeAI(openai_replies=[(200, {"text": teacher_says})]).install()
    done = lesson_in_subject()
    assert done["processingStatus"] == "ready", done["processingError"]
    content = json.loads(fake.claude_calls[0].content)["messages"][0]["content"]
    assert "<course_material>" in content and "[Bio textbook.pdf, page 42]" in content
    assert content.index("page 42]") < content.index("page 41]"), "the page the teacher named comes first"
    assert "never guess a page number" in json.loads(fake.claude_calls[0].content)["system"]

    set_mode("groq")
    fake = FakeAI(groq_audio_replies=[(200, {"text": "x", "segments": [{"start": 0, "text": teacher_says, "no_speech_prob": 0.01}]})]).install()
    done = lesson_in_subject()
    assert done["processingStatus"] == "ready", done["processingError"]
    for call in fake.groq_chat_calls:
        assert "[Bio textbook.pdf, page 42]" in json.loads(call.content)["messages"][1]["content"]
    assert all(n <= config.GROQ_TOKENS_PER_MINUTE for _, n in fake.groq_chat_log)

    fake = FakeAI().install()
    plain = get(h, new_lesson(h)["id"])  # a lesson with no subject: no material block
    assert "<course_material>" not in json.loads(fake.groq_chat_calls[0].content)["messages"][1]["content"]
    print(" Claude and Groq both get the named page first; Groq stays within its free limit; no subject = no material")

    print("\n ALL AI TESTS PASSED! \n")


if __name__ == "__main__":
    test_ai()
