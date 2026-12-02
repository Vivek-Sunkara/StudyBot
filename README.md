# StudyRAG

A real multimodal RAG study assistant built with Next.js + FastAPI.

## No pretrained supporting models

This project does not use Whisper, CLIP, BERT, Sentence Transformers, Qwen-VL, LLaVA,
OCR models, embedding models, or downloaded pretrained models.

The supporting pipeline is deterministic:
- TF-IDF/BM25-style lexical retrieval
- PDF/DOCX/TXT/MD extraction
- safe AST calculator
- OpenCV image analysis
- OpenCV video frame/scene analysis
- Unicode script detection

An optional Groq LLM is used for natural-language generation, local calculator tool
calling, and image description. When configured, image descriptions are indexed in
SQLite and can be used by later RAG questions. Without a Groq key, deterministic RAG
and pixel-level image analysis still work, but the system cannot identify image
content or describe objects and scenes.

## Run

Python 3.12+:

    python -m venv .venv
    # Windows: .venv\Scripts\activate
    # Linux/macOS: source .venv/bin/activate
    pip install -r requirements.txt

Copy `.env.example` to `.env` (`Copy-Item .env.example .env` in PowerShell) and set
`MONGODB_URI` and `MONGODB_DATABASE` for persistent library and chat data. You may
also set `GROQ_API_KEY`.
For image descriptions, optionally set `GROQ_VISION_MODEL` (the default is
`qwen/qwen3.8-27b`).

Authentication supports account registration, sign-in, and email OTP password
recovery. Configure `AUTH_SECRET` with a randomly generated value of at least 32
characters, plus `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, and
`SMTP_FROM_EMAIL` to deliver reset codes. Use SMTP port `465` for implicit TLS;
other ports use STARTTLS. Reset codes expire after 10 minutes and allow five
verification attempts. Without SMTP configured, password-reset email delivery
is unavailable. For Gmail, enable 2-Step Verification and use a Google App
Password as `SMTP_PASSWORD` (not the normal account password); set
`SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`, and use the Gmail address for both
`SMTP_USERNAME` and `SMTP_FROM_EMAIL`. Restart FastAPI after changing `.env`.
Documents, conversations, exams, saved gaps, and mastery history are scoped to
the signed-in account.

The chat retrieves chunks from the user's documents and streams grounded answers
with source references. Chat uses `GROQ_CHAT_MODEL` (default
`openai/gpt-oss-20b`) to reduce response latency; set `GROQ_MODEL` to choose the
exam-generation and translation model. Set `GROQ_EXAM_MODEL` to override the
exam model; if that model request fails, exam generation makes one attempt with
`GROQ_CHAT_MODEL` (or `openai/gpt-oss-20b`). Large or rate-limited requests are
retried with fewer, shorter retrieved chunks before the model fallback. Both
require `GROQ_API_KEY`. Exam
generation requires at least one indexed text document and will not create
questions when the model is unavailable. Exams identify major topics in the
selected retrieved chunks and generate the chosen 5 to 10 questions for each topic
in grounded batches. Exam attempts and confidence-weighted
topic mastery are stored alongside the user's other data.
If the Next.js server and FastAPI service run on different hosts, set
`STUDYRAG_API_URL` to the FastAPI base URL so streaming chat and exam generation
can reach the authenticated API.

Install Node dependencies from the repository root:

    npm install

Run API directly:

From the repository root, with the project virtual environment activated:

    python -m uvicorn api.index:app --reload --port 8000

Or use Vercel locally so frontend and FastAPI share one origin:

    npm install -g vercel
    vercel dev

## Test

    pytest -q

## Deployment

Vercel can deploy Next.js and FastAPI together. Set `MONGODB_URI`, `MONGODB_DATABASE`,
`GROQ_API_KEY`, `GROQ_MODEL`, `AUTH_SECRET`, and the SMTP settings above as Vercel
environment variables. Add the deployment network access rule in MongoDB Atlas.

The included 4 MB upload limit is deliberate because serverless request payloads
are constrained. For large production video uploads, use direct object storage and
asynchronous processing.

SQLite is retained as a local fallback when `MONGODB_URI` is not set. MongoDB stores
documents, images, videos, and previous chat sessions for deployed environments.
On Vercel, the SQLite fallback uses `/tmp` and is ephemeral, so configure MongoDB for
persistent data.

## Multimodal boundary

Text and documents are fully searchable. Images and videos always receive
deterministic computer-vision analysis. With Groq vision configured, images also
receive a factual visual description that is added to the knowledge base for RAG.
The system does not pretend to perform arbitrary OCR, speech transcription, or
human-level visual understanding, and it does not describe images when the vision
service is unavailable.
Images and videos always receive deterministic computer-vision analysis. With Groq
vision configured, images also receive a factual visual description that is added to
the knowledge base for RAG. The system does not pretend to perform arbitrary OCR,
speech transcription, or human-level visual understanding, and it does not describe
images when the vision service is unavailable.
