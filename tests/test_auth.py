from pathlib import Path
import tempfile
from dataclasses import replace

from fastapi.testclient import TestClient

import api.app.auth as auth
import api.index as api
from api.app.auth import create_session, hash_password, read_session, verify_password
from api.app.db import Database


def test_password_hash_is_salted_and_verifiable():
    first = hash_password("a-long-study-password")
    second = hash_password("a-long-study-password")

    assert first != second
    assert verify_password("a-long-study-password", first)
    assert not verify_password("incorrect-password", first)


def test_password_reset_code_is_single_use_and_updates_password():
    with tempfile.TemporaryDirectory() as directory:
        db = Database(str(Path(directory) / "auth.db"))
        user = db.create_user(
            "user-1", "Study Student", "study student", "student@example.com",
            hash_password("old-password-123"),
        )
        assert user["session_version"] == 0
        assert db.save_password_reset(
            "student@example.com", "study student", "otp-hash", 1100, 1000, 60
        )
        assert not db.save_password_reset(
            "student@example.com", "study student", "new-hash", 1100, 1050, 60
        )

        assert not db.consume_password_reset(
            "student@example.com", "study student", "wrong-hash",
            hash_password("new-password-123"), 1050, 5,
        )
        new_password_hash = hash_password("new-password-123")
        assert db.consume_password_reset(
            "student@example.com", "study student", "otp-hash",
            new_password_hash, 1050, 5,
        )
        updated_user = db.get_user_by_email("student@example.com")
        assert updated_user["password_hash"] == new_password_hash
        assert updated_user["session_version"] == 1
        assert not db.consume_password_reset(
            "student@example.com", "study student", "otp-hash",
            hash_password("another-password-123"), 1050, 5,
        )


def test_password_reset_expires_and_locks_after_failed_attempts():
    with tempfile.TemporaryDirectory() as directory:
        db = Database(str(Path(directory) / "auth.db"))
        db.create_user(
            "user-2", "Study Student", "study student", "student@example.com",
            hash_password("old-password-123"),
        )
        assert db.save_password_reset(
            "student@example.com", "study student", "otp-hash", 1100, 1000, 60
        )
        for _ in range(2):
            assert not db.consume_password_reset(
                "student@example.com", "study student", "wrong-hash",
                hash_password("new-password-123"), 1050, 2,
            )
        assert not db.consume_password_reset(
            "student@example.com", "study student", "otp-hash",
            hash_password("new-password-123"), 1050, 2,
        )
        assert db.save_password_reset(
            "student@example.com", "study student", "fresh-hash", 1200, 1100, 60
        )
        assert not db.consume_password_reset(
            "student@example.com", "study student", "fresh-hash",
            hash_password("new-password-123"), 1201, 5,
        )


def test_session_signature_cannot_be_tampered_with():
    token = create_session({"id": "user-1", "email": "student@example.com", "session_version": 0})

    assert read_session(token)["sub"] == "user-1"
    tampered = ("A" if token[0] != "A" else "B") + token[1:]
    assert read_session(tampered) is None


def test_auth_routes_gate_workspace_and_reset_password(monkeypatch, tmp_path):
    database = Database(str(Path(tmp_path) / "routes.db"))
    reset_codes = []
    monkeypatch.setattr(api, "db", database)
    monkeypatch.setattr(
        auth, "settings",
        replace(auth.settings, auth_secret="test-auth-secret-value-long-enough-123456"),
    )
    monkeypatch.setattr(api, "send_password_reset_email", lambda email, otp: reset_codes.append((email, otp)))

    client = TestClient(api.app)
    assert client.get("/api/documents").status_code == 401
    registration = client.post("/api/auth/register", json={
        "name": "Study Student", "email": "Student@example.com", "password": "old-password-123",
    })
    assert registration.status_code == 200
    assert client.get("/api/documents").status_code == 200

    request = client.post("/api/auth/forgot-password", json={
        "name": "study student", "email": "student@example.com",
    })
    assert request.status_code == 200
    assert reset_codes[0][0] == "student@example.com"
    reset = client.post("/api/auth/reset-password", json={
        "name": "Study Student", "email": "student@example.com",
        "otp": reset_codes[0][1], "new_password": "new-password-123",
    })
    assert reset.status_code == 200
    assert client.get("/api/documents").status_code == 401

    login = client.post("/api/auth/login", json={
        "email": "student@example.com", "password": "new-password-123",
    })
    assert login.status_code == 200
    user_id = login.json()["id"]
    document_id = database.create_document(
        "persistent-notes.txt", ".txt", owner_id=user_id,
    )
    database.insert_chunks(document_id, [{
        "page": 1, "section": "Persistence", "content": "Saved study material.",
    }])
    assert len(client.get("/api/documents").json()) == 1
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/documents").status_code == 401
    assert client.post("/api/auth/login", json={
        "email": "student@example.com", "password": "new-password-123",
    }).status_code == 200
    assert len(client.get("/api/documents").json()) == 1
