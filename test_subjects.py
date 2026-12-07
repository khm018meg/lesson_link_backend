"""
Tests for subjects and course material. Uses a temporary database (never your users.db).

Run with:  uv run python test_subjects.py
"""
import os
import sys
import tempfile

backend_dir = os.path.dirname(os.path.abspath(__file__))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

_tmp = tempfile.mkdtemp()
os.environ["LESSONLINK_UPLOAD_DIR"] = os.path.join(_tmp, "uploads")
os.environ["LESSONLINK_ENV_FILE"] = os.path.join(_tmp, ".env")

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import database
import materials
from main import app

engine = create_engine(f"sqlite:///{os.path.join(_tmp, 'test.db')}", connect_args={"check_same_thread": False})
TestSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)
database.Base.metadata.create_all(bind=engine)
database.SessionLocal = TestSession


def override_get_db():
    db = TestSession()
    try:
        yield db
    finally:
        db.close()


app.dependency_overrides[database.get_db] = override_get_db
client = TestClient(app)


def make_pdf(page_texts, first_label=None):
    """A small real PDF with one line of text per page (optionally numbered from first_label, like a book chapter)."""
    objects = []
    kids = []
    for i, text in enumerate(page_texts):
        content = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode() if text else b""
        objects.append(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
        content_num = len(objects) + 2  # +2: catalog and pages come first
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {content_num} 0 R "
                       f"/Resources << /Font << /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >> >> >>".encode())
        kids.append(len(objects) + 2)
    labels = f" /PageLabels << /Nums [0 << /S /D /St {first_label} >>] >>" if first_label else ""
    head = [f"<< /Type /Catalog /Pages 2 0 R{labels} >>".encode(),
            f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>".encode()]
    all_objects = head + objects
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for n, body in enumerate(all_objects, 1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(all_objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(all_objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return bytes(out)


def login(name):
    client.post("/auth/register", json={"username": name, "email": f"{name}@test.com", "password": "password123"})
    token = client.post("/auth/login", json={"username": name, "password": "password123"}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_subjects():
    me, other = login("malika"), login("classmate")

    print("\n--- 1. New users have no subjects (the frontend then shows the welcome page) ---")
    assert client.get("/subjects", headers=me).json() == []
    assert client.get("/subjects").status_code in (401, 403)
    print(" empty list; login required")

    print("\n--- 2. Choose subjects ---")
    bio = client.post("/subjects", json={"name": "  Biology ", "color": "emerald"}, headers=me)
    assert bio.status_code == 201, bio.text
    bio = bio.json()
    assert bio["name"] == "Biology" and bio["materials"] == []
    history = client.post("/api/subjects", json={"name": "World History"}, headers=me).json()
    assert client.post("/subjects", json={"name": "biology"}, headers=me).status_code == 400
    assert client.post("/subjects", json={"name": ""}, headers=me).status_code == 422
    assert [s["name"] for s in client.get("/subjects", headers=me).json()] == ["Biology", "World History"]
    print(" names tidied; duplicates refused (any case); listed in order added")

    print("\n--- 3. Course material: PDF with book page numbers, text file, bad files ---")
    pdf = make_pdf(["Cells and membranes", "Photosynthesis happens in chloroplasts", "Respiration releases energy"], first_label=40)
    res = client.post(f"/subjects/{bio['id']}/materials", files={"file": ("Bio textbook.pdf", pdf, "application/pdf")}, headers=me)
    assert res.status_code == 201, res.text
    assert res.json()["pageCount"] == 3 and res.json()["kind"] == "pdf"
    with TestSession() as db:
        import models
        pages = db.query(models.SubjectMaterial).first().pages
    assert [p["label"] for p in pages] == ["40", "41", "42"] and "chloroplasts" in pages[1]["text"]
    txt = ("Topic one.\n\n" + "Plants. " * 500).encode()
    res = client.post(f"/subjects/{bio['id']}/materials", files={"file": ("notes.txt", txt, "text/plain")}, headers=me)
    assert res.status_code == 201 and res.json()["kind"] == "text" and res.json()["pageCount"] >= 2
    bad = client.post(f"/subjects/{bio['id']}/materials", files={"file": ("x.docx", b"PK..", "application/vnd.openxmlformats")}, headers=me)
    assert bad.status_code == 415
    scanned = client.post(f"/subjects/{bio['id']}/materials", files={"file": ("scan.pdf", make_pdf(["", ""]), "application/pdf")}, headers=me)
    assert scanned.status_code == 422 and "scanned" in scanned.json()["detail"]
    broken = client.post(f"/subjects/{bio['id']}/materials", files={"file": ("broken.pdf", b"%PDF-1.4 nonsense", "application/pdf")}, headers=me)
    assert broken.status_code == 422
    listed = client.get("/subjects", headers=me).json()[0]
    assert [m["filename"] for m in listed["materials"]] == ["Bio textbook.pdf", "notes.txt"]
    assert "pages" not in listed["materials"][0], "page text stays on the server"
    print(" PDF pages labelled 40-42 like the book; text file split into parts; docx/scanned/broken refused")

    print("\n--- 4. Other users can't touch your subjects ---")
    assert client.get("/subjects", headers=other).json() == []
    assert client.patch(f"/subjects/{bio['id']}", json={"name": "x"}, headers=other).status_code == 404
    assert client.delete(f"/subjects/{bio['id']}", headers=other).status_code == 404
    assert client.post(f"/subjects/{bio['id']}/materials", files={"file": ("a.txt", b"hi", "text/plain")}, headers=other).status_code == 404
    print(" 404 everywhere")

    print("\n--- 5. Lessons belong to a subject ---")
    lesson = client.post("/lessons", json={"title": "Plants", "subject": "ignored", "subjectId": bio["id"]}, headers=me).json()
    assert lesson["subjectId"] == bio["id"] and lesson["subject"] == "Biology"
    theirs = client.post("/subjects", json={"name": "Art"}, headers=other).json()
    assert client.post("/lessons", json={"title": "Sneaky", "subjectId": theirs["id"]}, headers=me).status_code == 400
    moved = client.patch(f"/lessons/{lesson['id']}", json={"subjectId": history["id"]}, headers=me).json()
    assert moved["subject"] == "World History"
    client.patch(f"/lessons/{lesson['id']}", json={"subjectId": bio["id"]}, headers=me)
    print(" subject name filled in from your subject; someone else's subject refused; can be moved")

    print("\n--- 6. Rename and delete ---")
    renamed = client.patch(f"/subjects/{bio['id']}", json={"name": "Biology HL"}, headers=me).json()
    assert renamed["name"] == "Biology HL"
    assert client.get(f"/lessons/{lesson['id']}", headers=me).json()["subject"] == "Biology HL"
    assert client.patch(f"/subjects/{bio['id']}", json={"name": "World History"}, headers=me).status_code == 400
    material_id = listed["materials"][1]["id"]
    assert client.delete(f"/subjects/{bio['id']}/materials/{material_id}", headers=me).status_code == 204
    assert len(client.get("/subjects", headers=me).json()[0]["materials"]) == 1
    assert client.delete(f"/subjects/{bio['id']}", headers=me).status_code == 204
    kept = client.get(f"/lessons/{lesson['id']}", headers=me).json()
    assert kept["subjectId"] is None and kept["subject"] == "Biology HL"
    print(" rename updates its lessons; deleting a subject keeps its lessons")

    print("\n--- 7. Picking material pages for a lesson ---")
    mats = [{"filename": "book.pdf", "pages": [
        {"label": "40", "text": "Cells are the basic unit of life. " * 20},
        {"label": "41", "text": "Chloroplasts capture light energy for photosynthesis. " * 20},
        {"label": "42", "text": "Mitochondria and respiration. " * 20},
        {"label": "43", "text": "Exercises on genetics. " * 20},
    ]}]
    lesson_text = "[0:00] Today we look at photosynthesis and chloroplasts and light energy. For homework do the exercises on page 43."
    out = materials.select_excerpts(lesson_text, mats, 5000)
    assert out.index("page 43") < out.index("page 41"), "the page the teacher named comes first"
    assert "page 41" in out and len(out) <= 5000
    tiny = materials.select_excerpts(lesson_text, mats, 900)
    assert tiny.startswith("[book.pdf, page 43]") and len(tiny) <= 900
    assert materials.select_excerpts(lesson_text, [], 5000) == ""
    assert materials.page_references("see p. 12, pages 3-5 and 7-sahifa, стр. 9") == ["12", "3", "4", "5", "7", "9"]
    print(" named pages first, then the best-matching pages, always within the size limit")

    print("\n ALL SUBJECT TESTS PASSED! \n")


if __name__ == "__main__":
    test_subjects()
