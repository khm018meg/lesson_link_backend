from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, Column, Date, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import relationship

from database import Base


def utc_now():
    return datetime.now(timezone.utc)


class User(Base):
    """
    Represents the 'users' table in our SQLite database.
    Each user has an id, username, email, hashed password, and a role (student or teacher).
    """
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True, nullable=False)
    email = Column(String, unique=True, index=True, nullable=False)
    hashed_password = Column(String, nullable=False)
    role = Column(String, default="student", nullable=False)

    # All lessons recorded by this user. Deleting a user deletes their lessons too.
    lessons = relationship("Lesson", back_populates="owner", cascade="all, delete-orphan")
    subjects = relationship("Subject", back_populates="owner", cascade="all, delete-orphan")


class Subject(Base):
    """
    A subject the user studies (chosen when they first sign in), e.g. "Biology".
    Course material (textbook, slides, notes) can be added to it; the AI uses the relevant
    pages when making notes, so "as on page 42" becomes a real page reference.
    """
    __tablename__ = "subjects"

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    color = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)

    owner = relationship("User", back_populates="subjects")
    materials = relationship("SubjectMaterial", back_populates="subject", cascade="all, delete-orphan",
                             order_by="SubjectMaterial.id")


class SubjectMaterial(Base):
    """
    One file of course material for a subject. Only its text is kept, page by page:
    pages = [{"label": "42", "text": "..."}] (label = the page number printed in the book when the
    PDF has one, otherwise its position).
    """
    __tablename__ = "subject_materials"

    id = Column(Integer, primary_key=True, index=True)
    subject_id = Column(Integer, ForeignKey("subjects.id"), nullable=False, index=True)
    filename = Column(String, nullable=False)
    kind = Column(String, nullable=False)          # "pdf" or "text"
    pages = Column(JSON, nullable=False, default=list)
    page_count = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)

    subject = relationship("Subject", back_populates="materials")


class Lesson(Base):
    """
    Represents the 'lessons' table: one recorded lesson and all the AI notes generated from it.

    Simple fields (title, subject, ...) get their own columns.
    The structured AI output (summary, Cornell notes, flashcards, quiz, transcript)
    is stored as JSON, in the same shape the frontend already uses.
    """
    __tablename__ = "lessons"

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    subject_id = Column(Integer, ForeignKey("subjects.id"), nullable=True, index=True)  # one of the user's subjects

    title = Column(String, nullable=False)
    subject = Column(String, nullable=False, default="General")
    subject_color = Column(String, nullable=True)
    professor = Column(String, nullable=True)
    date = Column(Date, nullable=True)
    duration = Column(String, nullable=True)          # display text, e.g. "46:12"
    duration_minutes = Column(Integer, nullable=True)
    duration_seconds = Column(Integer, nullable=True)

    # The recording itself is a file in uploads/user_<id>/ (see storage.py).
    # The database only remembers its name, type and size.
    audio_filename = Column(String, nullable=True)
    audio_mime_type = Column(String, nullable=True)
    audio_size = Column(Integer, nullable=True)       # bytes

    # AI processing: None (not started), "queued", "transcribing", "writing_notes", "ready" or "failed"
    processing_status = Column(String, nullable=True)
    processing_error = Column(String, nullable=True)
    notes_generated_at = Column(DateTime(timezone=True), nullable=True)
    notes_test_mode = Column(Boolean, nullable=True)  # True = sample notes made in test mode, not by the AI

    summary = Column(JSON, nullable=True)        # {headline, keyPoints, coreTerms}
    cornell_notes = Column(JSON, nullable=True)  # {cues: [...], summary}
    flashcards = Column(JSON, nullable=False, default=list)
    quiz = Column(JSON, nullable=False, default=list)
    transcript = Column(JSON, nullable=False, default=list)
    report = Column(JSON, nullable=True)         # {overview, outline, actionItems, reviewTopics, furtherStudy}

    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    owner = relationship("User", back_populates="lessons")

    @property
    def has_audio(self) -> bool:
        return bool(self.audio_filename)
