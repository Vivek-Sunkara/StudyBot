import heapq
import math
import re
import threading
import time
import unicodedata
from collections import Counter, defaultdict
from functools import lru_cache

# Combining marks / vowel signs (matras) are NOT matched by \w in Python's re,
# so Telugu, Hindi, Arabic and Thai words used to be split into fragments.
# The ranges below keep them inside the word (U+0964/0965 danda are punctuation).
_MARKS = "\u0300-\u036f\u064b-\u065f\u0900-\u0963\u0966-\u0dff\u0e00-\u0e7f\u200c\u200d"
_WORD = f"[\\w{_MARKS}]"  # underscores are turned into spaces in tokenize()
TOKEN_RE = re.compile(f"{_WORD}+(?:['\u2019\\-]{_WORD}+)*", re.UNICODE)
_POSSESSIVE_RE = re.compile("['\u2019]s$")

STOP_WORDS = frozenset(
    "a an and are as at be but by can could did do does for from give has have how "
    "i if in is it me more of on or say should tell that the their them this to was "
    "what when where which who why with you your "
    # Hindi
    "है हैं था थे थी का के की को में से पर और यह वह एक भी क्या कैसे कौन कब कहाँ क्यों "
    # Telugu
    "ఏమిటి ఏది ఎలా ఎందుకు ఎప్పుడు ఎక్కడ ఈ ఆ ఒక మరియు లో కు ని యొక్క అని".split()
)

NOT_FOUND_MESSAGES = {
    "Telugu": "మీ ప్రశ్నకు సంబంధించిన సమాచారం Knowledge Base లో దొరకలేదు.",
    "Hindi": "इस प्रश्न से संबंधित जानकारी Knowledge Base में नहीं मिली।",
}
DEFAULT_NOT_FOUND = "I could not find sufficiently relevant information in the knowledge base."
INTRO_MESSAGES = {
    "Telugu": "Knowledge Base నుండి లభించిన సంబంధిత సమాచారం:",
    "Hindi": "Knowledge Base से मिली संबंधित जानकारी:",
}
DEFAULT_INTRO = "Relevant information retrieved from the knowledge base:"

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?\u0964\u0965])\s+|\n+")
_DEFINITION_QUERY_RE = re.compile(
    r"\b(?:what\s+(?:is|are)|define|definition\s+of|meaning\s+of)\b",
    re.IGNORECASE,
)
_DEFINITION_SENTENCE_RE = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*\s+)?(?:an?|the)?\s*"
    r"(?P<subject>[\w-]+(?:\s+[\w-]+){0,5})\s+"
    r"(?:is|are|means|refers to|defined as)\b",
    re.IGNORECASE,
)
_PLACEHOLDER_SECTION = "Data file"  # CSV placeholder chunks must never be retrieved as text


def _undouble(token):
    return token[:-1] if len(token) > 3 and token[-1] == token[-2] and token[-1] not in "lsz" else token


@lru_cache(maxsize=100_000)
def _stem(token):
    """Light, symmetric stemmer (applied to both documents and queries)."""
    if not (token.isascii() and token.isalpha()):
        return token
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 5 and token.endswith(("ches", "shes", "xes", "sses")):
        token = token[:-2]
    elif len(token) > 3 and token.endswith("s") and not token.endswith(("ss", "us", "is")):
        token = token[:-1]
    if len(token) > 6 and token.endswith("ing"):
        token = _undouble(token[:-3])
    elif len(token) > 5 and token.endswith("ed"):
        token = _undouble(token[:-2])
    if len(token) > 4 and token.endswith("e"):
        token = token[:-1]
    return token


def tokenize(text):
    text = unicodedata.normalize("NFKC", text or "").casefold().replace("_", " ")
    tokens = []
    for value in TOKEN_RE.findall(text):
        value = _POSSESSIVE_RE.sub("", value)
        pieces = [value]
        if "-" in value:  # "machine-learning" must match "machine" and "learning"
            pieces.extend(part for part in value.split("-") if part)
        for piece in pieces:
            if piece in STOP_WORDS:
                continue
            token = _stem(piece)
            if token and token not in STOP_WORDS:
                tokens.append(token)
    return tokens


class RAG:
    """In-memory BM25 index, cached per owner.

    * invalidation is per owner (an upload by one user no longer rebuilds
      everybody else's index);
    * an inverted index means only documents containing a query term are scored;
    * a TTL makes multi-instance / serverless deployments self-heal, since
      invalidate() can only clear the cache of the current process.
    """

    def __init__(self, db, top_k=5, ttl_seconds=300):
        self.db = db
        self.top_k = top_k
        self.ttl = ttl_seconds
        self.profiles = {}
        self._lock = threading.RLock()
        self._build_locks = {}
        self._generation = 0

    # ------------------------------------------------------------------ cache
    def invalidate(self, owner_id=None):
        with self._lock:
            self._generation += 1
            if owner_id is None:
                self.profiles.clear()
            else:
                self.profiles.pop(owner_id, None)
                self.profiles.pop(None, None)  # the "all owners" profile is stale too

    def _profile(self, owner_id):
        with self._lock:
            profile = self.profiles.get(owner_id)
            if profile and time.monotonic() - profile["built_at"] < self.ttl:
                return profile
            build_lock = self._build_locks.setdefault(owner_id, threading.Lock())
        with build_lock:  # avoid several threads rebuilding the same index
            with self._lock:
                profile = self.profiles.get(owner_id)
                if profile and time.monotonic() - profile["built_at"] < self.ttl:
                    return profile
            return self.build(owner_id)

    def build(self, owner_id=None):
        with self._lock:
            generation = self._generation
        docs = [
            d for d in self.db.all_chunks(owner_id=owner_id)
            if d.get("section") != _PLACEHOLDER_SECTION
        ]
        tfs, lengths = [], []
        postings = defaultdict(list)
        for index, d in enumerate(docs):
            searchable_text = " ".join((
                d.get("content") or "", d.get("section") or "", d.get("document") or "",
            ))
            tf = Counter(tokenize(searchable_text))
            tfs.append(tf)
            lengths.append(sum(tf.values()))
            for term, freq in tf.items():
                postings[term].append((index, freq))
        profile = {
            "docs": docs, "tfs": tfs, "lengths": lengths,
            "postings": dict(postings), "total_length": sum(lengths),
            "built_at": time.monotonic(),
        }
        with self._lock:
            if generation == self._generation:  # not invalidated while we were building
                self.profiles[owner_id] = profile
        return profile

    # ----------------------------------------------------------------- lookups
    def sources(self, owner_id=None, document_ids=None):
        """Set of (chunk_id, document_id, document, page) for validating citations."""
        wanted = {str(i) for i in document_ids} if document_ids else None
        return {
            (str(d["chunk_id"]), str(d["document_id"]), d["document"], d["page"])
            for d in self._profile(owner_id)["docs"]
            if wanted is None or str(d["document_id"]) in wanted
        }

    def search(self, query, include_all=False, kinds=None, owner_id=None,
               document_ids=None, limit=None):
        profile = self._profile(owner_id)
        docs = profile["docs"]
        if not docs:
            return []
        size = max(1, limit) if limit is not None else self.top_k
        definition_query = bool(_DEFINITION_QUERY_RE.search(query))
        if limit is None and definition_query:
            size += 2
        wanted = {str(i) for i in document_ids} if document_ids else None
        kinds = set(kinds) if kinds else None
        filtered = wanted is not None or kinds is not None
        if filtered:
            allowed = [
                i for i, d in enumerate(docs)
                if (kinds is None or d.get("kind", "document") in kinds)
                and (wanted is None or str(d.get("document_id")) in wanted)
            ]
        else:
            allowed = range(len(docs))
        n = len(allowed)
        if not n:
            return []

        if include_all:
            return self._sample(docs, allowed, min(size, n))

        q = set(tokenize(query))
        if not q:
            return []
        allowed_set = set(allowed) if filtered else None
        lengths = profile["lengths"]
        total_length = sum(lengths[i] for i in allowed) if filtered else profile["total_length"]
        average_length = (total_length / n) or 1
        k1, b = 1.5, 0.75
        scores = defaultdict(float)
        matched = defaultdict(int)
        for term in q:
            posting = profile["postings"].get(term)
            if not posting:
                continue
            if allowed_set is not None:
                posting = [(i, f) for i, f in posting if i in allowed_set]
            df = len(posting)
            if not df:
                continue
            idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
            for i, f in posting:
                denom = f + k1 * (1 - b + b * lengths[i] / average_length)
                scores[i] += idf * f * (k1 + 1) / denom
                matched[i] += 1
        if definition_query:
            topic_terms = q - {"defin", "definition", "meaning"}
            for i in scores:
                best_definition_match = 0.0
                for sentence in _SENTENCE_SPLIT_RE.split(docs[i].get("content") or ""):
                    definition = _DEFINITION_SENTENCE_RE.search(sentence)
                    if not definition:
                        continue
                    subject_terms = set(tokenize(definition.group("subject")))
                    overlap = len(topic_terms.intersection(subject_terms))
                    if overlap:
                        coverage = overlap / max(1, len(topic_terms))
                        precision = overlap / max(1, len(subject_terms))
                        best_definition_match = max(
                            best_definition_match, 1.0 + coverage + precision,
                        )
                scores[i] += best_definition_match
        top = heapq.nlargest(
            size, ((score + 0.05 * matched[i], -i) for i, score in scores.items())
        )
        return [dict(docs[-neg_i], score=score) for score, neg_i in top if score]

    @staticmethod
    def _sample(docs, allowed, requested):
        """Evenly spread `requested` chunks over the selected documents (for summaries)."""
        groups = {}
        for i in allowed:
            groups.setdefault(str(docs[i].get("document_id")), []).append(i)
        quotas = {group_id: 0 for group_id in groups}
        remaining = requested
        while remaining:
            progressed = False
            for group_id, members in groups.items():
                if remaining and quotas[group_id] < len(members):
                    quotas[group_id] += 1
                    remaining -= 1
                    progressed = True
            if not progressed:
                break
        sampled = []
        for group_id, members in groups.items():
            quota = quotas[group_id]
            if not quota:
                continue
            positions = (
                [len(members) // 2] if quota == 1
                else [round(k * (len(members) - 1) / (quota - 1)) for k in range(quota)]
            )
            sampled.extend(members[p] for p in positions)
        return [dict(docs[i], score=1.0) for i in sampled]

    # ---------------------------------------------------------------- fallback
    def fallback(self, query, results, language, summary=False):
        not_found = NOT_FOUND_MESSAGES.get(language, DEFAULT_NOT_FOUND)
        if not results:
            return not_found
        query_terms = set(tokenize(query))
        relevant = []
        passages = []
        seen = set()
        for result in results:
            sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(result["content"]) if s.strip()]
            passages.append((result, sentences))
            if summary:  # summaries have no keyword overlap; take the opening sentences
                selected = [s for s in sentences[:2] if s not in seen]
            else:
                scored = [
                    (len(query_terms.intersection(tokenize(s))), -position, s)
                    for position, s in enumerate(sentences)
                ]
                best = heapq.nlargest(2, (item for item in scored if item[0] > 0))
                # keep the original reading order, drop sentences repeated by chunk overlap
                selected = [
                    s for _, neg_pos, s in sorted(best, key=lambda item: -item[1])
                    if s not in seen
                ]
            if selected:
                seen.update(selected)
                relevant.append((result, selected))
        if not relevant:
            relevant = [
                (result, sentences[:2])
                for result, sentences in passages[:2]
                if sentences
            ]
            if not relevant:
                return not_found
            intro = {
                "Telugu": "దొరికిన సమీప మూల భాగాలు (ఇవి మీ ప్రశ్నకు పూర్తిగా సమాధానం ఇవ్వకపోవచ్చు):",
                "Hindi": "मिले-जुले सबसे निकट के स्रोत अंश (इनसे आपके प्रश्न का पूरा उत्तर न भी मिले):",
            }.get(
                language,
                "Closest passages found (they may not answer every part of your question):",
            )
        else:
            intro = INTRO_MESSAGES.get(language, DEFAULT_INTRO)
        lines = []
        for i, (result, sentences) in enumerate(relevant, 1):
            page = f" (page {result['page']})" if result.get("page") else ""
            lines.append(f"[{i}] {result['document']}{page}: {' '.join(sentences)}")
        return intro + "\n\n" + "\n\n".join(lines)