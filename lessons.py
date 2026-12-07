"""
Lesson routes: create, list, read, edit and delete recorded lessons.

Every route requires a logged-in user (Authorization: Bearer <token>),
and users can only ever see and change their OWN lessons.
"""
import os
import uuid
from typing import List

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

import auth
import config
import models
import processing
import schemas
import storage
from database import get_db

router = APIRouter(prefix="/lessons", tags=["lessons"])


def get_own_lesson(lesson_id: int, db: Session, user: models.User) -> models.Lesson:
    """
    Finds a lesson that belongs to the current user.
    Someone else's lesson gets the same 404 as a missing one, so users
    can't discover which lesson IDs exist.
    """
    lesson = (
        db.query(models.Lesson)
        .filter(models.Lesson.id == lesson_id, models.Lesson.owner_id == user.id)
        .first()
    )
    if lesson is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lesson not found")
    return lesson


def apply_subject(lesson_data: dict, db: Session, user: models.User) -> dict:
    """If a subjectId is given, it must be one of the user's subjects; its name becomes `subject`."""
    subject_id = lesson_data.get("subject_id")
    if subject_id is not None:
        subject = (
            db.query(models.Subject)
            .filter(models.Subject.id == subject_id, models.Subject.owner_id == user.id)
            .first()
        )
        if subject is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="That subject wasn't found. Pick one of your subjects.")
        lesson_data["subject"] = subject.name
    return lesson_data


@router.get("", response_model=List[schemas.LessonResponse])
def list_lessons(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """Returns all of the current user's lessons, newest first."""
    return (
        db.query(models.Lesson)
        .filter(models.Lesson.owner_id == current_user.id)
        .order_by(models.Lesson.created_at.desc(), models.Lesson.id.desc())
        .all()
    )


@router.post("", response_model=schemas.LessonResponse, status_code=status.HTTP_201_CREATED)
def create_lesson(
    lesson_in: schemas.LessonCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """Saves a new lesson for the current user."""
    lesson = models.Lesson(**apply_subject(lesson_in.model_dump(), db, current_user), owner_id=current_user.id)
    db.add(lesson)
    db.commit()
    db.refresh(lesson)
    return lesson


@router.get("/{lesson_id}", response_model=schemas.LessonResponse)
def get_lesson(
    lesson_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """Returns one lesson, with all its notes, flashcards, quiz and transcript."""
    return get_own_lesson(lesson_id, db, current_user)


@router.patch("/{lesson_id}", response_model=schemas.LessonResponse)
def update_lesson(
    lesson_id: int,
    lesson_in: schemas.LessonUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """Changes only the fields that were sent, e.g. {"title": "New title"}."""
    lesson = get_own_lesson(lesson_id, db, current_user)
    changes = apply_subject(lesson_in.model_dump(exclude_unset=True), db, current_user)

    # Don't allow clearing required fields by sending null
    for required in ("title", "subject", "flashcards", "quiz", "transcript"):
        if required in changes and changes[required] is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"'{required}' cannot be null",
            )

    for field, value in changes.items():
        setattr(lesson, field, value)
    db.commit()
    db.refresh(lesson)
    return lesson


@router.delete("/{lesson_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_lesson(
    lesson_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """Deletes one of the current user's lessons."""
    lesson = get_own_lesson(lesson_id, db, current_user)
    filename = lesson.audio_filename
    db.delete(lesson)
    db.commit()
    storage.delete_audio_file(current_user.id, filename)  # remove the recording too
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ----------------- RECORDINGS -----------------

@router.put("/{lesson_id}/audio", response_model=schemas.LessonResponse)
async def upload_audio(
    lesson_id: int,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(..., description="The lesson recording"),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """
    Uploads (or replaces) the recording for a lesson.
    Send it as multipart form data with the file in a field called "file".
    If AI notes are set up, making notes starts automatically in the background.
    """
    lesson = get_own_lesson(lesson_id, db, current_user)

    mime = storage.base_mime_type(file.content_type)
    extension = storage.AUDIO_EXTENSIONS.get(mime)
    if extension is None:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="That file type isn't supported. Upload an audio file such as MP3, WAV, M4A or WebM.",
        )

    folder = storage.user_folder(current_user.id)
    final_name = f"lesson_{lesson.id}.{extension}"
    temp_path = folder / f".upload_{uuid.uuid4().hex}.tmp"  # unfinished uploads never overwrite a good file

    # Copy the upload to disk in 1 MB pieces, stopping if it gets too big
    size = 0
    try:
        with open(temp_path, "wb") as out:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > storage.MAX_AUDIO_BYTES:
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail=f"The recording is too large (limit {storage.MAX_AUDIO_BYTES // (1024 * 1024)} MB).",
                    )
                out.write(chunk)
        if size == 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The uploaded file is empty.")
        os.replace(temp_path, folder / final_name)
    finally:
        temp_path.unlink(missing_ok=True)

    # If the old recording had a different extension, remove that file
    if lesson.audio_filename and lesson.audio_filename != final_name:
        storage.delete_audio_file(current_user.id, lesson.audio_filename)

    lesson.audio_filename = final_name
    lesson.audio_mime_type = mime
    lesson.audio_size = size
    start_notes = config.ai_mode() != "off" and lesson.processing_status not in processing.BUSY_STATUSES
    if start_notes:
        lesson.processing_status = "queued"
        lesson.processing_error = None
    db.commit()
    db.refresh(lesson)
    if start_notes:
        background_tasks.add_task(processing.run_lesson_processing, lesson.id)
    return lesson


# ----------------- AI NOTES -----------------

@router.post("/{lesson_id}/notes", response_model=schemas.LessonResponse, status_code=status.HTTP_202_ACCEPTED)
def make_notes(
    lesson_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """
    Starts making (or re-making) the AI notes, flashcards, quiz and report for a lesson.
    Returns straight away; poll GET /lessons/{id} and watch processingStatus.
    """
    lesson = get_own_lesson(lesson_id, db, current_user)
    if not lesson.audio_filename:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This lesson has no recording to make notes from.")
    if config.ai_mode() == "off":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=config.AI_SETUP_HELP,
        )
    if lesson.processing_status in processing.BUSY_STATUSES:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Notes for this lesson are already being made.")

    lesson.processing_status = "queued"
    lesson.processing_error = None
    db.commit()
    db.refresh(lesson)
    background_tasks.add_task(processing.run_lesson_processing, lesson.id)
    return lesson


@router.get("/{lesson_id}/audio")
def download_audio(
    lesson_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """Sends the lesson's recording (supports skipping ahead via HTTP Range requests)."""
    lesson = get_own_lesson(lesson_id, db, current_user)
    path = storage.audio_path(current_user.id, lesson.audio_filename) if lesson.audio_filename else None
    if path is None or not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="This lesson has no recording")
    return FileResponse(path, media_type=lesson.audio_mime_type or "application/octet-stream")
