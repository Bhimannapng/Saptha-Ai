"""Lightweight deterministic university domain guard and intent pre-classifier."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable


OFF_TOPIC_POLITE_REPLY = (
    "I’m Saptha AI, your Sapthagiri NPS University assistant. "
    "I can help with university and student-related questions."
)

_GREETING_EXACT = {
    "hi",
    "hii",
    "hello",
    "hey",
    "helo",
    "good morning",
    "good afternoon",
    "good evening",
    "thanks",
    "thank you",
    "thx",
    "ok thanks",
    "bye",
    "goodbye",
    "help",
    "who are you",
    "what can you do",
}

_STRONG_UNIVERSITY_PATTERNS = [
    r"\b(saptha|sapthagiri|snpsu|university|college|campus|institute|department|dept)\b",
    r"\b(class|classes|lecture|lectures|lab|labs|period|periods|timetable|time table|schedule)\b",
    r"\b(subject|subjects|course|courses|syllabus|module|unit|credits|textbook)\b",
    r"\b(room|classroom|classrooms|hall|block|floor|cabin|library|sports|proctor|mentor|mentee|pwm)\b",
    r"\b(exam|exams|examination|examinations|seat|seating|hall ticket|cie|see|ia|viva|practical)\b",
    r"\b(srn|usn|branch|section|semester|sem|batch|advisor|faculty|professor|teacher|sir|madam|hod|dean|registrar)\b",
    r"\b(notice|circular|calendar|holiday|vacation|working day|assignment|submission|due date)\b",
    r"\b(question bank|important questions|notes|lecture notes|attendance|shortage|cgpa|sgpa|marks|score|result|results|backlog|revaluation)\b",
    r"\b(fee|fees|tuition|dues|pending|scholarship|hostel|mess|transport|bus|fine|challan|receipt|bonafide)\b",
    r"\b(id card|office|contact|email|phone|internship|placement|rules|ordinance|regulation)\b",
    r"\b(first class|last class|next class|current class)\b",
    r"\buploaded\s*(?:document|doc|pdf|file|sheet|excel)\b",
]

_WEAK_TIME_ACADEMIC_PATTERNS = [
    r"\bwhat\s+do\s+i\s+have\s+(today|tomorrow|next|on\s+\w+)\b",
    r"\bwhat\s+is\s+(?:my|our)\s+.*\b(today|tomorrow|mon|monday|tue|tuesday|wed|wednesday|thu|thur|thursday|fri|friday|sat|saturday)\b",
    r"\b\d{1,2}(?:[:.]\d{2})?\s*(?:am|pm)\b",
]

_OFF_TOPIC_SIGNALS = [
    r"\b(cricket|ipl|football|fifa|soccer|nba|match score|world cup|who will win)\b",
    r"\b(weather|forecast|temperature|rain today|humidity|climate)\b",
    r"\b(movie|film|song|lyrics|album|netflix|celebrity|actor|actress)\b",
    r"\b(story|poem|joke|riddle|meme|horoscope|zodiac)\b",
    r"\b(stock price|crypto|bitcoin|share market|trading)\b",
    r"\b(recipe|cook|biryani|pizza|dinner)\b",
    r"\b(prime minister|president|election|politics|war)\b",
]


@dataclass
class GuardDecision:
    """Routing decision for incoming student chat input."""

    category: str  # "greeting" | "off_topic" | "university"
    reply: str | None = None


def evaluate_question_domain(
    question: str,
    known_subjects: Iterable[str] = (),
    known_doc_titles: Iterable[str] = (),
    known_search_cues: Iterable[str] = (),
) -> GuardDecision:
    """Classify greetings, university questions, and off-topic queries without spending AI tokens."""
    normalized = re.sub(r"[^\w\s:./-]", " ", (question or "").lower()).strip()
    normalized = re.sub(r"\s+", " ", normalized)

    if not normalized:
        return GuardDecision(
            category="greeting",
            reply="Please ask a question about your Sapthagiri NPS University classes, timetable, exams, or uploaded documents.",
        )

    stripped_punct = re.sub(r"[^\w\s]", "", normalized).strip()
    if stripped_punct in _GREETING_EXACT or re.match(r"^(hi+|hello+|hey+)\b(\s+saptha(\s+ai)?)?$", stripped_punct):
        return GuardDecision(
            category="greeting",
            reply=(
                "Hello! I’m Saptha AI, your Sapthagiri NPS University assistant. "
                "Ask me about your next class, weekly timetable, exam seating, notices, syllabus, or uploaded academic documents."
            ),
        )

    if "thank" in stripped_punct and len(stripped_punct) <= 25:
        return GuardDecision(
            category="greeting",
            reply="You’re welcome! Let me know whenever you need anything about your university schedule or documents.",
        )

    has_strong_uni = any(re.search(pat, normalized) for pat in _STRONG_UNIVERSITY_PATTERNS)
    if not has_strong_uni:
        for term in known_subjects:
            t_clean = (term or "").strip().lower()
            if len(t_clean) >= 2 and re.search(rf"\b{re.escape(t_clean)}\b", normalized):
                has_strong_uni = True
                break

    if has_strong_uni:
        return GuardDecision(category="university")

    if any(re.search(pat, normalized) for pat in _OFF_TOPIC_SIGNALS):
        return GuardDecision(category="off_topic", reply=OFF_TOPIC_POLITE_REPLY)

    _generic_cue_stopwords = {
        "list", "sheet", "file", "info", "data", "details", "detail", "table",
        "document", "documents", "report", "records", "record", "version",
        "update", "updated", "final", "draft", "copy", "page", "pages", "form",
        "what", "where", "when", "which", "who", "whom", "whose", "will", "have",
        "tell", "show", "give", "about", "today", "tomorrow", "yesterday",
        "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
        "morning", "evening", "next", "last", "this", "that", "with", "from",
        "your", "their", "here", "there", "directory", "name", "section", "department",
    }
    if known_doc_titles or known_search_cues:
        for cue in (*known_doc_titles, *known_search_cues):
            for token in re.findall(r"[a-z]{4,}", (cue or "").lower()):
                if token in _generic_cue_stopwords:
                    continue
                if re.search(rf"\b{re.escape(token)}\b", normalized):
                    return GuardDecision(category="university")

    if any(re.search(pat, normalized) for pat in _WEAK_TIME_ACADEMIC_PATTERNS):
        return GuardDecision(category="university")

    return GuardDecision(category="off_topic", reply=OFF_TOPIC_POLITE_REPLY)
