"""Grounded comment extraction, per-respondent theme counts and MCQ reconciliation."""

from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import tempfile

from .models import ModelError
from .themes import COMPARABLE_THEMES, EXTRACTION_SCHEMA, SENSITIVE, STANCES, SYSTEM_PROMPT, THEMES

PROMPT_VERSION = "comments-v1"
NO_FEEDBACK = re.compile(r"^(?:n/?a|none|nil|nothing|no(?: major)?(?: feedback| comments?| suggestions?| issues?)?|not applicable|[-.]+)[.!\s]*$", re.I)
INJECTION = re.compile(r"ignore.{0,30}(?:instructions|rules|prompt)|system prompt|mark (?:everything|all).{0,20}(?:positive|negative)", re.I)


def redact(text, terms=()):
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", text)
    text = re.sub(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", "[EMAIL]", text, flags=re.I)
    text = re.sub(r"https?://\S+", "[URL]", text, flags=re.I)
    text = re.sub(r"\b(?i:my name is|student name\s*:)\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,3}", "[NAME]", text)
    text = re.sub(r"\b(?:roll\s*(?:number|no\.?)|student\s*id)\s*[:#=-]?\s*[A-Z0-9_-]+", "[STUDENT_ID]", text, flags=re.I)
    text = re.sub(r"(?<!\w)\+?\d[\d ()-]{7,}\d(?!\w)", "[NUMBER]", text)
    for term in sorted({str(t).strip() for t in terms if str(t).strip()}, key=len, reverse=True):
        if len(term) >= 3:
            text = re.sub(r"(?<!\w)" + re.escape(term) + r"(?!\w)", "[NAME]", text, flags=re.I)
    return re.sub(r"\s+", " ", text).strip()


def split_text(text, size=2000, overlap=100):
    # No truncation: overlap prevents losing a point at an arbitrary boundary.
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            boundary = text.rfind(" ", start + size // 2, end)
            if boundary > start:
                end = boundary
        yield text[start:end]
        if end == len(text):
            break
        start = max(start + 1, end - overlap)


def validate_extraction(document, segments):
    if not isinstance(document, dict) or set(document) != {"items"} or not isinstance(document["items"], list):
        raise ModelError("Comment extraction must contain an items array")
    expected = {s["segment_id"]: s["text"] for s in segments}
    validated = {}
    for item in document["items"]:
        if not isinstance(item, dict) or set(item) != {"segment_id", "findings"}:
            raise ModelError("Malformed comment extraction item")
        sid = item["segment_id"]
        if not isinstance(sid, str) or sid not in expected or sid in validated:
            raise ModelError("Comment model returned unknown or duplicate evidence IDs")
        findings = item["findings"]
        if not isinstance(findings, list) or len(findings) > 12:
            raise ModelError("Invalid number of findings for a comment segment")
        accepted = []
        for f in findings:
            if not isinstance(f, dict) or set(f) != {"theme", "stance", "quote"}:
                raise ModelError("Malformed comment finding")
            if not isinstance(f["theme"], str) or f["theme"] not in THEMES or not isinstance(f["stance"], str) or f["stance"] not in STANCES:
                raise ModelError("Comment model returned an unsupported theme or stance")
            quote = f["quote"]
            if not isinstance(quote, str) or not 3 <= len(quote) <= 500 or quote not in expected[sid]:
                raise ModelError("Comment model returned a quote not grounded in its source segment")
            if f not in accepted:
                accepted.append(f)
        validated[sid] = accepted
    if set(validated) != set(expected):
        raise ModelError("Comment model omitted one or more segments; analysis stopped to avoid silently dropping feedback")
    return validated


# Conservative offline option: explicitly heuristic, not a language model.
RULE_PATTERNS = {
    "deadline_clustering": r"deadlines?.{0,45}(?:together|cluster|last month|same week)|(?:projects?|assignments?).{0,45}(?:last month|same week)",
    "workload": r"\bworkload\b|too many assignments|too much work",
    "project_time": r"(?:time|weeks?).{0,30}(?:project)|project.{0,30}(?:time|weeks?)",
    "practical_learning": r"\blabs?\b|hands.on|practical learning",
    "coding_practice": r"coding practice|code on paper|leetcode|programming practice",
    "debugging": r"\bdebug(?:ging)?\b",
    "code_examples": r"code examples|pieces of code|poorly written code",
    "resource_access": r"\bslides?\b|learning resources|resource sharing|lecture notes",
    "pace_fast": r"\brushed\b|too fast|pace.{0,10}fast",
    "pace_slow": r"too slow|pace.{0,10}slow",
    "pacing": r"\bpacing\b|\bpace\b|well.paced",
    "grading_consistency": r"biased|unfair|inconsistent.{0,20}(?:grad|mark)|(?:grad|mark).{0,25}(?:inconsistent|normalis|normaliz)|favou?ritism",
    "rubrics": r"\brubrics?\b|answer keys?|marking explanations",
    "marking_turnaround": r"(?:marked|graded|returned).{0,20}(?:late|slow|timely)|marking turnaround",
    "assessment_balance": r"(?:more|fewer|less|many|number of|without|no|only|two|2).{0,20}\bexams?\b|exam.free|weightage|exam.only",
    "exam_difficulty": r"(?:exam|quiz).{0,20}(?:hard|easy|difficult)|(?:hard|easy|difficult).{0,20}(?:exam|quiz)",
    "memorization": r"memori[sz]|cramming|mugging|mug up|mugging up",
    "curriculum_relevance": r"(?:topics?|content).{0,20}(?:relevant|irrelevant|unnecessary)|(?:relevant|irrelevant|unnecessary).{0,20}(?:topics?|content)",
    "topic_depth": r"too much content|too many topics|depth of|topic coverage|foundational concepts|proof practice",
    "research_opportunities": r"research|papers? production",
    "guest_lectures": r"guest lectures?|industry speakers?",
    "teaching_clarity": r"explanations?|explained|teaching methods",
    "engagement": r"engaging|interesting|creative|discussions?|unmotivating",
    "ta_support": r"\bTAs?\b|teaching assistants?",
    "instructor_support": r"approachable|responsive|instructor support|office hours",
    "syllabus_coverage": r"syllabus|course content",
}
POSITIVE = re.compile(r"\b(?:good|great|helpful|useful|clear|interesting|effective|excellent|enjoyed|supportive|well|creative|engaging)\b|helped|reinforced", re.I)
NEGATIVE = re.compile(r"\b(?:poor|bad|rushed|excessive|unclear|unfair|biased|difficult|unmotivating|confusing|inconsistent|overloaded)\b|too (?:much|many|fast|slow)|not (?:clear|useful|helpful|available)|deadlines?.{0,45}(?:together|cluster)|not provided|relied on memor|reliance on memor", re.I)
SUGGESTION = re.compile(r"\b(?:more|fewer|less|should|could|please|need|needs|wish|recommend|suggest|reduce|increase|provide|add|spread)\b|would help", re.I)


class RulesExtractor:
    name = "rules"
    model = "offline-keywords-v1"
    calls = 0

    def extract(self, segments):
        result = []
        for segment in segments:
            findings = []
            for sentence in re.split(r"(?<=[.!?])\s+|[;\n]|\bbut\b|\bhowever\b", segment["text"], flags=re.I):
                sentence = sentence.strip()
                if len(sentence) < 3 or NO_FEEDBACK.fullmatch(sentence) or INJECTION.search(sentence):
                    continue
                stance = "suggestion" if SUGGESTION.search(sentence) else "negative" if NEGATIVE.search(sentence) else "positive" if POSITIVE.search(sentence) else "neutral"
                for theme, pattern in RULE_PATTERNS.items():
                    match = re.search(pattern, sentence, re.I)
                    if not match:
                        continue
                    if theme in {"pace_fast", "pace_slow"} and re.search(r"\b(?:not|never)\s+(?:too\s+)?(?:fast|slow|rushed)\b", sentence, re.I):
                        continue
                    if theme == "pacing" and any(f["theme"] in {"pace_fast", "pace_slow"} for f in findings):
                        continue
                    start = max(0, match.start() - 150)
                    quote = sentence[start:start + 500]
                    findings.append({"theme": theme, "stance": stance, "quote": quote})
            # Split_text bounds a segment; excessive classification is rejected rather than silently dropped.
            if len(findings) > 12:
                raise ModelError("Offline classifier found too many points in one segment; use Gemini or shorten the source comment")
            result.append({"segment_id": segment["segment_id"], "findings": findings})
        return {"items": result}


class CommentAnalyzer:
    def __init__(self, extractor, *, cache_dir=None, batch_size=5, redact_terms=()):
        if not isinstance(batch_size, int) or not 1 <= batch_size <= 10:
            raise ValueError("Comment batch size must be between 1 and 10")
        self.extractor = extractor
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.batch_size = batch_size
        self.redact_terms = tuple(redact_terms)
        self.cache_hits = 0
        self._memory_cache = {}

    def _key(self, segment):
        data = [PROMPT_VERSION, self.extractor.name, self.extractor.model, SYSTEM_PROMPT,
                EXTRACTION_SCHEMA, segment]
        return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

    def _load(self, segment):
        key = self._key(segment)
        if key in self._memory_cache:
            self.cache_hits += 1
            return self._memory_cache[key]
        path = self.cache_dir / (key + ".json") if self.cache_dir else None
        if path and path.exists():
            try:
                found = validate_extraction(json.loads(path.read_text()), [segment])[segment["segment_id"]]
            except (OSError, json.JSONDecodeError, ModelError):
                raise ModelError("An extraction cache file is invalid; remove the comment cache or use --no-cache") from None
            self._memory_cache[key] = found
            self.cache_hits += 1
            return found
        return None

    def _save(self, segment, findings):
        key = self._key(segment)
        self._memory_cache[key] = findings
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            document = {"items": [{"segment_id": segment["segment_id"], "findings": findings}]}
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.cache_dir, delete=False) as handle:
                json.dump(document, handle, ensure_ascii=False)
                temporary = Path(handle.name)
            temporary.replace(self.cache_dir / (key + ".json"))

    def process(self, comments, stats, total, *, min_responses=5, majority_threshold=0.5,
                min_mentions=2, known_names=()):
        segments = {}
        sources = defaultdict(list)
        reviewed = []
        usable_respondents = set()
        skipped = 0
        for index, comment in enumerate(comments, 1):
            text = redact(comment["text"], self.redact_terms + tuple(known_names))
            comment_id = f"comment_{index:05}"
            if not text or NO_FEEDBACK.fullmatch(text):
                skipped += 1
                continue
            usable_respondents.add(comment["response_number"])
            if INJECTION.search(text):
                reviewed.append({"comment_id": comment_id, "reason": "Possible instructions embedded in feedback; treated as untrusted data"})
            for part in split_text(text):
                sid = hashlib.sha256(part.encode()).hexdigest()[:24]
                segments[sid] = {"segment_id": sid, "text": part}
                sources[sid].append({"comment_id": comment_id, "response_number": comment["response_number"], "field": comment["field"]})
        extracted = {}
        pending = []
        for segment in segments.values():
            cached = self._load(segment)
            if cached is not None:
                extracted[segment["segment_id"]] = cached
            else:
                pending.append(segment)
        for start in range(0, len(pending), self.batch_size):
            batch = pending[start:start + self.batch_size]
            found = validate_extraction(self.extractor.extract(batch), batch)
            for segment in batch:
                findings = found[segment["segment_id"]]
                extracted[segment["segment_id"]] = findings
                self._save(segment, findings)
        # Per-respondent sets prevent repeated comments/segments inflating support.
        buckets = defaultdict(lambda: {"respondents": set(), "evidence": []})
        unclassified = []
        for sid, findings in extracted.items():
            if not findings:
                unclassified.extend({**s, "quote": segments[sid]["text"]} for s in sources[sid])
            for finding in findings:
                key = (finding["theme"], finding["stance"])
                bucket = buckets[key]
                for source in sources[sid]:
                    bucket["respondents"].add(source["response_number"])
                    evidence = {**source, "quote": finding["quote"]}
                    if evidence not in bucket["evidence"]:
                        bucket["evidence"].append(evidence)
        theme_reports = []
        stats_by_id = {s["question_id"]: s for s in stats}
        for (theme, stance), bucket in sorted(buckets.items()):
            label, qids = THEMES[theme]
            count = len(bucket["respondents"])
            links = []
            for qid in qids:
                s = stats_by_id.get(qid)
                if not s or s["applicable_responses"] < min_responses:
                    continue
                pos = s["positive_percentage"] > majority_threshold * 100
                neg = s["negative_percentage"] > majority_threshold * 100
                relation = "context_only"
                if stance in {"negative", "positive"} and theme in COMPARABLE_THEMES:
                    matching = pos if stance == "positive" else neg
                    opposing = neg if stance == "positive" else pos
                    relation = "broadly_consistent" if matching else "different_signal" if opposing else "no_majority"
                links.append({"question_id": qid, "relation": relation})
            theme_reports.append({
                "theme_id": f"{theme}:{stance}", "theme": theme, "label": label, "stance": stance,
                "respondent_count": count, "total_respondents": total,
                "percentage_of_all_respondents": 100 * count / total,
                "commenting_respondents": len(usable_respondents),
                "percentage_of_commenting_respondents": 100 * count / len(usable_respondents),
                "majority_of_all_respondents": total >= min_responses and count / total > majority_threshold,
                "recurring": count >= min_mentions,
                "requires_review": self.extractor.name == "rules" or theme in SENSITIVE or theme == "other",
                "mcq_links": links, "evidence": bucket["evidence"],
            })
        # Both stances remain visible, even when they come from the same respondent.
        for theme in theme_reports:
            theme["opposing_comment_count"] = sum(t["respondent_count"] for t in theme_reports
                if t["theme"] == theme["theme"] and (t["stance"], theme["stance"]) in {("positive", "negative"), ("negative", "positive")})
        return {
            "backend": self.extractor.name, "model": self.extractor.model,
            "total_comment_boxes": len(comments), "empty_or_no_feedback_boxes": skipped,
            "substantive_commenting_respondents": len(usable_respondents),
            "unique_segments": len(segments), "themes": theme_reports,
            "unclassified_segments": unclassified, "review_flags": reviewed,
            "notes": [
                "Theme support counts each retained respondent once per theme and stance; silence is not agreement.",
                "Quotes are best-effort redacted, not guaranteed anonymous; model classification needs human review.",
                "Offline keyword classification has limited language/negation coverage and needs review."
                if self.extractor.name == "rules" else "Gemini classification is grounded in verbatim excerpts but can still misinterpret meaning.",
            ],
        }


def combined_summary(mcq_summary, analysis, total, *, min_responses=5, limit=3):
    """Append deterministic comment claims; model never writes statistics or prose."""
    if total < min_responses:
        return mcq_summary, []
    themes = [t for t in analysis["themes"] if t["recurring"] and t["stance"] != "neutral" and t["theme"] != "other"]
    # Give room to both praise and improvement requests when both exist.
    ranked = sorted(themes, key=lambda t: (-t["respondent_count"], {"negative": 0, "suggestion": 1, "positive": 2}[t["stance"]], t["theme"]))
    selected = ranked[:limit]
    if selected and not any(t["stance"] == "positive" for t in selected):
        praise = next((t for t in ranked if t["stance"] == "positive"), None)
        if praise and len(selected) == limit:
            selected[-1] = praise
    claims = []
    for t in selected:
        count = t["respondent_count"]
        verb = {"positive": "praised", "negative": "raised concerns about", "suggestion": "suggested changes to"}[t["stance"]]
        text = f"{count}/{total} respondents {verb} {t['label']} in comments"
        if t["theme"] in SENSITIVE:
            text += " (reported perceptions requiring review)"
        if t["opposing_comment_count"]:
            text += f", with contrasting views also present ({t['opposing_comment_count']}/{total})"
        if any(link["relation"] == "different_signal" for link in t["mcq_links"]):
            text += ", differing from the related MCQ majority"
        claims.append({"text": text, "kind": "comment_" + t["stance"], "theme_ids": [t["theme_id"]], "question_ids": []})
    if not claims:
        return mcq_summary, []
    return mcq_summary.rstrip(".") + "; written feedback: " + "; ".join(c["text"] for c in claims) + ".", claims
