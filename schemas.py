from datetime import date as Date, datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

# Schema for incoming data when registering a new user
class UserRegister(BaseModel):
    username: str
    email: str
    password: str
    role: Optional[str] = "student"  # default to 'student', can also be 'teacher'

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
    has_audio: bool = False
    audio_mime_type: Optional[str] = None
    audio_size: Optional[int] = None
    created_at: datetime
    updated_at: datetime
