"""The check a card passes the moment the writer hands it back, before it is saved. The writer is told every rule, but a model sometimes skips one: no source for the code it teaches,
no sub-headings, an opening that defines a term. The review finds these later, when the card is already saved and each repair is a separate round. Here the same code checks (agents/rule_checker.py)
run on the one new card, and when something fixable is wrong the writer is asked ONCE more, told exactly what to fix. The better of the two answers is kept, so this never makes a card worse."""
from typing import Any, Dict, List, Tuple

from agents.rule_checker import check_script

FIXABLE = ("A7", "R13", "T1")            # the sources of the code a card teaches, 2 to 4 sub-headings, an opening that is not a definition


def checkable(written: Dict[str, Any], spec: Dict[str, Any]) -> Dict[str, Any]:
    """The writer's card in the shape the checks read."""
    quiz = written.get("quiz_json") or written.get("quiz")
    return {"card_index": 1, "card_id": spec.get("card_id") or "c", "title": written.get("title") or spec.get("title") or "",
            "duration_mins": float(written.get("duration_sec") or spec.get("duration_sec") or 300) / 60.0,
            "pedagogical_phase": str(written.get("card_type") or spec.get("card_type") or "concept").title(),
            "content_script": written.get("body_markdown") or written.get("content_script") or "", "code_snippet": written.get("code_snippet"),
            "code_language": written.get("code_language"), "quiz": quiz if isinstance(quiz, dict) else None, "sources": written.get("sources") or [],
            "visual_type": None, "visual_content": None}


def problems(written: Dict[str, Any], spec: Dict[str, Any]) -> List[Tuple[str, str]]:
    """(rule, what to fix) for each fixable problem in this card. Empty for a card that needs nothing."""
    card = checkable(written, spec)
    if str(spec.get("card_type") or "").lower() == "welcome" and spec.get("profile") == "dsa" and not spec.get("instructor_intro"):
        from agents import blueprint          # the DSA welcome follows data/blueprints/dsa.md: the flow is checked, and the writer is asked once more when it is not followed
        if blueprint.block("dsa", "welcome"):
            return [("W1", p) for p in blueprint.welcome_problems(card["content_script"], spec.get("previous_class_title"), written.get("instructor_note") or written.get("stage_directions"))]
    if str(spec.get("card_type") or "").lower() not in ("concept", "walkthrough", "problem"):
        return []
    intro: List[Tuple[str, str]] = []
    if spec.get("profile") == "dsa":
        from agents import blueprint          # rule 5 of the DSA general block: a variable is explained before a question is asked about it
        intro = [("T5", m) for m in blueprint.intro_problems(card["content_script"])]
    try:
        found = check_script([card], max(1, int(card["duration_mins"])), planned_cards=999, class_title=spec.get("class_title") or "")      # planned_cards: the whole-script checks wait for the other cards
    except Exception:
        return intro
    out = list(intro)
    for f in found:
        if f.get("rule") in FIXABLE and f.get("card_id") in (card["card_id"], 1, "c"):
            out.append((f["rule"], f"{f.get('problem')} {f.get('suggested_fix') or ''}".strip()))
    return out


def fix_note(items: List[Tuple[str, str]]) -> str:
    """The sentence added to the writer's task for the second try."""
    lines = "\n".join(f"- {text}" for _rule, text in items)
    return ("YOUR LAST ANSWER FOR THIS CARD BROKE THESE RULES. Write the card again and fix every one; keep everything else that was right:\n" + lines +
            "\n- For a missing source: give a \"sources\" entry for each API or command the code uses, with the claim, the official documentation name, search terms and url.")


_STOP = {"with", "from", "that", "this", "what", "when", "your", "into", "about", "does", "then", "than", "have", "them", "they", "their", "using", "and", "the", "for", "how", "why", "are", "check", "recap", "quiz", "intro", "introduction"}


def _stems(text: str) -> set:
    import re
    return {w[:5] for w in re.findall(r"[a-z]+", (text or "").lower()) if len(w) >= 3 and w not in _STOP}


def title_vs_plan(title: str, plan_note: str, agenda_items: List[str]) -> str:
    """A sentence for the SME when a card's title shares no word with what the card is planned to teach (its plan note and agenda items), else an empty string. The script is written from the plan, so a title that
    says one thing over a plan that says another gives a card whose text does not match its title."""
    words = _stems(title)
    plan = _stems(plan_note) | _stems(" ".join(agenda_items or []))
    if len(words) >= 2 and plan and not (words & plan):
        return (f'The title "{title}" no longer matches what the card is planned to teach ({"; ".join(agenda_items or []) or (plan_note or "")[:80]}). '
                "The script is written from that plan, so change the plan too (for example: \"make this card teach X\"), or give the card a title that fits it.")
    return ""


_SIGNPOST = "Now that the basics are clear, let's go a level deeper."


def trim_stray_lead(text: str) -> str:
    """A card that steps up a level opens with the signpost sentence. The writer sometimes puts one loose sentence from the card before in front of it (the end of that card, which no longer
    belongs here). That sentence is dropped; a card without the signpost, or with a longer lead-in, is left alone."""
    if not isinstance(text, str) or _SIGNPOST not in text:
        return text
    head, _sep, tail = text.partition(_SIGNPOST)
    h = head.strip()
    if h and len(h) <= 220 and "\n" not in h and h.count(". ") + h.count("? ") + h.count("! ") == 0:
        return _SIGNPOST + tail
    return text
