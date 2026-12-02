from sqlalchemy import create_engine, inspect, text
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


# 6. Small automatic upgrade for existing databases.
# create_all() makes new tables, but never adds new columns to tables that already exist.
# This adds any column the models have that the database file is missing, so an old
# users.db keeps working (and keeps its data) after new fields are added to a model.
# Only use it for new columns that are allowed to be empty (nullable).
def add_missing_columns(bind=None):
    bind = bind or engine
    inspector = inspect(bind)
    with bind.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if not inspector.has_table(table.name):
                continue
            existing = {col["name"] for col in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name not in existing and column.nullable:
                    col_type = column.type.compile(dialect=bind.dialect)
                    conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {col_type}'))
