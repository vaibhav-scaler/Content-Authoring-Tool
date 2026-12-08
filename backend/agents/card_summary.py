"""A short plain-English summary for each card of the outline: what the card is for and what it will contain.

One small request (Haiku) writes the summaries of every card that has none yet, or whose title, note, agenda items, level or code changed since its summary was written.
The summary is stored on the card with a signature of what it was written from; describe_card (agents/outliner.py) shows it only while the signature still matches, and
falls back to its fixed wording otherwise, so an edited card never shows a stale summary. Best effort: a failed request leaves every card as it was."""
import hashlib
import json
import re
from typing import Any, Callable, Dict, List, Optional

# the cards whose fixed wording is already exact (they say nothing about the topic)
SKIP_TYPES = ("welcome", "agenda", "instructor_note", "announcement", "custom")
MAX_CHARS = 260


def signature(card: Dict[str, Any]) -> str:
    """What a summary is written from. A change to any of it makes the stored summary stale."""
    basis = json.dumps([card.get("card_type"), card.get("title"), card.get("teaching_shape_note"), list(card.get("agenda_items") or []), card.get("level"),
                        bool(card.get("has_code"))], sort_keys=True, default=str)
    return hashlib.sha1(basis.encode("utf-8")).hexdigest()[:12]


def tidy(text: str) -> str:
    """A summary never ends with a second ', with code' once it has already said code: 'three code snippets, with code.' reads as a slip."""
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    stripped = re.sub(r",?\s+with code(?=\s*[.!]?$)", "", t, flags=re.I)
    if stripped != t and re.search(r"\b(code|snippets?|function|loop)\b", stripped, re.I):
        return stripped if re.search(r"[.!?]$", stripped) else stripped + "."
    if stripped != t and re.search(r"\bwith\b", stripped, re.I):          # 'with worked comparisons, with code.' -> 'with worked comparisons and code.'
        return re.sub(r",?\s+with code(?=\s*[.!]?$)", " and code", t, flags=re.I)
    return t


def fresh(card: Dict[str, Any]) -> Optional[str]:
    """The stored summary, if it still matches the card."""
    text = card.get("ai_summary")
    return tidy(text) if isinstance(text, str) and text.strip() and card.get("summary_sig") == signature(card) else None


def _prompt(cards: List[Dict[str, Any]]) -> str:
    rows = []
    for n, c in cards:
        rows.append({"i": n, "type": c.get("card_type"), "title": c.get("title"), "note": (c.get("teaching_shape_note") or "")[:300],
                     "agenda_items": list(c.get("agenda_items") or [])[:4], "level": c.get("level"), "has_code": bool(c.get("has_code"))})
    return ("You describe the cards of a live class outline for the teacher who is reviewing it, so they know what each card is for and what it will contain.\n"
            "For each card below write ONE or TWO short sentences (at most 40 words) in simple English. Say what the card does for the learner and what it will show or ask. "
            "Use only what is given: its type, title, note and agenda items. Do not invent facts, numbers or examples that are not there. Do not repeat the title word for word. "
            "A quiz card checks or asks: say what it asks about. Say that a card has code only when has_code is true, and say it once: never end a sentence with \"with code\" after already naming code, snippets or a function. No quotes, no markdown, no emoji.\n"
            "Reply with JSON only: {\"summaries\": [{\"i\": <the card's i>, \"text\": \"...\"}]}\n\nCARDS:\n" + json.dumps(rows, ensure_ascii=False))


def ensure_summaries(outline: Any, ask: Optional[Callable[[str], Any]]) -> int:
    """Write the missing or stale summaries of the outline in one request. Returns how many were stored. `ask(prompt)` returns the parsed JSON reply, or None to skip."""
    from agents.outliner import _cards_in_order
    if ask is None or not isinstance(outline, dict) or not outline.get("sections"):
        return 0
    todo = [(n, c) for n, c in enumerate(_cards_in_order(outline), 1) if c.get("card_type") not in SKIP_TYPES and not fresh(c)]
    if not todo:
        return 0
    try:
        got = ask(_prompt(todo))
    except Exception as err:                                           # best effort: the outline never fails because a summary could not be written
        print(f"Card summaries not written ({str(err)[:120]})")
        return 0
    rows = (got or {}).get("summaries") if isinstance(got, dict) else None
    by_i = {}
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict) and isinstance(r.get("text"), str):
            by_i[r.get("i")] = re.sub(r"\s+", " ", r["text"]).strip().strip('"')
    stored = 0
    for n, c in todo:
        text = by_i.get(n, "")
        if text and len(text) <= MAX_CHARS:
            c["ai_summary"], c["summary_sig"] = text, signature(c)
            stored += 1
    return stored
