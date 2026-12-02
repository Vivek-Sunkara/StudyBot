# StudyRAG: Multimodal AI Study Assistant

## Project Report

**Assignment:** AI-powered study assistant

**Project name:** StudyRAG

**Technology:** Next.js, FastAPI, Python, pandas, OpenCV, SQLite/MongoDB, and optional Groq tool-calling

**Prepared for:** HR and technical evaluation

---

## 1. Introduction

StudyRAG is a **Retrieval-Augmented Generation (RAG) multimodal AI study assistant** designed to help students organize learning material, search uploaded resources, ask grounded questions, analyze datasets, and work with images and videos from one interface.

RAG is the core of the project. Instead of asking a language model to answer from general memory, StudyRAG first retrieves relevant passages from the user's uploaded study material and then uses those passages as context for the response. This makes the assistant useful for private notes, course material, and assignment documents that are not part of a general model's training knowledge.

The project combines a modern web frontend with a Python backend. Users can upload PDF, DOCX, TXT, Markdown, and CSV files, then interact with the uploaded material through a chat interface. The RAG pipeline extracts, cleans, chunks, indexes, and retrieves relevant information from the user's study material before an optional language model produces a natural-language response.

A major design goal was to keep factual and computational work deterministic wherever possible. The language model is responsible for understanding the user's intent and selecting an appropriate tool, while Python performs calculations, CSV analysis, document processing, and computer-vision operations. This separation reduces hallucination risk and demonstrates a practical AI engineering pattern: **LLM for orchestration, deterministic code for execution**.

The project was developed as an assignment to demonstrate full-stack development, backend API design, retrieval-augmented generation, data analysis, multimodal processing, tool calling, persistence, testing, and deployment awareness.

---

## 2. What Was Used

### 2.1 Frontend

- **Next.js and React:** Used to build the interactive single-page study workspace.
- **TypeScript:** Used for typed frontend state, message objects, uploaded-document metadata, conversations, and API responses.
- **React Markdown:** Used to render assistant responses with headings, lists, code blocks, and tables.
- **Responsive CSS:** Used to support desktop and mobile layouts, theme switching, fixed chat composition, and scrollable conversations.

### 2.2 Backend

- **FastAPI:** Provides the REST API for chat, uploads, translation, documents, library items, conversations, and media analysis.
- **Uvicorn:** Runs the FastAPI application locally.
- **Pydantic:** Validates incoming API request data such as chat messages, translation requests, and rename operations.
- **Python:** Coordinates routing, data storage, document processing, retrieval, tool execution, and fallback behavior.

### 2.3 Retrieval and document processing

- **Retrieval-Augmented Generation (RAG):** Grounds answers in the user's uploaded study material instead of relying only on general model knowledge.
- **TF-IDF/BM25-style lexical retrieval:** Finds relevant passages from indexed documents without requiring downloaded embedding models.
- **PyMuPDF:** Extracts text from PDF files.
- **python-docx:** Extracts text from DOCX files.
- **Native text processing:** Handles TXT and Markdown files.
- **Chunking with overlap:** Splits longer documents into manageable passages while preserving context between chunks.

### 2.4 Data analysis

- **pandas:** Performs actual CSV and dataframe operations.
- Supported operations include column inspection, previews, descriptions, data types, missing-value counts, unique values, value counts, filtering, sorting, grouping, aggregation, mean, median, sum, minimum, maximum, count, standard deviation, correlation, quantiles, and creating a modified CSV column.

### 2.5 Image and video processing

- **OpenCV:** Performs deterministic image and video analysis.
- **Pillow:** Loads and normalizes image files.
- **NumPy:** Supports numerical image and video calculations.
- The system can measure brightness, contrast, sharpness, edge density, contours, frame changes, scene changes, dimensions, duration, FPS, and sampled frames.

### 2.6 Language model integration

- **Groq API:** Optional integration for natural-language generation, image descriptions, translation, and tool calling.
- The application remains useful without an API key because deterministic retrieval, calculation, CSV analysis, and pixel-level image/video analysis continue to work locally.

### 2.7 Storage and deployment

- **SQLite:** Local fallback database for documents, extracted chunks, uploaded file data, and chat history.
- **MongoDB and GridFS:** Supported for persistent production storage.
- **Vercel:** Supported deployment target for the Next.js frontend and FastAPI backend.
- **Environment variables:** Used for API keys, model names, database configuration, upload limits, and retrieval settings.

---

## 3. System Architecture

### 3.1 RAG architecture

The RAG pipeline is the central information flow for document-based questions:

1. **Ingest:** The user uploads a PDF, DOCX, TXT, or Markdown study file.
2. **Extract:** The backend extracts readable text and page information.
3. **Chunk:** Long text is divided into overlapping passages.
4. **Index:** Tokens, term frequencies, and document frequencies are prepared for search.
5. **Retrieve:** A user's question is scored against the indexed passages using BM25-style lexical retrieval.
6. **Augment:** The highest-ranked passages are added to the model's private context.
7. **Generate:** The assistant writes a direct answer grounded in the retrieved material.

This retrieve-then-generate design is why the project is called StudyRAG. It gives the assistant access to the user's current learning material without requiring the material to be hard-coded into the model.

The application follows this general flow:

1. The user uploads study material or asks a question through the Next.js interface.
2. The FastAPI backend validates the request.
3. Uploaded documents are parsed and divided into searchable chunks.
4. The chunks and original file data are stored in SQLite or MongoDB.
5. The query router identifies whether the request is conversational, a calculation, a data-analysis request, a document question, or an explanation request.
6. Relevant document passages are retrieved when retrieval is appropriate.
7. For supported tasks, the LLM selects a tool such as `calculate` or `analyze_data`.
8. Python executes the selected operation using controlled local code.
9. The result is returned to the LLM for a clear user-facing answer.
10. The conversation and answer can be stored for later access.

### Architectural principle

The system does not ask the language model to invent numerical results or directly execute arbitrary Python code. Instead:

- The LLM identifies intent, relevant columns, and the required operation.
- The backend validates the requested operation and file.
- Python or pandas performs the actual computation.
- The final answer is generated from the verified result.

This is safer, easier to test, and more reliable than allowing unrestricted model-generated code execution.

---

## 4. Main Features

### 4.1 Chat with study sources

**What it does:** Users can ask questions about uploaded study material through a conversational interface.

**Why it was included:** Students usually need answers in context rather than a separate search result page. A chat interface makes the system easier to use for revision, clarification, and follow-up questions.

**How it works:**

1. The user's question is sent to the FastAPI chat endpoint.
2. The router determines the type of request.
3. The retrieval engine searches indexed document chunks.
4. Relevant context is passed to the response layer.
5. The assistant generates a direct answer and can include source information.
6. Conversation messages are saved when a conversation ID is provided.

**Value demonstrated:** This feature shows API integration, state management, retrieval, prompt design, source grounding, and user-oriented response generation.

---

### 4.2 Document upload and indexing

**Supported formats:** PDF, DOCX, TXT, Markdown, and CSV.

**Why it was included:** A study assistant must work with the material a student already has. Supporting multiple common formats makes the project more practical and demonstrates file-processing skills.

**How it works:**

- The frontend uploads the file using `multipart/form-data`.
- The backend checks the extension and upload size.
- PDF and DOCX files are converted into text.
- TXT and Markdown files are decoded and cleaned.
- Text is split into overlapping chunks.
- Chunks are stored with document and page information.
- The original file is retained for later CSV analysis or media processing.

**Why chunk overlap matters:** Overlap reduces the chance that an important sentence is split across two chunks and loses its context during retrieval.

---

### 4.3 Retrieval-augmented generation

**What it does:** Retrieves relevant passages from the user's own study material before generating an answer.

**Why it was included:** A general language model may know a topic but may not know the user's uploaded notes, syllabus, or private material. Retrieval grounds the answer in the user's content.

**How it works:**

- The document text is tokenized.
- Term frequency and document frequency statistics are built.
- Candidate chunks are scored using BM25-style lexical scoring.
- The highest-ranked passages are selected.
- The selected passages are supplied as private context to the answer generator.

**Important design decision:** The project deliberately uses deterministic lexical retrieval rather than requiring a downloaded embedding model. This keeps setup lightweight, reduces external model dependencies, and makes the retrieval behavior easier to inspect and test.

---

### 4.4 PDF, DOCX, TXT, and Markdown extraction

**What it does:** Converts common study file formats into searchable text.

**Why it was included:** It demonstrates that the system is not limited to one file type and can operate as a real study workspace.

**How it works:**

- PDFs are processed page by page with PyMuPDF.
- DOCX paragraphs are collected with python-docx.
- TXT and Markdown files are decoded with UTF-8 handling.
- Text is cleaned and divided into chunks.

**Result:** Retrieved answers can retain document and page context, making responses more useful for study and review.

---

### 4.5 CSV and dataframe analysis

**What it does:** Allows users to ask natural-language questions about uploaded CSV files.

**Why it was included:** Data analysis is a strong demonstration of the difference between an AI assistant that only generates text and one that can perform verifiable computation.

**How it works:**

1. The router identifies analytical language such as average, mean, median, sum, total, count, correlation, or dataset.
2. The LLM selects the operation and relevant column names.
3. The backend confirms that the requested file is an uploaded CSV.
4. pandas loads the CSV with a row limit.
5. The selected operation is executed in Python.
6. The verified result is returned to the response layer.

**Supported basic pandas-style operations:**

- `columns`: list column names
- `summary`: return rows, columns, data types, missing values, and descriptive statistics
- `describe`: produce descriptive statistics
- `head` and `tail`: preview rows
- `dtypes`: inspect column types
- `unique_values`: list distinct values
- `value_counts`: count occurrences
- `missing_values`: count missing values
- `filter`: select rows matching a value
- `sort`: sort rows by a column
- `group_mean`: calculate group means
- `group_agg`: calculate group mean, sum, median, min, max, count, or standard deviation
- `mean`, `median`, `sum`, `min`, `max`, `count`, and `std`: calculate numeric statistics
- `corr`: calculate correlation between two numeric columns
- `quantile`: calculate a requested percentile
- `create_column`: create a modified CSV using a numeric multiplier

**Example:** If a CSV contains a column named `original_bytes`, a user can ask for the average of `original bytes`. The system normalizes the wording, identifies the matching column, and pandas calculates the result.

**Why this feature creates a strong impression:** It shows practical AI orchestration, data validation, pandas knowledge, safe execution, natural-language column matching, and the ability to extend from one hard-coded example to a reusable analysis tool.

---

### 4.6 Calculator tool

**What it does:** Performs arithmetic and selected mathematical operations through a restricted evaluator.

**Why it was included:** Mathematical answers should be computed rather than guessed by a language model.

**How it works:**

- The LLM identifies a calculation request.
- The calculator parses the expression into a Python AST.
- Only approved operators and functions are allowed.
- Unsupported code, imports, attributes, and arbitrary execution are rejected.

**Supported examples:**

- Addition, subtraction, multiplication, division
- Floor division, modulus, and powers
- Square root and absolute value
- Rounding, floor, and ceiling
- Trigonometric and logarithmic functions
- Basic statistics such as mean, median, and standard deviation
- Constants such as pi, e, and tau

**Security benefit:** The calculator does not use Python `eval`. AST validation provides a controlled boundary around executable operations.

---

### 4.7 Image analysis

**What it does:** Performs deterministic analysis of uploaded images.

**Why it was included:** It demonstrates multimodal processing while clearly separating measurable computer-vision results from human-level visual interpretation.

**How it works:**

- Pillow loads the image.
- NumPy converts it into an RGB array.
- OpenCV calculates grayscale values, brightness, contrast, sharpness, edges, and contours.
- The backend returns structured measurements and an assessment such as low, moderate, or high brightness, sharpness, and edge density.
- When Groq vision is configured, a separate factual image description can also be generated and indexed for later retrieval.

**Boundary:** The deterministic image pipeline does not claim to perform general OCR, speech recognition, or human-level scene understanding.

---

### 4.8 Video analysis

**What it does:** Analyzes sampled video frames and detects measurable visual changes.

**Why it was included:** Video processing makes the project more complete as a multimodal assistant and demonstrates frame sampling, resource control, and temporal analysis.

**How it works:**

- OpenCV opens the video.
- The backend reads FPS, frame count, duration, width, and height.
- A limited number of frames are sampled across the video.
- Each sample is analyzed for brightness and edge density.
- Consecutive sampled frames are compared to estimate scene change.

**Boundary:** The feature does not claim to transcribe audio or understand every object, action, or spoken word in a video.

---

### 4.9 Library and conversation management

**What it does:** Provides a workspace for uploaded files and previous chats.

**Implemented actions:**

- View uploaded documents and media
- Rename library items
- Delete library items
- View previous conversations
- Open previous conversations
- Rename conversations
- Delete conversations
- Start a new chat

**Why it was included:** A study assistant is more useful when it preserves continuity. This feature turns the project from a one-time demo into a reusable workspace.

---

### 4.10 Multilingual responses and translation

**What it does:** Detects common scripts and supports response-language selection for English, Telugu, Hindi, and Tamil.

**Why it was included:** Students may learn and ask questions in different languages. The feature also demonstrates internationalization and language-aware backend behavior.

**How it works:**

- The backend detects the script of the incoming request when no language is selected.
- The frontend allows the user to select a response language.
- Existing conversation messages can be translated through the optional language model integration.
- Markdown structure, formulas, citations, and code are instructed to remain intact during translation.

---

### 4.11 Responsive user interface and themes

**What it does:** Provides a responsive chat workspace for desktop and mobile users.

**Implemented interface behavior:**

- Desktop sidebar navigation
- Mobile bottom navigation
- Dark and light themes
- Fixed message composer
- Scrollable conversation area
- Upload controls for documents, images, and videos
- Markdown response rendering
- Loading and status states
- Source display for grounded answers

**Why it was included:** User experience is part of a complete product. A strong backend is less valuable if users cannot comfortably navigate, upload material, and continue a long conversation.

---

## 5. Tool Calling in Detail

### 5.1 What tool calling means in this project

Tool calling allows the language model to select a named backend function instead of trying to perform every task through generated text.

The available tools are:

1. **`calculate`**
2. **`analyze_data`**

The model receives a schema describing each tool, its purpose, required arguments, and allowed analysis operations. It returns a structured tool call. The backend validates the call, executes the corresponding Python function, and sends the result back into the model conversation.

### 5.2 Tool-calling sequence

```text
User question
    |
    v
Query router identifies the request
    |
    v
LLM selects calculate or analyze_data
    |
    v
Backend validates file, operation, and parameters
    |
    v
Python executes the deterministic operation
    |
    v
Verified result is returned to the LLM
    |
    v
User receives a readable answer
```

### 5.3 Why tool calling was kept

Tool calling was kept because it provides a practical division of responsibility:

- Natural language is handled by the model.
- File and column selection can be inferred from the user's wording.
- Numerical and dataframe operations are handled by trusted Python code.
- The same tool can support many questions without writing one special handler per question.
- Tool inputs and outputs can be logged for debugging and evaluation.

### 5.4 Safety controls

The tool-calling layer includes several controls:

- Only registered tool names are accepted.
- The calculator uses an AST-based allowlist rather than arbitrary `eval`.
- CSV files must exist in the uploaded document store.
- CSV analysis is limited to approved operations.
- Requested columns are validated against the actual dataframe.
- Numeric analysis converts values with pandas and handles invalid values as missing.
- CSV loading has a maximum row limit.
- Uploaded files have a maximum size limit.
- The language model is not allowed to execute arbitrary Python source code.

### 5.5 How the tool-calling feature can be improved further

Future improvements could include:

- Returning a structured analysis plan before execution.
- Showing the selected operation and columns in the user interface.
- Adding multi-condition filters such as greater-than, less-than, and date ranges.
- Supporting joins between two uploaded CSV files.
- Adding chart generation for distributions, trends, and correlations.
- Adding a downloadable analysis report.
- Adding stronger schema validation for every tool parameter.
- Recording tool latency, failures, and successful operations for observability.

---

## 6. Strongest Working Features

The following parts currently provide the strongest demonstration of engineering ability and are likely to create the best impression in a recruitment review.

### 6.1 Deterministic CSV analysis with LLM orchestration

This is the strongest feature because it goes beyond chatbot text generation. The model interprets the question, but pandas calculates the result. It demonstrates a modern and responsible AI architecture with clear boundaries.

### 6.2 Safe calculator execution

The calculator shows security awareness. Instead of passing arbitrary text to Python execution, the system parses and validates allowed syntax. This is a strong example of thinking about misuse and attack surfaces.

### 6.3 Retrieval over private user documents

The RAG pipeline demonstrates that the assistant can work with user-provided study material rather than only answering generic questions. Chunking, lexical scoring, source metadata, and fallback behavior show understanding of the full retrieval workflow.

### 6.4 Multimodal processing with honest boundaries

The image and video features demonstrate practical computer vision while clearly documenting what the system does not do. Being explicit about limitations is a positive engineering quality because it avoids overclaiming model capability.

### 6.5 Full-stack integration

The project is not only a Python script or a UI mockup. It connects a Next.js frontend, FastAPI backend, persistence layer, file upload pipeline, LLM integration, tool execution, and responsive user experience.

### 6.6 Optional service architecture

The application can run local deterministic functionality without a Groq key and can use MongoDB for persistent deployment. This separation improves portability and demonstrates awareness of local development versus production deployment.

---

## 7. Features That Create the Best Recruiter Impression

From a recruitment perspective, the project communicates the following strengths:

- **Practical AI engineering:** The AI is connected to real tools and data rather than being only a prompt demo.
- **Backend fundamentals:** FastAPI endpoints, validation, exception handling, storage, and file processing are implemented.
- **Data engineering:** pandas operations are validated against real uploaded CSV contents.
- **Security awareness:** The calculator has an allowlist and avoids unrestricted code execution.
- **Product thinking:** The system includes library management, chat history, responsive design, loading states, and file-size limits.
- **Responsible communication:** The project documents limitations around OCR, speech recognition, and visual understanding.
- **Deployment awareness:** SQLite is available for local use, while MongoDB is supported for persistent environments and Vercel deployment.
- **Testing mindset:** Regression tests cover routing, retrieval, calculator behavior, language detection, CSV fallback behavior, and core dataframe operations.

The strongest way to present the project in an interview is to explain the design decision clearly:

> "I used the language model for intent understanding and tool selection, but I kept calculation and data analysis inside deterministic Python functions. This allowed the system to answer naturally while keeping numerical results verifiable."

---

## 8. Testing and Validation

The project includes automated tests for:

- Safe arithmetic evaluation
- Blocking unsupported calculator code
- Script and language detection
- Document extraction
- Retrieval ranking
- Relevant-sentence fallback behavior
- Query routing
- Document summary retrieval
- Conversation history
- CSV column detection
- CSV average calculation
- Core pandas-style analysis operations

The data-analysis engine has also been directly verified with sample CSV input for column listing, mean, median, sum, grouped aggregation, and sorting.

A Windows-specific SQLite temporary-file cleanup issue can affect some tests during teardown when a database connection remains locked. This is an environment cleanup concern rather than a failure of the CSV analysis logic. Production configuration is intended to use MongoDB for persistent deployment.

---

## 9. Current Limitations

The project intentionally has several boundaries:

- CSV uploads are limited in size and row count to protect serverless execution.
- The lexical retriever may be less semantically flexible than an embedding-based retriever.
- Images are not treated as general human-level visual understanding.
- Video analysis does not transcribe speech or understand all events.
- Translation requires the optional language model service.
- Persistent production storage requires MongoDB configuration.
- The CSV tool currently focuses on common single-file dataframe operations rather than full analytical notebook functionality.

These limitations are documented to make the system's behavior clear and trustworthy.

---

## 10. Future Improvements

The next improvements I would prioritize are:

1. Add charts and downloadable reports for CSV analysis.
2. Add advanced filter expressions and date-aware analysis.
3. Add multi-file joins and dataset comparison.
4. Add semantic embeddings as an optional retrieval mode.
5. Add end-to-end browser tests for upload, chat, and library workflows.
6. Improve test database lifecycle handling on Windows.
7. Add structured logging and metrics for tool calls and API latency.
8. Add authentication and per-user data isolation for production use.
9. Add background jobs for larger video processing tasks.
10. Add a visible analysis trace showing the selected file, operation, columns, and verified result.

---

## 11. Conclusion

StudyRAG demonstrates a complete AI-enabled application rather than an isolated model experiment. It combines a responsive Next.js interface, FastAPI services, document retrieval, deterministic data analysis, safe arithmetic, computer vision, optional language-model orchestration, persistence, and deployment configuration.

The most important engineering decision was separating reasoning from execution. The language model helps understand the user's request and select the correct operation, while Python performs the actual calculation or dataframe work. This approach makes the application more reliable, testable, explainable, and easier to extend.

As an assignment project, StudyRAG demonstrates the ability to:

- Design and implement a full-stack application
- Integrate AI services with deterministic backend tools
- Process multiple file formats
- Build retrieval over private documents
- Perform real pandas-based data analysis
- Apply basic security controls to computation
- Create a responsive user-facing product
- Document limitations and future engineering work

This combination of product thinking, practical AI integration, backend engineering, and responsible system design is the primary value of the project.
