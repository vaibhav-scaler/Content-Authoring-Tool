"""Every quiz, diagram, animation and picture must be about what its card teaches. The card's topic is its title, the agenda items it serves, its plan note and the terms its text puts in bold. A part whose
words share nothing with that topic is off topic: it is refused when the SME asks for it (with a sentence saying what the card teaches), or asked again when the AI made it, and a part that slipped through is
flagged. Plain word overlap on purpose: cheap, with no AI call, and it catches the blatant case (an animation of 'Welcome' printing, on a card about variables)."""
import re
from typing import Any, Dict, Iterable, List, Optional, Set

_STOP = {"with", "from", "that", "this", "what", "when", "your", "into", "about", "does", "then", "than", "have", "them", "they", "their", "using", "and", "the", "for", "how", "why", "are", "check",
         "recap", "quiz", "intro", "introduction", "show", "shows", "draw", "make", "step", "steps", "each", "every", "card", "class", "code", "left", "right", "simple", "main", "idea", "diagram",
         "picture", "image", "animation", "flow", "text", "example", "learners", "learner", "output", "input", "program", "what", "which", "where"}


def stems(text: str) -> Set[str]:
    return {w[:5] for w in re.findall(r"[a-z]+", (text or "").lower()) if len(w) >= 3 and w not in _STOP}


def bold_terms(text: str) -> List[str]:
    return re.findall(r"\*\*([^*\n]{2,60})\*\*", text or "")


def topic_stems(title: str, agenda_items: Optional[Iterable[str]] = None, plan_note: str = "", card_text: str = "") -> Set[str]:
    """What the card is about, as word stems."""
    return stems(title) | stems(" ".join(agenda_items or [])) | stems(plan_note) | stems(" ".join(bold_terms(card_text)))


def off_topic(candidate: str, topic: Set[str], need: int = 1, min_topic: int = 3) -> bool:
    """True when the candidate text shares fewer than `need` stems with the topic. A card with too few topic words to judge (fewer than `min_topic`) is never called off topic."""
    if len(topic) < min_topic:
        return False
    return len(stems(candidate) & topic) < need


def visual_words(asset: Dict[str, Any]) -> str:
    """The words a made visual says: the labels of a flow, the visible text of an animation, its caption."""
    content = str(asset.get("content") or "")
    if asset.get("type") == "animation":
        content = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", content, flags=re.S | re.I)
        content = re.sub(r"<[^>]+>", " ", content)
    else:
        content = " ".join(a or b or c for a, b, c in re.findall(r'"([^"]+)"|\[([^\]]+)\]|\(([^)]+)\)', content))             # the labels of the boxes, not the diagram syntax
    return " ".join([content, str(asset.get("caption") or ""), str(asset.get("alt_text") or "")])


def what_it_teaches(title: str, agenda_items: Optional[Iterable[str]]) -> str:
    items = [a for a in (agenda_items or []) if a]
    return f'"{title}"' + (f" ({'; '.join(items)})" if items else "")
