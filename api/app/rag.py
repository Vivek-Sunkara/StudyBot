import math
import re
import unicodedata
from collections import Counter

TOKEN_RE = re.compile(r"[^\W_]+(?:['’][^\W_]+)*", re.UNICODE)
STOP_WORDS = frozenset(
    "a an and are as at be but by can could did do does for from give has have how "
    "i if in is it me more of on or say should tell that the their them this to was "
    "what when where which who why with you your".split()
)

def tokenize(text):
    tokens = []
    normalized_text = unicodedata.normalize("NFKC", text)
    for value in TOKEN_RE.findall(normalized_text):
        token = value.casefold()
        if token.endswith(("'s", "’s")):
            token = token[:-2]
        if token in STOP_WORDS:
            continue
        if len(token) > 4 and token.endswith("ies"):
            token = token[:-3] + "y"
        elif len(token) > 5 and token.endswith(("ches", "shes", "xes", "zes", "sses")):
            token = token[:-2]
        elif len(token) > 3 and token.endswith("s") and not token.endswith(("ss", "us", "is")):
            token = token[:-1]
        if token not in STOP_WORDS:
            tokens.append(token)
    return tokens

class RAG:
    def __init__(self, db, top_k=5):
        self.db = db
        self.top_k = top_k
        self.profiles = {}

    def invalidate(self):
        self.profiles.clear()

    def build(self, owner_id=None):
        docs = self.db.all_chunks(owner_id=owner_id)
        tfs = []
        lengths = []
        for d in docs:
            searchable_text = " ".join((
                d["content"], d.get("section", ""), d.get("document", ""),
            ))
            tf = Counter(tokenize(searchable_text))
            tfs.append(tf)
            lengths.append(sum(tf.values()))
        self.profiles[owner_id] = {
            "docs": docs,
            "tfs": tfs,
            "lengths": lengths,
        }

    def search(self, query, include_all=False, kinds=None, owner_id=None, document_ids=None, limit=None):
        if owner_id not in self.profiles:
            self.build(owner_id)
        profile = self.profiles[owner_id]
        if not profile["docs"]:
            return []
        candidates = [
            (document, profile["tfs"][index], profile["lengths"][index])
            for index, document in enumerate(profile["docs"])
            if (not kinds or document.get("kind", "document") in kinds)
            and (not document_ids or str(document.get("document_id")) in document_ids)
        ]
        if include_all:
            requested = min(max(1, limit if limit is not None else self.top_k), len(candidates))
            groups = {}
            for candidate in candidates:
                document, _, _ = candidate
                groups.setdefault(str(document.get("document_id")), []).append(candidate)
            group_ids = list(groups)
            quotas = {group_id: 0 for group_id in group_ids}
            while sum(quotas.values()) < requested:
                for group_id in group_ids:
                    if quotas[group_id] < len(groups[group_id]):
                        quotas[group_id] += 1
                        if sum(quotas.values()) == requested:
                            break
            sampled = []
            for group_id in group_ids:
                group = groups[group_id]
                quota = quotas[group_id]
                indexes = (
                    [len(group) // 2]
                    if quota == 1
                    else [round(i * (len(group) - 1) / (quota - 1)) for i in range(quota)]
                )
                sampled.extend(group[index] for index in indexes)
            return [
                dict(document, score=1.0)
                for document, _, _ in sampled
            ]
        q = set(tokenize(query))
        n = len(candidates)
        if not q or not n:
            return []
        document_frequencies = {
            term: sum(term in tf for _, tf, _ in candidates)
            for term in q
        }
        average_length = sum(length for _, _, length in candidates) / n or 1
        scored = []
        k1, b = 1.5, 0.75
        for d, tf, length in candidates:
            score = 0.0
            for term in q:
                f = tf.get(term, 0)
                if not f:
                    continue
                df = document_frequencies[term]
                idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
                denom = f + k1 * (1 - b + b * length / average_length)
                score += idf * f * (k1 + 1) / denom
            score += 0.05 * len(q.intersection(tf))
            if score:
                item = dict(d)
                item["score"] = score
                scored.append(item)
        return sorted(scored, key=lambda x: x["score"], reverse=True)[:self.top_k]

    def fallback(self, query, results, language):
        if not results:
            if language == "Telugu":
                return "మీ ప్రశ్నకు సంబంధించిన సమాచారం Knowledge Base లో దొరకలేదు."
            if language == "Hindi":
                return "इस प्रश्न से संबंधित जानकारी Knowledge Base में नहीं मिली।"
            return "I could not find sufficiently relevant information in the knowledge base."
        query_terms = set(tokenize(query))
        relevant = []
        passages = []
        for result in results:
            sentences = [part.strip() for part in re.split(
                r"(?<=[.!?])\s+|\n+", result["content"]
            ) if part.strip()]
            passages.append((result, sentences))
            ranked = sorted(
                sentences,
                key=lambda sentence: len(query_terms.intersection(tokenize(sentence))),
                reverse=True,
            )
            selected = [sentence for sentence in ranked[:2]
                        if query_terms.intersection(tokenize(sentence))]
            if selected:
                relevant.append((result, selected))
        if not relevant:
            relevant = [
                (result, sentences[:2])
                for result, sentences in passages[:2]
                if sentences
            ]
            if not relevant:
                if language == "Telugu":
                    return "మీ ప్రశ్నకు సంబంధించిన సమాచారం Knowledge Base లో దొరకలేదు."
                if language == "Hindi":
                    return "इस प्रश्न से संबंधित जानकारी Knowledge Base में नहीं मिली।"
                return "I could not find sufficiently relevant information in the knowledge base."
            intro = {
                "Telugu": "దొరికిన సమీప మూల భాగాలు (ఇవి మీ ప్రశ్నకు పూర్తిగా సమాధానం ఇవ్వకపోవచ్చు):",
                "Hindi": "मिले-जुले सबसे निकट के स्रोत अंश (इनसे आपके प्रश्न का पूरा उत्तर न भी मिले):",
            }.get(language, "Closest passages found (they may not answer every part of your question):")
        else:
            intro = {
                "Telugu": "Knowledge Base నుండి లభించిన సంబంధిత సమాచారం:",
                "Hindi": "Knowledge Base से मिली संबंधित जानकारी:",
            }.get(language, "Relevant information retrieved from the knowledge base:")
        return intro + "\n\n" + "\n\n".join(
            f"[{i}] {result['document']} (page {result['page']}): {' '.join(sentences)}"
            for i, (result, sentences) in enumerate(relevant, 1)
        )
