"""Lightweight rule-based university document classifier before Gemini fallback."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class ClassificationDecision:
    """Result of deterministic rule-based document classification."""

    category: str
    confidence: str  # "high" | "medium" | "low"
    needs_ai_classification: bool
    reason: str


_CATEGORY_RULES: list[tuple[str, list[tuple[str, int]]]] = [
    (
        "exam_seating",
        [
            (r"\bseating\s*(arrangement|plan|allotment)?\b", 6),
            (r"\bseat\s*(no|number)\b", 5),
            (r"\bseat\b", 3),
            (r"\bhall\s*(ticket|no|number)\b", 3),
            (r"\b\d{2}suu[a-z]{2,8}\d{3,4}\b", 1),
            (r"\broom\s*(no|number)?\b", 2),
            (r"\binvigilator\b", 3),
        ],
    ),
    (
        "timetable",
        [
            (r"\bday\s*/?\s*time\b", 5),
            (r"\bcourse\s*allocation\b", 4),
            (r"\bclass\s*advisor\b", 3),
            (r"\btime\s*table\b", 3),
            (r"\b(tea|lunch)\s*break\b", 3),
            (r"\bperiod\b", 2),
            (r"\b(mon|tue|wed|thur|fri|sat)\b", 2),
        ],
    ),
    (
        "exam_timetable",
        [
            (r"\bexam(ination)?\s*(time\s*table|schedule|date\s*sheet)\b", 5),
            (r"\b(cie|see|ia)\s*(exam|schedule|timetable)\b", 4),
            (r"\bqp\s*code\b", 3),
            (r"\b(forenoon|afternoon|fn|an)\b", 2),
        ],
    ),
    (
        "exam_document",
        [
            (r"\bexam(ination)?\s*(instructions|guidelines|rules|notification)\b", 5),
            (r"\bhall\s*ticket\s*(instructions|rules)\b", 4),
            (r"\bmalpractice\b", 4),
            (r"\bquestion\s*paper\s*pattern\b", 3),
        ],
    ),
    (
        "proctor_directory",
        [
            (r"\bproctor\s*(directory|list|details|allotment|system)?\b", 6),
            (r"\bmentor\s*(list|allotment|details)\b", 4),
            (r"\bassigned\s*(sections?|students?|mentees?)\b", 3),
        ],
    ),
    (
        "fee_rules",
        [
            (r"\bfee\s*(structure|rules|circular|payment|status|dues|pending|balance|waiver)\b", 6),
            (r"\bpending\s*(fees?|amount|dues|balance)\b", 6),
            (r"\btuition\s*fees?\b", 5),
            (r"\blate\s*fees?\b", 4),
            (r"\bscholarship\b", 4),
            (r"\bhostel\s*fees?\b", 4),
            (r"\b(fees|challan|dues)\b", 3),
        ],
    ),
    (
        "academic_calendar",
        [
            (r"\bacademic\s*calendar\b", 6),
            (r"\bcommencement\s*of\s*classes\b", 4),
            (r"\blast\s*working\s*day\b", 4),
            (r"\bpublic\s*holiday\b", 3),
            (r"\beven\s*semester|odd\s*semester\b", 2),
        ],
    ),
    (
        "syllabus",
        [
            (r"\bsyllabus\b", 5),
            (r"\bcourse\s*outcomes\b", 4),
            (r"\bcourse\s*objectives\b", 3),
            (r"\b(module|unit)\s*[-–]?\s*[1-5i]\b", 3),
            (r"\btext\s*books?\b", 2),
        ],
    ),
    (
        "question_bank",
        [
            (r"\bquestion\s*bank\b", 6),
            (r"\bimportant\s*questions\b", 4),
            (r"\bmodel\s*question\s*paper\b", 4),
            (r"\bpart\s*[-–]?\s*[ab]\b", 2),
        ],
    ),
    (
        "assignment",
        [
            (r"\bassignment\b", 5),
            (r"\bsubmission\s*date\b", 3),
            (r"\bdue\s*date\b", 3),
            (r"\brubric\b", 2),
        ],
    ),
    (
        "attendance",
        [
            (r"\battendance\b", 5),
            (r"\bclasses\s*(held|attended)\b", 4),
            (r"\bshortage\b", 3),
        ],
    ),
    (
        "faculty_info",
        [
            (r"\bfaculty\s*(directory|list|details|profile)\b", 5),
            (r"\b(assistant|associate)\s*professor\b", 4),
            (r"\bcabin\b", 2),
            (r"\bhead\s*of\s*department\b", 3),
        ],
    ),
    (
        "university_notice",
        [
            (r"\bnotice\b", 4),
            (r"\bhereby\s*informed\b", 4),
            (r"\boffice\s*of\s*(the\s*)?(registrar|dean|controller)\b", 3),
        ],
    ),
    (
        "circular",
        [
            (r"\bcircular\b", 5),
            (r"\bref\.?\s*no\b", 3),
            (r"\ball\s*hods?\b", 3),
        ],
    ),
    (
        "rules",
        [
            (r"\brules\s*(&|and)\s*regulations\b", 5),
            (r"\bcode\s*of\s*conduct\b", 4),
            (r"\banti[-\s]?ragging\b", 4),
            (r"\bordinance\b", 3),
        ],
    ),
    (
        "subject_notes",
        [
            (r"\blecture\s*notes\b", 4),
            (r"\bstudy\s*material\b", 4),
            (r"\bchapter\s*[1-9]\b", 2),
        ],
    ),
]


def classify_document_deterministically(
    filename: str,
    title: str,
    text_sample: str,
    requested_category: str | None = None,
) -> ClassificationDecision:
    """Classify uploaded documents locally via regex signals before falling back to Gemini."""
    if requested_category and requested_category != "auto":
        return ClassificationDecision(
            category=requested_category,
            confidence="high",
            needs_ai_classification=False,
            reason=f"Explicit admin category '{requested_category}' preserved.",
        )

    corpus = f"{filename}\n{title}\n{text_sample[:5000]}".lower()
    scores: list[tuple[str, int]] = []
    for category, patterns in _CATEGORY_RULES:
        score = 0
        for pat, weight in patterns:
            if re.search(pat, corpus, flags=re.IGNORECASE):
                score += weight
        if score > 0:
            scores.append((category, score))

    scores.sort(key=lambda item: item[1], reverse=True)
    if not scores:
        return ClassificationDecision(
            category="unclassified",
            confidence="low",
            needs_ai_classification=True,
            reason="No strong deterministic category patterns matched.",
        )

    top_cat, top_score = scores[0]
    second_score = scores[1][1] if len(scores) > 1 else 0
    if top_score >= 4 and (top_score - second_score) >= 2:
        return ClassificationDecision(
            category=top_cat,
            confidence="high",
            needs_ai_classification=False,
            reason=f"Rule-based classification matched '{top_cat}' cleanly (score={top_score}).",
        )

    return ClassificationDecision(
        category=top_cat if top_score >= 3 else "unclassified",
        confidence="medium" if top_score >= 3 else "low",
        needs_ai_classification=True,
        reason=f"Ambiguous rule scores ({scores[:2]}); AI classification recommended.",
    )
