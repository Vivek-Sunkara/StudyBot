from pathlib import Path

import api.index as api
from api.app.db import Database
from api.app.rag import RAG
from fastapi.testclient import TestClient


def test_chat_context_expands_queries_that_miss_document_wording(tmp_path, monkeypatch):
    database = Database(str(Path(tmp_path) / "query-expansion.db"))
    document_id = database.create_document(
        "plants.txt", ".txt", owner_id="student",
    )
    database.insert_chunks(document_id, [{
        "page": 1,
        "section": "Photosynthesis",
        "content": "Photosynthesis uses sunlight to produce glucose in plants.",
    }])
    database.ensure_conversation("plant-chat", "student")

    class FakeLLM:
        enabled = True

        def expand_search_query(self, query):
            assert query == "How do leaves make energy?"
            return "photosynthesis sunlight glucose"

    monkeypatch.setattr(api, "db", database)
    monkeypatch.setattr(api, "rag", RAG(database))
    monkeypatch.setattr(api, "llm", FakeLLM())

    result = api.chat_context(
        api.ChatContextRequest(
            conversation_id="plant-chat",
            message="How do leaves make energy?",
        ),
        {"id": "student"},
    )

    assert [source["document"] for source in result["results"]] == ["plants.txt"]
    assert result["results"][0]["page"] == 1
    assert "Photosynthesis uses sunlight" in result["fallback_answer"]

def test_chat_context_expands_weak_lexical_matches(tmp_path, monkeypatch):
    database = Database(str(Path(tmp_path) / "weak-query-expansion.db"))
    document_id = database.create_document(
        "cells.txt", ".txt", owner_id="student",
    )
    database.insert_chunks(document_id, [
        {
            "page": 1, "section": "",
            "content": "Cell mitochondria produce ATP through cellular respiration.",
        },
        *[
            {"page": page, "section": "", "content": "Cell."}
            for page in range(2, 13)
        ],
    ])
    database.ensure_conversation("cell-chat", "student")

    class FakeLLM:
        enabled = True

        def expand_search_query(self, query):
            assert query == "cell"
            return "mitochondria ATP respiration"

    monkeypatch.setattr(api, "db", database)
    monkeypatch.setattr(api, "rag", RAG(database))
    monkeypatch.setattr(api, "llm", FakeLLM())

    result = api.chat_context(
        api.ChatContextRequest(conversation_id="cell-chat", message="cell"),
        {"id": "student"},
    )

    assert result["results"][0]["page"] == 1
    assert "mitochondria produce ATP" in result["fallback_answer"]

def test_chat_context_retrieves_hyphenated_document_terms_without_groq(tmp_path, monkeypatch):
    database = Database(str(Path(tmp_path) / "hyphenated-chat-context.db"))
    document_id = database.create_document("vision.txt", ".txt", owner_id="student")
    database.insert_chunks(document_id, [{
        "page": 3,
        "section": "",
        "content": "Edge-detection finds object boundaries in an image.",
    }])
    database.ensure_conversation("vision-chat", "student")

    class DisabledLLM:
        enabled = False

    monkeypatch.setattr(api, "db", database)
    monkeypatch.setattr(api, "rag", RAG(database))
    monkeypatch.setattr(api, "llm", DisabledLLM())

    result = api.chat_context(
        api.ChatContextRequest(
            conversation_id="vision-chat",
            message="How does edge detection work?",
        ),
        {"id": "student"},
    )

    assert len(result["results"]) == 1
    assert result["results"][0]["page"] == 3
    assert "Edge-detection finds object boundaries" in result["fallback_answer"]

def test_chat_context_uses_previous_topic_for_short_follow_up_without_groq(
    tmp_path, monkeypatch,
):
    database = Database(str(Path(tmp_path) / "short-follow-up.db"))
    document_id = database.create_document("biology.txt", ".txt", owner_id="student")
    database.insert_chunks(document_id, [{
        "page": 1,
        "section": "",
        "content": "Photosynthesis converts sunlight into glucose.",
    }])
    database.ensure_conversation("follow-up-chat", "student")
    database.add_message(
        "follow-up-chat", "user", "What is photosynthesis?", owner_id="student",
    )
    database.add_message(
        "follow-up-chat", "assistant", "It converts sunlight into glucose.",
        owner_id="student",
    )

    class DisabledLLM:
        enabled = False

    monkeypatch.setattr(api, "db", database)
    monkeypatch.setattr(api, "rag", RAG(database))
    monkeypatch.setattr(api, "llm", DisabledLLM())

    result = api.chat_context(
        api.ChatContextRequest(
            conversation_id="follow-up-chat",
            message="Why?",
        ),
        {"id": "student"},
    )

    assert len(result["results"]) == 1
    assert "Photosynthesis converts sunlight" in result["fallback_answer"]

def test_second_chat_context_request_retrieves_average_pooling_follow_up(
    tmp_path, monkeypatch,
):
    database = Database(str(Path(tmp_path) / "sequential-follow-up.db"))
    document_id = database.create_document("vision.txt", ".txt", owner_id="student")
    database.insert_chunks(document_id, [{
        "page": 4,
        "section": "Pooling",
        "content": (
            "Max pooling selects the maximum value in each local region. "
            "Average pooling computes the mean value in each region."
        ),
    }])
    database.ensure_conversation("pooling-chat", "student")
    assert database.link_document_to_conversation(
        "pooling-chat", document_id, "student",
    )

    class DisabledLLM:
        enabled = False

    monkeypatch.setattr(api, "db", database)
    monkeypatch.setattr(api, "rag", RAG(database))
    monkeypatch.setattr(api, "llm", DisabledLLM())
    user = {"id": "student"}

    first_question = "Explain pooling."
    first_route = api.classify_query(first_question, False)
    first_result = api.chat_context(
        api.ChatContextRequest(
            conversation_id="pooling-chat", message=first_question,
        ),
        user,
    )
    assert len(first_result["results"]) == 1
    api.persist_chat_messages(
        "pooling-chat",
        api.PersistChatMessagesRequest(
            user_message=first_question,
            assistant_message="Max pooling selects the maximum value in each local region.",
            sources=[{
                key: first_result["results"][0][key]
                for key in ("chunk_id", "document_id", "document", "page", "score")
            }],
        ),
        user,
    )

    second_question = "What does average pooling compute?"
    history = database.get_messages("pooling-chat", owner_id="student")
    second_route = api.classify_query(second_question, bool(history))
    linked_documents = database.list_conversation_documents("pooling-chat", "student")
    second_result = api.chat_context(
        api.ChatContextRequest(
            conversation_id="pooling-chat", message=second_question,
        ),
        user,
    )
    assert first_route == "explanation"
    assert second_route == "general"
    assert len(history) == 2
    assert [item["role"] for item in history] == ["user", "assistant"]
    assert [item["id"] for item in linked_documents] == [document_id]
    assert len(second_result["results"]) == 1
    assert "Average pooling computes the mean" in second_result["results"][0]["content"]

def test_chat_endpoint_passes_ordered_history_to_second_llm_call(
    tmp_path, monkeypatch, caplog,
):
    database = Database(str(Path(tmp_path) / "sequential-chat-endpoint.db"))
    document_id = database.create_document("biology.txt", ".txt", owner_id="student")
    database.insert_chunks(document_id, [{
        "page": 1,
        "section": "",
        "content": "Photosynthesis converts sunlight into glucose.",
    }])
    database.ensure_conversation("photosynthesis-chat", "student")
    assert database.link_document_to_conversation(
        "photosynthesis-chat", document_id, "student",
    )

    class TracingLLM:
        enabled = True

        def __init__(self):
            self.calls = []

        def answer(self, question, language, results, executor, schemas, **kwargs):
            self.calls.append({
                "question": question,
                "history": kwargs["history"],
                "route": kwargs["route"],
                "results": results,
            })
            if len(self.calls) == 2:
                raise RuntimeError("simulated Groq 429")
            return f"Answer {len(self.calls)}", []

    fake_llm = TracingLLM()
    user = {"id": "student"}
    monkeypatch.setattr(api, "db", database)
    monkeypatch.setattr(api, "rag", RAG(database))
    monkeypatch.setattr(api, "llm", fake_llm)
    monkeypatch.setitem(api.app.dependency_overrides, api.require_user, lambda: user)
    client = TestClient(api.app)

    first_question = "What is photosynthesis?"
    first_route = api.classify_query(first_question, False)
    first_query = api.retrieval_query(first_question, [], first_route)
    first_response = client.post("/api/chat", json={
        "conversation_id": "photosynthesis-chat",
        "message": first_question,
    })
    assert first_response.status_code == 200

    follow_up = "Explain that more."
    history = database.get_messages("photosynthesis-chat", owner_id="student")
    follow_up_route = api.classify_query(follow_up, bool(history))
    follow_up_query = api.retrieval_query(follow_up, history, follow_up_route)
    second_response = client.post("/api/chat", json={
        "conversation_id": "photosynthesis-chat",
        "message": follow_up,
    })
    assert second_response.status_code == 200
    assert len(fake_llm.calls) == 2
    assert len(fake_llm.calls[0]["results"]) == 1
    assert len(fake_llm.calls[1]["results"]) == 1
    assert first_route == "general"
    assert first_query == first_question
    assert follow_up_route == "explanation"
    assert follow_up_query.startswith(first_question)
    assert fake_llm.calls[0]["route"] == "general"
    assert fake_llm.calls[1]["route"] == "explanation"
    assert second_response.json()["mode"] == "local-rag-fallback"
    assert "LLM answer failed; using local fallback" in caplog.text
    assert "simulated Groq 429" in caplog.text
    assert "Traceback" in caplog.text
    assert [item["role"] for item in fake_llm.calls[1]["history"]] == [
        "user", "assistant",
    ]
    assert fake_llm.calls[1]["history"][0]["content"] == first_question
    assert fake_llm.calls[1]["history"][1]["content"] == "Answer 1"
    assert "Photosynthesis converts sunlight" in fake_llm.calls[1]["results"][0]["content"]


def test_documents_chats_and_retrieval_are_scoped_to_the_owner(tmp_path):
    database = Database(str(Path(tmp_path) / "scope.db"))
    first_document = database.create_document(
        "first.txt", ".txt", data=b"first owner unique material",
        owner_id="user-first",
    )
    second_document = database.create_document(
        "second.txt", ".txt", data=b"second owner private material",
        owner_id="user-second",
    )
    database.insert_chunks(first_document, [{
        "page": 1, "section": "First", "content": "first owner unique material",
    }])
    database.insert_chunks(second_document, [{
        "page": 1, "section": "Second", "content": "second owner private material",
    }])

    rag = RAG(database)
    assert [item["document"] for item in rag.search("first owner", owner_id="user-first")] == ["first.txt"]
    assert rag.search("private", owner_id="user-first") == []
    assert [item["filename"] for item in database.list_documents(owner_id="user-first")] == ["first.txt"]

    assert database.ensure_conversation("first-chat", "user-first")
    assert not database.ensure_conversation("first-chat", "user-second")
    assert database.link_document_to_conversation("first-chat", first_document, "user-first")
    assert not database.link_document_to_conversation("first-chat", second_document, "user-first")
    assert [item["filename"] for item in database.list_conversation_documents(
        "first-chat", "user-first"
    )] == ["first.txt"]

    assert database.add_message("first-chat", "user", "First owner's question", owner_id="user-first")
    assert database.get_messages("first-chat", owner_id="user-second") == []
    assert database.list_conversations(owner_id="user-second") == []
