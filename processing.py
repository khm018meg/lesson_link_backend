"""
Makes AI notes for a lesson in the background, step by step, saving progress as it goes
so the frontend can show "Transcribing…" / "Writing notes…".

Runs after the response has been sent (FastAPI BackgroundTasks), with its own database session.
"""
import logging
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.orm.exc import StaleDataError

import ai
import config
import models
import database
import materials
import storage

log = logging.getLogger("lessonlink.processing")

BUSY_STATUSES = ("queued", "transcribing", "writing_notes")
TEST_MODE_DELAY_SECONDS = 2  # so test mode shows the progress steps like the real thing


class _LessonGone(Exception):
    """The lesson was deleted while its notes were being made."""


def _save(db, lesson_id: int, **fields) -> models.Lesson:
    # populate_existing re-reads the row, so a lesson deleted meanwhile is noticed
    lesson = db.get(models.Lesson, lesson_id, populate_existing=True)
    if lesson is None:
        raise _LessonGone()
    for name, value in fields.items():
        setattr(lesson, name, value)
    try:
        db.commit()
    except StaleDataError:  # deleted between reading and saving
        db.rollback()
        raise _LessonGone()
    db.refresh(lesson)
    return lesson


def run_lesson_processing(lesson_id: int) -> None:
    db = database.SessionLocal()  # looked up each time so tests can point it at a test database
    try:
        lesson = db.get(models.Lesson, lesson_id)
        if lesson is None:
            return
        mode = config.ai_mode()
        if mode == "off":
            _save(db, lesson_id, processing_status="failed", processing_error=config.AI_SETUP_HELP)
            return

        title, subject, professor = lesson.title, lesson.subject, lesson.professor
        # The subject's course material (only its text), for page references in the notes
        material_files = []
        if lesson.subject_id:
            subject_row = db.get(models.Subject, lesson.subject_id)
            if subject_row is not None and subject_row.owner_id == lesson.owner_id:
                material_files = [{"filename": m.filename, "pages": m.pages} for m in subject_row.materials]
        total_seconds = lesson.duration_seconds
        audio = storage.audio_path(lesson.owner_id, lesson.audio_filename) if lesson.audio_filename else None
        if audio is None or not audio.is_file():
            _save(db, lesson_id, processing_status="failed", processing_error="This lesson has no recording to make notes from.")
            return

        # Step 1: recording -> transcript
        _save(db, lesson_id, processing_status="transcribing", processing_error=None)
        if mode == "test":
            time.sleep(TEST_MODE_DELAY_SECONDS)
            transcript = ai.test_mode_transcript(total_seconds)
        else:
            with ai.make_client() as client, tempfile.TemporaryDirectory() as workdir:
                transcript = ai.transcribe_recording(client, audio, Path(workdir), title, subject, total_seconds)
        if not transcript:
            _save(db, lesson_id, processing_status="failed", transcript=[],
                  processing_error="No speech was found in this recording.")
            return

        # Step 2: transcript -> notes, flashcards, quiz and report
        _save(db, lesson_id, processing_status="writing_notes", transcript=transcript)
        if mode == "test":
            time.sleep(TEST_MODE_DELAY_SECONDS)
            notes = ai.test_mode_notes(title)
        else:
            excerpts = materials.select_excerpts(
                ai.transcript_as_text(transcript), material_files, ai.material_budget_chars()
            ) if material_files else ""
            with ai.make_client() as client:
                notes = ai.generate_notes(client, transcript, title, subject, professor, excerpts)

        _save(
            db, lesson_id,
            summary=notes["summary"],
            cornell_notes=notes["cornellNotes"],
            flashcards=notes["flashcards"],
            quiz=notes["quiz"],
            report=notes["report"],
            processing_status="ready",
            processing_error=None,
            notes_generated_at=datetime.now(timezone.utc),
            notes_test_mode=(mode == "test"),
        )
    except _LessonGone:
        db.rollback()
    except ai.AIError as err:
        db.rollback()
        _mark_failed(db, lesson_id, str(err))
    except Exception:
        db.rollback()
        log.exception("Making notes failed for lesson %s", lesson_id)
        _mark_failed(db, lesson_id, "Something went wrong while making the notes. Try again.")
    finally:
        db.close()


def _mark_failed(db, lesson_id: int, message: str) -> None:
    try:
        _save(db, lesson_id, processing_status="failed", processing_error=message[:500])
    except _LessonGone:
        pass


def recover_interrupted(db) -> int:
    """On startup: jobs that were running when the server stopped will never finish, so mark them failed."""
    stuck = db.query(models.Lesson).filter(models.Lesson.processing_status.in_(BUSY_STATUSES)).all()
    for lesson in stuck:
        lesson.processing_status = "failed"
        lesson.processing_error = "Making notes was interrupted because the server restarted. Click Try again."
    db.commit()
    return len(stuck)
