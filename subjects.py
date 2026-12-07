"""
Subject routes: the subjects a user studies, and the course material attached to each.
All routes need a logged-in user, and users only ever see their own subjects.
"""
from typing import List

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from sqlalchemy import func
from sqlalchemy.orm import Session

import auth
import materials
import models
import schemas
from database import get_db

router = APIRouter(prefix="/subjects", tags=["subjects"])

MAX_SUBJECTS = 30
MAX_MATERIALS_PER_SUBJECT = 10


def get_own_subject(subject_id: int, db: Session, user: models.User) -> models.Subject:
    subject = (
        db.query(models.Subject)
        .filter(models.Subject.id == subject_id, models.Subject.owner_id == user.id)
        .first()
    )
    if subject is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Subject not found")
    return subject


def _name_taken(db: Session, user: models.User, name: str, except_id: int = None) -> bool:
    query = db.query(models.Subject).filter(
        models.Subject.owner_id == user.id, func.lower(models.Subject.name) == name.lower()
    )
    if except_id is not None:
        query = query.filter(models.Subject.id != except_id)
    return query.first() is not None


@router.get("", response_model=List[schemas.SubjectResponse])
def list_subjects(db: Session = Depends(get_db), current_user: models.User = Depends(auth.get_current_user)):
    """Your subjects in the order you added them (an empty list = show the welcome page)."""
    return (
        db.query(models.Subject)
        .filter(models.Subject.owner_id == current_user.id)
        .order_by(models.Subject.id)
        .all()
    )


@router.post("", response_model=schemas.SubjectResponse, status_code=status.HTTP_201_CREATED)
def create_subject(
    subject_in: schemas.SubjectCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    if _name_taken(db, current_user, subject_in.name):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"You already have a subject called {subject_in.name}")
    count = db.query(models.Subject).filter(models.Subject.owner_id == current_user.id).count()
    if count >= MAX_SUBJECTS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"You can have up to {MAX_SUBJECTS} subjects")
    subject = models.Subject(name=subject_in.name, color=subject_in.color, owner_id=current_user.id)
    db.add(subject)
    db.commit()
    db.refresh(subject)
    return subject


@router.patch("/{subject_id}", response_model=schemas.SubjectResponse)
def update_subject(
    subject_id: int,
    subject_in: schemas.SubjectUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    subject = get_own_subject(subject_id, db, current_user)
    changes = subject_in.model_dump(exclude_unset=True)
    if changes.get("name"):
        if _name_taken(db, current_user, changes["name"], except_id=subject.id):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"You already have a subject called {changes['name']}")
        # Keep the name shown on this subject's lessons in step
        db.query(models.Lesson).filter(models.Lesson.subject_id == subject.id).update({"subject": changes["name"]})
        subject.name = changes["name"]
    if "color" in changes:
        subject.color = changes["color"]
    db.commit()
    db.refresh(subject)
    return subject


@router.delete("/{subject_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_subject(
    subject_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """Deletes the subject and its material. Its lessons are kept (they keep the subject's name)."""
    subject = get_own_subject(subject_id, db, current_user)
    db.query(models.Lesson).filter(models.Lesson.subject_id == subject.id).update({"subject_id": None})
    db.delete(subject)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{subject_id}/materials", response_model=schemas.MaterialResponse, status_code=status.HTTP_201_CREATED)
async def upload_material(
    subject_id: int,
    file: UploadFile = File(..., description="A PDF or a .txt / .md file"),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    """Adds course material (textbook, slides, notes). Only its text is kept, page by page."""
    subject = get_own_subject(subject_id, db, current_user)
    if len(subject.materials) >= MAX_MATERIALS_PER_SUBJECT:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail=f"A subject can have up to {MAX_MATERIALS_PER_SUBJECT} files. Remove one first.")

    data = await file.read(materials.MAX_MATERIAL_BYTES + 1)
    if len(data) > materials.MAX_MATERIAL_BYTES:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                            detail=f"The file is too large (limit {materials.MAX_MATERIAL_BYTES // (1024 * 1024)} MB).")
    try:
        kind, pages = materials.read_material(file.filename, file.content_type, data)
    except materials.MaterialError as err:
        code = status.HTTP_415_UNSUPPORTED_MEDIA_TYPE if "isn't supported" in str(err) else status.HTTP_422_UNPROCESSABLE_CONTENT
        raise HTTPException(status_code=code, detail=str(err))

    material = models.SubjectMaterial(
        subject_id=subject.id,
        filename=(file.filename or "material")[:200],
        kind=kind,
        pages=pages,
        page_count=len(pages),
    )
    db.add(material)
    db.commit()
    db.refresh(material)
    return material


@router.delete("/{subject_id}/materials/{material_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_material(
    subject_id: int,
    material_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(auth.get_current_user),
):
    subject = get_own_subject(subject_id, db, current_user)
    material = next((m for m in subject.materials if m.id == material_id), None)
    if material is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found")
    db.delete(material)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
