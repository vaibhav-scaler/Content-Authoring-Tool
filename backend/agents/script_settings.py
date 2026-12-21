"""The script-wide choices an SME makes on the class inputs form, before the outline is drafted: the programming language, the quiz types to use, where quizzes sit, one running example and the
explanation style. Defined here and nowhere else: the page draws its form from `options()`, the server checks the answers, and every AI prompt that uses the script's inputs gets `prompt_block(script)`,
so the outline, the writer, the quiz buttons and the Add card popup all follow the same choices instead of each guessing.

An empty choice means "not set": the AI decides from the class as before, and that part is left out of the prompts."""
import re
import json
from typing import Any, Dict, List, Optional, Tuple

LANGUAGES: List[Tuple[str, str]] = [
    ("python", "Python"), ("java", "Java"), ("c", "C"), ("cpp", "C++"), ("csharp", "C#"), ("javascript", "JavaScript"), ("typescript", "TypeScript"), ("go", "Go"), ("rust", "Rust"),
    ("kotlin", "Kotlin"), ("swift", "Swift"), ("ruby", "Ruby"), ("php", "PHP"), ("r", "R"), ("scala", "Scala"), ("dart", "Dart"), ("matlab", "MATLAB"), ("bash", "Bash / Shell"),
    ("sql", "SQL"), ("html_css", "HTML and CSS"), ("pseudocode", "Pseudocode"), ("none", "No code"),
]
QUIZ_TYPES: List[Tuple[str, str]] = [("predict", "Predict the output"), ("mistake", "Spot the mistake"), ("concept", "A concept question"), ("compare", "Compare two options"),
                                     ("complete", "Complete the code")]
PLACEMENTS: List[Tuple[str, str]] = [("before", "Before the concept"), ("after", "After the concept")]
STYLES: List[Tuple[str, str]] = [("simple", "Simple and friendly"), ("standard", "Standard"), ("technical", "Technical and precise")]

_STYLE_TEXT = {"simple": "simple and friendly: short sentences, everyday words, no jargon without a plain explanation",
               "standard": "standard: clear and direct",
               "technical": "technical and precise: correct terms, exact wording, no loose comparisons"}


def options() -> Dict[str, Any]:
    """What the form offers."""
    pairs = lambda rows: [[k, v] for k, v in rows]
    return {"languages": pairs(LANGUAGES), "quiz_types": pairs(QUIZ_TYPES), "placements": pairs(PLACEMENTS), "styles": pairs(STYLES)}


def _label(rows: List[Tuple[str, str]], key: Optional[str]) -> Optional[str]:
    return next((v for k, v in rows if k == key), None)


def names_several(example: Optional[str]) -> bool:
    """True when the running example field holds a list (commas, semicolons or line breaks). The AI is told how to use several examples; it is never asked to pick one silently."""
    from agents.example_plan import example_list
    return len(example_list(example)) >= 2


def clean(language: Optional[str], quiz_types: Optional[List[str]], placement: Optional[str], example: Optional[str], style: Optional[str]) -> Dict[str, Any]:
    """The choices checked and tidied. Raises ValueError with a sentence the SME can read when a value is not one of the options."""
    language = (language or "").strip().lower() or None
    if language and language not in {k for k, _ in LANGUAGES}:
        raise ValueError("Pick the programming language from the list.")
    kinds = []
    for q in quiz_types or []:
        q = str(q).strip().lower()
        if q not in {k for k, _ in QUIZ_TYPES}:
            raise ValueError("Pick the quiz types from the list.")
        if q not in kinds:
            kinds.append(q)
    placement = (placement or "").strip().lower() or None
    if placement and placement not in {k for k, _ in PLACEMENTS}:
        raise ValueError("Quizzes can go before the concept or after the concept.")
    style = (style or "").strip().lower() or None
    if style and style not in {k for k, _ in STYLES}:
        raise ValueError("Pick the explanation style from the list.")
    example = " ".join((example or "").split())[:400] or None
    return {"language": language, "quiz_types": kinds, "placement": placement, "example": example, "style": style}


def of(script) -> Dict[str, Any]:
    """The script's saved choices, as plain values (None or [] when not set)."""
    try:
        kinds = json.loads(script.quiz_types) if getattr(script, "quiz_types", None) else []
    except ValueError:
        kinds = []
    return {"language": getattr(script, "prog_language", None) or None, "quiz_types": [k for k in kinds if k in {q for q, _ in QUIZ_TYPES}],
            "placement": getattr(script, "quiz_placement", None) or None, "example": getattr(script, "running_example", None) or None, "style": getattr(script, "explain_style", None) or None}


def quiz_after(script) -> Optional[bool]:
    """True when the SME wants each quiz after the concept it checks, False for before it, None when they did not say (the class's own profile decides)."""
    p = of(script)["placement"]
    return None if p is None else p == "after"


def lines(script, with_example: bool = True) -> List[str]:
    """The choices as plain sentences, only for what was set."""
    s, out = of(script), []
    if s["language"]:
        lang = _label(LANGUAGES, s["language"])
        out.append("Programming language: No code. The script has no code; teach in words and diagrams." if s["language"] == "none" else
                   f"Programming language: {lang}. All code, the code in quizzes and the code in animations is {lang}, and it runs as written." if s["language"] != "pseudocode" else
                   "Programming language: Pseudocode. Code is written as plain pseudocode, not in a real language.")
    if s["quiz_types"]:
        out.append("Quiz types to use: " + ", ".join(_label(QUIZ_TYPES, k) for k in s["quiz_types"]) + ". Use only these kinds of quiz question.")
    if s["placement"] == "after":
        out.append("Quiz placement: each quiz comes AFTER the concept it checks, and tests only what was just taught. Write each quiz's plan note that way: it checks what was just taught. Never write "
                   "'before teaching', 'think first' or 'then teach' in a quiz's note.")
    elif s["placement"] == "before":
        out.append("Quiz placement: each quiz comes BEFORE the concept it tests: it asks first, and the cards right after it answer it. Write each quiz's plan note that way: learners predict first, and the next "
                   "card explains. Never write 'after teaching' or 'just taught' in a quiz's note.")
    if s["example"] and not with_example:
        pass
    elif s["example"] and names_several(s["example"]):
        out.append(f"Running examples the SME wrote: {s['example']}. If this names several separate examples, use all of them across the class: give each concept or section ONE of them, and keep that "
                   "example's names and data the same wherever it appears. Never mix two examples inside one card, and do not invent a different one. These are the SME's preferences: use an example only where "
                   "it genuinely helps explain an idea; a card that is clear without an example needs none. Card titles name the idea, never one of the examples. A change of example between parts of the class is "
                   "intended and is never a breach of the one-running-example rule.")
    elif s["example"]:
        out.append(f"Running example: {s['example']}. This is the SME's preferred example. Use it wherever it genuinely helps explain an idea, with the same names and data each time. Do not force it into a card "
                   "that does not need an example, and do not invent a different running story; a card that is clear without an example needs none.")
    if s["style"]:
        out.append(f"Explanation style: {_STYLE_TEXT[s['style']]}.")
    return out


def prompt_block(script, with_example: bool = True) -> str:
    """The text added to every AI prompt that uses the script's inputs. Empty when the SME set nothing."""
    ls = lines(script, with_example)
    return ("SCRIPT SETTINGS CHOSEN BY THE SME (follow them in every card):\n" + "\n".join(f"- {x}" for x in ls)) if ls else ""
