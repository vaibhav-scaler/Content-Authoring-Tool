"""Several running examples, one per part of the class.

When the SME names more than one example ("a school register, a library book loan system, a cinema ticket booking"), the class does not keep to the first and forget the rest.
Each teaching part of the class gets ONE of them, in order, and every card of that part uses only that example and that example's own small dataset. The plan is made here, in code,
because the model left to itself used the first example and ignored the others.

What is chosen for a card is stored on the card in the outline (`card["example"]`). A card added later has none: it takes the example of the nearest teaching card, so adding or
deleting cards never breaks the plan.

The flow between parts is part of the plan: the first card of a new part is told which example the class has just left and which it moves to, and says in one short sentence that the
idea is the same and the setting changes. A card never borrows names or data from another part's example.
"""
import re
from typing import Any, Dict, List, Optional, Sequence

MAX_EXAMPLES = 4
TEACHING = ("concept", "problem", "walkthrough", "quiz")           # the cards that carry an example; welcome, agenda, FAQ and recap do not


def example_list(text: Optional[str], limit: int = MAX_EXAMPLES) -> List[str]:
    """The examples in the field, one by one: split at commas, semicolons and line breaks, tidied, without repeats, at most `limit`."""
    out: List[str] = []
    for part in re.split(r"[,;\n]+", text or ""):
        part = " ".join(part.split()).strip(" .")
        if part and part.lower() not in [o.lower() for o in out]:
            out.append(part)
    return out[:limit]


def _teaching(card: Dict[str, Any]) -> bool:
    return str(card.get("card_type") or "").lower() in TEACHING


def _flat(outline: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [c for sec in (outline.get("sections") or []) for c in (sec.get("cards") or [])]


def active(outline: Any) -> List[str]:
    """The examples this outline spreads across the class: empty unless there are two or more."""
    ex = outline.get("examples") if isinstance(outline, dict) else None
    return [str(e) for e in ex] if isinstance(ex, list) and len(ex) >= 2 else []


def clear(outline: Dict[str, Any]) -> None:
    for k in ("examples", "examples_unused"):
        outline.pop(k, None)
    for c in _flat(outline):
        c.pop("example", None)


def _units(cards: List[Dict[str, Any]], quiz_after: bool) -> List[List[Dict[str, Any]]]:
    """The teaching cards grouped into parts that stay together: a worked walkthrough stays with the concept before it, and a quiz stays with the idea it checks (a quiz that comes after
    its idea joins the card before it, one that comes first joins the card after it). A part is never split between two examples."""
    teach = [c for c in cards if _teaching(c)]
    kind = lambda c: str(c.get("card_type")).lower()
    anchors = [c for c in teach if kind(c) in ("concept", "problem")] or [c for c in teach if kind(c) == "walkthrough"] or [c for c in teach if kind(c) != "quiz"]
    if not anchors:
        return [teach] if teach else []
    ids = {id(a) for a in anchors}
    units: Dict[int, List[Dict[str, Any]]] = {id(a): [a] for a in anchors}
    order = [id(a) for a in anchors]
    for i, c in enumerate(teach):
        if id(c) in ids:
            continue
        before = [a for a in teach[:i] if id(a) in ids]
        after = [a for a in teach[i + 1:] if id(a) in ids]
        if kind(c) == "quiz" and not quiz_after:
            home = after[0] if after else before[-1]
        else:
            home = before[-1] if before else after[0]
        units[id(home)].append(c)
    return [sorted(units[k], key=lambda c: teach.index(c)) for k in order]


def assign(outline: Dict[str, Any], examples: List[str], quiz_after: bool) -> None:
    """Spread `examples` over the teaching parts of the class, in order, in even blocks. A class with fewer parts than examples uses the first ones and says so (`examples_unused`)."""
    if not isinstance(outline, dict) or not outline.get("sections"):
        return
    clear(outline)
    examples = [e for e in examples if e][:MAX_EXAMPLES]
    if len(examples) < 2:
        return
    cards = _flat(outline)
    units = _units(cards, quiz_after)
    if not units:
        return
    used = min(len(examples), len(units))
    for i, unit in enumerate(units):
        ex = examples[(i * used) // len(units)]
        for c in unit:
            c["example"] = ex
    outline["examples"] = examples
    outline["examples_unused"] = examples[used:]


def resolve(specs: Sequence[Dict[str, Any]], index: int, examples: Sequence[str]) -> Optional[str]:
    """The example of the card at `index` (0-based): its own; for a teaching card with none, the nearest earlier teaching card's, else the next one's, else the first example. None for
    a card that is not a teaching card."""
    if not examples or not (0 <= index < len(specs)) or not _teaching(specs[index]):
        return None
    own = specs[index].get("example")
    if own in examples:
        return own
    for j in range(index - 1, -1, -1):
        if _teaching(specs[j]) and specs[j].get("example") in examples:
            return specs[j]["example"]
    for j in range(index + 1, len(specs)):
        if _teaching(specs[j]) and specs[j].get("example") in examples:
            return specs[j]["example"]
    return examples[0]


def flow(specs: Sequence[Dict[str, Any]], index: int, examples: Sequence[str]) -> Optional[Dict[str, Any]]:
    """Where this card sits among the examples: its own, the one the class was last in, and the one the very next card moves to."""
    if not examples:
        return None
    here = resolve(specs, index, examples)
    prev = next((resolve(specs, j, examples) for j in range(index - 1, -1, -1) if resolve(specs, j, examples)), None)
    nxt = resolve(specs, index + 1, examples) if index + 1 < len(specs) else None
    return {"this": here, "previous": prev, "next": nxt, "all": list(examples), "type": str(specs[index].get("card_type") or "").lower() if 0 <= index < len(specs) else ""}


def flow_lines(fl: Optional[Dict[str, Any]]) -> List[str]:
    """The prompt lines that keep the flow between parts: a bridge into a new example, the same names inside one, and a nod to what comes next."""
    if not fl:
        return []
    this, prev, nxt = fl.get("this"), fl.get("previous"), fl.get("next")
    out: List[str] = []
    if this:
        out.append(f'EXAMPLE OF THIS CARD: "{this}". The SME named several examples and each part of the class uses one. Use only this one here, with its own names and data. '
                   "Do not take names, rows or numbers from the class's other examples.")
        if prev and prev != this:
            out.append(f'EXAMPLE CHANGE: the cards before this one used "{prev}". This card moves to "{this}" for the next idea. Join the two with ONE short spoken sentence near the start: '
                       'the idea carries on and only the setting changes (for example "Same idea, new setting: now think of a library."). Never say "as in the register" or reuse the earlier example\'s names '
                       "after that sentence, and do not assume learners remember its details.")
        elif prev == this:
            out.append(f'SAME EXAMPLE as the cards just before this one ("{this}"): keep its names and data exactly and carry on; do not re-introduce it.')
        if nxt and nxt != this:
            out.append(f'The very next card moves to "{nxt}". Close with one short line saying the same idea comes next in a new setting. Do not describe that example\'s data now.')
    elif fl.get("type") == "recap" and fl.get("all"):
        out.append("EXAMPLES OF THIS CLASS: " + "; ".join(fl["all"]) + ". The recap may name each setting once, in one short line, to show the same idea in each. It teaches no new example.")
    else:
        out.append("This card needs no running example. Do not bring in one of the class's examples here.")
    return out


def writer_text(this: Optional[str], examples: Sequence[str], card_type: str, data_block: str = "") -> str:
    """What the writer's `Running example:` line says for one card when the class has several examples."""
    if this:
        txt = (f"{this} (the SME named several examples and each part of the class uses one; this card uses only this one, with its own names and data, and no other example)")
        return txt + (f"\n\n{data_block}" if data_block else "")
    if str(card_type or "").lower() == "recap" and examples:
        return "none for this card; the class used these examples, one per part: " + "; ".join(examples)
    return "none for this card: it needs no example"


def review_lines(outline: Any) -> List[str]:
    """What the reviewers are told when the class deliberately uses several examples, so a change of example at a part boundary is not reported as a flaw."""
    ex = active(outline)
    if not ex:
        return []
    cards = [c for c in _flat(outline) if c.get("example")]
    groups: List[str] = []
    for i, c in enumerate(_flat(outline), start=1):
        if not c.get("example"):
            continue
        if groups and groups[-1][0] == c["example"]:
            groups[-1][2] = i
        else:
            groups.append([c["example"], i, i])
    plan = "; ".join(f'cards {a}-{b}: {e}' if a != b else f'card {a}: {e}' for e, a, b in groups)
    return [f"EXAMPLE PLAN: this script deliberately uses several running examples, one per part of the class ({plan}). A change of example at the start of a part is intended and is "
            "never a breach of the one-running-example rule (T4) or of continuity. Report only a card that mixes two examples, a change of example inside one part, or a card that "
            "uses names or data from another part's example."] if cards else []
