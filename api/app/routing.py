import re


GREETING_RE = re.compile(
    r"^(?:hi|hello|hey|how are you(?: doing)?|good morning|good afternoon|good evening|"
    r"namaste|नमस्ते|नमस्कार|హాయ్|నమస్కారం)"
    r"(?:[!.?,\s].*)?$", re.IGNORECASE)
EXPLANATION_RE = re.compile(
    r"\b(explain|simplify|clarify|give examples?|provide examples?|"
    r"explain further|explain it more|in detail|clearly)\b", re.IGNORECASE)
FOLLOW_UP_RE = re.compile(
    r"^(?:(?:why|how|what|where|when|who|which)\s*[?.!]*|"
    r"explain it more|explain further|what about .+|"
    r"give (?:an )?example|simplify (?:this|that|it)|tell me more|"
    r"(?:what|why|how|where|when|who|which)\b.{0,80}\b"
    r"(?:it|this|that|they|them|these|those|its|their|above)\b.*)$",
    re.IGNORECASE)
CALCULATOR_RE = re.compile(
    r"\b(?:calculate|compute|evaluate|what is)\b.*"
    r"(?:\d|pi\b|tau\b|sqrt\b|sin\b|cos\b|tan\b|log\b)",
    re.IGNORECASE)
DOCUMENT_RE = re.compile(
    r"\b(?:document|notes?|material|uploaded|source|according to|"
    r"in the (?:text|file|document))\b", re.IGNORECASE)
SUMMARY_RE = re.compile(
    r"\b(?:summar(?:y|ize|ise|ized|ised)|overview|give me the gist)\b",
    re.IGNORECASE,
)
VIDEO_REFERENCE_RE = re.compile(
    r"\b(?:this|that|attached|uploaded|my)\s+(?:video|clip|footage|recording)\b|"
    r"\b(?:in|inside|within)\s+(?:this|that|the|my|attached|uploaded)\s+"
    r"(?:video|clip|footage|recording)\b",
    re.IGNORECASE,
)
IMAGE_REFERENCE_RE = re.compile(
    r"\b(?:this|that|attached|uploaded|my)\s+(?:image|picture|photo|diagram|figure)\b|"
    r"\b(?:in|inside|within)\s+(?:this|that|the|my|attached|uploaded)\s+"
    r"(?:image|picture|photo|diagram|figure)\b",
    re.IGNORECASE,
)
DATA_REFERENCE_RE = re.compile(
    r"\b(?:csv|dataframe|data frame|dataset|pandas|dtype|data type|missing values)\b|\.csv\b",
    re.IGNORECASE,
)
DATA_FIELD_REQUEST_RE = re.compile(
    r"\b(?:column names?|headers?|row count|number of rows)\b|"
    r"\b(?:list|show|name)\b.{0,40}\b(?:columns?|headers?|rows?)\b",
    re.IGNORECASE,
)
DATA_OPERATION_RE = re.compile(
    r"\b(?:count|average|avg|mean|median|sum|total|min(?:imum)?|max(?:imum)?|"
    r"std(?:dev)?|correlation|quantile|unique|describe|head|tail)\b",
    re.IGNORECASE,
)
DATA_FIELD_OPERATION_RE = re.compile(
    r"\b(?:count|average|avg|mean|median|sum|total|min(?:imum)?|max(?:imum)?|"
    r"std(?:dev)?|correlation|quantile|unique)\b.{0,40}"
    r"\b(?:columns?|headers?|rows?)\b",
    re.IGNORECASE,
)
SNAKE_CASE_COLUMN_RE = re.compile(r"\b[a-z][a-z0-9]*_[a-z0-9_]+\b", re.IGNORECASE)


def is_data_query(query):
    return bool(
        DATA_FIELD_REQUEST_RE.search(query)
        or DATA_FIELD_OPERATION_RE.search(query)
        or (
            DATA_OPERATION_RE.search(query)
            and (
                DATA_REFERENCE_RE.search(query)
                or SNAKE_CASE_COLUMN_RE.search(query)
            )
        )
    )


def classify_query(query, has_history=False):
    if GREETING_RE.match(query.strip()):
        return "conversation"
    if is_data_query(query):
        return "data"
    if CALCULATOR_RE.search(query):
        return "calculator"
    if FOLLOW_UP_RE.match(query.strip()) and has_history:
        return "explanation"
    if EXPLANATION_RE.search(query):
        return "explanation"
    if DOCUMENT_RE.search(query):
        return "document"
    return "general"


def retrieval_query(query, history, route):
    if route == "explanation" and history:
        previous_user = next(
            (item["content"] for item in reversed(history) if item["role"] == "user"),
            "",
        )
        if previous_user:
            return f"{previous_user}\n{query}"
    return query

def requests_document_summary(query):
    return bool(SUMMARY_RE.search(query) and DOCUMENT_RE.search(query))

def requested_media_kind(query):
    if VIDEO_REFERENCE_RE.search(query):
        return "video"
    if IMAGE_REFERENCE_RE.search(query):
        return "image"
    return None

def calculator_expression(query):
    match = re.search(r"(?:calculate|compute|evaluate|what is)\s+(.+?)(?:\?|$)", query, re.IGNORECASE)
    return match.group(1).strip() if match else query.strip()