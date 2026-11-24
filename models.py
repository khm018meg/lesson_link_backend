from sqlalchemy import Column, Integer, String
from database import Base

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
