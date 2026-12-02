"""
Where lesson recordings are kept on disk.

Files go in:   test_backend/uploads/user_<user id>/lesson_<lesson id>.<ext>
You can change the folder with the LESSONLINK_UPLOAD_DIR environment variable
(the tests use this so they never touch your real recordings).
"""
import os
from pathlib import Path

UPLOAD_DIR = Path(os.environ.get("LESSONLINK_UPLOAD_DIR", Path(__file__).resolve().parent / "uploads"))

MAX_AUDIO_BYTES = 500 * 1024 * 1024  # 500 MB, roughly 10+ hours of browser recording

# Which file types are accepted, and the file extension each one is saved with
AUDIO_EXTENSIONS = {
    "audio/webm": "webm",
    "audio/ogg": "ogg",
    "audio/mp4": "m4a",
    "audio/x-m4a": "m4a",
    "audio/m4a": "m4a",
    "audio/aac": "aac",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/flac": "flac",
    "video/webm": "webm",  # some browsers label audio-only recordings as video
    "video/mp4": "mp4",
}


def base_mime_type(content_type: str | None) -> str:
    """'audio/webm;codecs=opus' -> 'audio/webm'"""
    return (content_type or "").split(";")[0].strip().lower()


def user_folder(user_id: int) -> Path:
    folder = UPLOAD_DIR / f"user_{user_id}"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def audio_path(user_id: int, filename: str) -> Path:
    return UPLOAD_DIR / f"user_{user_id}" / filename


def delete_audio_file(user_id: int, filename: str | None) -> None:
    if filename:
        audio_path(user_id, filename).unlink(missing_ok=True)
