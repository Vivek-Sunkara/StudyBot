from pathlib import Path

import api.index as api
from api.app.db import Database
from api.app.rag import RAG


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
