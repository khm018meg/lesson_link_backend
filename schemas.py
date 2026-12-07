from datetime import date as Date, datetime
from typing import Any, Dict, List, Optional

import re

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel
from typing import Literal

EMAIL_PATTERN = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{3,30}$")

# Schema for incoming data when registering a new user
class UserRegister(BaseModel):
    username: str
    email: str
    password: str
    role: Literal["student", "teacher"] = "student"

    # These checks match the ones on the sign-up page, so nobody can skip them
    # by calling the API directly.
    @field_validator("username")
    @classmethod
    def check_username(cls, v: str) -> str:
        v = v.strip()
        if not USERNAME_PATTERN.match(v):
            raise ValueError("Username must be 3-30 characters: letters, numbers, dots, dashes or underscores")
        return v

    @field_validator("email")
    @classmethod
    def check_email(cls, v: str) -> str:
        v = v.strip().lower()
        if len(v) > 254 or not EMAIL_PATTERN.match(v):
            raise ValueError("Enter a valid email address")
        return v

    @field_validator("password")
    @classmethod
    def check_password(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters")
        if len(v.encode("utf-8")) > 72:
            raise ValueError("Password is too long (maximum 72 characters)")
        return v

# Schema for incoming data when logging in
class UserLogin(BaseModel):
    username: str  # user can enter username or email
    password: str

# Schema for public user information returned to the frontend (NEVER return hashed_password!)
class UserResponse(BaseModel):
    id: int
    username: str
    email: str
    role: str

    class Config:
        from_attributes = True

# Schema for the JWT Token response after successful login
class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse


# ----------------- LESSON SCHEMAS -----------------
# The frontend uses camelCase (subjectColor, cornellNotes, ...) while Python uses
# snake_case (subject_color, cornell_notes, ...). This config converts between them
# automatically, so the JSON the API sends and receives matches the frontend exactly.
class CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)


# Schema for creating a lesson (POST /lessons)
class LessonCreate(CamelModel):
    title: str = Field(min_length=1, max_length=200)
    subject_id: Optional[int] = None         # one of your subjects; its name is used as `subject`
    subject: str = Field(default="General", min_length=1, max_length=100)
    subject_color: Optional[str] = None
    professor: Optional[str] = None
    date: Optional[Date] = None              # "YYYY-MM-DD"
    duration: Optional[str] = None           # e.g. "46:12"
    duration_minutes: Optional[int] = Field(default=None, ge=0)
    duration_seconds: Optional[int] = Field(default=None, ge=0)
    summary: Optional[Dict[str, Any]] = None
    cornell_notes: Optional[Dict[str, Any]] = None
    flashcards: List[Dict[str, Any]] = Field(default_factory=list)
    quiz: List[Dict[str, Any]] = Field(default_factory=list)
    transcript: List[Dict[str, Any]] = Field(default_factory=list)


# Schema for editing a lesson (PATCH /lessons/{id}): every field is optional,
# and only the fields you send get changed.
class LessonUpdate(CamelModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    subject_id: Optional[int] = None
    subject: Optional[str] = Field(default=None, min_length=1, max_length=100)
    subject_color: Optional[str] = None
    professor: Optional[str] = None
    date: Optional[Date] = None
    duration: Optional[str] = None
    duration_minutes: Optional[int] = Field(default=None, ge=0)
    duration_seconds: Optional[int] = Field(default=None, ge=0)
    summary: Optional[Dict[str, Any]] = None
    cornell_notes: Optional[Dict[str, Any]] = None
    flashcards: Optional[List[Dict[str, Any]]] = None
    quiz: Optional[List[Dict[str, Any]]] = None
    transcript: Optional[List[Dict[str, Any]]] = None


# Schema for a lesson returned to the frontend.
# The audio file itself is downloaded separately from GET /lessons/{id}/audio.
class LessonResponse(LessonCreate):
    id: int
    report: Optional[Dict[str, Any]] = None
    processing_status: Optional[str] = None   # None, queued, transcribing, writing_notes, ready, failed
    processing_error: Optional[str] = None
    notes_generated_at: Optional[datetime] = None
    notes_test_mode: Optional[bool] = None
    has_audio: bool = False
    audio_mime_type: Optional[str] = None
    audio_size: Optional[int] = None
    created_at: datetime
    updated_at: datetime


# What GET /ai/status returns: whether AI notes are set up
class AiStatusResponse(CamelModel):
    mode: Literal["real", "test", "off"]
    provider: Optional[Literal["groq", "premium"]] = None
    transcribe_model: Optional[str] = None
    notes_model: Optional[str] = None


# ----------------- SUBJECT SCHEMAS -----------------
class SubjectCreate(CamelModel):
    name: str = Field(min_length=1, max_length=60)
    color: Optional[str] = Field(default=None, max_length=20)

    @field_validator("name")
    @classmethod
    def tidy_name(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("Enter a subject name")
        return v


class SubjectUpdate(CamelModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=60)
    color: Optional[str] = Field(default=None, max_length=20)

    @field_validator("name")
    @classmethod
    def tidy_name(cls, v):
        return " ".join(v.split()) if v is not None else v


# A material file as listed to the frontend (its text stays on the server)
class MaterialResponse(CamelModel):
    id: int
    filename: str
    kind: str
    page_count: int
    created_at: datetime


class SubjectResponse(CamelModel):
    id: int
    name: str
    color: Optional[str] = None
    created_at: datetime
    materials: List[MaterialResponse] = Field(default_factory=list)
