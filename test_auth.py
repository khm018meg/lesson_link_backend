import os
import sys

# Ensure test_backend folder is on the python path
backend_dir = os.path.dirname(os.path.abspath(__file__))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from fastapi.testclient import TestClient
from main import app
from database import Base, engine

# Initialize database tables
Base.metadata.create_all(bind=engine)

client = TestClient(app)

def test_full_auth_flow():
    print("\n--- 1. Testing Root Endpoint ---")
    res = client.get("/")
    assert res.status_code == 200, f"Expected 200, got {res.status_code}"
    print(" Root endpoint works:", res.json())

    print("\n--- 2. Testing User Registration (Student) ---")
    student_payload = {
        "username": "alice_student",
        "email": "alice@school.edu",
        "password": "password123",
        "role": "student"
    }
    res = client.post("/auth/register", json=student_payload)
    if res.status_code == 400 and "already registered" in res.text:
        print(" User already exists from previous run, proceeding...")
    else:
        assert res.status_code == 201, f"Failed registration: {res.text}"
        data = res.json()
        assert data["username"] == "alice_student"
        assert data["role"] == "student"
        assert "password" not in data  # Ensure password is never leaked!
        print(" Student registered successfully:", data)

    print("\n--- 3. Testing Duplicate Registration Prevention ---")
    res_dup = client.post("/auth/register", json=student_payload)
    assert res_dup.status_code == 400, f"Expected 400 for duplicate, got {res_dup.status_code}"
    print(" Duplicate registration prevented as expected (HTTP 400):", res_dup.json()["detail"])

    print("\n--- 4. Testing User Registration (Teacher) ---")
    teacher_payload = {
        "username": "mr_smith",
        "email": "smith@school.edu",
        "password": "teacherpass456",
        "role": "teacher"
    }
    res_teacher = client.post("/auth/register", json=teacher_payload)
    if res_teacher.status_code == 201:
        print(" Teacher registered successfully:", res_teacher.json())
    elif res_teacher.status_code == 400:
        print(" Teacher already registered from previous run, proceeding...")

    print("\n--- 5. Testing Login with Wrong Password ---")
    bad_login = client.post("/auth/login", json={"username": "alice_student", "password": "wrongpassword"})
    assert bad_login.status_code == 401, f"Expected 401, got {bad_login.status_code}"
    print(" Wrong password rejected as expected (HTTP 401):", bad_login.json()["detail"])

    print("\n--- 6. Testing Successful Login (JWT Token) ---")
    login_res = client.post("/auth/login", json={"username": "alice_student", "password": "password123"})
    assert login_res.status_code == 200, f"Login failed: {login_res.text}"
    token_data = login_res.json()
    assert "access_token" in token_data
    assert token_data["token_type"] == "bearer"
    token = token_data["access_token"]
    print(" Logged in successfully! Received JWT token:")
    print(f"   Token preview: {token[:30]}...")

    print("\n--- 7. Testing Protected Route (/auth/me) WITHOUT Token ---")
    unauth_res = client.get("/auth/me")
    assert unauth_res.status_code in [401, 403], f"Expected 401/403, got {unauth_res.status_code}"
    print(" Protected route blocked unauthorized access as expected:", unauth_res.status_code)

    print("\n--- 8. Testing Protected Route (/auth/me) WITH Token ---")
    auth_headers = {"Authorization": f"Bearer {token}"}
    me_res = client.get("/auth/me", headers=auth_headers)
    assert me_res.status_code == 200, f"Expected 200, got {me_res.status_code}: {me_res.text}"
    profile = me_res.json()
    assert profile["username"] == "alice_student"
    assert profile["email"] == "alice@school.edu"
    print(" Protected route granted access! User Profile:", profile)

    print("\n--- 9. The user list is no longer public ---")
    assert client.get("/users").status_code == 404
    print(" /users is gone (it exposed everyone's email)")

    print("\n--- 10. Sign-up rules are checked by the backend ---")
    bad_cases = [
        ({"username": "ab", "email": "x1@school.edu", "password": "password123"}, "Username"),
        ({"username": "bob", "email": "not-an-email", "password": "password123"}, "valid email"),
        ({"username": "bob", "email": "bob@school.edu", "password": "short"}, "at least 8"),
        ({"username": "bob", "email": "bob@school.edu", "password": "x" * 73}, "too long"),
        ({"username": "bob", "email": "bob@school.edu", "password": "password123", "role": "admin"}, None),
    ]
    for payload, expected in bad_cases:
        res = client.post("/auth/register", json=payload)
        assert res.status_code == 422, (payload, res.text)
        if expected:
            assert expected in res.text, (expected, res.text)
    print(" Short usernames, bad emails, short/long passwords and unknown roles are refused (422)")

    dup = client.post("/auth/register", json={"username": "alice2", "email": "ALICE@School.edu", "password": "password123"})
    assert dup.status_code == 400 and dup.json()["detail"] == "Email already registered"
    print(" Email check ignores upper/lower case")

    res = client.post("/auth/login", json={"username": "Alice@SCHOOL.edu", "password": "password123"})
    assert res.status_code == 200
    res = client.post("/auth/login", json={"username": "alice_student", "password": "y" * 100})
    assert res.status_code == 401
    print(" Login by email ignores case; a 100-character password gets a normal 'incorrect' answer")

    print("\n ALL TESTS PASSED SUCCESSFULLY! \n")

if __name__ == "__main__":
    test_full_auth_flow()
