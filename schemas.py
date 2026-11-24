from pydantic import BaseModel, EmailStr
from typing import Optional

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
