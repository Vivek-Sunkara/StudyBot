from fastapi.responses import JSONResponse
import io
import os
import logging
import re
import secrets
import smtplib
import sqlite3
import tempfile
import time
import uuid
from pathlib import Path
from typing import Literal, Optional

import pandas as pd

from api.app.data_tools import analyze_csv

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from pymongo.errors import ConfigurationError, DuplicateKeyError, PyMongoError, ServerSelectionTimeoutError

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

app = FastAPI(title="StudyRAG API", version="1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], allow_credentials=False,
    allow_methods=["*"], allow_headers=["*"]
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

db = MongoDatabase(settings.mongodb_uri, settings.mongodb_database) if settings.mongodb_uri else Database(settings.database_path)
rag = RAG(db, settings.top_k)
llm = LLM()

class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=12000)
    conversation_id: Optional[str] = None
    language: Optional[str] = None

class TranslationRequest(BaseModel):
    text: str = Field(min_length=1, max_length=12000)
    language: str = Field(min_length=2, max_length=40)

class RenameRequest(BaseModel):
    name: str = Field(min_length=1, max_length=160)

class DataAnalysisRequest(BaseModel):
    file_id: str
    operation: str
    parameters: dict = Field(default_factory=dict)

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


def _set_session_cookie(response, user):
    response.set_cookie(
        "studyrag_session", create_session(user),
        max_age=7 * 24 * 60 * 60, httponly=True, secure=bool(os.getenv("VERCEL")),
        samesite="lax", path="/",
    )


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
                          secure=bool(os.getenv("VERCEL")))
    return {"ok": True}

@app.post("/api/exams/context")
def exam_context(req: ExamContextRequest, user=Depends(require_user)):
    documents = db.list_documents(owner_id=user["id"])
    owned = {str(document["id"]): document for document in documents}
    if any(document_id not in owned for document_id in req.document_ids):
        raise HTTPException(404, "One or more selected documents were not found.")
    if any(
        owned[document_id]["kind"] != "document"
        or str(owned[document_id]["filename"]).lower().endswith(".csv")
        for document_id in req.document_ids
    ):
        raise HTTPException(422, "Practice exams require indexed text documents, not CSV or media files.")
    if not any(owned[document_id]["chunks"] for document_id in req.document_ids):
        raise HTTPException(422, "The selected documents do not contain indexed study text.")

    retrieved = []
    seen = set()
    for topic in req.weak_topics:
        for chunk in rag.search(
            topic, owner_id=user["id"], document_ids=req.document_ids,
        ):
            if chunk["chunk_id"] not in seen:
                retrieved.append(chunk)
                seen.add(chunk["chunk_id"])
    for chunk in rag.search(
        "key concepts definitions processes and examples",
        include_all=True,
        owner_id=user["id"],
        document_ids=req.document_ids,
        limit=40,
    ):
        if chunk["chunk_id"] not in seen:
            retrieved.append(chunk)
            seen.add(chunk["chunk_id"])
    if not retrieved:
        raise HTTPException(422, "No retrievable text was found in the selected documents.")
    return {
        "chunks": [
            {
                "chunk_id": str(chunk["chunk_id"]),
                "document_id": str(chunk["document_id"]),
                "document": chunk["document"],
                "page": chunk["page"],
                "score": round(float(chunk["score"]), 4),
                "content": chunk["content"][:3500],
            }
            for chunk in retrieved[:40]
        ],
    }

@app.post("/api/exams")
def save_exam(req: SaveExamRequest, user=Depends(require_user)):
    documents = db.list_documents(owner_id=user["id"])
    owned_documents = {str(document["id"]): document for document in documents}
    owned_ids = set(owned_documents)
    if any(document_id not in owned_ids for document_id in req.document_ids):
        raise HTTPException(404, "One or more selected documents were not found.")
    if any(
        owned_documents[document_id]["kind"] != "document"
        or owned_documents[document_id]["filename"].lower().endswith(".csv")
        for document_id in req.document_ids
    ):
        raise HTTPException(422, "Practice exams require indexed text documents, not CSV or media files.")
    available_sources = {
        (str(chunk["chunk_id"]), str(chunk["document_id"]), chunk["document"], chunk["page"])
        for chunk in db.all_chunks(owner_id=user["id"])
        if str(chunk["document_id"]) in req.document_ids
    }
    questions = [question.model_dump() for question in req.questions]
    for question in questions:
        source = question["source"]
        source_key = (
            source["chunk_id"], source["document_id"],
            source["document"], source["page"],
        )
        if source["document_id"] not in req.document_ids or source_key not in available_sources:
            raise HTTPException(422, "An exam question referenced a source outside the selected documents.")
    saved = db.save_exam(req.id, user["id"], req.title, req.document_ids, questions)
    return saved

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


def _local_data_fallback(question: str, database, language: str, owner_id=None):
    text = (question or "").lower()

    def normalized(value):
        return "".join(character for character in str(value).lower() if character.isalnum())

    csv_docs = [
        doc         for doc in database.list_documents(owner_id=owner_id)
        if (doc.get("file_type") or "").lower() == ".csv" or str(doc.get("filename") or "").lower().endswith(".csv")
    ]
    if not csv_docs:
        return "I could not find any uploaded CSV file to inspect directly."

    target_name = None
    for doc in csv_docs:
        filename = str(doc.get("filename") or "").lower()
        if filename in text or text in filename:
            target_name = doc["filename"]
            break
    if target_name is None:
        target_name = csv_docs[0]["filename"]

    doc = database.document_info(target_name, owner_id=owner_id)
    if doc is None:
        return "I could not locate the CSV file in the uploaded study data."

    payload = database.document_bytes(target_name, owner_id=owner_id)
    if not payload:
        return "The CSV file is present, but its contents are not available for inspection."

    try:
        frame = pd.read_csv(io.BytesIO(payload))
    except Exception:
        return "I could not parse the uploaded CSV file."

    columns = list(frame.columns)
    if not columns:
        return "I inspected the CSV, but it does not contain any columns."

    if any(token in text for token in ["column names", "columns", "header", "headers", "field", "fields", "name", "names"]) and not any(token in text for token in ["average", "avg", "mean", "sum", "total", "count", "describe", "distribution", "unique"]):
        return "I inspected the uploaded CSV and the columns are: " + ", ".join(columns)

    if any(token in text for token in ["average", "avg", "mean"]):
        normalized_text = normalized(text)
        match = next((column for column in columns if normalized(column) in normalized_text), None)
        if match is None:
            numeric = [c for c in columns if pd.api.types.is_numeric_dtype(frame[c])]
            if len(numeric) == 1:
                match = numeric[0]
        if match is None:
            return "I inspected the CSV, but I could not find a numeric column to average."
        values = pd.to_numeric(frame[match], errors="coerce").dropna()
        if values.empty:
            return f"The {match} column does not contain numeric values that can be averaged."
        average_value = float(values.mean())
        return f"The average of the {match} column is {average_value:.6g}."

    if any(token in text for token in ["sum", "total"]):
        normalized_text = normalized(text)
        match = next((column for column in columns if normalized(column) in normalized_text), None)
        if match is None:
            numeric = [c for c in columns if pd.api.types.is_numeric_dtype(frame[c])]
            if len(numeric) == 1:
                match = numeric[0]
        if match is None:
            return "I inspected the CSV, but I could not find a numeric column to sum."
        total = pd.to_numeric(frame[match], errors="coerce").sum()
        return f"The total of the {match} column is {float(total):.6g}."

    if any(token in text for token in ["describe", "summary", "overview"]):
        summary = analyze_csv(payload, "summary")
        rows = summary.get("rows", 0)
        return f"I inspected the uploaded CSV and found {rows} rows with the following columns: {', '.join(columns)}."

    result = analyze_csv(payload, "summary")
    rows = result.get("rows", 0)
    return f"I inspected the uploaded CSV and found {rows} rows with the following columns: {', '.join(columns)}."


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

@app.get("/api/documents")
def documents(user=Depends(require_user)):
    return db.list_documents(owner_id=user["id"])

@app.get("/api/library")
def library(user=Depends(require_user)):
    return db.list_documents(owner_id=user["id"])

@app.patch("/api/library/{document_id}")
def rename_library_item(document_id: str, req: RenameRequest, user=Depends(require_user)):
    try:
        name = req.name.strip()
        if not name or not db.rename_document(document_id, name, owner_id=user["id"]):
            raise HTTPException(404, "Library item not found")
        rag.invalidate()
        return {"ok": True}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(404, "Library item not found") from exc

@app.delete("/api/library/{document_id}")
def delete_library_item(document_id: str, user=Depends(require_user)):
    try:
        if not db.delete_document(document_id, owner_id=user["id"]):
            raise HTTPException(404, "Library item not found")
        rag.invalidate()
        return {"ok": True}
    except Exception as exc:
        raise HTTPException(404, "Library item not found") from exc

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
    search_query = retrieval_query(req.message, history, route)
    fallback_query = search_query
    results = [] if route in {"conversation", "calculator", "data"} else rag.search(
        search_query,
        include_all=requests_document_summary(req.message),
        kinds={media_kind} if media_kind else None,
        owner_id=user["id"],
        document_ids=document_ids,
    )
    best_score = max((float(item["score"]) for item in results), default=0.0)
    if (not results or best_score < MIN_RETRIEVAL_SCORE) and route not in {
        "conversation", "calculator", "data",
    } and (
        linked_documents or db.list_documents(owner_id=user["id"])
    ) and llm.enabled:
        try:
            expanded_query = llm.expand_search_query(search_query)
        except Exception as exc:
            logger.exception("Document search-query expansion failed")
            raise HTTPException(
                502, "Could not search your study material. Please try again."
            ) from exc
        if expanded_query:
            expanded_results = rag.search(
                f"{search_query}\n{expanded_query}",
                kinds={media_kind} if media_kind else None,
                owner_id=user["id"],
                document_ids=document_ids,
            )
            if expanded_results:
                fallback_query = f"{search_query}\n{expanded_query}"
                results = expanded_results
    language = req.language or detect_script(req.message)
    return {
        "results": [
            {
                "chunk_id": str(item["chunk_id"]),
                "document_id": str(item["document_id"]),
                "document": item["document"],
                "page": item["page"],
                "score": round(float(item["score"]), 4),
                "content": item["content"],
            }
            for item in results
        ],
        "history": history,
        "route": route,
        "fallback_answer": rag.fallback(fallback_query, results, language),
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
    rag.invalidate()
    return {"ok": True}

@app.post("/api/documents")
async def upload_document(
    file: UploadFile = File(...),
    conversation_id: Optional[str] = Form(None),
    user=Depends(require_user),
):
    from api.app.documents import extract_document

    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in {".pdf", ".docx", ".txt", ".md", ".csv"}:
        raise HTTPException(400, "Supported files: PDF, DOCX, TXT, MD, CSV")
    data = await file.read()
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(413, f"File exceeds {settings.max_upload_mb} MB")
    try:
        if conversation_id and not db.ensure_conversation(conversation_id, user["id"]):
            raise HTTPException(404, "Chat not found")
        if suffix == ".csv":
            chunks = [{"page": 0, "section": "Data file", "content": "CSV data file available for local analysis."}]
        else:
            chunks = extract_document(data, suffix, file.filename or "document")
        if not chunks:
            raise ValueError("No readable text found")
        doc_id = db.create_document(
            file.filename or "document", suffix, "document", data, owner_id=user["id"]
        )
        db.insert_chunks(doc_id, chunks)
        if conversation_id and not db.link_document_to_conversation(
            conversation_id, doc_id, user["id"]
        ):
            raise HTTPException(404, "Chat not found")
        rag.invalidate()
        return {"ok": True, "document_id": doc_id, "chunks": len(chunks)}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, str(exc)) from exc

@app.post("/api/chat")
def chat(req: ChatRequest, user=Depends(require_user)):
    lang = req.language or detect_script(req.message)
    if req.conversation_id and not db.ensure_conversation(req.conversation_id, user["id"]):
        raise HTTPException(404, "Chat not found")
    history = db.get_messages(req.conversation_id, owner_id=user["id"]) if req.conversation_id else []
    route = classify_query(req.message, bool(history))
    media_kind = requested_media_kind(req.message)
    chat_documents = db.list_conversation_documents(req.conversation_id, user["id"]) if req.conversation_id else []
    scoped_document_ids = [str(document["id"]) for document in chat_documents] or None
    results = [] if route in {"conversation", "calculator", "data"} else rag.search(
        retrieval_query(req.message, history, route),
        include_all=requests_document_summary(req.message),
        kinds={media_kind} if media_kind else None,
        owner_id=user["id"],
        document_ids=scoped_document_ids,
    )
    if llm.enabled:
        try:
            data_files = [
                str(doc.get("filename")) for doc in db.list_documents(owner_id=user["id"])
                if (doc.get("file_type") or "").lower() == ".csv"
                or str(doc.get("filename") or "").lower().endswith(".csv")
            ]
            answer, calls = llm.answer(
                req.message, lang, results,
                lambda name, args: execute_tool(name, args, db, owner_id=user["id"]), TOOL_SCHEMAS,
                history=history, route=route, data_files=data_files,
            )
            mode = "groq+local-rag"
        except Exception:
            if route == "conversation":
                answer = "Hello! I can help you study, explain concepts, and work with your uploaded notes."
            elif route == "calculator":
                answer = "I could not complete the calculation safely."
            elif route == "data":
                answer = _local_data_fallback(req.message, db, lang, owner_id=user["id"])
            else:
                answer = rag.fallback(req.message, results, lang)
            calls = []
            mode = "local-rag-fallback"
    else:
        if route == "calculator":
            answer, calls = "Calculator requests require a configured language model.", []
        elif route == "conversation":
            answer, calls = "Hello! I can help you study, explain concepts, and work with your uploaded notes.", []
        elif route == "data":
            answer, calls = _local_data_fallback(req.message, db, lang, owner_id=user["id"]), []
        elif route in {"document", "explanation"}:
            answer, calls = rag.fallback(req.message, results, lang), []
        else:
            answer, calls = rag.fallback(req.message, results, lang), []
        mode = "local-rag"
    if req.conversation_id:
        db.add_message(req.conversation_id, "user", req.message, owner_id=user["id"])
        db.add_message(
            req.conversation_id, "assistant", answer, owner_id=user["id"],
            sources=[
                {"chunk_id": str(x["chunk_id"]), "document_id": str(x["document_id"]),
                 "document": x["document"], "page": x["page"],
                 "score": round(float(x["score"]), 4)}
                for x in results
            ],
        )
    return {
        "answer": answer, "language": lang, "mode": mode, "tool_calls": calls,
        "sources": [
            {"document_id": str(x["document_id"]), "document": x["document"], "page": x["page"],
             "score": round(float(x["score"]), 4), "chunk_id": x["chunk_id"]}
            for x in results
        ]
    }

@app.post("/api/analyze-image")
async def analyze_image(
    file: UploadFile = File(...),
    conversation_id: Optional[str] = Form(None),
    user=Depends(require_user),
):
    from api.app.images import analyze_image_bytes

    data = await file.read()
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(413, f"File exceeds {settings.max_upload_mb} MB")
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
            if description:
                doc_id = db.create_document(
                    file.filename or "image", ".image", "image", data, owner_id=user["id"]
                )
                db.insert_chunks(doc_id, [{
                    "page": 0,
                    "section": "Image description",
                    "content": description,
                }])
                if conversation_id and not db.link_document_to_conversation(
                    conversation_id, doc_id, user["id"]
                ):
                    raise HTTPException(404, "Chat not found")
                rag.invalidate()
        analysis["description"] = description
        analysis["indexed"] = bool(description)
        analysis["vision_error"] = vision_error
        analysis["note"] = (
            "The image description was generated and added to the knowledge base."
            if description else
            "Image description is unavailable. Check GROQ_VISION_MODEL and the Groq model access; "
            "deterministic pixel analysis is still available."
        )
        if not description:
            doc_id = db.create_document(
                file.filename or "image",
                Path(file.filename or "image").suffix.lower() or ".image",
                "image", data, owner_id=user["id"],
            )
            if conversation_id and not db.link_document_to_conversation(
                conversation_id, doc_id, user["id"]
            ):
                raise HTTPException(404, "Chat not found")
        analysis["document_id"] = doc_id
        analysis["chunks"] = 1 if description else 0
        return analysis
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, str(exc)) from exc

@app.post("/api/analyze-video")
async def analyze_video(
    file: UploadFile = File(...),
    conversation_id: Optional[str] = Form(None),
    user=Depends(require_user),
):
    data = await file.read()
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(413, f"File exceeds {settings.max_upload_mb} MB")
    suffix = Path(file.filename or "").suffix.lower() or ".mp4"
    temp = None
    try:
        if conversation_id and not db.ensure_conversation(conversation_id, user["id"]):
            raise HTTPException(404, "Chat not found")
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as f:
            f.write(data)
            temp = f.name
        from api.app.video import analyze_video_file, sample_video_frames
        result = analyze_video_file(temp)
        descriptions = llm.describe_video_frames(sample_video_frames(temp)) if llm.enabled else []
        video_id = db.create_document(
            file.filename or "video", suffix, "video", data, owner_id=user["id"]
        )
        summary = (
            f"Video file {file.filename or 'video'}. Duration: {result['duration_seconds']} seconds. "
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
        rag.invalidate()
        result["description"] = "\n".join(descriptions) if descriptions else None
        result["indexed"] = True
        result["document_id"] = video_id
        result["chunks"] = 1
        result["note"] = "Video analysis and representative-frame descriptions were added to the knowledge base." if descriptions else "Video analysis was added, but visual descriptions require GROQ_API_KEY."
        return result
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, str(exc)) from exc
    finally:
        if temp:
            try: os.unlink(temp)
            except OSError: pass
