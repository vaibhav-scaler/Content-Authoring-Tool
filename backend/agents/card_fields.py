"""What the SME is asked when adding an extra card to the outline, for each kind of card.

One list per kind, here and nowhere else: the page draws its form from it (GET /api/outline/card-kinds), the server checks the required answers against it, and the AI is given the
answers by their labels. To change a question, change it here.

A field is {key, label, type (text | textarea | select), options, placeholder, ai}. The SME gives only an instruction (what the card should cover); a field WITH `ai: True` is a detail the AI decides
from that instruction and the cards around the new one. The details are stored on the card, and the writer uses them later. A note kind (announcement, instructor note, custom) is the SME's own text: no AI."""
from typing import Any, Dict, List, Optional


def _ai(field: Dict[str, Any]) -> Dict[str, Any]:
    return {**field, "ai": True}


_CODE = _ai({"key": "code", "label": "Code", "type": "select", "options": [["no", "No code"], ["yes", "With code"]]})
_IMAGE = _ai({"key": "image", "label": "Image", "type": "select", "options": [["none", "No image"], ["diagram", "Diagram"], ["image", "Picture"], ["animation", "Animation"]]})
_IMAGE_NOTE = _ai({"key": "imagenote", "label": "What the image should show", "type": "text", "placeholder": "For example: three boxes in a row, one for each step"})

KINDS: Dict[str, Dict[str, Any]] = {
    "concept": {"label": "Concept", "teaching": True, "minutes": [4, 10, 6], "covers_label": "What will this card cover?",
                "covers_placeholder": "List the topics and points this card will cover. For example: how a loop counts from one to ten, when it stops, and one UPI payment example.",
                "fields": [_ai({"key": "idea", "label": "The idea in one sentence", "type": "text", "placeholder": "For example: A loop repeats a step until a condition stops it."}),
                           _ai({"key": "why", "label": "Why it matters", "type": "text"}), _ai({"key": "mistake", "label": "A common mistake to correct", "type": "text"}),
                           _ai({"key": "example", "label": "Example or analogy", "type": "text"}), _CODE,
                           _ai({"key": "codenote", "label": "What the code shows", "type": "text"}), _IMAGE, _IMAGE_NOTE]},
    "walkthrough": {"label": "Walkthrough", "teaching": True, "minutes": [4, 10, 6], "covers_label": "What will this walkthrough cover?",
                    "covers_placeholder": "List what the walkthrough will show, from start to finish.",
                    "fields": [_ai({"key": "traced", "label": "What is being traced (the program or problem)", "type": "text", "placeholder": "For example: a loop that adds the numbers one to five"}),
                               _ai({"key": "sample_input", "label": "Sample input", "type": "text"}), _ai({"key": "expected_output", "label": "Expected output", "type": "text"}),
                               _ai({"key": "steps", "label": "The steps to show, in order", "type": "textarea", "placeholder": "One step on each line"}),
                               _ai({"key": "code_language", "label": "Code language", "type": "text", "placeholder": "For example: Java"}),
                               _ai({"key": "slip", "label": "Where learners usually slip", "type": "text"}), _CODE, _IMAGE, _IMAGE_NOTE]},
    "problem": {"label": "Problem", "teaching": True, "minutes": [4, 10, 6], "covers_label": "What will this problem cover?",
                "covers_placeholder": "List the skills or ideas this practice problem uses.",
                "fields": [_ai({"key": "problem", "label": "The problem in one line", "type": "text", "placeholder": "For example: Count how many numbers from 1 to N are even."}),
                           _ai({"key": "difficulty", "label": "Difficulty", "type": "select", "options": [["easy", "Easy"], ["medium", "Medium"], ["hard", "Hard"]], "default": "medium"}),
                           _ai({"key": "sample", "label": "Sample input and output", "type": "text"}), _ai({"key": "constraints", "label": "Constraints", "type": "text"}),
                           _ai({"key": "help", "label": "How much help to give", "type": "select", "options": [["none", "No hint"], ["hint", "A hint"], ["approach", "A full approach"]]}),
                           _ai({"key": "solution", "label": "Solution", "type": "select", "options": [["yes", "Show the solution"], ["no", "Do not show the solution"]]}), _CODE]},
    "quiz": {"label": "Quiz", "teaching": False, "minutes": [2, 5, 3], "covers_label": "What should this quiz cover?",
             "covers_placeholder": "Say what the quiz should check.",
             "fields": [_ai({"key": "tests", "label": "The concept it tests", "type": "text", "placeholder": "For example: when a loop stops"}),
                        _ai({"key": "right_idea", "label": "What the right answer should be about", "type": "text"}),
                        _ai({"key": "wrong", "label": "The common mistakes that become the wrong options", "type": "text"}),
                        _ai({"key": "style", "label": "Style", "type": "select", "options": [["any", "Any style"], ["predict", "Predict the output"], ["mistake", "Spot the mistake"],
                                                                                           ["compare", "Compare two options"], ["concept", "A concept question"]]}), _CODE]},
    # an announcement, a note and a custom section are the SME's own text: one answer, no AI step
    "announcement": {"label": "Announcement", "teaching": False, "minutes": [1, 3, 2], "covers_label": "The message", "covers_placeholder": "What learners must be told.",
                     "fields": [{"key": "read_aloud", "label": "How it is shown", "type": "select", "options": [["yes", "Read aloud"], ["no", "On screen only"]]}]},
    "instructor_note": {"label": "Instructor note", "teaching": False, "minutes": [1, 3, 2], "covers_label": "What should the instructor do?", "covers_placeholder": "The action, in a sentence.",
                        "fields": [{"key": "spoken", "label": "How it is shown", "type": "select", "options": [["no", "Not spoken"], ["yes", "Spoken"]]}]},
    "custom": {"label": "Custom section", "teaching": False, "minutes": [1, 3, 2], "covers_label": "The content", "covers_placeholder": "What this section says or does.",
               "fields": [{"key": "spoken", "label": "How it is shown", "type": "select", "options": [["yes", "Spoken"], ["no", "Not spoken"]]}]},
}

NOTE_KINDS = ("announcement", "instructor_note", "custom")
_SKIP = {("code", "no"), ("image", "none"), ("style", "any")}          # a choice that means "nothing in particular" says nothing to the AI


def fields_for(kind: str) -> List[Dict[str, Any]]:
    return list((KINDS.get(kind) or {}).get("fields") or [])


def ask_fields(kind: str) -> List[Dict[str, Any]]:
    """The questions on the first screen."""
    return [f for f in fields_for(kind) if not f.get("ai")]


def suggest_fields(kind: str) -> List[Dict[str, Any]]:
    """The details the AI drafts for the review screen."""
    return [f for f in fields_for(kind) if f.get("ai")]


def clean_value(field: Dict[str, Any], value: Any) -> str:
    """One answer, tidied. A select takes one of its options, else its default (or its first option)."""
    v = str(value if value is not None else "").strip()[:600]
    if field["type"] == "select":
        allowed = [o[0] for o in field["options"]]
        return v if v in allowed else str(field.get("default") or allowed[0])
    return v


def clean_details(kind: str, details: Optional[Dict[str, Any]]) -> Dict[str, str]:
    """The answers for this kind only: known keys, text, trimmed."""
    raw = details if isinstance(details, dict) else {}
    return {f["key"]: clean_value(f, raw.get(f["key"])) for f in fields_for(kind)}


def clean_suggestions(kind: str, suggestions: Any) -> Dict[str, str]:
    """What the AI drafted, kept only for the fields it is allowed to draft, with a select kept only when it is one of the options. An empty suggestion is left out."""
    raw = suggestions if isinstance(suggestions, dict) else {}
    out: Dict[str, str] = {}
    for f in suggest_fields(kind):
        v = str(raw.get(f["key"]) if raw.get(f["key"]) is not None else "").strip()[:600]
        if not v:
            continue
        if f["type"] == "select" and v not in [o[0] for o in f["options"]]:
            continue
        out[f["key"]] = v
    return out


def missing_required(kind: str, details: Dict[str, str]) -> Optional[str]:
    """A sentence naming the first required answer that is empty, or None."""
    for f in fields_for(kind):
        if f.get("required") and not (details.get(f["key"]) or "").strip():
            return f'Fill in "{f["label"]}".'
    return None


def answer_lines(kind: str, details: Dict[str, str]) -> List[str]:
    """['Label: answer', ...] for every answer that says something. A select shows the words of the chosen option; "No code" and "Any style" are left out."""
    lines = []
    for f in fields_for(kind):
        v = (details.get(f["key"]) or "").strip()
        if not v:
            continue
        if f["type"] == "select":
            if (f["key"], v) in _SKIP:
                continue
            v = next((o[1] for o in f["options"] if o[0] == v), v)
        lines.append(f'{f["label"]}: {v}')
    return lines


def plain_note(kind: str, covers: str, details: Dict[str, str]) -> str:
    """The plan note made only from the SME's answers, as they gave them."""
    covers = (covers or "").strip()
    if kind in NOTE_KINDS:
        return covers
    parts = [covers.rstrip(" .") + "." if covers else ""]
    parts += [line.rstrip(" .") + "." for line in answer_lines(kind, details)]
    return " ".join(p for p in parts if p)
