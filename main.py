import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import func
from sqlalchemy.orm import Session

import config  # loads .env first

import models
import schemas
from database import SessionLocal, engine, get_db, add_missing_columns
import auth
import lessons
import subjects
import processing

# Lifespan context: automatically create database tables on startup if they don't exist yet
@asynccontextmanager
async def lifespan(app: FastAPI):
    models.Base.metadata.create_all(bind=engine)
    add_missing_columns(engine)  # upgrades an existing users.db with any new columns
    with SessionLocal() as db:
        processing.recover_interrupted(db)  # notes that were mid-way when the server stopped
    mode = config.ai_mode()
    print(f"[LessonLink] AI notes: {mode} mode" + (f" ({config.ai_provider()}: {', '.join(config.ai_models())})" if mode == "real" else ""))
    yield

app = FastAPI(
    title="LessonLink Backend API",
    description="Backend with SQLite database and JWT Authentication",
    version="1.0.0",
    lifespan=lifespan
)

# CORS: which websites may call this backend directly from the browser.
# In development the frontend goes through Vite's proxy, so only the local dev
# addresses are allowed. Add your real site later with FRONTEND_ORIGINS in .env
# (comma-separated, e.g. https://lessonlink.app).
FRONTEND_ORIGINS = [
    o.strip()
    for o in os.environ.get("FRONTEND_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")
    if o.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=FRONTEND_ORIGINS,
    allow_credentials=False,  # we use "Authorization: Bearer" headers, not cookies
    allow_methods=["*"],
    allow_headers=["*"],
)

# Lesson routes live in lessons.py. Like the auth routes, they work both with
# and without the /api prefix (e.g. /lessons and /api/lessons).
app.include_router(lessons.router)
app.include_router(lessons.router, prefix="/api")
app.include_router(subjects.router)
app.include_router(subjects.router, prefix="/api")

@app.get("/")
def root():
    return {
        "message": "Welcome to LessonLink Backend!",
        "status": "online",
        "docs_url": "/docs"
    }

# ----------------- AUTHENTICATION ROUTES -----------------

@app.post("/auth/register", response_model=schemas.UserResponse, status_code=status.HTTP_201_CREATED)
@app.post("/api/auth/register", response_model=schemas.UserResponse, status_code=status.HTTP_201_CREATED)
def register_user(user_in: schemas.UserRegister, db: Session = Depends(get_db)):
    """
    Registers a new user:
    1. Checks if username already exists.
    2. Checks if email already exists.
    3. Hashes the password securely.
    4. Saves the user to SQLite database.
    """
    # Check if username is already taken (ignoring case, so "Sam" and "sam" can't both exist)
    existing_user = db.query(models.User).filter(func.lower(models.User.username) == user_in.username.lower()).first()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username already registered"
        )

    # Check if email is already taken
    existing_email = db.query(models.User).filter(func.lower(models.User.email) == user_in.email).first()
    if existing_email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email already registered"
        )

    # Hash the password with bcrypt
    hashed = auth.hash_password(user_in.password)

    # Create the user object
    new_user = models.User(
        username=user_in.username,
        email=user_in.email,
        hashed_password=hashed,
        role=user_in.role
    )

    db.add(new_user)
    db.commit()
    db.refresh(new_user)

    return new_user

@app.post("/auth/login", response_model=schemas.TokenResponse)
@app.post("/api/auth/login", response_model=schemas.TokenResponse)
def login_user(login_data: schemas.UserLogin, db: Session = Depends(get_db)):
    """
    Authenticates a user:
    1. Looks up user by username or email.
    2. Verifies the password using bcrypt.
    3. Creates and returns a JWT access token.
    """
    # Allow login with either username or email, ignoring case.
    # An exact username match wins (older accounts may differ only by case).
    identifier = login_data.username.strip()
    user = db.query(models.User).filter(models.User.username == identifier).first()
    if user is None:
        user = db.query(models.User).filter(
            (func.lower(models.User.username) == identifier.lower()) | (func.lower(models.User.email) == identifier.lower())
        ).first()

    if not user or not auth.verify_password(login_data.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username/email or password"
        )

    # Generate JWT token
    access_token = auth.create_access_token(data={"sub": user.username, "role": user.role})

    return {
        "access_token": access_token,
        "token_type": "bearer",
        "user": user
    }

# ----------------- PROTECTED ROUTES (AUTHORIZATION TEST) -----------------

@app.get("/auth/me", response_model=schemas.UserResponse)
@app.get("/api/auth/me", response_model=schemas.UserResponse)
def get_current_user_profile(current_user: models.User = Depends(auth.get_current_user)):
    """
    Protected route: Only accessible if a valid JWT token is provided
    in the header: 'Authorization: Bearer <token>'
    """
    return current_user

# ----------------- AI -----------------

@app.get("/ai/status", response_model=schemas.AiStatusResponse)
@app.get("/api/ai/status", response_model=schemas.AiStatusResponse)
def ai_status():
    """Whether AI notes are set up: 'real' (API keys), 'test' (sample notes) or 'off'."""
    mode = config.ai_mode()
    transcribe_model, notes_model = config.ai_models()
    real = mode == "real"
    return {
        "mode": mode,
        "provider": config.ai_provider() if real else None,
        "transcribe_model": transcribe_model if real else None,
        "notes_model": notes_model if real else None,
    }
