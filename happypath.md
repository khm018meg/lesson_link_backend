# LessonLink Backend — Happy Path

This is the FastAPI backend for LessonLink. The full click sequence is in the frontend repository's
`happypath.md`: https://github.com/khm018meg/cs_alevel_10_11_project.git

## 1. Access / Launch

- Live URL (no local launch required if deployed): not deployed yet.
- Or Local / LAN Launch: `uv run uvicorn main:app --reload --port 8000`, then start the frontend; open `http://<local-ip>:5173`.
  The backend stays private on the laptop: other devices reach it through the frontend's `/api` proxy.
- Interactive API docs (on the laptop): `http://127.0.0.1:8000/docs`
- Settings and keys go in `.env` (see `.env.example`): `GROQ_API_KEY` for free AI notes, or `AI_TEST_MODE=true`.
- First time: `uv add imageio-ffmpeg pypdf` (ffmpeg for long recordings, pypdf for textbook PDFs).

## 2. Working Click Sequence

1. Open `http://127.0.0.1:8000/docs`.
2. `POST /auth/register`, then `POST /auth/login`; click **Authorize** and paste the `access_token`.
3. `POST /subjects` with `{"name": "Biology"}`; `POST /subjects/{id}/materials` with a PDF.
4. `POST /lessons` with `{"title": "Energy in cells", "subjectId": <id>}`; `PUT /lessons/{id}/audio` with a recording.
5. Result: `GET /lessons/{id}` shows `processingStatus` going `queued` → `transcribing` → `writing_notes` → `ready`, then the notes, flashcards, quiz and report.

## 3. Tech Stack

- **FastAPI**: the web API and its interactive docs.
- **SQLAlchemy + SQLite**: the database (`users.db`), upgraded automatically when new columns are added.
- **JWT (PyJWT) + bcrypt**: login tokens and password hashing.
- **httpx**: calls the AI services (Groq, or OpenAI + Claude) with retries and rate-limit pacing.
- **ffmpeg (imageio-ffmpeg)**: compresses and splits long recordings for transcription.
- **pypdf**: reads course material PDFs page by page, keeping the book's page numbers.
- **uv**: Python package and environment manager.
