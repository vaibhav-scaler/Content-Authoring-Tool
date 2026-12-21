"""The instructor-only "If a learner asks" list of a card: a few likely questions with a short answer each (DSA blueprint). It is stored with the card as JSON, shown only to the
instructor, and never counted in the spoken words or read aloud."""
import json
from typing import Any, List, Optional

MOST_QUESTIONS = 4
MOST_WORDS_PER_ANSWER = 60            # about two lines


def clean(raw: Any) -> List[dict]:
    """A list of {"question", "answer"} from whatever the writer or the editor sent: a list of dicts (question/answer or q/a), a JSON string of one, or a "Q: ... A: ..." text.
    Empty pairs are dropped and the list is cut to MOST_QUESTIONS."""
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        try:
            raw = json.loads(text)
        except ValueError:
            raw = _from_text(text)
    out: List[dict] = []
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, dict):
            q = item.get("question") or item.get("q") or item.get("Q")
            a = item.get("answer") or item.get("a") or item.get("A")
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            q, a = item
        else:
            continue
        q, a = " ".join(str(q or "").split()), " ".join(str(a or "").split())
        if q and a:
            out.append({"question": q, "answer": a})
    return out[:MOST_QUESTIONS]


def _from_text(text: str) -> list:
    pairs, q, a = [], None, []
    for line in text.splitlines():
        s = line.strip().lstrip("-*• ").strip()
        low = s.lower()
        if low.startswith(("q:", "q.", "question:")):
            if q:
                pairs.append({"question": q, "answer": " ".join(a)})
            q, a = s.split(":", 1)[-1].strip() if ":" in s else s[2:].strip(), []
        elif s.endswith("?") and not low.startswith(("a:", "a.", "answer:")) and len(s.split()) <= 25:
            if q:
                pairs.append({"question": q, "answer": " ".join(a)})
            q, a = s, []
        elif low.startswith(("a:", "a.", "answer:")) and q is not None:
            a.append(s.split(":", 1)[-1].strip() if ":" in s else s[2:].strip())
        elif s and q is not None:
            a.append(s)
    if q:
        pairs.append({"question": q, "answer": " ".join(a)})
    return pairs


def dump(raw: Any) -> Optional[str]:
    """The text stored in the card's column, or None when there is nothing to keep."""
    items = clean(raw)
    return json.dumps(items, ensure_ascii=False) if items else None


def load(text: Optional[str]) -> List[dict]:
    return clean(text) if text else []


def markdown(items: Any) -> str:
    """The list as a block for a downloaded script: an instructor-only heading and one line per question."""
    items = clean(items)
    if not items:
        return ""
    lines = ["> **If a learner asks (instructor only, not read aloud)**", ">"]
    for it in items:
        lines.append(f"> - **{it['question']}** {it['answer']}")
    return "\n".join(lines) + "\n"


import re

_HEADING = re.compile(r"(?im)^[ \t>#*_-]*if a learner asks\b[^\n]*\n")
_NEXT_SECTION = re.compile(r"(?m)^(?:#{1,4} |\[\[|---)")


def split_from_body(body: str) -> tuple:
    """A writer may put the "If a learner asks" list inside the spoken text, as the blueprint names it. Cut it out of the text and return (the text without it, its questions), so it is never
    read aloud or counted. Returns (body, []) when the text has no such list."""
    text = body or ""
    m = _HEADING.search(text)
    if not m:
        return text, []
    rest = text[m.end():]
    nxt = _NEXT_SECTION.search(rest)
    block, tail = (rest[:nxt.start()], rest[nxt.start():]) if nxt else (rest, "")
    by_lines = clean(_from_text("\n".join(re.sub(r"[*_]{1,2}", "", ln) for ln in block.splitlines())))
    inline = clean([{"question": q.strip(), "answer": a.strip()} for q, a in re.findall(r"(?m)^\s*[-*\u2022]\s*\**([^?\n]+\?)\**[ \t]*[:\u2013\u2014-]?[ \t]*([^\n]+)$", block)])      # "- question? answer" on one line
    items = inline if len(inline) > len(by_lines) else by_lines
    return (text[:m.start()].rstrip() + ("\n\n" + tail.lstrip() if tail.strip() else "")).strip(), items
