# 🚀 LessonLink Backend

Welcome to the backend for **LessonLink**! This is a modern, lightweight REST API built with **Python**, **FastAPI**, **SQLite**, and managed by **`uv`**.

---

## 🛠️ Tech Stack

* **Framework:** [FastAPI](https://fastapi.tiangolo.com/) (fast, modern Python web framework)
* **Database:** [SQLite](https://www.sqlite.org/) (file-based database, stored locally in `users.db`)
* **ORM:** [SQLAlchemy 2.0](https://www.sqlalchemy.org/) (handles database tables using Python classes)
* **Security:** [Bcrypt](https://pypi.org/project/bcrypt/) (one-way password hashing)
* **Authentication:** [PyJWT](https://pyjwt.readthedocs.io/) (JSON Web Tokens / Bearer tokens)
* **Package & Environment Manager:** [uv](https://docs.astral.sh/uv/) (blazing-fast Python package manager written in Rust)

---

## 🌟 Why `uv`?

Instead of juggling old tools like `pip`, `virtualenv`, and manual activation scripts:
* **No manual activation required:** You can run any command in your project environment with `uv run <command>`.
* **Instant installs:** Installs packages in milliseconds instead of minutes.
* **Deterministic:** Uses `pyproject.toml` and `uv.lock` so your project works reliably on any computer.

---

## 📁 File Structure

```text
test_backend/
├── pyproject.toml    # Project dependencies and configuration for uv
├── uv.lock           # Exact versions of all packages installed
├── database.py       # SQLite connection and session management
├── models.py         # SQLAlchemy models (defines the 'users' table)
├── schemas.py        # Pydantic schemas (validates incoming & outgoing JSON data)
├── auth.py           # Password hashing (bcrypt) and JWT token generation
├── main.py           # FastAPI app, CORS setup, and API routes
├── test_auth.py      # Automated test script to verify all endpoints
├── users.db          # SQLite database file (created automatically)
└── README.md         # This guide!
```

---

## ⚡ Getting Started

Make sure you are in the `test_backend` directory:
```bash
cd test_backend
```

### 1. Run the Development Server
```bash
uv run uvicorn main:app --reload --port 8000
```

* The server will start at: **`http://127.0.0.1:8000`**
* The `--reload` flag means every time you save changes to your Python code, the server will reload automatically!

### 2. Run Automated Verification Tests
We have included a full test suite that tests registration, duplicate checks, login, password verification, and protected routes:
```bash
uv run python test_auth.py
```

### 3. Adding New Packages in the Future
If you ever want to install another library (for example, `requests` or `python-dotenv`), simply run:
```bash
uv add <package-name>
```
`uv` will automatically update `pyproject.toml` and install it into your project!

---

## 🧪 Interactive API Documentation (Swagger UI)

FastAPI provides an interactive web interface to test your API directly in your browser:

1. Start your server: `uv run uvicorn main:app --reload --port 8000`
2. Open your browser and visit: **[http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)**
3. You will see all available endpoints:

### How to test the authentication flow:
1. **Register a user:**
   - Click `POST /auth/register` -> **Try it out**.
   - Enter a JSON body (e.g., username, email, password, and role `"student"` or `"teacher"`).
   - Click **Execute** and verify you get a `201 Created` response.

2. **Log in:**
   - Click `POST /auth/login` -> **Try it out**.
   - Enter your username and password.
   - Click **Execute** and copy the `access_token` string from the response.

3. **Authorize:**
   - Scroll to the top and click the green **Authorize** button.
   - Paste your token into the box and click **Authorize**.
   - Now test `GET /auth/me` -> click **Execute** to see your personal profile returned!

---

## 📡 API Endpoints Reference

| Method | Endpoint | Description | Requires Token? |
| :--- | :--- | :--- | :---: |
| `GET` | `/` | Health check & welcome message | No |
| `POST` | `/auth/register` | Register a new user (`student` or `teacher`) | No |
| `POST` | `/auth/login` | Log in with username/email & password, receive JWT token | No |
| `GET` | `/auth/me` | Fetch currently logged-in user profile | **Yes** (`Authorization: Bearer <token>`) |
| `GET` | `/lessons` | List your lessons, newest first | **Yes** |
| `POST` | `/lessons` | Save a new lesson (only `title` is required) | **Yes** |
| `GET` | `/lessons/{id}` | Get one lesson with all its notes | **Yes** |
| `PATCH` | `/lessons/{id}` | Edit a lesson; send only the fields you want to change | **Yes** |
| `DELETE` | `/lessons/{id}` | Delete a lesson (and its recording) | **Yes** |
| `PUT` | `/lessons/{id}/audio` | Upload the lesson's recording (form field `file`, max 500 MB) | **Yes** |
| `GET` | `/lessons/{id}/audio` | Download/stream the recording | **Yes** |
| `GET` | `/subjects` | Your subjects with their material files | **Yes** |
| `POST` | `/subjects` | Add a subject (`{"name": "Biology"}`) | **Yes** |
| `PATCH` / `DELETE` | `/subjects/{id}` | Rename / delete a subject (its lessons are kept) | **Yes** |
| `POST` | `/subjects/{id}/materials` | Upload course material: PDF or .txt/.md (form field `file`, max 50 MB) | **Yes** |
| `DELETE` | `/subjects/{id}/materials/{materialId}` | Remove a material file | **Yes** |
| `POST` | `/lessons/{id}/notes` | Make (or remake) the AI notes, flashcards, quiz and report | **Yes** |
| `GET` | `/ai/status` | Whether AI notes are set up: `real`, `test` or `off` | No |

All routes also work with an `/api` prefix (e.g. `/api/lessons`). Users can only see and change their own lessons.

Recordings are saved as files in `uploads/user_<id>/lesson_<id>.<ext>` (ignored by Git).
Lesson JSON uses the same camelCase field names as the frontend (`subjectColor`, `cornellNotes`, `flashcards`, `quiz`, `transcript`, ...).

To test the lesson routes (uses a temporary database, never touches `users.db`):
```bash
uv run python test_lessons.py
```

---

## 🔗 Connecting with your React Frontend (`test_frontend`)

When calling the backend from your React components (e.g. using `fetch` or `axios`):

### Register Example:
```javascript
const response = await fetch("http://127.0.0.1:8000/auth/register", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({
    username: "john_doe",
    email: "john@example.com",
    password: "securepassword",
    role: "student"
  })
});
const data = await response.json();
```

### Login Example:
```javascript
const response = await fetch("http://127.0.0.1:8000/auth/login", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({
    username: "john_doe",
    password: "securepassword"
  })
});
const data = await response.json();
// Store token in localStorage
localStorage.setItem("token", data.access_token);
```

### Accessing Protected Routes Example:
```javascript
const token = localStorage.getItem("token");

const response = await fetch("http://127.0.0.1:8000/auth/me", {
  method: "GET",
  headers: {
    "Authorization": `Bearer ${token}`
  }
});
const userProfile = await response.json();
```

## Settings & secrets (`.env`)

Secrets are kept in a file called `.env` in this folder, never in the code. Git ignores it.
Copy `.env.example` to `.env` to see every setting. If there's no `JWT_SECRET_KEY`, one is
created and saved to `.env` automatically the first time the server starts.

## AI notes

After a recording is uploaded, the backend makes notes in the background
(code in `ai.py` and `processing.py`):

1. **Transcription:** the recording becomes text. Long recordings are cut into 10-minute
   pieces first, which needs **ffmpeg**. Easiest, with no admin rights: `uv add imageio-ffmpeg`
   (a Python package that includes ffmpeg). Or install it system-wide with `brew install ffmpeg`.
   Without ffmpeg, only recordings under about 24 MB can be transcribed.
2. **Notes:** summary, key terms, Cornell notes, flashcards, quiz and a lesson report
   (outline, homework/deadlines, review topics, further study).

Each lesson's `processingStatus` goes `queued` → `transcribing` → `writing_notes` → `ready`
(or `failed`, with a message in `processingError`).

Choose how in `.env` (see `.env.example`):

| Option | Set in `.env` | Services | Cost |
|--------|---------------|----------|------|
| off | nothing | Recordings are saved; notes don't start | free |
| test | `AI_TEST_MODE=true` | Clearly-labelled sample notes, nothing sent anywhere | free |
| groq | `GROQ_API_KEY` | Groq: Whisper (exact timestamps) + `openai/gpt-oss-120b` | free plan |
| premium | `OPENAI_API_KEY` + `ANTHROPIC_API_KEY` | OpenAI `gpt-transcribe` + Claude `claude-sonnet-5-5` | paid per lesson |

On Groq's free plan the notes model allows about 8,000 tokens per minute, so long lectures
are condensed in steps and the backend paces its requests. A 1-hour lecture can take
around 5-10 minutes. Check Groq's data policy before using it for other people's lectures.

Tests (no AI service is called, free):
```bash
uv run python test_ai.py
```

## Subjects and course material

Users choose their subjects on first sign-in and can upload course material for each (textbook,
slides, notes). Only the text is kept, page by page, with the page numbers printed in the book when
the PDF has them. When notes are made for a lesson in that subject, the pages the teacher named
("open page 42", "стр. 42", "42-sahifa") and the pages most related to the lesson are given to the
AI, so the notes can cite them. Code: `subjects.py` (routes) and `materials.py` (reading files,
picking pages). Reading PDFs needs `uv add pypdf`.

```bash
uv run python test_subjects.py
```
