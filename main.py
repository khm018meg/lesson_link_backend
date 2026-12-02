from contextlib import asynccontextmanager
from typing import List
from fastapi import FastAPI, Depends, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session

import models
import schemas
from database import engine, get_db, add_missing_columns
import auth
import lessons

# Lifespan context: automatically create database tables on startup if they don't exist yet
@asynccontextmanager
async def lifespan(app: FastAPI):
    models.Base.metadata.create_all(bind=engine)
    add_missing_columns(engine)  # upgrades an existing users.db with any new columns
    yield

app = FastAPI(
    title="LessonLink Backend API",
    description="Backend with SQLite database and JWT Authentication",
    version="1.0.0",
    lifespan=lifespan
)

# Enable CORS so our frontend (React running on Vite / localhost:5173) can talk to this backend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Allows all origins in development
    allow_credentials=True,
    allow_methods=["*"],  # Allows GET, POST, PUT, DELETE, etc.
    allow_headers=["*"],  # Allows all headers including Authorization
)

# Lesson routes live in lessons.py. Like the auth routes, they work both with
# and without the /api prefix (e.g. /lessons and /api/lessons).
app.include_router(lessons.router)
app.include_router(lessons.router, prefix="/api")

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
    # Check if username is already taken
    existing_user = db.query(models.User).filter(models.User.username == user_in.username).first()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username already registered"
        )

    # Check if email is already taken
    existing_email = db.query(models.User).filter(models.User.email == user_in.email).first()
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
        role=user_in.role or "student"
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
    # Allow login with either username or email
    user = db.query(models.User).filter(
        (models.User.username == login_data.username) | (models.User.email == login_data.username)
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

# ----------------- HELPER / TESTING ROUTES -----------------

@app.get("/users", response_model=List[schemas.UserResponse])
@app.get("/api/users", response_model=List[schemas.UserResponse])
def list_users(db: Session = Depends(get_db)):
    """
    Helper route: List all users in the SQLite database (passwords omitted!).
    Useful for checking database contents during development.
    """
    return db.query(models.User).all()
