from pathlib import Path
import tempfile
from api.app.tools import SafeCalculator, execute_tool
from api.app.data_tools import analyze_csv
from api.app.language import detect_script
from api.app.documents import extract_document
from api.app.db import Database
from api.app.rag import RAG, tokenize
from api.app.routing import (
    calculator_expression, classify_query, requested_media_kind, retrieval_query,
    requests_document_summary,
)
from api.app.llm import SYSTEM
from api.index import _local_data_fallback

def test_calculator():
    c = SafeCalculator()
    assert c.evaluate("2 + 3 * 4") == 14
    assert round(c.evaluate("(437/512)*100"), 2) == 85.35
    assert c.evaluate("sqrt(144)") == 12

def test_calculator_blocks_code():
    try:
        SafeCalculator().evaluate("__import__('os').getcwd()")
    except ValueError:
        assert True
    else:
        assert False

def test_language():
    assert detect_script("Hello") == "English"
    assert detect_script("నమస్కారం") == "Telugu"
    assert detect_script("नमस्ते") == "Hindi"

def test_document():
    result = extract_document(b"machine learning " * 500, ".txt", "a.txt")
    assert result and all(x["content"] for x in result)

def test_rag():
    with tempfile.TemporaryDirectory() as d:
        db = Database(str(Path(d) / "x.db"))
        did = db.create_document("notes.txt", ".txt")
        db.insert_chunks(did, [
            {"page": 1, "section": "", "content": "Overfitting means memorizing training data."},
            {"page": 2, "section": "", "content": "Gradient descent updates parameters."}
        ])
        out = RAG(db, 2).search("overfitting training")
        assert out[0]["page"] == 1

def test_rag_normalizes_plural_terms_and_searches_document_names(tmp_path):
    database = Database(str(Path(tmp_path) / "document-name.db"))
    document_id = database.create_document(
        "image_processing_notes.txt", ".txt", owner_id="student",
    )
    database.insert_chunks(document_id, [{
        "page": 1, "section": "", "content": "Color gradients identify object boundaries.",
    }])

    assert tokenize("image") == tokenize("images")
    results = RAG(database).search("What is images?", owner_id="student")
    assert [item["document"] for item in results] == ["image_processing_notes.txt"]

def test_rag_matches_hyphenated_terms_to_separate_query_words(tmp_path):
    database = Database(str(Path(tmp_path) / "hyphenated-terms.db"))
    document_id = database.create_document("vision.txt", ".txt", owner_id="student")
    database.insert_chunks(document_id, [{
        "page": 1, "section": "", "content": "Edge-detection finds object boundaries.",
    }])

    results = RAG(database).search("How does edge detection work?", owner_id="student")

    assert len(results) == 1
    assert "Edge-detection" in results[0]["content"]
    assert tokenize("student's images") == tokenize("student image")


def test_image_processing_topic_search_includes_text_document(tmp_path):
    database = Database(str(Path(tmp_path) / "image-processing.db"))
    document_id = database.create_document("vision.txt", ".txt", owner_id="student")
    database.insert_chunks(document_id, [
        {
            "page": page,
            "section": "",
            "content": "Image processing filters improve image quality and analyze images.",
        }
        for page in range(1, 13)
    ] + [
        {
            "page": 13,
            "section": "",
            "content": "An image is a visual representation made of pixels.",
        },
        {
            "page": 14,
            "section": "",
            "content": "Digital image processing is the use of computer algorithms to analyze digital images.",
        },
    ])
    query = "Define an image and image processing."
    media_kind = requested_media_kind(query)

    results = RAG(database).search(
        query,
        owner_id="student",
        document_ids=[str(document_id)],
        kinds={media_kind} if media_kind else None,
    )

    assert results
    retrieved_text = " ".join(result["content"] for result in results)
    assert "An image is a visual representation" in retrieved_text
    assert "Digital image processing is the use" in retrieved_text


def test_rag_recalculates_bm25_statistics_for_selected_documents(tmp_path):
    database = Database(str(Path(tmp_path) / "selected-document.db"))
    selected_id = database.create_document(
        "selected.txt", ".txt", owner_id="student",
    )
    database.insert_chunks(selected_id, [{
        "page": 1, "section": "", "content": "Shared retrieval term.",
    }])
    other_id = database.create_document(
        "other.txt", ".txt", owner_id="student",
    )
    database.insert_chunks(other_id, [
        {"page": page, "section": "", "content": "Shared retrieval term."}
        for page in range(1, 8)
    ])

    results = RAG(database).search(
        "retrieval", owner_id="student", document_ids=[str(selected_id)],
    )

    assert len(results) == 1
    assert str(results[0]["document_id"]) == str(selected_id)
    assert results[0]["score"] > 0

def test_rag_include_all_samples_across_long_documents(tmp_path):
    database = Database(str(Path(tmp_path) / "sampled.db"))
    document_id = database.create_document("long.txt", ".txt", owner_id="student")
    database.insert_chunks(document_id, [
        {"page": page, "section": "", "content": f"Unique lesson section {page}."}
        for page in range(1, 8)
    ])

    results = RAG(database).search(
        "summary", include_all=True, limit=3, owner_id="student",
    )

    assert [item["page"] for item in results] == [1, 4, 7]

def test_rag_reuses_cached_chunk_terms(monkeypatch):
    import api.app.rag as rag_module

    with tempfile.TemporaryDirectory() as d:
        db = Database(str(Path(d) / "cached.db"))
        did = db.create_document("notes.txt", ".txt")
        db.insert_chunks(did, [
            {"page": 1, "section": "", "content": "Overfitting memorizes training data."},
            {"page": 2, "section": "", "content": "Gradient descent updates parameters."},
        ])
        original_tokenize = rag_module.tokenize
        tokenized = []

        def count_tokenize(text):
            tokenized.append(text)
            return original_tokenize(text)

        monkeypatch.setattr(rag_module, "tokenize", count_tokenize)
        rag = RAG(db, 2)
        first = rag.search("overfitting")
        second = rag.search("gradient")

        assert first[0]["page"] == 1
        assert second[0]["page"] == 2
        assert len(tokenized) == 4

def test_rag_fallback_answers_with_relevant_sentences_only():
    with tempfile.TemporaryDirectory() as d:
        db = Database(str(Path(d) / "focused.db"))
        did = db.create_document("notes.txt", ".txt")
        db.insert_chunks(did, [{
            "page": 1,
            "section": "",
            "content": "Overfitting means memorizing training data. "
                       "Gradient descent updates parameters. "
                       "Regularization can reduce overfitting."
        }])
        rag = RAG(db, 2)
        answer = rag.fallback("What is overfitting?", rag.search("What is overfitting?"), "English")
        assert "Overfitting means memorizing training data." in answer
        assert "Gradient descent updates parameters." not in answer

def test_rag_fallback_shows_retrieved_passages_without_exact_query_overlap():
    rag = RAG(object())
    answer = rag.fallback(
        "How do leaves create sugar?",
        [{
            "document": "biology.txt",
            "page": 2,
            "score": 0.8,
            "content": "Photosynthesis converts light energy into chemical energy.",
        }],
        "English",
    )

    assert "Photosynthesis converts light energy" in answer
    assert "could not find sufficiently relevant information" not in answer

def test_llm_synthesizes_instead_of_copying_document_chunks():
    assert "answer it directly in your own words" in SYSTEM
    assert "returning whole chunks" in SYSTEM
    assert "proofread the complete answer" in SYSTEM

def test_llm_expands_search_query_with_chat_model(monkeypatch):
    from types import SimpleNamespace
    from api.app.llm import LLM

    calls = []

    class FakeCompletions:
        def create(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(choices=[
                SimpleNamespace(message=SimpleNamespace(content="photosynthesis sunlight glucose"))
            ])

    llm = object.__new__(LLM)
    llm.client = SimpleNamespace(
        chat=SimpleNamespace(completions=FakeCompletions())
    )

    assert llm.expand_search_query("How do leaves make energy?") == \
        "photosynthesis sunlight glucose"
    assert calls[0]["temperature"] == 0
    assert calls[0]["max_completion_tokens"] == 120

def test_query_routing():
    assert classify_query("Hi") == "conversation"
    assert classify_query("How are you?") == "conversation"
    assert classify_query("నమస్కారం") == "conversation"
    assert classify_query("What is photosynthesis?") == "general"
    assert classify_query("What is max pooling?") == "general"
    assert classify_query("What does average pooling compute?") == "general"
    assert classify_query("What is mean squared error?") == "general"
    assert classify_query("What is the mean of 2 and 4?") == "calculator"
    assert classify_query("Count the rows in this table") == "data"
    assert classify_query("Explain this in detail") == "explanation"
    assert classify_query("What does the document say about overfitting?") == "document"
    assert classify_query("Calculate (437/512)*100") == "calculator"
    assert classify_query("What are the column names in results.csv?") == "data"
    assert classify_query("Describe the dataset") == "data"
    assert classify_query("average of original_bytes") == "data"


def test_media_filter_only_applies_to_references_to_uploaded_media():
    assert requested_media_kind("What is an image and image processing?") is None
    assert requested_media_kind("What is video processing?") is None
    assert requested_media_kind("What does this image show?") == "image"
    assert requested_media_kind("What is happening in the uploaded video?") == "video"


def test_document_summary_retrieves_indexed_chunks_without_keyword_overlap():
    assert requests_document_summary("Can you summarize the document?")
    with tempfile.TemporaryDirectory() as d:
        db = Database(str(Path(d) / "summary.db"))
        did = db.create_document("notes.txt", ".txt")
        db.insert_chunks(did, [{"page": 1, "section": "", "content": "Gradient descent updates model parameters."}])
        results = RAG(db).search("Can you summarize the document?", include_all=True)
        assert len(results) == 1
        assert "Gradient descent" in results[0]["content"]

def test_follow_up_uses_previous_topic_for_retrieval():
    history = [{"role": "user", "content": "What is overfitting?"}]
    assert classify_query("Explain it more", True) == "explanation"
    assert retrieval_query("Explain it more", history, "explanation") == \
        "What is overfitting?\nExplain it more"
    assert classify_query("Why is it important?", True) == "explanation"
    assert retrieval_query("Why is it important?", history, "explanation") == \
        "What is overfitting?\nWhy is it important?"

def test_missing_document_information_remains_unavailable():
    with tempfile.TemporaryDirectory() as d:
        db = Database(str(Path(d) / "empty.db"))
        answer = RAG(db).fallback("What is absent?", [], "English")
        assert "could not find sufficiently relevant information" in answer

def test_calculator_request_uses_safe_calculator():
    expression = calculator_expression("Calculate (437/512)*100")
    assert round(float(execute_tool("calculate", {"expression": expression})), 2) == 85.35

def test_database_conversation_history():
    with tempfile.TemporaryDirectory() as d:
        db = Database(str(Path(d) / "history.db"))
        db.add_message("c1", "user", "What is overfitting?")
        db.add_message("c1", "assistant", "It is memorization of training data.")
        assert db.get_messages("c1") == [
            {"role": "user", "content": "What is overfitting?"},
            {"role": "assistant", "content": "It is memorization of training data."},
        ]


def test_local_data_fallback_reads_csv_columns_without_groq():
    with tempfile.TemporaryDirectory() as d:
        db = Database(str(Path(d) / "csv.db"))
        doc_id = db.create_document("results.csv", ".csv", "document", b"Name,Age,City\nAlice,30,Paris\nBob,25,London\n")
        answer = _local_data_fallback("List all column names from results.csv file", db, "English")
        assert doc_id is not None
        assert "Name" in answer and "Age" in answer and "City" in answer


def test_local_data_fallback_calculates_average_for_named_csv_column_without_groq():
    with tempfile.TemporaryDirectory() as d:
        db = Database(str(Path(d) / "csv_average.db"))
        db.create_document("result.csv", ".csv", "document", b"original_bytes\n10\n20\n30\n")
        answer = _local_data_fallback("can u calculate the average of the original bytes column from the result.csv", db, "English")
        assert "20" in answer or "20.0" in answer


def test_data_analysis_supports_basic_pandas_operations():
    csv_bytes = b"team,score,minutes\nA,10,30\nA,15,40\nB,5,20\n"

    assert analyze_csv(csv_bytes, "columns") == ["team", "score", "minutes"]
    assert analyze_csv(csv_bytes, "mean", {"column": "score"}) == 10.0
    assert analyze_csv(csv_bytes, "median", {"column": "score"}) == 10.0
    assert analyze_csv(csv_bytes, "sum", {"column": "score"}) == 30.0
    assert analyze_csv(csv_bytes, "group_agg", {"by": "team", "column": "score", "agg": "mean"}) == [
        {"team": "A", "score": 12.5},
        {"team": "B", "score": 5.0},
    ]
    assert analyze_csv(csv_bytes, "sort", {"column": "score", "ascending": False})[0]["score"] == 15
