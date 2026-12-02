import io
import logging
import os
import re
import secrets
import smtplib
import sqlite3
import tempfile
import time
import uuid
from pathlib import Path
from typing import Literal, Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

try:  # pymongo is optional (SQLite mode); distinct dummy classes keep the handlers safe
    from pymongo.errors import ConfigurationError, DuplicateKeyError, PyMongoError, ServerSelectionTimeoutError
except ImportError:
    class PyMongoError(Exception):
        pass

    class ConfigurationError(PyMongoError):
        pass

    class DuplicateKeyError(PyMongoError):
        pass

    class ServerSelectionTimeoutError(PyMongoError):
        pass

from api.app.config import settings
from api.app.db import Database, MongoDatabase
from api.app.auth import (
    OTP_COOLDOWN_SECONDS,
    OTP_MAX_ATTEMPTS,
    OTP_SECONDS,
    create_session,
    ensure_auth_configured,
    hash_password,
    make_otp_hash,
    normalize_name,
    read_session,
    require_user,
    send_password_reset_email,
    verify_password,
)
from api.app.language import detect_script
from api.app.rag import RAG
from api.app.routing import calculator_expression, classify_query, retrieval_query, requests_document_summary, requested_media_kind
from api.app.tools import execute_tool, TOOL_SCHEMAS
from api.app.llm import LLM

logger = logging.getLogger(__name__)
MIN_RETRIEVAL_SCORE = 0.25
SUMMARY_CHUNKS = 12          # a 5-chunk sample is too thin to summarise a whole document
MAX_WEAK_TOPIC_CHUNKS = 24   # leaves room for broad coverage in practice exams
NO_RETRIEVAL_ROUTES = {"conversation", "calculator", "data"}
DOCUMENT_SUFFIXES = {".pdf", ".docx", ".txt", ".md", ".csv"}
VIDEO_SUFFIXES = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v"}
GREETING = "Hello! I can help you study, explain concepts, and work with your uploaded notes."

app = FastAPI(title="StudyRAG API", version="1.0")

_cors_origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
if _cors_origins:  # explicit allow-list: cookies may be sent
    app.add_middleware(
        CORSMiddleware, allow_origins=_cors_origins, allow_credentials=True,
        allow_methods=["*"], allow_headers=["*"],
    )
else:  # same-origin deployment: keep the previous permissive, credential-less behaviour
    app.add_middleware(
        CORSMiddleware, allow_origins=["*"], allow_credentials=False,
        allow_methods=["*"], allow_headers=["*"],
    )


def _safe_mongodb_error(exc):
    message = str(exc)
    return message.replace(settings.mongodb_uri, "<redacted-mongodb-uri>") if settings.mongodb_uri else message


@app.exception_handler(PyMongoError)
async def mongodb_error_handler(request, exc):
    error_type = type(exc).__name__
    if isinstance(exc, ServerSelectionTimeoutError):
        category = "server selection timeout; check Atlas Network Access, DNS, and TLS"
    elif isinstance(exc, ConfigurationError):
        category = "configuration error; check MONGODB_URI and database credentials"
    else:
        category = "database operation failure"
    logger.error("MongoDB %s (%s): %s", category, error_type, _safe_mongodb_error(exc))
    return JSONResponse(
        status_code=503,
        content={
            "detail": (
                "MongoDB is unavailable. Check MONGODB_URI, MongoDB Atlas Network Access, "
                "and the local network/TLS connection."
            )
        },
    )


@app.exception_handler(sqlite3.Error)
async def sqlite_error_handler(request, exc):
    logger.error("SQLite error (%s): %s", type(exc).__name__, exc)
    return JSONResponse(status_code=503, content={"detail": "The database is temporarily unavailable."})


db = MongoDatabase(settings.mongodb_uri, settings.mongodb_database) if settings.mongodb_uri else Database(settings.database_path)
rag = RAG(db, settings.top_k)
llm = LLM()


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=12000)
    conversation_id: Optional[str] = Field(default=None, max_length=100)
    language: Optional[str] = None

class TranslationRequest(BaseModel):
    text: str = Field(min_length=1, max_length=12000)
    language: str = Field(min_length=2, max_length=40)

class RenameRequest(BaseModel):
    name: str = Field(min_length=1, max_length=160)

class CredentialsRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)

class RegisterRequest(CredentialsRequest):
    name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=10, max_length=128)

class PasswordResetRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(min_length=3, max_length=254)

class ResetPasswordRequest(PasswordResetRequest):
    otp: str = Field(pattern=r"^\d{6}$")
    new_password: str = Field(min_length=10, max_length=128)

class ChatContextRequest(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=100)
    message: str = Field(min_length=1, max_length=12000)
    language: Optional[str] = None

class ChatSource(BaseModel):
    chunk_id: str
    document_id: str
    document: str
    page: int
    score: float

class PersistChatMessagesRequest(BaseModel):
    user_message: str = Field(min_length=1, max_length=12000)
    assistant_message: str = Field(min_length=1, max_length=24000)
    sources: list[ChatSource] = Field(default_factory=list)

class ExamContextRequest(BaseModel):
    document_ids: list[str] = Field(min_length=1, max_length=10)
    weak_topics: list[str] = Field(default_factory=list, max_length=20)

class ExamSource(BaseModel):
    chunk_id: str
    document_id: str
    document: str
    page: int
    score: float

class ExamQuestion(BaseModel):
    topic: str = Field(min_length=1, max_length=120)
    prompt: str = Field(min_length=1, max_length=2000)
    options: list[str] = Field(min_length=4, max_length=4)
    correctIndex: int = Field(ge=0, le=3)
    explanation: str = Field(min_length=1, max_length=3000)
    source: ExamSource

class SaveExamRequest(BaseModel):
    id: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=160)
    document_ids: list[str] = Field(min_length=1, max_length=10)
    questions: list[ExamQuestion] = Field(min_length=5, max_length=500)

class ExamAnswerRequest(BaseModel):
    question_index: int = Field(ge=0, le=499)
    selected_index: int = Field(ge=0, le=3)
    confidence: Literal["guess", "unsure", "sure"]

class KnowledgeGapRequest(BaseModel):
    topic: str = Field(min_length=1, max_length=160)
    question: str = Field(min_length=1, max_length=12000)
    answer: str = Field(min_length=1, max_length=24000)
    sources: list[ChatSource] = Field(default_factory=list, max_length=20)


# --------------------------------------------------------------------- helpers
def _normalized_email(value):
    email = value.strip().lower()
    if not re.fullmatch(r"[^@\s]{1,64}@[^@\s]{1,253}\.[^@\s]{2,63}", email):
        raise HTTPException(422, "Enter a valid email address.")
    return email


def _validated_name(value):
    name = " ".join(value.split())
    if not name or len(name) > 120:
        raise HTTPException(422, "Enter your name.")
    return name


def _cookie_secure():
    return bool(os.getenv("VERCEL")) or os.getenv("COOKIE_SECURE", "").lower() in {"1", "true", "yes"}


def _set_session_cookie(response, user):
    response.set_cookie(
        "studyrag_session", create_session(user),
        max_age=7 * 24 * 60 * 60, httponly=True, secure=_cookie_secure(),
        samesite="lax", path="/",
    )


def _safe_filename(name, default):
    name = str(name or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()[:255]
    return name or default


def _read_upload(file: UploadFile):
    """Read at most the allowed size (the old code read the whole body first)."""
    data = file.file.read(settings.max_upload_bytes + 1)
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(413, f"File exceeds {settings.max_upload_mb} MB")
    if not data:
        raise HTTPException(400, "The uploaded file is empty.")
    return data


def _discard_document(document_id, owner_id):
    """Best-effort cleanup so a failed upload never leaves an orphaned document."""
    try:
        db.delete_document(document_id, owner_id=owner_id)
    except Exception:
        logger.exception("Could not clean up partially created document %s", document_id)


def _source_payload(item):
    return {
        "chunk_id": str(item["chunk_id"]),
        "document_id": str(item["document_id"]),
        "document": item["document"],
        "page": item["page"],
        "score": round(float(item["score"]), 4),
    }


def _is_csv(document):
    return (document.get("file_type") or "").lower() == ".csv" or str(document.get("filename") or "").lower().endswith(".csv")


# ------------------------------------------------------------------------ auth
@app.post("/api/auth/register")
def register(req: RegisterRequest, response: Response):
    ensure_auth_configured()
    name = _validated_name(req.name)
    email = _normalized_email(req.email)
    try:
        user = db.create_user(
            secrets.token_urlsafe(24), name, normalize_name(name), email, hash_password(req.password)
        )
    except (sqlite3.IntegrityError, DuplicateKeyError):
        raise HTTPException(409, "An account with this email already exists.")
    _set_session_cookie(response, user)
    return {"id": user["id"], "name": user["name"], "email": user["email"]}


@app.post("/api/auth/login")
def login(req: CredentialsRequest, response: Response):
    ensure_auth_configured()
    email = _normalized_email(req.email)
    user = db.get_user_by_email(email)
    if not user or not verify_password(req.password, user["password_hash"]):
        raise HTTPException(401, "Email or password is incorrect.")
    _set_session_cookie(response, user)
    return {"id": user["id"], "name": user["name"], "email": user["email"]}


@app.post("/api/auth/logout")
def logout(response: Response, user=Depends(require_user)):
    db.invalidate_user_sessions(user["id"])
    response.delete_cookie("studyrag_session", path="/", httponly=True, samesite="lax",
                           secure=_cookie_secure())
    return {"ok": True}


@app.get("/api/auth/me")
def current_user(user=Depends(require_user)):
    return {"id": user["id"], "name": user["name"], "email": user["email"]}


@app.post("/api/auth/forgot-password")
def forgot_password(req: PasswordResetRequest):
    name = _validated_name(req.name)
    email = _normalized_email(req.email)
    otp = "{:06d}".format(secrets.randbelow(1_000_000))
    now = int(time.time())
    saved = db.save_password_reset(
        email, normalize_name(name), make_otp_hash(email, otp), now + OTP_SECONDS,
        now, OTP_COOLDOWN_SECONDS,
    )
    if saved:
        try:
            send_password_reset_email(email, otp)
        except (OSError, RuntimeError, smtplib.SMTPException) as exc:
            db.clear_password_reset(email)
            logger.exception("Password reset email delivery failed")
            raise HTTPException(503, "Password reset email could not be sent. Check the SMTP configuration.") from exc
    return {"message": "If those details match an account, a verification code has been emailed."}


@app.post("/api/auth/reset-password")
def reset_password(req: ResetPasswordRequest):
    name = _validated_name(req.name)
    email = _normalized_email(req.email)
    changed = db.consume_password_reset(
        email, normalize_name(name), make_otp_hash(email, req.otp),
        hash_password(req.new_password), int(time.time()), OTP_MAX_ATTEMPTS,
    )
    if not changed:
        raise HTTPException(400, "The verification code or account details are invalid or expired.")
    return {"message": "Password changed. Please sign in with your new password."}


# ----------------------------------------------------------------------- exams
def _owned_exam_documents(user, document_ids):
    owned = {str(document["id"]): document for document in db.list_documents(owner_id=user["id"])}
    if any(document_id not in owned for document_id in document_ids):
        raise HTTPException(404, "One or more selected documents were not found.")
    if any(owned[i]["kind"] != "document" or _is_csv(owned[i]) for i in document_ids):
        raise HTTPException(422, "Practice exams require indexed text documents, not CSV or media files.")
    return owned


@app.post("/api/exams/context")
def exam_context(req: ExamContextRequest, user=Depends(require_user)):
    owned = _owned_exam_documents(user, req.document_ids)
    if not any(owned[document_id]["chunks"] for document_id in req.document_ids):
        raise HTTPException(422, "The selected documents do not contain indexed study text.")

    retrieved, seen = [], set()
    # Weak topics first, but capped so the whole document is still covered.
    for topic in req.weak_topics:
        for chunk in rag.search(topic, owner_id=user["id"], document_ids=req.document_ids, limit=3):
            if chunk["chunk_id"] not in seen and len(retrieved) < MAX_WEAK_TOPIC_CHUNKS:
                retrieved.append(chunk)
                seen.add(chunk["chunk_id"])
    for chunk in rag.search(
        "key concepts definitions processes and examples",
        include_all=True, owner_id=user["id"], document_ids=req.document_ids, limit=40,
    ):
        if chunk["chunk_id"] not in seen and len(retrieved) < 40:
            retrieved.append(chunk)
            seen.add(chunk["chunk_id"])
    if not retrieved:
        raise HTTPException(422, "No retrievable text was found in the selected documents.")
    return {"chunks": [{**_source_payload(chunk), "content": chunk["content"][:3500]} for chunk in retrieved]}


@app.post("/api/exams")
def save_exam(req: SaveExamRequest, user=Depends(require_user)):
    _owned_exam_documents(user, req.document_ids)
    available_sources = rag.sources(owner_id=user["id"], document_ids=req.document_ids)
    questions = [question.model_dump() for question in req.questions]
    for question in questions:
        source = question["source"]
        source_key = (source["chunk_id"], source["document_id"], source["document"], source["page"])
        if source["document_id"] not in req.document_ids or source_key not in available_sources:
            raise HTTPException(422, "An exam question referenced a source outside the selected documents.")
    try:
        return db.save_exam(req.id, user["id"], req.title, req.document_ids, questions)
    except (sqlite3.IntegrityError, DuplicateKeyError):
        raise HTTPException(409, "An exam with this id already exists.")


@app.get("/api/exams")
def list_exams(user=Depends(require_user)):
    return db.list_exams(user["id"])


@app.post("/api/exams/{exam_id}/answers")
def submit_exam_answer(exam_id: str, req: ExamAnswerRequest, user=Depends(require_user)):
    result = db.record_exam_answer(
        exam_id, user["id"], req.question_index, req.selected_index, req.confidence,
    )
    if result is None:
        raise HTTPException(404, "Exam question not found.")
    topic = next((item for item in db.topic_mastery(user["id"]) if item["topic"].casefold() == result["topic"].casefold()), None)
    return {**result, "mastery": topic}


@app.get("/api/gaps")
def get_knowledge_gaps(user=Depends(require_user)):
    return {"topics": db.topic_mastery(user["id"]), "gaps": db.list_knowledge_gaps(user["id"])}


@app.post("/api/gaps")
def add_knowledge_gap(req: KnowledgeGapRequest, user=Depends(require_user)):
    question = req.question.strip()
    topic = req.topic.strip()
    if not question or not topic:
        raise HTTPException(422, "A question and topic are required.")
    gap_id = str(uuid.uuid4())
    db.add_knowledge_gap(
        gap_id, user["id"], topic, question, req.answer.strip(),
        [source.model_dump() for source in req.sources],
    )
    return {"id": gap_id, "ok": True}


# ------------------------------------------------------------------- CSV / data
_COLUMN_WORDS = ("column names", "column", "columns", "header", "headers", "field", "fields", "name", "names")
_STAT_WORDS = ("average", "avg", "mean", "sum", "total", "count", "describe", "distribution", "unique")


def _has_word(text, words):
    # Word boundaries matter: "sum" used to match "summary", "mean" matched "meaning".
    return any(re.search(rf"\b{re.escape(word)}\b", text) for word in words)


def _local_data_fallback(question: str, database, language: str, owner_id=None):
    import pandas as pd  # lazy: pandas adds ~1s to every cold start

    text = (question or "").lower()

    def normalized(value):
        return "".join(character for character in str(value).lower() if character.isalnum())

    csv_docs = [doc for doc in database.list_documents(owner_id=owner_id) if _is_csv(doc)]
    if not csv_docs:
        return "I could not find any uploaded CSV file to inspect directly."

    target = csv_docs[0]  # newest upload by default
    for doc in csv_docs:
        filename = str(doc.get("filename") or "").lower()
        stem = Path(filename).stem
        if (filename and filename in text) or (stem and stem in text):
            target = doc
            break

    payload = database.document_bytes(target["id"], owner_id=owner_id)
    if not payload:
        return "The CSV file is present, but its contents are not available for inspection."
    try:
        frame = pd.read_csv(io.BytesIO(payload), encoding_errors="replace")
    except Exception:
        return "I could not parse the uploaded CSV file."

    columns = list(frame.columns)
    if not columns:
        return "I inspected the CSV, but it does not contain any columns."

    def find_column():
        normalized_text = normalized(text)
        matches = [c for c in columns if normalized(c) and normalized(c) in normalized_text]
        if matches:
            return max(matches, key=lambda c: len(normalized(c)))  # most specific name wins
        numeric = [c for c in columns if pd.api.types.is_numeric_dtype(frame[c])]
        return numeric[0] if len(numeric) == 1 else None

    if _has_word(text, _COLUMN_WORDS) and not _has_word(text, _STAT_WORDS):
        return "I inspected the uploaded CSV and the columns are: " + ", ".join(map(str, columns))

    if _has_word(text, ("average", "avg", "mean")):
        match = find_column()
        if match is None:
            return "I inspected the CSV, but I could not find a numeric column to average."
        values = pd.to_numeric(frame[match], errors="coerce").dropna()
        if values.empty:
            return f"The {match} column does not contain numeric values that can be averaged."
        return f"The average of the {match} column is {float(values.mean()):.6g}."

    if _has_word(text, ("sum", "total")):
        match = find_column()
        if match is None:
            return "I inspected the CSV, but I could not find a numeric column to sum."
        total = pd.to_numeric(frame[match], errors="coerce").sum()
        return f"The total of the {match} column is {float(total):.6g}."

    if _has_word(text, ("rows", "records", "entries")) and _has_word(text, ("how", "many", "number", "count")):
        return f"The uploaded CSV has {len(frame)} rows."

    return (
        f"I inspected the uploaded CSV and found {len(frame)} rows with the following columns: "
        f"{', '.join(map(str, columns))}."
    )


# ---------------------------------------------------------------------- system
@app.get("/api/health")
def health(user=Depends(require_user)):
    if os.getenv("VERCEL") and not settings.mongodb_uri:
        return JSONResponse(
            status_code=503,
            content={"ok": False, "detail": "MONGODB_URI is not configured for the Vercel deployment."},
        )
    db.ping()
    return {"ok": True, "groq_configured": llm.enabled,
            "database": "mongodb" if settings.mongodb_uri else "sqlite",
            "documents": db.document_count(owner_id=user["id"]),
            "chunks": db.chunk_count(owner_id=user["id"])}


@app.post("/api/translate")
def translate(req: TranslationRequest, user=Depends(require_user)):
    if not llm.enabled:
        raise HTTPException(503, "Translation requires a configured language model")
    try:
        return {"text": llm.translate(req.text, req.language)}
    except Exception as exc:
        logger.exception("Translation request failed")
        raise HTTPException(502, "Translation failed") from exc


# ------------------------------------------------------------------- documents
@app.get("/api/documents")
def documents(user=Depends(require_user)):
    return db.list_documents(owner_id=user["id"])


@app.get("/api/library")
def library(user=Depends(require_user)):
    return db.list_documents(owner_id=user["id"])


@app.patch("/api/library/{document_id}")
def rename_library_item(document_id: str, req: RenameRequest, user=Depends(require_user)):
    name = req.name.strip()
    # Database errors now propagate (503) instead of being disguised as "not found".
    if not name or not db.rename_document(document_id, name, owner_id=user["id"]):
        raise HTTPException(404, "Library item not found")
    rag.invalidate(user["id"])
    return {"ok": True}


@app.delete("/api/library/{document_id}")
def delete_library_item(document_id: str, user=Depends(require_user)):
    if not db.delete_document(document_id, owner_id=user["id"]):
        raise HTTPException(404, "Library item not found")
    rag.invalidate(user["id"])
    return {"ok": True}


@app.get("/api/chats")
def chats(user=Depends(require_user)):
    return db.list_conversations(owner_id=user["id"])


@app.get("/api/chats/{conversation_id}")
def chat_history(conversation_id: str, user=Depends(require_user)):
    if not db.conversation_exists(conversation_id, user["id"]):
        raise HTTPException(404, "Chat not found")
    return {
        "id": conversation_id,
        "messages": db.get_messages(
            conversation_id, limit=1000, owner_id=user["id"], include_sources=True
        ),
    }


@app.get("/api/chats/{conversation_id}/documents")
def chat_documents(conversation_id: str, user=Depends(require_user)):
    if not db.conversation_exists(conversation_id, user["id"]):
        raise HTTPException(404, "Chat not found")
    return db.list_conversation_documents(conversation_id, user["id"])


@app.post("/api/chat/context")
def chat_context(req: ChatContextRequest, user=Depends(require_user)):
    if not db.ensure_conversation(req.conversation_id, user["id"]):
        raise HTTPException(404, "Chat not found")
    history = db.get_messages(req.conversation_id, owner_id=user["id"])
    route = classify_query(req.message, bool(history))
    linked_documents = db.list_conversation_documents(req.conversation_id, user["id"])
    document_ids = [str(document["id"]) for document in linked_documents] or None
    media_kind = requested_media_kind(req.message)
    summary = requests_document_summary(req.message)
    search_query = retrieval_query(req.message, history, route)
    fallback_query = search_query
    kinds = {media_kind} if media_kind else None
    results = [] if route in NO_RETRIEVAL_ROUTES else rag.search(
        search_query, include_all=summary, limit=SUMMARY_CHUNKS if summary else None,
        kinds=kinds, owner_id=user["id"], document_ids=document_ids,
    )
    best_score = max((float(item["score"]) for item in results), default=0.0)
    if (
        (not results or best_score < MIN_RETRIEVAL_SCORE)
        and route not in NO_RETRIEVAL_ROUTES
        and llm.enabled
        and (linked_documents or db.document_count(owner_id=user["id"]))
    ):
        try:
            expanded_query = llm.expand_search_query(search_query)
        except Exception:
            # Query expansion is an enhancement: keep the lexical results instead of failing the chat.
            logger.exception("Document search-query expansion failed")
            expanded_query = None
        if expanded_query:
            combined_query = f"{search_query}\n{expanded_query}"
            expanded_results = rag.search(
                combined_query, kinds=kinds, owner_id=user["id"], document_ids=document_ids,
            )
            expanded_best = max((float(item["score"]) for item in expanded_results), default=0.0)
            if expanded_results and expanded_best > best_score:
                fallback_query = combined_query
                results = expanded_results
    language = req.language or detect_script(req.message)
    return {
        "results": [{**_source_payload(item), "content": item["content"]} for item in results],
        "history": history,
        "route": route,
        "fallback_answer": rag.fallback(fallback_query, results, language, summary=summary),
    }


@app.post("/api/chats/{conversation_id}/messages")
def persist_chat_messages(
    conversation_id: str,
    req: PersistChatMessagesRequest,
    user=Depends(require_user),
):
    if not db.conversation_exists(conversation_id, user["id"]):
        raise HTTPException(404, "Chat not found")
    sources = [source.model_dump() for source in req.sources]
    saved_user = db.add_message(
        conversation_id, "user", req.user_message, owner_id=user["id"]
    )
    saved_assistant = db.add_message(
        conversation_id, "assistant", req.assistant_message,
        owner_id=user["id"], sources=sources,
    )
    if not saved_user or not saved_assistant:
        raise HTTPException(404, "Chat not found")
    return {"ok": True}


@app.patch("/api/chats/{conversation_id}")
def rename_chat(conversation_id: str, req: RenameRequest, user=Depends(require_user)):
    name = req.name.strip()
    if not name or not db.rename_conversation(conversation_id, name, owner_id=user["id"]):
        raise HTTPException(404, "Chat not found")
    return {"ok": True}


@app.delete("/api/chats/{conversation_id}")
def delete_chat(conversation_id: str, user=Depends(require_user)):
    if not db.delete_conversation(conversation_id, owner_id=user["id"]):
        raise HTTPException(404, "Chat not found")
    # Deleting a chat does not change any chunk, so the search index is left alone
    # (it used to be rebuilt for every user on each chat deletion).
    return {"ok": True}


# Upload endpoints are plain `def`: FastAPI runs them in a worker thread. They used
# to be `async def` yet did blocking PDF parsing and database I/O, freezing the
# whole event loop (every other request) for the duration of an upload.
@app.post("/api/documents")
def upload_document(
    file: UploadFile = File(...),
    conversation_id: Optional[str] = Form(None, max_length=100),
    user=Depends(require_user),
):
    from api.app.documents import extract_document

    filename = _safe_filename(file.filename, "document")
    suffix = Path(filename).suffix.lower()
    if suffix not in DOCUMENT_SUFFIXES:
        raise HTTPException(400, "Supported files: PDF, DOCX, TXT, MD, CSV")
    data = _read_upload(file)
    doc_id = None
    try:
        if conversation_id and not db.ensure_conversation(conversation_id, user["id"]):
            raise HTTPException(404, "Chat not found")
        if suffix == ".csv":
            import pandas as pd
            try:
                pd.read_csv(io.BytesIO(data), nrows=5, encoding_errors="replace")
            except Exception as exc:
                raise ValueError("The CSV file could not be parsed.") from exc
            chunks = [{"page": 0, "section": "Data file", "content": "CSV data file available for local analysis."}]
        else:
            chunks = extract_document(data, suffix, filename)
        if not chunks:
            raise ValueError("No readable text found")
        doc_id = db.create_document(filename, suffix, "document", data, owner_id=user["id"])
        db.insert_chunks(doc_id, chunks)
        if conversation_id and not db.link_document_to_conversation(
            conversation_id, doc_id, user["id"]
        ):
            raise HTTPException(404, "Chat not found")
        rag.invalidate(user["id"])
        return {"ok": True, "document_id": doc_id, "chunks": len(chunks)}
    except Exception as exc:
        if doc_id is not None:
            _discard_document(doc_id, user["id"])
        if isinstance(exc, (HTTPException, PyMongoError, sqlite3.Error)):
            raise
        if isinstance(exc, ValueError):
            raise HTTPException(422, str(exc)) from exc
        logger.exception("Document processing failed")
        raise HTTPException(422, "Could not read this file. It may be corrupted or unsupported.") from exc


@app.post("/api/chat")
def chat(req: ChatRequest, user=Depends(require_user)):
    lang = req.language or detect_script(req.message)
    if req.conversation_id and not db.ensure_conversation(req.conversation_id, user["id"]):
        raise HTTPException(404, "Chat not found")
    history = db.get_messages(req.conversation_id, owner_id=user["id"]) if req.conversation_id else []
    route = classify_query(req.message, bool(history))
    media_kind = requested_media_kind(req.message)
    summary = requests_document_summary(req.message)
    linked_documents = db.list_conversation_documents(req.conversation_id, user["id"]) if req.conversation_id else []
    scoped_document_ids = [str(document["id"]) for document in linked_documents] or None
    search_query = retrieval_query(req.message, history, route)
    results = [] if route in NO_RETRIEVAL_ROUTES else rag.search(
        search_query,
        include_all=summary, limit=SUMMARY_CHUNKS if summary else None,
        kinds={media_kind} if media_kind else None,
        owner_id=user["id"],
        document_ids=scoped_document_ids,
    )
    calls = []
    if llm.enabled:
        try:
            data_files = [
                str(doc.get("filename")) for doc in db.list_documents(owner_id=user["id"]) if _is_csv(doc)
            ]
            answer, calls = llm.answer(
                req.message, lang, results,
                lambda name, args: execute_tool(name, args, db, owner_id=user["id"]), TOOL_SCHEMAS,
                history=history, route=route, data_files=data_files,
            )
            mode = "groq+local-rag"
        except Exception:
            logger.exception(
                "LLM answer failed; using local fallback "
                "(route=%s, history_messages=%d, retrieved_chunks=%d)",
                route, len(history), len(results),
            )
            if route == "conversation":
                answer = GREETING
            elif route == "calculator":
                answer = "I could not complete the calculation safely."
            elif route == "data":
                answer = _local_data_fallback(req.message, db, lang, owner_id=user["id"])
            else:
                answer = rag.fallback(search_query, results, lang, summary=summary)
            calls = []
            mode = "local-rag-fallback"
    else:
        if route == "calculator":
            answer = "Calculator requests require a configured language model."
        elif route == "conversation":
            answer = GREETING
        elif route == "data":
            answer = _local_data_fallback(req.message, db, lang, owner_id=user["id"])
        else:
            answer = rag.fallback(search_query, results, lang, summary=summary)
        mode = "local-rag"
    sources = [_source_payload(x) for x in results]
    if req.conversation_id:
        db.add_message(req.conversation_id, "user", req.message, owner_id=user["id"])
        db.add_message(
            req.conversation_id, "assistant", answer, owner_id=user["id"], sources=sources,
        )
    return {"answer": answer, "language": lang, "mode": mode, "tool_calls": calls, "sources": sources}


@app.post("/api/analyze-image")
def analyze_image(
    file: UploadFile = File(...),
    conversation_id: Optional[str] = Form(None, max_length=100),
    user=Depends(require_user),
):
    from api.app.images import analyze_image_bytes

    if file.content_type and not file.content_type.lower().startswith("image/"):
        raise HTTPException(400, "Please upload an image file.")
    filename = _safe_filename(file.filename, "image")
    data = _read_upload(file)
    doc_id = None
    try:
        if conversation_id and not db.ensure_conversation(conversation_id, user["id"]):
            raise HTTPException(404, "Chat not found")
        analysis = analyze_image_bytes(data)
        description = None
        vision_error = None
        if llm.enabled:
            try:
                description = llm.describe_image(data, file.content_type or "image/jpeg")
            except Exception as exc:
                vision_error = type(exc).__name__
                logger.exception("Image description request failed")
        file_type = ".image" if description else (Path(filename).suffix.lower() or ".image")
        doc_id = db.create_document(filename, file_type, "image", data, owner_id=user["id"])
        if description:
            db.insert_chunks(doc_id, [{
                "page": 0, "section": "Image description", "content": description,
            }])
        if conversation_id and not db.link_document_to_conversation(
            conversation_id, doc_id, user["id"]
        ):
            raise HTTPException(404, "Chat not found")
        if description:
            rag.invalidate(user["id"])
        analysis["description"] = description
        analysis["indexed"] = bool(description)
        analysis["vision_error"] = vision_error
        analysis["note"] = (
            "The image description was generated and added to the knowledge base."
            if description else
            "Image description is unavailable. Check GROQ_VISION_MODEL and the Groq model access; "
            "deterministic pixel analysis is still available."
        )
        analysis["document_id"] = doc_id
        analysis["chunks"] = 1 if description else 0
        return analysis
    except Exception as exc:
        if doc_id is not None:
            _discard_document(doc_id, user["id"])
        if isinstance(exc, (HTTPException, PyMongoError, sqlite3.Error)):
            raise
        logger.exception("Image analysis failed")
        raise HTTPException(422, "Could not analyse this image.") from exc


@app.post("/api/analyze-video")
def analyze_video(
    file: UploadFile = File(...),
    conversation_id: Optional[str] = Form(None, max_length=100),
    user=Depends(require_user),
):
    filename = _safe_filename(file.filename, "video")
    data = _read_upload(file)
    suffix = Path(filename).suffix.lower()
    if suffix not in VIDEO_SUFFIXES:
        suffix = ".mp4"
    temp = None
    video_id = None
    try:
        if conversation_id and not db.ensure_conversation(conversation_id, user["id"]):
            raise HTTPException(404, "Chat not found")
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as f:
            f.write(data)
            temp = f.name
        from api.app.video import analyze_video_file, sample_video_frames
        result = analyze_video_file(temp)
        descriptions = []
        if llm.enabled:
            try:
                descriptions = llm.describe_video_frames(sample_video_frames(temp)) or []
            except Exception:
                # Visual descriptions are optional; keep the deterministic analysis.
                logger.exception("Video frame description failed")
        video_id = db.create_document(filename, suffix, "video", data, owner_id=user["id"])
        summary = (
            f"Video file {filename}. Duration: {result['duration_seconds']} seconds. "
            f"Resolution: {result['width']}x{result['height']}. FPS: {result['fps']}. "
            f"Sampled {len(result['sampled_frames'])} frames for brightness, edge density, and scene changes."
        )
        if descriptions:
            summary += " Visual descriptions from representative frames:\n" + "\n".join(descriptions)
        else:
            summary += " No vision description was available; deterministic analysis does not identify objects, speech, or actions."
        db.insert_chunks(video_id, [{"page": 0, "section": "Video analysis", "content": summary}])
        if conversation_id and not db.link_document_to_conversation(
            conversation_id, video_id, user["id"]
        ):
            raise HTTPException(404, "Chat not found")
        rag.invalidate(user["id"])
        result["description"] = "\n".join(descriptions) if descriptions else None
        result["indexed"] = True
        result["document_id"] = video_id
        result["chunks"] = 1
        result["note"] = (
            "Video analysis and representative-frame descriptions were added to the knowledge base."
            if descriptions else
            "Video analysis was added, but visual descriptions require GROQ_API_KEY."
        )
        return result
    except Exception as exc:
        if video_id is not None:
            _discard_document(video_id, user["id"])
        if isinstance(exc, (HTTPException, PyMongoError, sqlite3.Error)):
            raise
        logger.exception("Video analysis failed")
        raise HTTPException(422, "Could not analyse this video.") from exc
    finally:
        if temp:
            try:
                os.unlink(temp)
            except OSError:
                pass