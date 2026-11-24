from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

# 1. Location of our SQLite database file
# 'sqlite:///./users.db' creates a file called users.db in the test_backend directory
DATABASE_URL = "sqlite:///./users.db"

# 2. SQLite specific configuration
# check_same_thread=False allows FastAPI to handle requests across multiple threads
engine = create_engine(
    DATABASE_URL, connect_args={"check_same_thread": False}
)

# 3. Session factory to interact with the database
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# 4. Base class for all database models
Base = declarative_base()

# 5. Dependency for FastAPI endpoints to get a database session and close it when done
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
