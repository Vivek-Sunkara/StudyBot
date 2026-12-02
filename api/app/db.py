import json
import logging
import secrets
import sqlite3
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

_CORRECT_VALUE = {"guess": 0.35, "unsure": 0.7, "sure": 1.0}
_WRONG_VALUE = {"guess": 0.15, "unsure": 0.05, "sure": 0.0}


def _topic_mastery(attempts, gaps):
    grouped = {}
    for attempt in attempts:
        key = str(attempt["topic"]).strip().casefold()
        if not key:
            continue
        group = grouped.setdefault(key, {
            "topic": str(attempt["topic"]).strip(), "values": [], "history": [],
        })
        confidence = attempt["confidence"]
        table = _CORRECT_VALUE if attempt["correct"] else _WRONG_VALUE
        group["values"].append(table.get(confidence, table["unsure"]))
        group["history"].append(attempt)

    for gap in gaps:
        key = str(gap["topic"]).strip().casefold()
        if not key:
            continue
        grouped.setdefault(key, {
            "topic": str(gap["topic"]).strip(), "values": [], "history": [],
        })

    result = []
    for group in grouped.values():
        history = sorted(group["history"], key=lambda item: str(item.get("answered_at", "")))
        last = history[-1] if history else None
        flagged = bool(last and not last["correct"] and last["confidence"] == "sure")
        score = sum(group["values"]) / len(group["values"]) if group["values"] else 0
        level = "Gap" if flagged or score < 0.45 else "Review" if score < 0.75 else "Strong"
        result.append({
            "topic": group["topic"],
            "score": round(score, 2),
            "attempts": len(group["values"]),
            "confident_wrong": sum(
                1 for item in history if not item["correct"] and item["confidence"] == "sure"
            ),
            "flagged": flagged,
            "level": level,
            "last_seen": last.get("answered_at") if last else None,
            "history": [
                {
                    "exam_id": attempt.get("exam_id"),
                    "correct": bool(attempt["correct"]),
                    "confidence": attempt["confidence"],
                    "answered_at": attempt.get("answered_at"),
                }
                for attempt in history[-8:]
            ],
        })
    return sorted(result, key=lambda item: (item["level"] != "Gap", -item["confident_wrong"], item["topic"].casefold()))


try:
    from bson import ObjectId
    from gridfs import GridFSBucket
    from pymongo import MongoClient
    from pymongo.errors import DuplicateKeyError, PyMongoError
except ImportError:  # pymongo is optional (SQLite mode)
    ObjectId = None
    GridFSBucket = None
    MongoClient = None

    class PyMongoError(Exception):
        pass

    class DuplicateKeyError(PyMongoError):
        pass


def _doc_lookup(document_id):
    """Return (numeric id or -1, text) so lookups use the id / filename indexes."""
    text = str(document_id)
    return (int(text) if text.isdigit() else -1), text


class Database:
    """SQLite backend (local development / single instance)."""

    def __init__(self, path):
        path = str(path)
        try:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        except OSError:  # read-only filesystem (e.g. serverless)
            path = str(Path(tempfile.gettempdir()) / "studyrag.db")
            logger.warning("Database path is not writable; using %s (data is ephemeral)", path)
        self.path = path
        self.init()

    @contextmanager
    def conn(self, immediate=False):
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        # foreign_keys is per-connection: without this ON DELETE CASCADE never ran.
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA synchronous=NORMAL")
        try:
            if immediate:  # take the write lock up-front for read-then-write sequences
                c.execute("BEGIN IMMEDIATE")
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()

    def init(self):
        with self.conn() as c:
            c.executescript('''
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS documents(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                filename TEXT NOT NULL,
                file_type TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'document',
                data BLOB,
                owner_id TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS chunks(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id INTEGER NOT NULL,
                page INTEGER NOT NULL DEFAULT 0,
                section TEXT NOT NULL DEFAULT '',
                content TEXT NOT NULL,
                FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS messages(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                sources TEXT NOT NULL DEFAULT '[]',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS conversations(
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL DEFAULT 'New study session',
                owner_id TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS conversation_documents(
                conversation_id TEXT NOT NULL,
                document_id INTEGER NOT NULL,
                owner_id TEXT NOT NULL,
                PRIMARY KEY(conversation_id,document_id)
            );
            CREATE TABLE IF NOT EXISTS users(
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                normalized_name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT NOT NULL,
                session_version INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS password_reset_codes(
                email TEXT PRIMARY KEY COLLATE NOCASE,
                otp_hash TEXT NOT NULL,
                expires_at INTEGER NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                sent_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS exams(
                id TEXT PRIMARY KEY,
                owner_id TEXT NOT NULL,
                title TEXT NOT NULL,
                document_ids TEXT NOT NULL,
                questions TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS exam_answers(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id TEXT NOT NULL,
                exam_id TEXT NOT NULL,
                question_index INTEGER NOT NULL,
                topic TEXT NOT NULL,
                confidence TEXT NOT NULL,
                correct INTEGER NOT NULL,
                answered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(exam_id,question_index)
            );
            CREATE TABLE IF NOT EXISTS knowledge_gaps(
                id TEXT PRIMARY KEY,
                owner_id TEXT NOT NULL,
                topic TEXT NOT NULL,
                question TEXT NOT NULL,
                answer TEXT NOT NULL,
                sources TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(document_id);
            ''')
            # Migrations for databases created by older versions.
            for table, column, ddl in (
                ("documents", "kind", "TEXT NOT NULL DEFAULT 'document'"),
                ("documents", "data", "BLOB"),
                ("documents", "owner_id", "TEXT"),
                ("conversations", "owner_id", "TEXT"),
                ("messages", "sources", "TEXT NOT NULL DEFAULT '[]'"),
            ):
                columns = {row[1] for row in c.execute(f"PRAGMA table_info({table})")}
                if column not in columns:
                    c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
            for statement in (
                "CREATE INDEX IF NOT EXISTS idx_documents_owner ON documents(owner_id)",
                "CREATE INDEX IF NOT EXISTS idx_documents_owner_name ON documents(owner_id,filename)",
                "CREATE INDEX IF NOT EXISTS idx_conversations_owner ON conversations(owner_id)",
                "CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id,id)",
                "CREATE INDEX IF NOT EXISTS idx_conversation_documents_owner ON conversation_documents(owner_id)",
                "CREATE INDEX IF NOT EXISTS idx_conversation_documents_doc ON conversation_documents(document_id)",
                "CREATE INDEX IF NOT EXISTS idx_exams_owner ON exams(owner_id)",
                "CREATE INDEX IF NOT EXISTS idx_exam_answers_owner ON exam_answers(owner_id)",
                "CREATE INDEX IF NOT EXISTS idx_gaps_owner ON knowledge_gaps(owner_id)",
            ):
                c.execute(statement)

    # ------------------------------------------------------------------ users
    def create_user(self, user_id, name, normalized_name, email, password_hash):
        with self.conn() as c:
            c.execute(
                "INSERT INTO users(id,name,normalized_name,email,password_hash) VALUES(?,?,?,?,?)",
                (user_id, name, normalized_name, email, password_hash),
            )
        return self.get_user_by_email(email)

    def get_user_by_email(self, email):
        with self.conn() as c:
            row = c.execute(
                "SELECT id,name,normalized_name,email,password_hash,session_version FROM users WHERE email=?",
                (email,),
            ).fetchone()
            return dict(row) if row else None

    def get_user_by_id(self, user_id):
        with self.conn() as c:
            row = c.execute(
                "SELECT id,name,normalized_name,email,password_hash,session_version FROM users WHERE id=?",
                (user_id,),
            ).fetchone()
            return dict(row) if row else None

    def invalidate_user_sessions(self, user_id):
        with self.conn() as c:
            c.execute("UPDATE users SET session_version=session_version+1 WHERE id=?", (user_id,))

    def save_password_reset(self, email, normalized_name, otp_hash, expires_at, now, cooldown):
        with self.conn(immediate=True) as c:
            user = c.execute(
                "SELECT 1 FROM users WHERE email=? AND normalized_name=?",
                (email, normalized_name),
            ).fetchone()
            if not user:
                return False
            previous = c.execute(
                "SELECT sent_at FROM password_reset_codes WHERE email=?", (email,)
            ).fetchone()
            if previous and now - previous["sent_at"] < cooldown:
                return False
            c.execute(
                """INSERT INTO password_reset_codes(email,otp_hash,expires_at,attempts,sent_at)
                   VALUES(?,?,?,?,?) ON CONFLICT(email) DO UPDATE SET
                   otp_hash=excluded.otp_hash, expires_at=excluded.expires_at,
                   attempts=0, sent_at=excluded.sent_at""",
                (email, otp_hash, expires_at, 0, now),
            )
            return True

    def clear_password_reset(self, email):
        with self.conn() as c:
            c.execute("DELETE FROM password_reset_codes WHERE email=?", (email,))

    def consume_password_reset(self, email, normalized_name, otp_hash, password_hash, now, max_attempts):
        # IMMEDIATE: two parallel requests can no longer both consume the same code.
        with self.conn(immediate=True) as c:
            challenge = c.execute(
                "SELECT otp_hash,expires_at,attempts FROM password_reset_codes WHERE email=?",
                (email,),
            ).fetchone()
            if not challenge or challenge["expires_at"] < now or challenge["attempts"] >= max_attempts:
                c.execute("DELETE FROM password_reset_codes WHERE email=?", (email,))
                return False
            user = c.execute(
                "SELECT id FROM users WHERE email=? AND normalized_name=?",
                (email, normalized_name),
            ).fetchone()
            if not user or not secrets.compare_digest(challenge["otp_hash"], otp_hash):
                attempts = challenge["attempts"] + 1
                if attempts >= max_attempts:
                    c.execute("DELETE FROM password_reset_codes WHERE email=?", (email,))
                else:
                    c.execute(
                        "UPDATE password_reset_codes SET attempts=? WHERE email=?",
                        (attempts, email),
                    )
                return False
            c.execute(
                "UPDATE users SET password_hash=?,session_version=session_version+1 WHERE id=?",
                (password_hash, user["id"]),
            )
            c.execute("DELETE FROM password_reset_codes WHERE email=?", (email,))
            return True

    # -------------------------------------------------------------- documents
    def create_document(self, filename, file_type, kind="document", data=None, owner_id=None):
        with self.conn() as c:
            return c.execute(
                "INSERT INTO documents(filename,file_type,kind,data,owner_id) VALUES(?,?,?,?,?)",
                (filename, file_type, kind, data, owner_id)
            ).lastrowid

    def document_bytes(self, document_id, owner_id=None):
        numeric, text = _doc_lookup(document_id)
        with self.conn() as c:
            row = c.execute(
                """SELECT data FROM documents
                   WHERE (id=? OR filename=?) AND (? IS NULL OR owner_id=?)
                   ORDER BY id DESC LIMIT 1""",
                (numeric, text, owner_id, owner_id),
            ).fetchone()
            return bytes(row[0]) if row and row[0] is not None else None

    def document_info(self, document_id, owner_id=None):
        numeric, text = _doc_lookup(document_id)
        with self.conn() as c:
            row = c.execute(
                """SELECT id,filename,file_type,kind,owner_id FROM documents
                   WHERE (id=? OR filename=?) AND (? IS NULL OR owner_id=?)
                   ORDER BY id DESC LIMIT 1""",
                (numeric, text, owner_id, owner_id),
            ).fetchone()
            return dict(row) if row else None

    def insert_chunks(self, document_id, chunks):
        if not chunks:
            return
        with self.conn() as c:
            c.executemany(
                "INSERT INTO chunks(document_id,page,section,content) VALUES(?,?,?,?)",
                [(document_id, x.get("page", 0), x.get("section", ""), x["content"])
                 for x in chunks]
            )

    def all_chunks(self, owner_id=None):
        with self.conn() as c:
            rows = c.execute('''
                SELECT c.id chunk_id,c.page,c.section,c.content,d.id document_id,
                       d.filename document,d.kind
                FROM chunks c JOIN documents d ON d.id=c.document_id
                WHERE (? IS NULL OR d.owner_id=?)
                ORDER BY c.id
            ''', (owner_id, owner_id)).fetchall()
            return [dict(x) for x in rows]

    def list_documents(self, owner_id=None, conversation_id=None):
        # Chunk counts use a sub-query: the old double LEFT JOIN multiplied the
        # count by the number of conversations a document was linked to.
        with self.conn() as c:
            rows = c.execute('''
                SELECT d.id,d.filename,d.file_type,d.kind,d.created_at,
                       (SELECT COUNT(*) FROM chunks c WHERE c.document_id=d.id) AS chunks
                FROM documents d
                WHERE (? IS NULL OR d.owner_id=?)
                  AND (? IS NULL OR EXISTS(
                        SELECT 1 FROM conversation_documents cd
                        WHERE cd.document_id=d.id AND cd.conversation_id=?))
                ORDER BY d.id DESC
            ''', (owner_id, owner_id, conversation_id, conversation_id)).fetchall()
            return [dict(x) for x in rows]

    def rename_document(self, document_id, filename, owner_id=None):
        with self.conn() as c:
            result = c.execute(
                "UPDATE documents SET filename=? WHERE id=? AND (? IS NULL OR owner_id=?)",
                (filename, document_id, owner_id, owner_id),
            )
            return result.rowcount > 0

    def delete_document(self, document_id, owner_id=None):
        """Returns True when a document was deleted (it used to return None,
        so the API always answered 404 and never refreshed the search cache)."""
        with self.conn() as c:
            row = c.execute(
                "SELECT id FROM documents WHERE id=? AND (? IS NULL OR owner_id=?)",
                (document_id, owner_id, owner_id),
            ).fetchone()
            if not row:
                return False
            c.execute("DELETE FROM chunks WHERE document_id=?", (row["id"],))
            c.execute("DELETE FROM conversation_documents WHERE document_id=?", (row["id"],))
            c.execute("DELETE FROM documents WHERE id=?", (row["id"],))
            return True

    def document_count(self, owner_id=None):
        with self.conn() as c:
            return c.execute(
                "SELECT COUNT(*) FROM documents WHERE (? IS NULL OR owner_id=?)",
                (owner_id, owner_id),
            ).fetchone()[0]

    def chunk_count(self, owner_id=None):
        with self.conn() as c:
            return c.execute(
                """SELECT COUNT(*) FROM chunks c JOIN documents d ON d.id=c.document_id
                   WHERE (? IS NULL OR d.owner_id=?)""",
                (owner_id, owner_id),
            ).fetchone()[0]

    def ping(self):
        with self.conn() as c:
            c.execute("SELECT 1").fetchone()
        return True

    # ---------------------------------------------------------- conversations
    def ensure_conversation(self, conversation_id, owner_id=None, title="New study session"):
        with self.conn() as c:
            c.execute(
                "INSERT OR IGNORE INTO conversations(id,title,owner_id) VALUES(?,?,?)",
                (conversation_id, title, owner_id),
            )
            row = c.execute(
                "SELECT owner_id FROM conversations WHERE id=?", (conversation_id,)
            ).fetchone()
            return bool(row and row["owner_id"] == owner_id)

    def link_document_to_conversation(self, conversation_id, document_id, owner_id):
        with self.conn() as c:
            conversation = c.execute(
                "SELECT 1 FROM conversations WHERE id=? AND owner_id=?",
                (conversation_id, owner_id),
            ).fetchone()
            document = c.execute(
                "SELECT 1 FROM documents WHERE id=? AND owner_id=?",
                (document_id, owner_id),
            ).fetchone()
            if not conversation or not document:
                return False
            c.execute(
                """INSERT OR IGNORE INTO conversation_documents
                   (conversation_id,document_id,owner_id) VALUES(?,?,?)""",
                (conversation_id, document_id, owner_id),
            )
            return True

    def list_conversation_documents(self, conversation_id, owner_id):
        with self.conn() as c:
            rows = c.execute(
                """SELECT d.id,d.filename,d.file_type,d.kind,d.created_at,
                          (SELECT COUNT(*) FROM chunks c WHERE c.document_id=d.id) AS chunks
                   FROM conversation_documents cd
                   JOIN documents d ON d.id=cd.document_id
                   WHERE cd.conversation_id=? AND cd.owner_id=? AND d.owner_id=?
                   ORDER BY d.id DESC""",
                (conversation_id, owner_id, owner_id),
            ).fetchall()
            return [dict(row) for row in rows]

    def conversation_exists(self, conversation_id, owner_id):
        with self.conn() as c:
            row = c.execute(
                "SELECT 1 FROM conversations WHERE id=? AND owner_id=?",
                (conversation_id, owner_id),
            ).fetchone()
            return row is not None

    def add_message(self, conversation_id, role, content, owner_id=None, sources=None):
        with self.conn() as c:
            c.execute(
                "INSERT OR IGNORE INTO conversations(id,title,owner_id) VALUES(?,?,?)",
                (conversation_id, "New study session", owner_id),
            )
            conversation = c.execute(
                "SELECT owner_id FROM conversations WHERE id=?", (conversation_id,)
            ).fetchone()
            if not conversation or conversation["owner_id"] != owner_id:
                return False
            c.execute(
                "INSERT INTO messages(conversation_id,role,content,sources) VALUES(?,?,?,?)",
                (conversation_id, role, content, json.dumps(sources or []))
            )
            c.execute(
                "UPDATE conversations SET updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (conversation_id,),
            )
            if role == "user":
                c.execute(
                    "UPDATE conversations SET title=? WHERE id=? AND title='New study session'",
                    (content.strip()[:60] or "New study session", conversation_id),
                )
            return True

    def get_messages(self, conversation_id, limit=12, owner_id=None, include_sources=False):
        with self.conn() as c:
            rows = c.execute(
                """SELECT role, content, sources FROM messages
                   WHERE conversation_id=? AND EXISTS(
                     SELECT 1 FROM conversations c WHERE c.id=messages.conversation_id
                       AND (? IS NULL OR c.owner_id=?)
                   ) ORDER BY id DESC LIMIT ?""",
                (conversation_id, owner_id, owner_id, limit),
            ).fetchall()
        messages = list(reversed([dict(row) for row in rows]))
        for message in messages:
            raw = message.pop("sources", None)
            if include_sources:
                try:
                    message["sources"] = json.loads(raw or "[]")
                except ValueError:
                    message["sources"] = []
        return messages

    def list_conversations(self, owner_id=None):
        with self.conn() as c:
            rows = c.execute("""
                SELECT c.id,c.title,c.created_at,c.updated_at,
                       (SELECT COUNT(*) FROM messages m WHERE m.conversation_id=c.id) AS message_count
                FROM conversations c
                WHERE (? IS NULL OR c.owner_id=?)
                ORDER BY c.updated_at DESC
            """, (owner_id, owner_id)).fetchall()
            return [dict(row) for row in rows]

    def rename_conversation(self, conversation_id, title, owner_id=None):
        with self.conn() as c:
            result = c.execute(
                """UPDATE conversations SET title=? WHERE id=?
                   AND (? IS NULL OR owner_id=?)""",
                (title, conversation_id, owner_id, owner_id),
            )
            return result.rowcount > 0

    def delete_conversation(self, conversation_id, owner_id=None):
        with self.conn() as c:
            result = c.execute(
                "DELETE FROM conversations WHERE id=? AND (? IS NULL OR owner_id=?)",
                (conversation_id, owner_id, owner_id),
            )
            if result.rowcount:
                c.execute("DELETE FROM messages WHERE conversation_id=?", (conversation_id,))
                c.execute("DELETE FROM conversation_documents WHERE conversation_id=?", (conversation_id,))
            return result.rowcount > 0

    # ------------------------------------------------------------------ exams
    def save_exam(self, exam_id, owner_id, title, document_ids, questions):
        with self.conn() as c:
            c.execute(
                """INSERT INTO exams(id,owner_id,title,document_ids,questions)
                   VALUES(?,?,?,?,?)""",
                (exam_id, owner_id, title, json.dumps(document_ids), json.dumps(questions)),
            )
        return self.get_exam(exam_id, owner_id)

    def get_exam(self, exam_id, owner_id):
        with self.conn() as c:
            row = c.execute(
                "SELECT * FROM exams WHERE id=? AND owner_id=?", (exam_id, owner_id)
            ).fetchone()
            if not row:
                return None
            exam = dict(row)
        exam["document_ids"] = json.loads(exam["document_ids"])
        exam["questions"] = json.loads(exam["questions"])
        return exam

    def record_exam_answer(self, exam_id, owner_id, question_index, selected_index, confidence):
        exam = self.get_exam(exam_id, owner_id)
        if not exam or question_index < 0 or question_index >= len(exam["questions"]):
            return None
        question = exam["questions"][question_index]
        correct = selected_index == question["correctIndex"]
        with self.conn() as c:
            c.execute(
                """INSERT INTO exam_answers(owner_id,exam_id,question_index,topic,confidence,correct)
                   VALUES(?,?,?,?,?,?)
                   ON CONFLICT(exam_id,question_index) DO UPDATE SET
                     topic=excluded.topic,confidence=excluded.confidence,correct=excluded.correct,
                     answered_at=CURRENT_TIMESTAMP""",
                (owner_id, exam_id, question_index, question["topic"], confidence, int(correct)),
            )
        return {
            "correct": correct,
            "explanation": question["explanation"],
            "source": question["source"],
            "correctIndex": question["correctIndex"],
            "topic": question["topic"],
        }

    def list_exams(self, owner_id):
        with self.conn() as c:
            rows = c.execute(
                "SELECT id,title,document_ids,created_at FROM exams WHERE owner_id=? ORDER BY created_at DESC",
                (owner_id,),
            ).fetchall()
        return [
            {"id": row["id"], "title": row["title"], "document_ids": json.loads(row["document_ids"]),
             "created_at": row["created_at"]}
            for row in rows
        ]

    def add_knowledge_gap(self, gap_id, owner_id, topic, question, answer, sources=None):
        with self.conn() as c:
            c.execute(
                """INSERT INTO knowledge_gaps(id,owner_id,topic,question,answer,sources)
                   VALUES(?,?,?,?,?,?)""",
                (gap_id, owner_id, topic, question, answer, json.dumps(sources or [])),
            )
        return True

    def list_knowledge_gaps(self, owner_id):
        with self.conn() as c:
            rows = c.execute(
                """SELECT id,topic,question,answer,sources,created_at
                   FROM knowledge_gaps WHERE owner_id=? ORDER BY created_at DESC""",
                (owner_id,),
            ).fetchall()
        return [
            {"id": row["id"], "topic": row["topic"], "question": row["question"],
             "answer": row["answer"], "sources": json.loads(row["sources"]),
             "created_at": row["created_at"]}
            for row in rows
        ]

    def topic_mastery(self, owner_id):
        with self.conn() as c:
            attempts = [
                dict(row) for row in c.execute(
                    """SELECT exam_id,topic,confidence,correct,answered_at FROM exam_answers
                           WHERE owner_id=? ORDER BY answered_at,id""",
                    (owner_id,),
                ).fetchall()
            ]
            gaps = c.execute(
                "SELECT topic FROM knowledge_gaps WHERE owner_id=?", (owner_id,)
            ).fetchall()
        return _topic_mastery(attempts, [dict(row) for row in gaps])


class MongoDatabase:
    """MongoDB / GridFS backend (production)."""

    def __init__(self, uri, database_name):
        if MongoClient is None:
            raise RuntimeError("pymongo is required when MONGODB_URI is configured")
        self.client = MongoClient(
            uri,
            appname="studyrag",
            serverSelectionTimeoutMS=5000,
            connectTimeoutMS=5000,
            socketTimeoutMS=10000,
            tz_aware=True,  # isoformat() now carries +00:00 so browsers don't read UTC as local time
        )
        self.database = self.client[database_name]
        self.documents = self.database.documents
        self.chunks = self.database.chunks
        self.conversations = self.database.conversations
        self.messages = self.database.messages
        self.users = self.database.users
        self.password_reset_codes = self.database.password_reset_codes
        self.exams = self.database.exams
        self.exam_answers = self.database.exam_answers
        self.knowledge_gaps = self.database.knowledge_gaps
        self.files = GridFSBucket(self.database)
        self._indexes_ready = False
        self._index_attempts = 0
        self._index_lock = threading.Lock()

    # ---------------------------------------------------------------- indexes
    def _ensure_indexes(self):
        """Without these indexes every query was a full collection scan."""
        if self._indexes_ready or self._index_attempts >= 3:
            return
        with self._index_lock:
            if self._indexes_ready or self._index_attempts >= 3:
                return
            self._index_attempts += 1
            specs = (
                (self.users, [("email", 1)], {"unique": True}),
                (self.password_reset_codes, [("email", 1)], {"unique": True}),
                (self.documents, [("owner_id", 1), ("_id", 1)], {}),
                (self.documents, [("owner_id", 1), ("conversation_ids", 1)], {}),
                (self.chunks, [("document_id", 1), ("_id", 1)], {}),
                (self.messages, [("conversation_id", 1), ("created_at", -1), ("_id", -1)], {}),
                (self.conversations, [("owner_id", 1), ("updated_at", -1)], {}),
                (self.exams, [("owner_id", 1), ("created_at", -1)], {}),
                (self.exam_answers, [("owner_id", 1), ("exam_id", 1), ("question_index", 1)], {"unique": True}),
                (self.exam_answers, [("owner_id", 1), ("answered_at", 1)], {}),
                (self.knowledge_gaps, [("owner_id", 1), ("created_at", -1)], {}),
            )
            failed = False
            for collection, keys, options in specs:
                try:
                    collection.create_index(keys, **options)
                except PyMongoError:
                    failed = True
                    logger.warning("Could not create index %s on %s", keys, collection.name, exc_info=True)
            self._indexes_ready = not failed

    _ensure_auth_indexes = _ensure_indexes  # backwards-compatible name

    @staticmethod
    def _id(value):
        """ObjectId or None (an invalid id used to raise and surface as a bogus 404)."""
        if isinstance(value, ObjectId):
            return value
        try:
            return ObjectId(str(value))
        except Exception:
            return None

    def _document_query(self, document_id, owner_id):
        object_id = self._id(document_id)
        query = {"_id": object_id} if object_id is not None else {"filename": str(document_id)}
        if owner_id is not None:
            query["owner_id"] = owner_id
        return query

    # ------------------------------------------------------------------ users
    def create_user(self, user_id, name, normalized_name, email, password_hash):
        self._ensure_indexes()
        self.users.insert_one({
            "_id": user_id, "name": name, "normalized_name": normalized_name,
            "email": email, "password_hash": password_hash, "session_version": 0,
        })
        return self.get_user_by_email(email)

    @staticmethod
    def _user_record(user):
        if not user:
            return None
        return {
            "id": user["_id"], "name": user["name"],
            "normalized_name": user["normalized_name"], "email": user["email"],
            "password_hash": user["password_hash"],
            "session_version": user.get("session_version", 0),
        }

    def get_user_by_email(self, email):
        return self._user_record(self.users.find_one({"email": email}))

    def get_user_by_id(self, user_id):
        return self._user_record(self.users.find_one({"_id": user_id}))

    def invalidate_user_sessions(self, user_id):
        self.users.update_one({"_id": user_id}, {"$inc": {"session_version": 1}})

    def save_password_reset(self, email, normalized_name, otp_hash, expires_at, now, cooldown):
        self._ensure_indexes()
        if not self.users.find_one({"email": email, "normalized_name": normalized_name}):
            return False
        previous = self.password_reset_codes.find_one({"email": email})
        if previous and now - previous["sent_at"] < cooldown:
            return False
        self.password_reset_codes.replace_one(
            {"email": email},
            {"email": email, "otp_hash": otp_hash, "expires_at": expires_at,
             "attempts": 0, "sent_at": now},
            upsert=True,
        )
        return True

    def clear_password_reset(self, email):
        self.password_reset_codes.delete_one({"email": email})

    def consume_password_reset(self, email, normalized_name, otp_hash, password_hash, now, max_attempts):
        challenge = self.password_reset_codes.find_one({"email": email})
        if not challenge or challenge["expires_at"] < now or challenge["attempts"] >= max_attempts:
            self.password_reset_codes.delete_one({"email": email})
            return False
        user = self.users.find_one({"email": email, "normalized_name": normalized_name})
        if not user or not secrets.compare_digest(challenge["otp_hash"], otp_hash):
            attempts = challenge["attempts"] + 1
            self.password_reset_codes.update_one(
                {"email": email, "otp_hash": challenge["otp_hash"],
                 "attempts": {"$lt": max_attempts}},
                {"$inc": {"attempts": 1}},
            )
            if attempts >= max_attempts:
                self.password_reset_codes.delete_one({"email": email})
            return False
        # Atomic: only one concurrent request can consume the code.
        consumed = self.password_reset_codes.find_one_and_delete({
            "email": email, "otp_hash": otp_hash, "expires_at": {"$gte": now},
            "attempts": {"$lt": max_attempts},
        })
        if not consumed:
            return False
        self.users.update_one(
            {"_id": user["_id"]},
            {"$set": {"password_hash": password_hash},
             "$inc": {"session_version": 1}},
        )
        return True

    def ping(self):
        self.client.admin.command("ping")
        self._ensure_indexes()
        return True

    # -------------------------------------------------------------- documents
    def create_document(self, filename, file_type, kind="document", data=None, owner_id=None):
        self._ensure_indexes()
        now = datetime.now(timezone.utc)
        file_id = self.files.upload_from_stream(filename, data) if data else None
        try:
            result = self.documents.insert_one({
                "filename": filename, "file_type": file_type, "kind": kind,
                "file_id": file_id, "created_at": now, "owner_id": owner_id,
            })
        except Exception:
            if file_id is not None:  # don't leave an orphaned GridFS file behind
                try:
                    self.files.delete(file_id)
                except Exception:
                    pass
            raise
        return str(result.inserted_id)

    def document_bytes(self, document_id, owner_id=None):
        document = self.documents.find_one(
            self._document_query(document_id, owner_id), sort=[("_id", -1)]
        )
        if not document or not document.get("file_id"):
            return None
        return self.files.open_download_stream(document["file_id"]).read()

    def document_info(self, document_id, owner_id=None):
        document = self.documents.find_one(
            self._document_query(document_id, owner_id), sort=[("_id", -1)]
        )
        if not document:
            return None
        return {"id": str(document["_id"]), "filename": document["filename"],
                "file_type": document["file_type"], "kind": document.get("kind", "document"),
                "owner_id": document.get("owner_id")}

    def insert_chunks(self, document_id, chunks):
        if not chunks:
            return
        object_id = self._id(document_id)
        if object_id is None:
            raise ValueError("Invalid document id")
        self.chunks.insert_many([
            {"document_id": object_id, "page": x.get("page", 0),
             "section": x.get("section", ""), "content": x["content"]}
            for x in chunks
        ])

    def all_chunks(self, owner_id=None):
        # One query for documents + one for all their chunks (was 1 + N queries).
        self._ensure_indexes()
        query = {"owner_id": owner_id} if owner_id is not None else {}
        documents = {
            d["_id"]: d for d in self.documents.find(query, {"filename": 1, "kind": 1}).sort("_id", 1)
        }
        if not documents:
            return []
        result = []
        cursor = self.chunks.find({"document_id": {"$in": list(documents)}}).sort(
            [("document_id", 1), ("_id", 1)]
        )
        for chunk in cursor:
            document = documents[chunk["document_id"]]
            result.append({
                "chunk_id": str(chunk["_id"]), "page": chunk.get("page", 0),
                "section": chunk.get("section", ""), "content": chunk["content"],
                "document_id": str(document["_id"]), "document": document["filename"],
                "kind": document.get("kind", "document"),
            })
        return result

    def _chunk_counts(self, document_ids):
        if not document_ids:
            return {}
        return {
            row["_id"]: row["n"] for row in self.chunks.aggregate([
                {"$match": {"document_id": {"$in": document_ids}}},
                {"$group": {"_id": "$document_id", "n": {"$sum": 1}}},
            ])
        }

    def _document_row(self, document, counts):
        return {"id": str(document["_id"]), "filename": document["filename"],
                "file_type": document["file_type"], "kind": document.get("kind", "document"),
                "created_at": document["created_at"].isoformat(),
                "chunks": counts.get(document["_id"], 0)}

    def list_documents(self, owner_id=None, conversation_id=None):
        self._ensure_indexes()
        query = {"owner_id": owner_id} if owner_id is not None else {}
        if conversation_id is not None:
            query["conversation_ids"] = conversation_id
        documents = list(self.documents.find(query).sort("created_at", -1))
        counts = self._chunk_counts([d["_id"] for d in documents])
        return [self._document_row(d, counts) for d in documents]

    def rename_document(self, document_id, filename, owner_id=None):
        object_id = self._id(document_id)
        if object_id is None:
            return False
        query = {"_id": object_id}
        if owner_id is not None:
            query["owner_id"] = owner_id
        result = self.documents.update_one(query, {"$set": {"filename": filename}})
        return result.matched_count > 0

    def delete_document(self, document_id, owner_id=None):
        object_id = self._id(document_id)
        if object_id is None:
            return False
        query = {"_id": object_id}
        if owner_id is not None:
            query["owner_id"] = owner_id
        document = self.documents.find_one(query)
        if not document:
            return False
        self.chunks.delete_many({"document_id": document["_id"]})
        self.documents.delete_one({"_id": document["_id"]})
        if document.get("file_id"):
            try:
                self.files.delete(document["file_id"])
            except Exception:
                logger.warning("Could not delete GridFS file for %s", document["_id"], exc_info=True)
        return True

    def document_count(self, owner_id=None):
        query = {"owner_id": owner_id} if owner_id is not None else {}
        return self.documents.count_documents(query)

    def chunk_count(self, owner_id=None):
        query = {"owner_id": owner_id} if owner_id is not None else {}
        ids = [doc["_id"] for doc in self.documents.find(query, {"_id": 1})]
        return self.chunks.count_documents({"document_id": {"$in": ids}}) if ids else 0

    # ---------------------------------------------------------- conversations
    def ensure_conversation(self, conversation_id, owner_id=None, title="New study session"):
        self._ensure_indexes()
        now = datetime.now(timezone.utc)
        document = {"$setOnInsert": {"title": title, "created_at": now,
                                     "updated_at": now, "owner_id": owner_id}}
        try:
            self.conversations.update_one({"_id": conversation_id}, document, upsert=True)
        except DuplicateKeyError:  # concurrent first request created it; that's fine
            pass
        conversation = self.conversations.find_one({"_id": conversation_id}, {"owner_id": 1})
        return bool(conversation and conversation.get("owner_id") == owner_id)

    def conversation_exists(self, conversation_id, owner_id):
        return self.conversations.find_one(
            {"_id": conversation_id, "owner_id": owner_id}, {"_id": 1}
        ) is not None

    def link_document_to_conversation(self, conversation_id, document_id, owner_id):
        object_id = self._id(document_id)
        if object_id is None:
            return False
        document = self.documents.find_one({"_id": object_id, "owner_id": owner_id})
        if not document or not self.conversation_exists(conversation_id, owner_id):
            return False
        self.documents.update_one(
            {"_id": document["_id"]},
            {"$addToSet": {"conversation_ids": conversation_id}},
        )
        return True

    def list_conversation_documents(self, conversation_id, owner_id):
        documents = list(self.documents.find({
            "owner_id": owner_id, "conversation_ids": conversation_id,
        }).sort("created_at", -1))
        counts = self._chunk_counts([d["_id"] for d in documents])
        return [self._document_row(d, counts) for d in documents]

    def add_message(self, conversation_id, role, content, owner_id=None, sources=None):
        if not self.ensure_conversation(conversation_id, owner_id):
            return False
        now = datetime.now(timezone.utc)
        self.conversations.update_one(
            {"_id": conversation_id, "owner_id": owner_id},
            {"$set": {"updated_at": now}},
        )
        self.messages.insert_one({"conversation_id": conversation_id, "role": role,
                                  "content": content, "sources": sources or [],
                                  "created_at": now})
        if role == "user":
            self.conversations.update_one(
                {"_id": conversation_id, "owner_id": owner_id, "title": "New study session"},
                {"$set": {"title": content.strip()[:60] or "New study session"}},
            )
        return True

    def get_messages(self, conversation_id, limit=12, owner_id=None, include_sources=False):
        query = {"_id": conversation_id}
        if owner_id is not None:
            query["owner_id"] = owner_id
        if not self.conversations.find_one(query, {"_id": 1}):
            return []
        # _id breaks ties: user + assistant messages can share the same millisecond.
        rows = list(self.messages.find({"conversation_id": conversation_id})
                    .sort([("created_at", -1), ("_id", -1)]).limit(limit))
        rows.reverse()
        messages = []
        for row in rows:
            message = {"role": row["role"], "content": row["content"]}
            if include_sources:
                message["sources"] = row.get("sources", [])
            messages.append(message)
        return messages

    def list_conversations(self, owner_id=None):
        self._ensure_indexes()
        query = {"owner_id": owner_id} if owner_id is not None else {}
        rows = list(self.conversations.find(query).sort("updated_at", -1))
        counts = {}
        if rows:
            counts = {
                row["_id"]: row["n"] for row in self.messages.aggregate([
                    {"$match": {"conversation_id": {"$in": [r["_id"] for r in rows]}}},
                    {"$group": {"_id": "$conversation_id", "n": {"$sum": 1}}},
                ])
            }
        return [{"id": row["_id"], "title": row["title"],
                 "created_at": row["created_at"].isoformat(),
                 "updated_at": row["updated_at"].isoformat(),
                 "message_count": counts.get(row["_id"], 0)}
                for row in rows]

    def rename_conversation(self, conversation_id, title, owner_id=None):
        query = {"_id": conversation_id}
        if owner_id is not None:
            query["owner_id"] = owner_id
        result = self.conversations.update_one(query, {"$set": {"title": title}})
        return result.matched_count > 0

    def delete_conversation(self, conversation_id, owner_id=None):
        query = {"_id": conversation_id}
        if owner_id is not None:
            query["owner_id"] = owner_id
        result = self.conversations.delete_one(query)
        if result.deleted_count:
            self.messages.delete_many({"conversation_id": conversation_id})
            # No owner filter here: it used to match owner_id=None documents only
            # when owner_id was None, and the conversation id is already unique.
            self.documents.update_many(
                {"conversation_ids": conversation_id},
                {"$pull": {"conversation_ids": conversation_id}},
            )
        return result.deleted_count > 0

    # ------------------------------------------------------------------ exams
    def save_exam(self, exam_id, owner_id, title, document_ids, questions):
        self._ensure_indexes()
        self.exams.insert_one({
            "_id": exam_id, "owner_id": owner_id, "title": title,
            "document_ids": document_ids, "questions": questions,
            "created_at": datetime.now(timezone.utc),
        })
        return self.get_exam(exam_id, owner_id)

    def get_exam(self, exam_id, owner_id):
        exam = self.exams.find_one({"_id": exam_id, "owner_id": owner_id})
        if not exam:
            return None
        return {
            "id": exam["_id"], "owner_id": exam["owner_id"], "title": exam["title"],
            "document_ids": exam["document_ids"], "questions": exam["questions"],
            "created_at": exam["created_at"].isoformat(),
        }

    def record_exam_answer(self, exam_id, owner_id, question_index, selected_index, confidence):
        self._ensure_indexes()
        exam = self.get_exam(exam_id, owner_id)
        if not exam or question_index < 0 or question_index >= len(exam["questions"]):
            return None
        question = exam["questions"][question_index]
        correct = selected_index == question["correctIndex"]
        self.exam_answers.update_one(
            {"owner_id": owner_id, "exam_id": exam_id, "question_index": question_index},
            {"$set": {
                "topic": question["topic"], "confidence": confidence,
                "correct": correct, "answered_at": datetime.now(timezone.utc),
            }},
            upsert=True,
        )
        return {
            "correct": correct, "explanation": question["explanation"],
            "source": question["source"], "correctIndex": question["correctIndex"],
            "topic": question["topic"],
        }

    def list_exams(self, owner_id):
        return [
            {"id": exam["_id"], "title": exam["title"], "document_ids": exam["document_ids"],
             "created_at": exam["created_at"].isoformat()}
            for exam in self.exams.find(
                {"owner_id": owner_id}, {"title": 1, "document_ids": 1, "created_at": 1}
            ).sort("created_at", -1)
        ]

    def add_knowledge_gap(self, gap_id, owner_id, topic, question, answer, sources=None):
        self.knowledge_gaps.insert_one({
            "_id": gap_id, "owner_id": owner_id, "topic": topic,
            "question": question, "answer": answer, "sources": sources or [],
            "created_at": datetime.now(timezone.utc),
        })
        return True

    def list_knowledge_gaps(self, owner_id):
        return [
            {"id": gap["_id"], "topic": gap["topic"], "question": gap["question"],
             "answer": gap["answer"], "sources": gap.get("sources", []),
             "created_at": gap["created_at"].isoformat()}
            for gap in self.knowledge_gaps.find({"owner_id": owner_id}).sort("created_at", -1)
        ]

    def topic_mastery(self, owner_id):
        attempts = [
            {
                "topic": attempt["topic"], "confidence": attempt["confidence"],
                "correct": attempt["correct"], "answered_at": attempt["answered_at"].isoformat(),
                "exam_id": attempt["exam_id"],
            }
            for attempt in self.exam_answers.find({"owner_id": owner_id}).sort("answered_at", 1)
        ]
        gaps = [{"topic": gap["topic"]} for gap in self.knowledge_gaps.find(
            {"owner_id": owner_id}, {"topic": 1}
        )]
        return _topic_mastery(attempts, gaps)