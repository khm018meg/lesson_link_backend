"""
Talks to the AI services. Two providers (chosen in .env, see config.py):
  premium: OpenAI transcribes the recording, Claude writes the notes (best quality, paid)
  groq:    Groq transcribes (Whisper) and writes the notes (open models, free tier)

Either way: recording -> transcript -> notes, flashcards, quiz and a lesson report.
Nothing here touches the database; processing.py does that.
"""
import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import List, Optional

import httpx
from pydantic import BaseModel, ValidationError, field_validator

import config

OPENAI_TRANSCRIBE_URL = "https://api.openai.com/v1/audio/transcriptions"
ANTHROPIC_MESSAGES_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2026-10-21"
GROQ_TRANSCRIBE_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"

CHUNK_SECONDS = 10 * 60                 # long recordings are sent in 10-minute pieces
OPENAI_MAX_BYTES = 24 * 1024 * 1024     # OpenAI accepts up to 25 MB per file; keep a margin
DIRECT_UPLOAD_TYPES = {"flac", "mp3", "mp4", "mpeg", "mpga", "m4a", "ogg", "wav", "webm"}
RETRY_STATUSES = {408, 429, 500, 502, 503, 504, 529}
API_KEY_NAMES = {"OpenAI": "OPENAI_API_KEY", "Claude": "ANTHROPIC_API_KEY", "Groq": "GROQ_API_KEY"}

# Waiting functions, kept here so tests can replace them with a fake clock
clock = time.monotonic
sleep = time.sleep


class AIError(Exception):
    """A problem worth showing to the user, in plain words."""


def make_client() -> httpx.Client:
    # Transcribing 10 minutes of audio or writing a full set of notes can take a while
    return httpx.Client(timeout=httpx.Timeout(connect=20.0, read=600.0, write=120.0, pool=20.0))


# ----------------- shared request helper -----------------

def _post(client: httpx.Client, url: str, service: str, attempts: int = 3, max_wait: float = 30, **kwargs) -> dict:
    """POSTs with a few retries for busy/temporary errors. Returns the JSON reply."""
    for attempt in range(1, attempts + 1):
        try:
            response = client.post(url, **kwargs)
        except httpx.TimeoutException:
            if attempt == attempts:
                raise AIError(f"{service} took too long to answer. Try again in a few minutes.")
            sleep(2 * attempt)
            continue
        except httpx.HTTPError:
            if attempt == attempts:
                raise AIError(f"Couldn't connect to {service}. Check the internet connection and try again.")
            sleep(2 * attempt)
            continue

        if response.status_code < 300:
            return response.json()

        if response.status_code in RETRY_STATUSES and attempt < attempts:
            wait = response.headers.get("retry-after", "")
            sleep(min(float(wait), max_wait) if wait.replace(".", "", 1).isdigit() else 3 * attempt)
            continue

        try:
            detail = response.json().get("error", {}).get("message", "")
        except ValueError:
            detail = ""
        if response.status_code in (401, 403):
            raise AIError(f"{service} rejected the API key. Check {API_KEY_NAMES[service]} in test_backend/.env.")
        if response.status_code == 413:
            raise AIError(f"{service} said the request is too large for your plan. {detail}".strip())
        if response.status_code == 429:
            raise AIError(f"{service} says the account is out of credit or over its rate limit. {detail}".strip())
        raise AIError(f"{service} returned an error ({response.status_code}). {detail}".strip())
    raise AIError(f"{service} couldn't be reached.")  # not reached


# ----------------- 1. audio → text -----------------

def ffmpeg_exe() -> Optional[str]:
    """
    Finds ffmpeg: one installed on the computer (e.g. with Homebrew), or the copy bundled in the
    imageio-ffmpeg package (install with: uv add imageio-ffmpeg; no admin rights needed).
    """
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def split_audio(path: Path, workdir: Path) -> List[tuple]:
    """
    Returns [(start_seconds, file), ...] ready to send to OpenAI.
    With ffmpeg installed, the recording is made smaller (mono speech quality) and cut into
    10-minute pieces, so recordings of any length work. Without ffmpeg, only files under
    24 MB in a supported format can be sent, in one piece.
    """
    exe = ffmpeg_exe()
    if exe:
        pattern = workdir / "chunk_%03d.mp3"
        result = subprocess.run(
            [
                exe, "-hide_banner", "-loglevel", "error", "-y", "-i", str(path),
                "-vn", "-ac", "1", "-ar", "16000", "-c:a", "libmp3lame", "-b:a", "48k",
                "-f", "segment", "-segment_time", str(CHUNK_SECONDS), "-reset_timestamps", "1",
                str(pattern),
            ],
            capture_output=True, text=True, timeout=1800,
        )
        chunks = sorted(workdir.glob("chunk_*.mp3"))
        if result.returncode != 0 or not chunks:
            raise AIError(
                "The recording couldn't be read for transcription. It may be damaged or in an unusual format. "
                + (result.stderr.strip().splitlines() or [""])[-1][:200]
            )
        return [(i * CHUNK_SECONDS, chunk) for i, chunk in enumerate(chunks)]

    extension = path.suffix.lstrip(".").lower()
    if extension in DIRECT_UPLOAD_TYPES and path.stat().st_size <= OPENAI_MAX_BYTES:
        return [(0, path)]
    raise AIError(
        "This recording is too long to transcribe in one piece. Install ffmpeg: in the test_backend folder run "
        "'uv add imageio-ffmpeg' (or 'brew install ffmpeg'), restart the backend and try again."
    )


def transcribe_file(client: httpx.Client, path: Path, context: str) -> tuple:
    """
    Sends one audio file for transcription. Returns (text, segments):
    segments is [{"start": seconds, "text": ...}] when the service gives timestamps (Groq), else None.
    """
    mime = "audio/mpeg" if path.suffix == ".mp3" else "application/octet-stream"
    with open(path, "rb") as f:
        if config.ai_provider() == "groq":
            reply = _post(
                client, GROQ_TRANSCRIBE_URL, "Groq", attempts=4, max_wait=60,
                headers={"Authorization": f"Bearer {config.GROQ_API_KEY}"},
                # Groq's prompt is limited to 224 tokens; verbose_json adds a timestamp per sentence
                data={"model": config.GROQ_TRANSCRIBE_MODEL, "response_format": "verbose_json",
                      "prompt": context[:400], "temperature": "0"},
                files={"file": (path.name, f, mime)},
            )
        else:
            reply = _post(
                client, OPENAI_TRANSCRIBE_URL, "OpenAI",
                headers={"Authorization": f"Bearer {config.OPENAI_API_KEY}"},
                data={"model": config.TRANSCRIBE_MODEL, "response_format": "json", "prompt": context[:800]},
                files={"file": (path.name, f, mime)},
            )

    if isinstance(reply.get("segments"), list):
        segments = [
            {"start": float(seg.get("start") or 0), "text": (seg.get("text") or "").strip()}
            for seg in reply["segments"]
            # Whisper sometimes "hears" words in silence; skip parts it thinks are not speech
            if (seg.get("text") or "").strip() and (seg.get("no_speech_prob") or 0) < 0.8
        ]
        return " ".join(seg["text"] for seg in segments), segments
    return (reply.get("text") or "").strip(), None


def format_time(seconds: float) -> str:
    s = max(0, int(seconds))
    h, m, sec = s // 3600, (s % 3600) // 60, s % 60
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def build_transcript(pieces: List[tuple], total_seconds: Optional[float]) -> List[dict]:
    """
    Turns [(start_seconds, text, timed_segments_or_None), ...] into readable paragraphs:
    [{"time": "12:30", "speaker": None, "text": "..."}]. With timed segments (Groq) the times
    are exact; otherwise they're estimated from where the paragraph falls inside its piece.
    """
    segments = []
    for index, (start, text, timed) in enumerate(pieces):
        if timed:
            paragraph, paragraph_start = [], 0.0
            for position, seg in enumerate(timed):
                if not paragraph:
                    paragraph_start = seg["start"]
                paragraph.append(seg["text"])
                if sum(len(p) for p in paragraph) >= 400 or position == len(timed) - 1:
                    segments.append({"time": format_time(start + paragraph_start), "speaker": None,
                                     "text": re.sub(r"\s+", " ", " ".join(paragraph)).strip()})
                    paragraph = []
            continue

        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            continue
        if index + 1 < len(pieces):
            length = pieces[index + 1][0] - start
        elif total_seconds and total_seconds > start:
            length = min(CHUNK_SECONDS, total_seconds - start)
        else:
            length = CHUNK_SECONDS if len(pieces) > 1 else (total_seconds or 0)

        sentences = re.split(r"(?<=[.!?])\s+", text)
        paragraph, offset, paragraph_start = [], 0, 0
        for position, sentence in enumerate(sentences):
            if not paragraph:
                paragraph_start = offset
            paragraph.append(sentence)
            offset += len(sentence) + 1
            if sum(len(p) for p in paragraph) >= 400 or position == len(sentences) - 1:
                segments.append({
                    "time": format_time(start + length * paragraph_start / max(len(text), 1)),
                    "speaker": None,
                    "text": " ".join(paragraph),
                })
                paragraph = []
    return segments


def transcribe_recording(client: httpx.Client, path: Path, workdir: Path, title: str, subject: str,
                         total_seconds: Optional[float]) -> List[dict]:
    pieces = []
    previous = ""
    for start, chunk in split_audio(path, workdir):
        # Telling the model what the lesson is about helps it spell subject words correctly;
        # the end of the previous piece helps it continue sentences across pieces.
        context = f"A lecture titled '{title}' ({subject})."
        if previous:
            context += " Previous part ended: " + previous[-300:]
        text, timed = transcribe_file(client, chunk, context)
        pieces.append((start, text, timed))
        previous = text or previous
    return build_transcript(pieces, total_seconds)


# ----------------- 2. text → notes and report -----------------

def _obj(properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


_STR = {"type": "string"}
_STR_LIST = {"type": "array", "items": _STR}

NOTES_SCHEMA = _obj({
    "summary": _obj({
        "headline": _STR,
        "keyPoints": _STR_LIST,
        "coreTerms": {"type": "array", "items": _obj({"term": _STR, "definition": _STR})},
    }),
    "cornellNotes": _obj({
        "cues": {"type": "array", "items": _obj({"cue": _STR, "note": _STR})},
        "summary": _STR,
    }),
    "flashcards": {"type": "array", "items": _obj({"question": _STR, "answer": _STR})},
    "quiz": {"type": "array", "items": _obj({
        "question": _STR,
        "options": _STR_LIST,
        "correctIndex": {"type": "integer"},
        "explanation": _STR,
    })},
    "report": _obj({
        "overview": _STR,
        "outline": {"type": "array", "items": _obj({"time": _STR, "topic": _STR, "summary": _STR})},
        "actionItems": _STR_LIST,
        "reviewTopics": _STR_LIST,
        "furtherStudy": _STR_LIST,
    }),
})

NOTES_INSTRUCTIONS = """You are LessonLink's study assistant. You turn a lecture transcript into study materials for a student.

Rules:
- Use only what is in the transcript. Never invent facts, names, numbers, dates or homework that weren't said.
- Write in the same language as the lecture.
- The transcript comes from speech recognition, so it can contain mistakes; fix obvious mis-hearings of subject terms only when you are sure.
- If the transcript is very short, mostly silence or not a lesson, say so plainly in summary.headline and report.overview, and keep the other lists short or empty rather than padding them.

Fill every field:
- summary.headline: 1-2 sentences on what the lesson was about.
- summary.keyPoints: the 4-8 most important takeaways.
- summary.coreTerms: 3-10 key terms with clear definitions, as used in the lesson.
- cornellNotes.cues: 5-12 cue questions or keywords, each with a detailed note answering it; cornellNotes.summary: a short paragraph tying it together.
- flashcards: 8-15 question/answer pairs testing the key ideas.
- quiz: 5-8 multiple-choice questions, each with exactly 4 options, correctIndex (0-3) of the right one, and an explanation of why it's right.
- report.overview: one paragraph a student could read instead of re-listening.
- report.outline: 3-10 sections in the order they were taught; time = the [time] marker where the section starts.
- report.actionItems: homework, deadlines, readings, exam dates or announcements that were explicitly mentioned; empty if none.
- report.reviewTopics: 3-6 ideas the student should make sure they understand before an exam, based on what was emphasised.
- report.furtherStudy: 2-5 related topics worth reading about next.

Course material: if <course_material> excerpts are given (pages from the student's textbook, slides or notes):
- Use them to understand the lesson and spell terms correctly, but the notes are about what was taught.
- When the lecturer refers to a page, exercise or figure ("open page 42"), or a point clearly comes from an
  excerpt, add the reference in the notes, e.g. "(p. 42)" or "(Biology textbook.pdf, p. 42)".
- Put readings and exercises the lecturer assigned, with their page numbers, in report.actionItems.
- Only cite pages that appear in the excerpts or that the lecturer said; never guess a page number."""


class _CoreTerm(BaseModel):
    term: str
    definition: str


class _Summary(BaseModel):
    headline: str
    keyPoints: List[str]
    coreTerms: List[_CoreTerm]


class _Cue(BaseModel):
    cue: str
    note: str


class _Cornell(BaseModel):
    cues: List[_Cue]
    summary: str


class _Flashcard(BaseModel):
    question: str
    answer: str


class _QuizQuestion(BaseModel):
    question: str
    options: List[str]
    correctIndex: int
    explanation: str


class _OutlineItem(BaseModel):
    time: str
    topic: str
    summary: str


class _Report(BaseModel):
    overview: str
    outline: List[_OutlineItem]
    actionItems: List[str]
    reviewTopics: List[str]
    furtherStudy: List[str]


class NotesResult(BaseModel):
    summary: _Summary
    cornellNotes: _Cornell
    flashcards: List[_Flashcard]
    quiz: List[_QuizQuestion]
    report: _Report

    @field_validator("quiz")
    @classmethod
    def drop_broken_questions(cls, quiz):
        # A question whose "correct answer" doesn't exist would confuse students; leave it out
        return [q for q in quiz if len(q.options) >= 2 and 0 <= q.correctIndex < len(q.options)]


def transcript_as_text(segments: List[dict]) -> str:
    return "\n".join(f"[{s['time']}] {s['text']}" for s in segments)


def _about(title: str, subject: str, professor: Optional[str]) -> str:
    return f"Lesson: {title}\nSubject: {subject}" + (f"\nLecturer: {professor}" if professor else "")


def material_budget_chars() -> int:
    """How much course material fits next to the lesson: plenty for Claude, a little on Groq's free plan."""
    if config.ai_provider() == "groq":
        return min(3000, max(0, (config.GROQ_TOKENS_PER_MINUTE - 6500) * CHARS_PER_TOKEN))
    return 40000


def _material_block(excerpts: str) -> str:
    return f"\n\n<course_material>\n{excerpts}\n</course_material>" if excerpts else ""


def generate_notes(client: httpx.Client, segments: List[dict], title: str, subject: str,
                   professor: Optional[str], excerpts: str = "") -> dict:
    """Notes, flashcards, quiz and report in LessonLink's exact format, from the chosen provider."""
    if config.ai_provider() == "groq":
        return _generate_notes_groq(client, segments, title, subject, professor, excerpts)
    return _generate_notes_claude(client, segments, title, subject, professor, excerpts)


def _generate_notes_claude(client, segments, title, subject, professor, excerpts="") -> dict:
    about = _about(title, subject, professor)
    reply = _post(
        client, ANTHROPIC_MESSAGES_URL, "Claude",
        headers={
            "x-api-key": config.ANTHROPIC_API_KEY,
            "anthropic-version": ANTHROPIC_VERSION,
            "content-type": "application/json",
        },
        json={
            "model": config.NOTES_MODEL,
            "max_tokens": 16000,
            "system": NOTES_INSTRUCTIONS,
            "messages": [{
                "role": "user",
                "content": f"{about}\n\n<transcript>\n{transcript_as_text(segments)}\n</transcript>{_material_block(excerpts)}",
            }],
            # Structured output: Claude's answer is guaranteed to match NOTES_SCHEMA
            "output_config": {"format": {"type": "json_schema", "schema": NOTES_SCHEMA}},
        },
    )

    stop = reply.get("stop_reason")
    if stop == "max_tokens":
        raise AIError("The notes came out too long to finish. Try again, or split very long recordings.")
    if stop == "refusal":
        raise AIError("Claude declined to make notes for this recording.")
    text = next((b.get("text", "") for b in reply.get("content", []) if b.get("type") == "text"), "")
    try:
        return NotesResult.model_validate(json.loads(text)).model_dump()
    except (json.JSONDecodeError, ValidationError):
        raise AIError("Claude's answer wasn't in the expected format. Try again.")


# ----------------- Groq notes (fits the free plan's tokens-per-minute limit) -----------------
#
# Groq's free plan allows about 8,000 tokens per minute for the notes model, and one request
# counts its input AND its longest possible answer. A 20+ minute lecture doesn't fit in one go, so:
#   1. long transcripts are first condensed, part by part, into dense notes (keeping [time] markers);
#   2. the notes are written in two smaller requests: (summary, Cornell notes, report) and (flashcards, quiz);
#   3. every request waits until it fits in the minute's budget.

CHARS_PER_TOKEN = 3          # a cautious estimate (real text is usually ~4 characters per token)
CONDENSE_MAX_TOKENS = 1200
NOTES_A_MAX_TOKENS = 3500    # summary + Cornell notes + report
NOTES_B_MAX_TOKENS = 2500    # flashcards + quiz
SAFETY_TOKENS = 300

CONDENSE_INSTRUCTIONS = """You condense part of a lecture into dense study notes for a student.
- Use only what was said. Never add facts.
- Write in the same language as the lecture.
- Keep the [time] marker where each new topic starts, e.g. "[12:30] Photosynthesis: ...".
- Keep key ideas, definitions, examples, formulas and names.
- Keep every homework, deadline, reading, exam date or announcement, with exact dates.
- Keep every page, exercise or figure number the lecturer mentions.
- Plain text with short bullet points. Be as brief as possible without losing content."""


def _tokens(text: str) -> int:
    return len(text) // CHARS_PER_TOKEN + 1


class TokenBudget:
    """Shared tokens-per-minute budget, so requests wait instead of being refused."""

    def __init__(self, per_minute: int):
        self.per_minute = per_minute
        self.used = []  # [(time, tokens)]
        self.lock = threading.Lock()

    def wait_for(self, tokens: int) -> None:
        while True:
            with self.lock:
                now = clock()
                self.used = [(t, n) for t, n in self.used if now - t < 60]
                if not self.used or sum(n for _, n in self.used) + tokens <= self.per_minute:
                    self.used.append((now, tokens))
                    return
                wait = 60 - (now - self.used[0][0]) + 0.5
            sleep(max(wait, 0.5))


_budget = None
_budget_lock = threading.Lock()


def groq_budget() -> TokenBudget:
    global _budget
    with _budget_lock:
        if _budget is None or _budget.per_minute != config.GROQ_TOKENS_PER_MINUTE:
            _budget = TokenBudget(config.GROQ_TOKENS_PER_MINUTE)
        return _budget


def _groq_chat(client, system: str, user: str, max_tokens: int, schema: Optional[dict] = None) -> str:
    body = {
        "model": config.GROQ_NOTES_MODEL,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "max_tokens": max_tokens,
        "temperature": 0.3,
    }
    if "gpt-oss" in config.GROQ_NOTES_MODEL:
        body["reasoning_effort"] = "low"  # less hidden "thinking", so more of the budget goes to the notes
    if schema:
        # Strict structured output: the answer is guaranteed to match the schema
        body["response_format"] = {"type": "json_schema", "json_schema": {"name": "lesson_notes", "strict": True, "schema": schema}}

    groq_budget().wait_for(_tokens(system) + _tokens(user) + max_tokens)
    reply = _post(
        client, GROQ_CHAT_URL, "Groq", attempts=4, max_wait=60,
        headers={"Authorization": f"Bearer {config.GROQ_API_KEY}", "content-type": "application/json"},
        json=body,
    )
    choice = (reply.get("choices") or [{}])[0]
    if choice.get("finish_reason") == "length":
        raise AIError("Groq's answer was cut off because it got too long. Try again.")
    return ((choice.get("message") or {}).get("content") or "").strip()


def _split_lines(text: str, max_chars: int) -> List[str]:
    parts, current = [], ""
    for line in text.splitlines():
        while len(line) > max_chars:  # one enormous line: cut it
            parts.append(line[:max_chars]); line = line[max_chars:]
        if current and len(current) + len(line) + 1 > max_chars:
            parts.append(current); current = ""
        current += ("\n" if current else "") + line
    if current:
        parts.append(current)
    return parts


def _groq_condense(client, material: str, about: str, limit_chars: int) -> str:
    """Condenses the transcript (or notes) until it's short enough for the final notes requests."""
    per_minute = config.GROQ_TOKENS_PER_MINUTE
    part_chars = (per_minute - CONDENSE_MAX_TOKENS - _tokens(CONDENSE_INSTRUCTIONS) - SAFETY_TOKENS - 100) * CHARS_PER_TOKEN
    if part_chars < 2000:
        raise AIError("GROQ_TOKENS_PER_MINUTE is too low to make notes. Use at least 6000.")
    for _ in range(4):
        if len(material) <= limit_chars:
            return material
        parts = _split_lines(material, part_chars)
        condensed = []
        for number, part in enumerate(parts, 1):
            condensed.append(_groq_chat(
                client, CONDENSE_INSTRUCTIONS,
                f"{about}\nPart {number} of {len(parts)}:\n\n<lecture>\n{part}\n</lecture>",
                CONDENSE_MAX_TOKENS,
            ))
        material = "\n\n".join(c for c in condensed if c)
    if len(material) > limit_chars:
        raise AIError("This lecture is too long to make notes for on Groq's free plan.")
    return material


def _generate_notes_groq(client, segments, title, subject, professor, excerpts="") -> dict:
    about = _about(title, subject, professor)
    transcript = transcript_as_text(segments)
    system = NOTES_INSTRUCTIONS + "\n\nOnly fill in the fields of the JSON format you are given."
    extra = _material_block(excerpts)
    biggest = max(NOTES_A_MAX_TOKENS, NOTES_B_MAX_TOKENS)
    limit_chars = (config.GROQ_TOKENS_PER_MINUTE - biggest - _tokens(system) - _tokens(about) - _tokens(extra) - SAFETY_TOKENS) * CHARS_PER_TOKEN
    if limit_chars < 2000:
        raise AIError("The course material leaves too little room on Groq's free plan. Try again without it.")

    material = _groq_condense(client, transcript, about, limit_chars)
    tag = "transcript" if material == transcript else "lesson_notes"
    user = f"{about}\n\n<{tag}>\n{material}\n</{tag}>{extra}"
    props = NOTES_SCHEMA["properties"]

    try:
        part_a = json.loads(_groq_chat(client, system, user, NOTES_A_MAX_TOKENS,
                                       _obj({k: props[k] for k in ("summary", "cornellNotes", "report")})))
        part_b = json.loads(_groq_chat(client, system, user, NOTES_B_MAX_TOKENS,
                                       _obj({k: props[k] for k in ("flashcards", "quiz")})))
        return NotesResult.model_validate({**part_a, **part_b}).model_dump()
    except (json.JSONDecodeError, ValidationError, TypeError):
        raise AIError("Groq's answer wasn't in the expected format. Try again.")


# ----------------- test mode -----------------

def test_mode_transcript(total_seconds: Optional[float]) -> List[dict]:
    end = total_seconds or 60
    lines = [
        "Test mode: this is not a real transcript. Nothing was sent to an AI service.",
        "Add an AI key to test_backend/.env (GROQ_API_KEY for the free option) and turn off AI_TEST_MODE to transcribe real recordings.",
        "These lines only show where the transcript will appear.",
    ]
    return [{"time": format_time(end * i / len(lines)), "speaker": None, "text": t} for i, t in enumerate(lines)]


def test_mode_notes(title: str) -> dict:
    """Clearly labelled sample notes, in the real format, for trying the app without API keys."""
    label = "[Test mode]"
    return NotesResult.model_validate({
        "summary": {
            "headline": f"{label} Sample notes for “{title}”. Real AI notes replace this once API keys are added.",
            "keyPoints": [f"{label} Key point {i}: real takeaways from the lesson appear here." for i in (1, 2, 3)],
            "coreTerms": [{"term": f"{label} Term {i}", "definition": "A definition from the lesson appears here."} for i in (1, 2)],
        },
        "cornellNotes": {
            "cues": [{"cue": f"{label} Cue question {i}?", "note": "The detailed answer from the lesson appears here."} for i in (1, 2, 3)],
            "summary": f"{label} A short paragraph summarising the lesson appears here.",
        },
        "flashcards": [{"question": f"{label} Flashcard question {i}?", "answer": "The answer appears here."} for i in (1, 2, 3)],
        "quiz": [{
            "question": f"{label} Sample quiz question {i}: which option is correct?",
            "options": ["Option A", "Option B (correct)", "Option C", "Option D"],
            "correctIndex": 1,
            "explanation": "Real quiz questions come from the lesson content.",
        } for i in (1, 2)],
        "report": {
            "overview": f"{label} This report shows the layout only. With real AI notes, this paragraph summarises the whole lesson.",
            "outline": [
                {"time": "0:00", "topic": f"{label} First section", "summary": "What was covered first."},
                {"time": "0:30", "topic": f"{label} Second section", "summary": "What was covered next."},
            ],
            "actionItems": [f"{label} Homework or deadlines mentioned in the lesson appear here."],
            "reviewTopics": [f"{label} Ideas to review before an exam appear here."],
            "furtherStudy": [f"{label} Related topics to read about appear here."],
        },
    }).model_dump()
