"""A card's text carries markers that say where its parts are shown: [[QUIZ]] for the quiz, [[VISUAL: id]] for a diagram or animation, [[CODE]] for the code. The parts are saved apart from the
text (quiz_json, visual_asset_json, code_snippet), so every change to a part, and every edit of the text, must keep the two in step. This module is the one place that does it: adding a quiz
writes its marker with a lead-in, deleting it takes the marker out, a Chat edit cannot drop a marker the card had, and a visual is placed in the text."""
import re
from typing import List

QUIZ_MARKER = re.compile(r"\[\[\s*QUIZ\s*\]\]", re.I)
CODE_MARKER = re.compile(r"\[\[\s*CODE\s*\]\]", re.I)
VISUAL_MARKER = re.compile(r"\[\[\s*VISUAL\s*:[^\]]*\]\]", re.I)

QUIZ_LEAD_IN = "Let's take a quiz.\n\n[[QUIZ]]\n\nType your answer in the chat. [pause for replies]"


def has_quiz_marker(text: str) -> bool:
    return bool(QUIZ_MARKER.search(text or ""))


def ensure_quiz_marker(text: str) -> str:
    """The text with the quiz marker, its lead-in and the pause for replies, at the end. Unchanged when the marker is already there."""
    text = (text or "").rstrip()
    if has_quiz_marker(text):
        return text
    text = re.sub(r"\s*(Quick question|Here is a quick question|Let's check|Time for a quick check)[.:!]?\s*$", "", text, flags=re.I).rstrip()      # a lead-in the writer left with no quiz after it
    return (text + "\n\n" + QUIZ_LEAD_IN).strip()


def drop_quiz_marker(text: str) -> str:
    """The text with the quiz marker, and the lead-in and pause that only served it, taken out."""
    out = QUIZ_MARKER.sub("", text or "")
    out = re.sub(r"(?im)^\s*Let's take a quiz\.\s*$", "", out)
    out = re.sub(r"(?im)^\s*Type your answer in the chat\.\s*\[pause for replies\]\s*$", "", out)
    return re.sub(r"\n{3,}", "\n\n", out).strip()


def visual_marker(visual_id: str) -> str:
    return f"[[VISUAL: {visual_id}]]"


def has_visual_marker(text: str, visual_id: str) -> bool:
    return bool(re.search(r"\[\[\s*VISUAL\s*:\s*" + re.escape(str(visual_id)) + r"\s*(?:\|[^\]]*)?\]\]", text or "", re.I))


_VISUAL_NOUN = r"(?:diagram|flow\s?chart|chart|figure|illustration|drawing|animation|picture|matrix\s+(?:diagram|chart|table))"
_DRAWN_NOUN = r"(?:diagram|flow\s?chart|chart|figure|illustration|drawing|animation|matrix\s+(?:diagram|chart|table))"          # "a picture" is too often an idiom ("get a picture of")
POINTS_AT_VISUAL = re.compile(r"\b(?:(?:the|this|that|following|above|below)\s+(?:same\s+)?(?:(?!big\b)\w+\s+)?(?:sketch\s+as\s+a\s+)?" + _VISUAL_NOUN + r"s?\b"
                              r"|(?<!big )\b" + _VISUAL_NOUN + r"s?\s+(?:above|below|on\s+(?:the\s+)?screen)|(?:here\s+is|here's|this\s+is|we\s+(?:draw|use))\s+an?\s+(?:\w+\s+)?" + _DRAWN_NOUN + r"\b"
                              r"|(?:as|in|with)\s+an?\s+" + _DRAWN_NOUN + r"\b|(?:notice|follow|watch|look\s+at)\s+the\s+(?:arrows?|boxes))", re.I)


def _is_heading(paragraph: str) -> bool:
    """A short line with no sentence in it: a section heading."""
    p = paragraph.strip()
    return "\n" not in p and len(p.split()) <= 12 and not re.search(r"[.!?:]\s*$|[.!?]\s+\S", p)


def _pointer_paragraph(paragraphs):
    """The index of the first paragraph whose words introduce a diagram ("here is the same sketch as a diagram"), else None. Code, quiz and other markers are never it."""
    for i, p in enumerate(paragraphs):
        lines = p.split("\n")
        if len(lines) > 1 and _is_heading(lines[0]):
            p = "\n".join(lines[1:])                              # a heading line stuck to its paragraph
        if re.match(r"\s*\[\[", p):
            continue
        if _is_heading(p):
            continue                                              # "The picture of the design" names the section; the diagram goes after the sentence that introduces it
        if POINTS_AT_VISUAL.search(p):
            return i
    return None


def visual_passage(text: str) -> str:
    """What the card says where it introduces its diagram: that paragraph and the next one, which hold the names and arrows the picture must show."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", re.sub(r"\[\[[^\]]*\]\]", "", text or "")) if p.strip()]
    i = _pointer_paragraph(paragraphs)
    return " ".join(paragraphs[i:i + 2])[:420] if i is not None else ""


def ensure_visual_marker(text: str, visual_id: str) -> str:
    """The visual's marker where the text introduces its diagram ("here is the same sketch as a diagram"); with no such place, after the first paragraph. Not added when the text has it."""
    text = (text or "").strip()
    if not visual_id or has_visual_marker(text, visual_id):
        return text
    paragraphs = re.split(r"\n\s*\n", text)
    at = _pointer_paragraph(paragraphs)
    at = 0 if at is None else at
    if len(paragraphs) == 1:
        return (text + "\n\n" + visual_marker(visual_id)).strip()
    return "\n\n".join(paragraphs[:at + 1] + [visual_marker(visual_id)] + paragraphs[at + 1:])


def drop_visual_marker(text: str, visual_id: str = "") -> str:
    """The marker of one visual (or of every visual when no id is given) taken out."""
    pat = (r"\[\[\s*VISUAL\s*:\s*" + re.escape(str(visual_id)) + r"\s*(?:\|[^\]]*)?\]\]") if visual_id else VISUAL_MARKER.pattern
    out = re.sub(pat, "", text or "", flags=re.I)
    return re.sub(r"\n{3,}", "\n\n", out).strip()


def keep_markers(before: str, after: str) -> str:
    """After an edit of the text: every marker the card had comes back if the edit lost it. The quiz at the end, the picture after the first paragraph, the code where the first paragraph ends."""
    out = (after or "").strip()
    out = re.sub(r"\[\[CODE\]\].*?\[\[/CODE\]\]", "[[CODE]]", out, flags=re.S | re.I)          # a marker is one line; code or a quiz typed between open and close tags is not part of the text
    out = re.sub(r"\[\[QUIZ\]\].*?\[\[/QUIZ\]\]", "[[QUIZ]]", out, flags=re.S | re.I)
    for m in VISUAL_MARKER.finditer(before or ""):
        vid = re.sub(r"^\s*\[\[\s*VISUAL\s*:\s*([^\]|]+?)\s*(?:\|[^\]]*)?\]\]\s*$", r"\1", m.group(0), flags=re.I)
        if not has_visual_marker(out, vid):
            out = ensure_visual_marker(out, vid)
    if CODE_MARKER.search(before or "") and not CODE_MARKER.search(out):
        parts = re.split(r"\n\s*\n", out, maxsplit=1)
        out = parts[0] + "\n\n[[CODE]]" + ("\n\n" + parts[1] if len(parts) > 1 else "")
    if has_quiz_marker(before) and not has_quiz_marker(out):
        out = ensure_quiz_marker(out)
    return out


_REVEAL = re.compile(r"(?m)^(?:The answer is|Reveal:|Answer:)[^\n]*$")


def sync_reveal(text: str, quiz: dict) -> str:
    """The card's spoken answer reveal ("The answer is B. ...") was written for the quiz the card had then. When the quiz is made again the reveal must say the new quiz's answer, so it is rewritten
    from the quiz itself: the right letter and its explanation. A closing sentence that leads to the next card ("Next, ...") is kept. A card with no such paragraph is left as it is."""
    if not isinstance(text, str) or not isinstance(quiz, dict):
        return text
    try:
        letter = "ABCD"[int(quiz.get("correct_option_index"))]
    except (TypeError, ValueError, IndexError):
        return text
    why = " ".join(str(quiz.get("explanation") or "").split())
    m = _REVEAL.search(text)
    if not m or not why:
        return text
    sentences = re.split(r"(?<=[.!?])\s+", m.group(0).strip())
    bridge = [x for x in sentences[1:] if re.match(r"(Next|Now|Let's|In the next)\b", x)]
    keep = " ".join(bridge[-2:]) if bridge else ""
    fresh = f"The answer is {letter}. {why}" + (" " + keep if keep else "")
    return text[:m.start()] + fresh + text[m.end():]
