"""
Settings and secrets for the backend.

Secrets live in a file called .env next to this one (never in the code, never in Git).
Each line looks like:   NAME=value
See .env.example for every setting you can use.

If .env has no JWT_SECRET_KEY yet, a strong random one is created and saved there
the first time the server starts, so you never have to make one yourself.
"""
import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
ENV_FILE = Path(os.environ.get("LESSONLINK_ENV_FILE", BASE_DIR / ".env"))


def _load_env_file(path: Path) -> None:
    """Reads NAME=value lines into the environment (real environment variables win)."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name, value = name.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(name, value)


def _ensure_secret_key() -> str:
    key = os.environ.get("JWT_SECRET_KEY", "").strip()
    if key:
        return key
    key = secrets.token_urlsafe(48)
    try:
        needs_newline = ENV_FILE.is_file() and not ENV_FILE.read_text(encoding="utf-8").endswith("\n")
        with open(ENV_FILE, "a", encoding="utf-8") as f:
            f.write(("\n" if needs_newline else "") + f"JWT_SECRET_KEY={key}\n")
        print(f"[LessonLink] Created a new JWT_SECRET_KEY in {ENV_FILE}")
    except OSError:
        print("[LessonLink] WARNING: couldn't save JWT_SECRET_KEY to .env; logins will reset when the server restarts.")
    os.environ["JWT_SECRET_KEY"] = key
    return key


def _flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


_load_env_file(ENV_FILE)

# --- Logins ---
JWT_SECRET_KEY = _ensure_secret_key()

# --- AI ---
# Which AI service makes the notes:
#   "groq"    - free tier (Whisper + open models), good for development; needs GROQ_API_KEY
#   "premium" - OpenAI transcription + Claude notes, best quality, paid; needs OPENAI_API_KEY and ANTHROPIC_API_KEY
# Leave it out to pick automatically from whichever keys are set (premium wins if both are set up).
AI_PROVIDER = os.environ.get("AI_PROVIDER", "").strip().lower()

GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "").strip()
GROQ_TRANSCRIBE_MODEL = os.environ.get("GROQ_TRANSCRIBE_MODEL", "whisper-large-v3-turbo").strip()
GROQ_NOTES_MODEL = os.environ.get("GROQ_NOTES_MODEL", "openai/gpt-oss-120b").strip()
# Groq's free plan allows 8,000 tokens per minute for the notes model; raise this on a paid plan
GROQ_TOKENS_PER_MINUTE = int(os.environ.get("GROQ_TOKENS_PER_MINUTE", "8000") or 8000)

OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "").strip()
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "").strip()
TRANSCRIBE_MODEL = os.environ.get("TRANSCRIBE_MODEL", "gpt-transcribe").strip()
NOTES_MODEL = os.environ.get("NOTES_MODEL", "claude-sonnet-5-5").strip()

# Test mode: makes clearly-labelled sample notes instead of calling the AI services (free, no keys needed)
AI_TEST_MODE = _flag("AI_TEST_MODE")


AI_SETUP_HELP = (
    "AI notes aren't set up yet. In test_backend/.env add GROQ_API_KEY (free, from console.groq.com), "
    "or OPENAI_API_KEY and ANTHROPIC_API_KEY, or AI_TEST_MODE=true to try it out. Then restart the backend."
)


def ai_provider() -> str:
    """'premium' or 'groq': the service used when AI is on."""
    if AI_PROVIDER in ("groq", "premium"):
        return AI_PROVIDER
    if OPENAI_API_KEY and ANTHROPIC_API_KEY:
        return "premium"
    return "groq" if GROQ_API_KEY else "premium"


def ai_mode() -> str:
    """'test' (sample notes), 'real' (the chosen provider's keys are set) or 'off' (not set up yet)."""
    if AI_TEST_MODE:
        return "test"
    if ai_provider() == "groq":
        return "real" if GROQ_API_KEY else "off"
    return "real" if OPENAI_API_KEY and ANTHROPIC_API_KEY else "off"


def ai_models() -> tuple:
    """(transcription model, notes model) for the chosen provider."""
    if ai_provider() == "groq":
        return GROQ_TRANSCRIBE_MODEL, GROQ_NOTES_MODEL
    return TRANSCRIBE_MODEL, NOTES_MODEL
