from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

import api.app.auth as auth
import api.index as api
from api.app.db import Database
from api.app.rag import RAG


def _exam_question(topic="Cell biology"):
    return {
        "topic": topic,
        "prompt": "Which process is described in the notes?",
        "options": ["A", "B", "C", "D"],
        "correctIndex": 1,
        "explanation": "The source describes option B.",
        "source": {
            "chunk_id": "chunk-1",
            "document_id": "1",
            "document": "biology.txt",
            "page": 2,
            "score": 1.0,
        },
    }


def test_exam_answers_are_scoped_and_confidence_affects_mastery(tmp_path):
    database = Database(str(Path(tmp_path) / "exam.db"))
    database.save_exam("guess-exam", "user-one", "Guess", ["1"], [_exam_question()])
    database.save_exam("sure-exam", "user-one", "Sure", ["1"], [_exam_question("Physics")])

    guess = database.record_exam_answer("guess-exam", "user-one", 0, 1, "guess")
    sure = database.record_exam_answer("sure-exam", "user-one", 0, 1, "sure")

    assert guess["correct"] is True
    assert sure["correct"] is True
    mastery = {item["topic"]: item for item in database.topic_mastery("user-one")}
    assert mastery["Cell biology"]["score"] == 0.35
    assert mastery["Physics"]["score"] == 1.0
    assert database.get_exam("guess-exam", "user-two") is None
    assert database.topic_mastery("user-two") == []


def test_confident_wrong_answer_is_flagged_and_chat_gaps_are_private(tmp_path):
    database = Database(str(Path(tmp_path) / "gaps.db"))
    database.save_exam("exam-one", "user-one", "Exam", ["1"], [_exam_question()])
    database.record_exam_answer("exam-one", "user-one", 0, 0, "sure")
    database.add_knowledge_gap("gap-one", "user-one", "Cell biology", "What is mitosis?", "Answer")

    topic = database.topic_mastery("user-one")[0]
    assert topic["flagged"] is True
    assert topic["level"] == "Gap"
    assert len(database.list_knowledge_gaps("user-one")) == 1
    assert database.list_knowledge_gaps("user-two") == []


def test_exam_api_retrieval_and_answers_cannot_cross_user_boundaries(monkeypatch, tmp_path):
    database = Database(str(Path(tmp_path) / "exam-api.db"))
    first = database.create_user("user-one", "First Student", "first student", "first@example.com", "hash")
    database.create_user("user-two", "Second Student", "second student", "second@example.com", "hash")
    document_id = database.create_document(
        "biology.txt", ".txt", data=b"Cell biology notes", owner_id="user-one",
    )
    database.insert_chunks(document_id, [{
        "page": 2, "section": "Cells", "content": "Mitosis is the process of cell division.",
    }])
    monkeypatch.setattr(api, "db", database)
    monkeypatch.setattr(api, "rag", RAG(database))
    monkeypatch.setattr(
        auth, "settings",
        replace(auth.settings, auth_secret="test-auth-secret-value-long-enough-123456"),
    )
    first_client = TestClient(api.app)
    first_client.cookies.set("studyrag_session", auth.create_session(first))
    context = first_client.post("/api/exams/context", json={"document_ids": [str(document_id)]})
    assert context.status_code == 200
    assert context.json()["chunks"][0]["document"] == "biology.txt"
    source = context.json()["chunks"][0]
    question = _exam_question()
    question["source"] = {
        "chunk_id": source["chunk_id"],
        "document_id": source["document_id"],
        "document": source["document"],
        "page": source["page"],
        "score": source["score"],
    }

    questions = [
        {**question,"topic":f"Biology topic {index}"}
        for index in range(25)
    ]
    saved = first_client.post("/api/exams", json={
        "id": "exam-one", "title": "Biology review",
        "document_ids": [str(document_id)], "questions": questions,
    })
    assert saved.status_code == 200
    answer = first_client.post("/api/exams/exam-one/answers", json={
        "question_index": 0, "selected_index": 1, "confidence": "guess",
    })
    assert answer.status_code == 200
    assert answer.json()["correct"] is True
    final_answer = first_client.post("/api/exams/exam-one/answers", json={
        "question_index": 24, "selected_index": 1, "confidence": "sure",
    })
    assert final_answer.status_code == 200

    second_client = TestClient(api.app)
    second_client.cookies.set("studyrag_session", auth.create_session({
        "id": "user-two", "email": "second@example.com", "session_version": 0,
    }))
    assert second_client.get("/api/gaps").json()["topics"] == []
    assert second_client.post("/api/exams/exam-one/answers", json={
        "question_index": 0, "selected_index": 1, "confidence": "sure",
    }).status_code == 404
