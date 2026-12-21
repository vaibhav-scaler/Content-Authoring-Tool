"""
Agent 1: Outliner Agent
Proposes card-level outline for a class, grouped into sections.
Handles GTG / Edit / ReThink flows from SME.
Uses Claude Sonnet for LLM-backed outline generation.
"""

import os
import re
import json
from typing import List, Dict, Any, Optional
from dotenv import load_dotenv

load_dotenv()

from agents.shared_context import CARD_TYPES, LIMITS, SME_SECTION_TYPES, TEACHING_CARD_TYPES, break_minutes, cards_for_duration, is_break_card, is_break_text

from agents.llm import call_llm_json, llm_configured

EXECUTION_MODE = os.getenv("EXECUTION_MODE", "hybrid")


# ── Outliner System Prompt Template ──────────────────────────────────────────

OUTLINER_SYSTEM = """\
You are the Outliner for Scaler's script authoring tool.
{block_a}
{block_b}
"""

OUTLINER_TASK = """\
TASK
Propose a card-level outline for {class_title}. Do not write card content yet.

STEPS
1. Map every agenda item and learning outcome to one or more cards.
2. Use the running example given for this class as the one example of the whole class. If none is given, pick one authentic, relatable running system tailored to what this class's agenda covers.
   It can be ANY relatable everyday system that anyone can immediately understand
   (for example: UPI payment transfers, BookMyShow seat booking, WhatsApp messaging, train/bus reservation, grocery delivery, parcel courier tracking, or ATM withdrawals).
   Do NOT add a second, different everyday example beside it: when a card needs an analogy, it is the running example itself, shown in a new way.
   STRICT REQUIREMENT: Any analogy MUST come from everyday real-world life that any student or engineer encounters daily.
   NEVER use esoteric, academic, or abstract analogies (such as rockets, fighter jets, particle accelerators, or nuclear reactors).
   State clearly where the example is a simplification and where it breaks.
3. Plan the difficulty climb for Track: {track} (Beginner | Intermediate | Advanced) to the target outcome,
   honouring the content mix ({beginner_pct}% beginner / {advanced_pct}% advanced).
4. Compare against PAST_CLASSES and UPCOMING_CLASSES and flag overlap.
5. Group cards into sections of 2 to 5 cards each, for section-by-section
   drafting and review.
6. Plan {min_cards} to {max_cards} cards in total (rule S1). Allocate durations that sum exactly to {duration_min} minutes
   (i.e. {duration_sec} seconds), with each card inside its range: concept, problem, walkthrough, faq and recap
   {t_lo} to {t_hi} minutes, quiz {q_lo} to {q_hi}, instructor_note and agenda {n_lo} to {n_hi}.
   card_type must be one of: instructor_note, agenda, concept, problem, walkthrough, quiz, faq, recap.
7. QUIZ FIRST: a quiz card comes BEFORE the cards that teach its topic, never after. It asks the learner to think, and the next cards answer it.
   Give a quiz the same agenda_items as the cards it comes before. Plan one short quiz (2 to 3 minutes) before EACH agenda topic, so the instructor asks first and
   then teaches every topic; put it right before that topic's first card, not stacked with other quizzes.
8. SCOPE: teach only what the agenda and learning outcomes in the context ask for, and use the SME's additional
   resources and reference material where given. Every card names the agenda items and outcomes it serves, using their
   exact wording. Add nothing else. The class title, module name and track name are LABELS, not scope: a topic that is in the title
   but not in the agenda or outcomes is not taught. Every concept, problem and walkthrough card must serve at least one agenda item or outcome.
   Never plan a card about anything an UPCOMING_CLASSES entry lists in its AGENDA; the only mention of an upcoming class is one closing
   line inside the recap. An upcoming class's title is only a label: a topic that is in its title but not in its agenda is not off limits. When one of this class's agenda items
   is close to an item in a later class's agenda, keep to what this class's agenda asks for and teach nothing of the later item itself.
9. NO NEW TOPICS OR TERMS: use only the technical terms that the agenda, the outcomes or the reference material use. Never add a topic or term they do not name (for example a compiler,
   machine code or a framework nobody asked for). Anything you say about a language must be true for that language (Python is run by an interpreter, not compiled to machine code).
10. TITLES AND ITEMS: a quiz title is a real question ("Predict: What does this loop print?"), never an agenda item copied. When an agenda item names a demo, hands-on work or Q&A, plan a card
   whose title says so, with its own time. Program logistics (PSP, attendance, contests, FAQs, dashboard) together take at most 15% of the class and never carry code.
11. LEVELS: advanced means a harder example of the same agenda topic, never a different topic. Basic if / else and simple loops are beginner topics.
12. ANALOGIES: an analogy is a simplification, so say that it is simplified, and do not state exact facts about the real system (UPI, banks, trains) that you are not sure of.
Keep every text field short: teaching_shape_note at most 15 words. A long answer will not fit, so brevity matters.

OUTPUT (JSON only)
{{
  "assumptions": [string],
  "running_example": string,
  "sections": [{{
    "section_id": string,
    "goal": string,
    "cards": [{{
      "card_id": string, "card_type": string, "title": string,
      "agenda_items": [string],
      "teaching_shape_note": string,
      "duration_sec": number
    }}]
  }}],
  "total_duration_sec": number
}}
agenda_items lists the exact agenda items or learning outcomes (their wording) that the card serves.
Visual cards are planned separately, so leave them out.
"""

RETHINK_ADDENDUM = """\
SME INSTRUCTIONS FOR THIS OUTLINE. They come first: they override every default above, except the class scope, the card count and minutes, and the quiz-first rule.
{rethink_feedback}
{earlier}
THE CURRENT OUTLINE (the one the SME is reacting to):
{current}

Apply the instructions exactly. Keep everything they do not mention exactly as it is now: the running example and analogy, the card order, the titles and the minutes.
Change only what they ask for.
"""

RETHINK_FRESH = """\
The SME chose ReThink without saying what to change.
Produce a STRUCTURALLY DIFFERENT outline, not a reworded one. Change section grouping, card order, analogy, or running example.
"""


def agenda_from_instruction(feedback: Optional[str], current_agenda: List[str], script_id: Optional[int] = None) -> Optional[List[str]]:
    """The new class agenda when the SME's ReThink instruction asks to change it ("change the agenda into this: ..."), else None.
    The agenda is the class scope: the outliner may not override it, so without this step a request to change it was ignored and the same outline came back.
    Only an instruction that mentions the agenda is looked at, and the SME's own wording is kept."""
    text = (feedback or "").strip()
    if not text or not re.search(r"\bagenda", text, re.I):
        return None
    prompt = (
        "An SME is giving instructions to rework a class outline. Decide whether they ask to CHANGE or REPLACE the class agenda.\n"
        "If they do, return the new agenda: the items they list, in their order and in their own wording, one per item. Remove only bullets, numbers and dashes in front of an item. "
        "Do not reword, merge, add or drop items. An item may run straight into another instruction on the same line "
        "(for example \"Big-O lies and then based on that regenerate the other cards\"): keep the item (\"Big-O lies\") and leave the instruction out.\n"
        "If they only mention the agenda without asking to change it (for example \"keep the agenda\"), return replace false.\n"
        'Return ONLY JSON: {"replace": true or false, "agenda": ["item", ...]}\n\n'
        f"CURRENT AGENDA:\n{json.dumps(current_agenda or [], ensure_ascii=False)}\n\nSME INSTRUCTION:\n{text[:3000]}"
    )
    try:
        got = call_llm_json(messages=[{"role": "user", "content": prompt}], max_tokens=800, agent="outline_assist", script_id=script_id)
    except Exception as e:                                     # the outline is still made, from the agenda the script has
        print(f"Agenda change not read from the instruction ({str(e)[:100]})")
        return None
    if not isinstance(got, dict) or got.get("replace") is not True:
        return None
    items = [re.sub(r"^\s*(?:[-*\u2022]|\d+[.)])\s*", "", str(i)).strip() for i in (got.get("agenda") or []) if str(i).strip()]
    items = list(dict.fromkeys(i for i in items if i))[:12]
    return items or None


def _clip(text: str, n: int = 80) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text if len(text) <= n else text[: n - 1].rstrip() + "\u2026"


_LEVEL_WORDS = {"beginner": "Beginner level: plain words, one small step at a time.", "bridge": "A bridge: the class steps up here from the basics to the deeper idea.",
                "advanced": "Advanced level: edge cases and trade-offs, for learners who have the basics."}
_VISUAL_WORD = {"mermaid": "a diagram", "diagram": "a diagram", "animation": "an animation", "image": "an image"}


def _plain_title(card: Dict[str, Any]) -> str:
    """The card's own title as its one-line summary, without a type prefix such as "Check:" or "FAQ:"."""
    t = re.sub(r"^\s*(predict|quiz|check|bridge|recap|faq|going deeper|walkthrough|concept|problem)\s*:\s*", "", str(card.get("title") or ""), flags=re.I).strip()
    return t.rstrip("?!. ") or str(card.get("title") or "").strip()


def _own_note(card: Dict[str, Any]) -> str:
    """The card's planning note when it says something specific (the generic default is skipped)."""
    n = re.sub(r"\s+", " ", str(card.get("teaching_shape_note") or "")).strip()
    return "" if (not n or n.startswith("Why -> What") or n.lower().startswith(("chat question first", "ask first", "check what was just taught"))) else n


def describe_card(card: Dict[str, Any], outline: Dict[str, Any]) -> str:
    """One or two plain sentences for the outline screen: what this card is for and what it will contain, so the SME does not have to guess from the title.
    Built from the card's own summary (its title and planning note, so an edit to either changes it), its type, level, code and pictures, and its place among the
    other cards. No model call, so it always matches the plan on screen."""
    kind = str(card.get("card_type") or "").lower()
    from agents.card_summary import fresh
    written = fresh(card)
    if written and kind not in ("welcome", "agenda", "instructor_note", "announcement", "custom"):
        return written                                                  # the model's own summary, while it still matches the card
    subject = _plain_title(card)
    if not subject or _KIND_WORDS.match(subject) or len(subject.split()) < 2:            # a bare "FAQ" or "Recap" says nothing: use what the card covers
        subject = "; ".join(_clip(a, 60) for a in (card.get("agenda_items") or []) if str(a).strip())[:110] or subject
    subject = _clip(subject, 110)
    note = _clip(_own_note(card), 140)
    if kind == "welcome":
        return "Opens the class with a short, warm welcome and leads into the agenda. Nothing is taught here."
    if kind == "agenda":
        n = len(card.get("agenda_items") or [])
        return f"Reads the agenda aloud, one line for each of the {n} items with how long it takes. Nothing is taught here." if n else "Reads the agenda aloud, with how long each item takes. Nothing is taught here."
    if kind == "instructor_note":
        return _clip(card.get("teaching_shape_note"), 160) or "A note for the instructor. It is not read aloud to the class."
    if kind in ("announcement", "custom"):
        return ("An announcement for the class. " if kind == "announcement" else "A section of your own. ") + "It says only what you write for it; it is not an agenda topic."
    cards = _cards_in_order(outline) if isinstance(outline, dict) and outline.get("sections") else []
    here = next((k for k, c in enumerate(cards) if c is card), None)
    if kind == "quiz":
        mine = {str(a).strip().lower() for a in (card.get("agenda_items") or [])}
        nxt = next((c for c in (cards[here + 1:] if here is not None else []) if c.get("card_type") in ("concept", "problem", "walkthrough")), None)
        asks_first = bool(nxt) and bool(mine & {str(a).strip().lower() for a in (nxt.get("agenda_items") or [])}) and not any(
            c.get("card_type") in ("concept", "problem", "walkthrough") and mine & {str(a).strip().lower() for a in (c.get("agenda_items") or [])} for c in (cards[:here] if here is not None else []))
        if asks_first:
            return f"Asks one short question before the topic is taught, so the class thinks first: {subject}. The next card gives the answer."
        return f"Checks what was just taught with one short question: {subject}. It has answer options and a reason for each wrong one."
    if kind == "faq":
        return f"Answers the doubts learners usually have: {subject}."
    if kind == "recap":
        return f"Pulls the whole class together and closes it: {subject}."
    doing = {"concept": "Explains the idea in plain words", "problem": "Sets up a problem and works to its solution",
             "walkthrough": "Works through a worked example step by step on small numbers"}.get(kind, "Teaches this part of the class")
    extras = []
    if card.get("has_code"):
        extras.append("code")
    vis = [v for v in ((outline or {}).get("visual_cards") or []) if v.get("parent_card_id") == card.get("card_id")]
    for v in vis[:2]:
        extras.append(f"{_VISUAL_WORD.get(str(v.get('kind') or '').lower(), 'a visual')} ({_clip(v.get('title'), 40)})")
    text = f"{doing}: {subject}."
    if note:
        text += f" Plan: {note.rstrip('. ')}."
    if extras:
        text += " Includes " + " and ".join(extras) + "."
    level = _LEVEL_WORDS.get(str(card.get("level") or "").lower())
    return text + (" " + level if level else "")


def outline_descriptions(outline: Any) -> List[str]:
    """The description of every card of the outline, in card order (see describe_card)."""
    if not isinstance(outline, dict) or not outline.get("sections"):
        return []
    return [describe_card(c, outline) for c in _cards_in_order(outline)]


def outline_digest(outline: Any) -> str:
    """The current outline in a few lines, so a ReThink can change what was asked and keep the rest."""
    if not isinstance(outline, dict):
        return "(not available)"
    lines = []
    if outline.get("running_example"):
        lines.append(f"Running example: {outline['running_example']}")
    n = 0
    for s_ in outline.get("sections", []):
        for c in s_.get("cards", []):
            n += 1
            lines.append(f"{n}. [{c.get('card_type')}] {c.get('title')} ({round((c.get('duration_sec') or 0) / 60.0, 1)} min)"
                         + (f" - serves: {'; '.join(str(a)[:60] for a in (c.get('agenda_items') or [])[:3])}" if c.get("agenda_items") else ""))
    return "\n".join(lines)[:3500] or "(empty)"


DSA_OUTLINE_ADDENDUM = """\
DSA CLASS RULES. These replace any rule above that says otherwise.
- NO running example, analogy or story carried through the cards. Set "running_example" to "". Card titles name the DSA idea (for example "Count factors by checking up to the square root"), never a story about seats, chats or restaurants.
- A quiz comes AFTER the cards that teach its topic and checks it. This replaces rule 7 (QUIZ FIRST).
- Each agenda item is taught in one unit: a single concept, problem or walkthrough card, or, when the item is a problem to solve, a short problem unit (the problem statement, the concept, the walkthrough with its dry run and complexity). Within a unit every card teaches a different part: say which part in the card's "teaching_shape_note", and never repeat what another card of the unit teaches. A quiz, the FAQ or the recap may refer back to it.
- Plan no instructor-note card and no second welcome card: the opening cards are added by the system.
- Teach each idea directly: the problem, a worked dry run on small numbers, then the rule.
"""


def rethink_addendum(feedback: Optional[str], current_outline: Any = None, earlier: Optional[List[str]] = None) -> str:
    """The text added to the outline request when the SME asks for a ReThink. With words from the SME it is a targeted change of the current outline; without
    words it is a fresh structure."""
    if not (feedback or "").strip():
        return RETHINK_FRESH
    prior = [e for e in (earlier or []) if e and e.strip() and e.strip() != feedback.strip()]
    return RETHINK_ADDENDUM.format(rethink_feedback=feedback.strip(), current=outline_digest(current_outline),
                                   earlier=("EARLIER INSTRUCTIONS THAT STILL APPLY unless the new ones change them:\n" + "\n".join(f"- {e.strip()}" for e in prior[-4:])) if prior else "")

EDIT_ADDENDUM = """\
The SME chose Edit and returned the modified outline below.
EDITED OUTLINE:
{edited_outline}

Validate the edited outline against ALL Block B rules and Block A context.
Return it with any new overlap_flags or coverage_check warnings.
"""


FIX_ADDENDUM = """\
CHECKER FEEDBACK
Your previous outline failed these checks, which were run by code:
{problems}

Return a corrected outline. Keep everything that is already good and change only what the checks require.
"""


def dsa_outline_addendum() -> str:
    """The DSA rules for the outline, followed by the class flow of the DSA blueprint (data/blueprints/dsa.md) when it has one: the order of the cards and what the class must hold."""
    from agents import blueprint
    flow = blueprint.block("dsa", "flow")
    if not flow:
        return DSA_OUTLINE_ADDENDUM
    planning = blueprint.block("dsa", "outline")
    return (DSA_OUTLINE_ADDENDUM + "\nCLASS FLOW. This is the SME's own blueprint for the shape of a DSA class. Follow it for the order of the cards and for what the class must hold "
            "(welcome, agenda, problem units, quizzes, diagrams, code, a FAQ of common doubts and a recap); where it differs from a rule above, it wins.\n" + flow + "\n"
            + (("\nOUTLINE PLANNING (the SME's rules for planning the outline; follow them where they fit the outline format above):\n" + planning + "\n") if planning else ""))


# What the class flow asks every DSA class to hold, checked on the finished outline (the cards that are missing are named for the SME, never invented).
_FLOW_NEEDS = (("welcome", "a welcome card"), ("agenda", "an agenda card"), ("quiz", "a quiz"), ("faq", "a FAQ / Common Doubts card"), ("recap", "a recap card"))


def dsa_flow_gaps(outline: Dict[str, Any]) -> List[str]:
    """What the DSA class flow expects that the outline does not have: a welcome, an agenda, a quiz, a diagram, a FAQ or a recap, and code when the SME asked for some.
    Empty when the blueprint has no class flow or the outline holds everything."""
    from agents import blueprint
    if not blueprint.block("dsa", "flow") or not isinstance(outline, dict) or not outline.get("sections"):
        return []
    cards = _cards_in_order(outline)
    kinds = {str(c.get("card_type") or "").lower() for c in cards}
    gaps = [f"The DSA class flow expects {label}; none is planned." for kind, label in _FLOW_NEEDS if kind not in kinds]
    if not outline.get("visual_cards") and not any(c.get("visuals_planned") for c in cards):
        gaps.append("The DSA class flow expects a diagram for a key structure or trace; none is planned.")
    return gaps


def generate_outline(
    class_title: str,
    agendas: List[str],
    duration_minutes: int,
    content_mix_beginner: int,
    code_ratio: int,
    memory_context: Dict[str, Any],
    block_a_context: Optional[str] = None,
    learning_outcomes: Optional[str] = None,
    additional_resources: Optional[str] = None,
    api_docs: Optional[str] = None,
    reference_urls: Optional[str] = None,
    rethink_feedback: Optional[str] = None,
    edited_outline: Optional[str] = None,
    fix_problems: Optional[List[str]] = None,
    rethink: bool = False,
    current_outline: Any = None,
    earlier_feedback: Optional[List[str]] = None,
    level: str = "intermediate",
    track: Optional[str] = None,
    script_id: Optional[int] = None,
    profile: str = ""
) -> Dict[str, Any]:
    """
    Generates a structured outline grouped into sections.
    Returns the full Outliner JSON schema (sections, overlap_flags, coverage_check, etc.).
    Handles ReThink and Edit flows when feedback is provided.
    """
    if not llm_configured() or EXECUTION_MODE == "mock":
        from agents.llm import LLMUnavailable, mock_fallback_allowed
        if not mock_fallback_allowed():                       # no key: say so, rather than invent a sample outline
            raise LLMUnavailable("The AI is not configured, so the outline cannot be made. Add the AI key in backend/.env and restart. Sample text is never written in its place.")
        from agents.mock_provider import get_mock_outline
        flat_cards = get_mock_outline(
            class_title=class_title,
            duration_mins=duration_minutes,
            agendas=agendas,
            rethink_feedback=rethink_feedback,
            additional_resources=additional_resources
        )
        return _wrap_flat_cards_as_sections(flat_cards, class_title, duration_minutes)

    try:
        from agents.shared_context import OUTLINER_RULES as BLOCK_B_GOOD_SCRIPT_RULES

        # Build context header
        if block_a_context:
            context_header = block_a_context
        else:
            context_header = (
                "<context>\n"
                f"Class title: {class_title}\n"
                f"Duration: {duration_minutes} minutes\n"
                f"Agenda (nested): {json.dumps(agendas, indent=2)}\n"
                f"Learning outcomes: {learning_outcomes or 'Comprehensive mastery.'}\n"
                f"Content mix: {content_mix_beginner}% beginner, "
                f"{100 - content_mix_beginner}% advanced\n"
                f"Code to content ratio: {code_ratio}% Code\n"
                "</context>"
            )

        system_prompt = OUTLINER_SYSTEM.format(
            block_a=context_header,
            block_b=BLOCK_B_GOOD_SCRIPT_RULES
        )

        task_prompt = OUTLINER_TASK.format(
            class_title=class_title,
            track=track or "Core Track",
            level=level,
            beginner_pct=content_mix_beginner,
            advanced_pct=100 - content_mix_beginner,
            duration_min=duration_minutes,
            duration_sec=duration_minutes * 60,
            min_diagrams=LIMITS["min_diagrams"],
            min_cards=cards_for_duration(duration_minutes)[0], max_cards=cards_for_duration(duration_minutes)[1],
            t_lo=LIMITS["teaching_card_minutes"][0], t_hi=LIMITS["teaching_card_minutes"][1],
            q_lo=LIMITS["quiz_card_minutes"][0], q_hi=LIMITS["quiz_card_minutes"][1],
            n_lo=LIMITS["note_card_minutes"][0], n_hi=LIMITS["note_card_minutes"][1]
        )

        from agents.image_gen import without_image_option
        task_prompt = without_image_option(task_prompt)
        b_pct = max(0, min(100, int(content_mix_beginner)))
        task_prompt += (
            f"\n\nTHE SME'S PLAN (follow it): {b_pct}% beginner and {100 - b_pct}% advanced, and about {code_ratio}% of the cards carry code.\n"
            + ("- DIFFICULTY ARC: the class climbs. The first " + str(b_pct) + "% of the teaching minutes is beginner level (plain words, one small idea at a time), then one bridge card "
               "where the class steps up, then the remaining " + str(100 - b_pct) + "% at advanced level (edge cases, how it works inside, trade-offs). Order the cards from the basics to the depth: "
               "no advanced idea before the basics it needs.\n" if 0 < b_pct < 100 else
               ("- Everything stays at beginner level: no internals or edge cases beyond the basics.\n" if b_pct >= 100 else "- Everything is advanced level: the learners already know the basics.\n"))
            + f"- CODE: plan code on about {code_ratio}% of the cards, mostly walkthrough cards, spread through the class. Code comes after the idea it shows. "
              f"{'Put more of it in the advanced part.' if 0 < b_pct < 100 else ''}\n")
        n_anim = min_animations_for(track)
        if n_anim:
            task_prompt += (f"\n\nANIMATIONS: this is a beginner track, so at least {n_anim} of the visual cards must be kind \"animation\" "
                            "(a step-by-step change over time that a learner watches), for example a query running or a request travelling.")

        if profile == "dsa":
            task_prompt += "\n\n" + dsa_outline_addendum()

        # Append ReThink or Edit addendum if applicable
        if rethink_feedback or rethink:
            task_prompt = rethink_addendum(rethink_feedback, current_outline, earlier_feedback) + "\n\n" + task_prompt if (rethink_feedback or "").strip() else task_prompt + "\n\n" + RETHINK_FRESH
        elif edited_outline:
            task_prompt += "\n\n" + EDIT_ADDENDUM.format(
                edited_outline=edited_outline
            )
        elif fix_problems:
            task_prompt += "\n\n" + FIX_ADDENDUM.format(problems="\n".join(f"- {p}" for p in fix_problems))

        # Whichever model the client is set to use (Claude / OpenRouter Sonnet by default) writes the outline.
        outline = call_llm_json(
            system=system_prompt,
            messages=[{"role": "user", "content": task_prompt}],
            max_tokens=10000,       # an outline is about 4000 tokens and Sonnet 5.5's hidden reasoning is counted in the limit; at 4000 the reply was often cut off mid-JSON. Only what is used is paid for.
            temperature=0.3,
            agent="outliner",
            script_id=script_id
        )

        outline = fill_card_defaults(outline)
        outline = _normalize_outline_duration(outline, duration_minutes)
        outline = normalize_visual_cards(outline)
        outline = ensure_visual_cards(outline, agendas, learning_outcomes, min_animations=min_animations_for(track))
        return ensure_animations(outline, min_animations_for(track))

    except Exception as e:
        from agents.llm import mock_fallback_allowed
        if not mock_fallback_allowed():
            raise      # a failed model call must be seen, not hidden behind sample content
        print(f"Warning: Outliner agent failed ({e}). Falling back to dynamic mock.")
        from agents.mock_provider import get_mock_outline
        flat_cards = get_mock_outline(
            class_title=class_title,
            duration_mins=duration_minutes,
            agendas=agendas,
            rethink_feedback=rethink_feedback,
            additional_resources=additional_resources
        )
        return _wrap_flat_cards_as_sections(flat_cards, class_title, duration_minutes)


VISUAL_PLANNER_TASK = """\
You plan the visual cards for a lecture outline. Do not change the cards.
Running example: {running_example}
Scope. Agenda: {agenda}. Learning outcomes: {outcomes}

CARDS (id, type, title, the agenda items it serves)
{cards}

Plan {need} to {most} visual cards (at least {need}). Each is attached to one teaching card (concept, walkthrough, problem or recap), at
most one per card, and only where a picture teaches better than words. At least one must branch or compare, and one
should be a recap that shows the whole class as one mental model.
- kind: "diagram" (flow, comparison or architecture), "animation" (a step-by-step change over time) or "image".
- It serves an agenda item or outcome, written in the exact words above, and shows nothing outside the scope.
- Use names from the running example. "prompt" is one or two sentences saying what to draw or animate, under 40 words, so the whole answer stays short.
  "elements" lists at most {max_nodes} labels.
- A "diagram" is drawn as a flowchart of boxes joined by arrows (at most {max_nodes} boxes in total, counting every box). It cannot draw axes, curves, grids, icons, markers
  or colours, so never ask for them; put the detail inside the text of the boxes. Anything that moves or changes over time is an "animation", not a diagram.

Return ONLY JSON:
{{"visual_cards": [{{"visual_id": "V01", "parent_card_id": string, "kind": string, "title": string,
  "serves_agenda_items": [string], "serves_outcomes": [string], "prompt": string, "elements": [string]}}]}}
"""


def min_animations_for(track: Optional[str]) -> int:
    """Beginner tracks need more to look at: at least 2 animations. Other tracks have no minimum."""
    return 2 if "beginner" in (track or "").lower() else 0


_MOTION = ("step", "sequence", "process", "flow", "trace", "query", "execut", "request", "cycle", "loop", "lifecycle", "journey", "pipeline",
           "handshake", "travel", "happens")
_STILL = ("compar", "versus", " vs ", "architecture", "recap", "mental model", "overview", "table", "difference")


def ensure_animations(outline: Dict[str, Any], minimum: int) -> Dict[str, Any]:
    """Make sure at least `minimum` visual cards are animations. When the model planned too few, the diagrams that describe a process
    over time (steps, flows, queries) are turned into animations; comparisons, architectures and recaps stay diagrams. No model call."""
    visuals = outline.get("visual_cards") or []
    have = sum(1 for v in visuals if v.get("kind") == "animation")
    if minimum <= 0 or have >= minimum:
        return outline

    def score(v):
        text = f" {v.get('title', '')} {v.get('prompt', '')} ".lower()
        return sum(w in text for w in _MOTION) - 2 * sum(w in text for w in _STILL)

    candidates = sorted((v for v in visuals if v.get("kind") != "animation"), key=score, reverse=True)
    converted = []
    for v in candidates[:minimum - have]:
        v["kind"] = "animation"
        converted.append(v.get("visual_id"))
    if converted:
        outline.setdefault("auto_adjustments", []).append(f"Turned visual card(s) {', '.join(map(str, converted))} into animations (beginner tracks need at least {minimum}).")
    return outline


def ensure_visual_cards(outline: Dict[str, Any], agendas: Optional[List[str]], outcomes: Optional[str], min_animations: int = 0) -> Dict[str, Any]:
    """When the outline came back with fewer visual cards than the rules need, plan them in a separate small request.
    The big outline request sometimes skips them when its prompt is large; this one only has that job."""
    existing = outline.get("visual_cards") or []
    need = LIMITS["min_diagrams"] - len(existing)
    cards = [c for sec in outline.get("sections", []) for c in sec.get("cards", [])]
    if need <= 0 or not cards or not (llm_configured() and EXECUTION_MODE != "mock"):
        return outline
    taken = {v.get("parent_card_id") for v in existing}
    listing = [{"id": c.get("card_id"), "type": c.get("card_type"), "title": c.get("title"),
                "agenda_items": c.get("agenda_items") or []} for c in cards if c.get("card_id") not in taken
               and str(c.get("card_type")) in ("concept", "walkthrough", "problem", "recap")]
    if not listing:
        return outline
    prompt = VISUAL_PLANNER_TASK.format(
        running_example=outline.get("running_example") or "none", agenda="; ".join(agendas or []) or "derive from the class title",
        outcomes=(outcomes or "").strip() or "derive from the class title", cards=json.dumps(listing, separators=(",", ":")),
        need=need, most=max(need, min(need + 2, len(listing))), max_nodes=LIMITS["max_diagram_nodes"])
    from agents.image_gen import without_image_option
    prompt = without_image_option(prompt)
    if min_animations:
        prompt += f"\nThis is a beginner track: at least {min_animations} visual cards in total must be kind \"animation\"."
    try:
        planned = call_llm_json(messages=[{"role": "user", "content": prompt}], max_tokens=3000, temperature=0.3, agent="visual_planner")
    except Exception as e:
        # a long answer can be cut off or come back as broken JSON: ask once more, for the smallest answer that still does the job
        print(f"Visual planner, first try failed ({e}); asking for a shorter answer")
        short = (prompt + f"\n\nYOUR LAST ANSWER WAS CUT OFF OR NOT VALID JSON. Answer again as short as you can: exactly {need} visual cards, \"prompt\" at most 20 words, "
                 f"\"elements\" at most 5 labels, and nothing outside the JSON.")
        try:
            planned = call_llm_json(messages=[{"role": "user", "content": short}], max_tokens=2000, temperature=0.2, agent="visual_planner")
        except Exception as e2:      # the outline stays valid without them; its checks will say visuals are missing
            print(f"Visual planner skipped: {e2}")
            return outline
    added = [v for v in (planned.get("visual_cards") if isinstance(planned, dict) else []) or [] if isinstance(v, dict)
             and v.get("parent_card_id") not in taken]
    outline["visual_cards"] = list(existing) + added
    return normalize_visual_cards(outline)


VISUAL_KIND_TO_TYPE = {"diagram": "mermaid", "mermaid": "mermaid", "animation": "animation", "image": "image"}


def fill_card_defaults(outline: Dict[str, Any]) -> Dict[str, Any]:
    """The Outliner writes only the essentials of each card, to fit a small token budget. The rest is filled in here."""
    n = 0
    for sec in outline.get("sections", []):
        for c in sec.get("cards", []):
            n += 1
            c.setdefault("card_id", f"C{n:02d}")
            c.setdefault("agenda_items", [])
            c.setdefault("outcomes", [])
            c.setdefault("analogy", None)
            c.setdefault("predict_moment", False)
            c.setdefault("visuals_planned", [])
            c.setdefault("teaching_shape_note", "")
    outline.setdefault("overlap_flags", [])
    return outline


def normalize_visual_cards(outline: Dict[str, Any]) -> Dict[str, Any]:
    """Make the visual_cards list safe to build on: every entry points at a real card, has a known kind, at most 7
    elements and an agenda or outcome it serves (inherited from its parent card when the model left it empty), and
    there are no more than one per two cards. Each card's visuals_planned lists the ids of its visuals."""
    cards = {c.get("card_id"): c for s in outline.get("sections", []) for c in s.get("cards", [])}
    for c in cards.values():             # a made-up card type (for example "closing") becomes a concept card
        c["card_type"] = str(c.get("card_type") or "concept").lower().replace(" ", "_")
        if c["card_type"] not in CARD_TYPES and c["card_type"] not in SME_SECTION_TYPES:
            c["card_type"] = "concept"
    raw = outline.get("visual_cards")
    visuals, seen = [], set()
    for v in raw if isinstance(raw, list) else []:
        if not isinstance(v, dict) or v.get("parent_card_id") not in cards:
            continue
        parent = cards[v["parent_card_id"]]
        vid = str(v.get("visual_id") or f"V{len(visuals) + 1:02d}")
        if vid in seen:
            vid = f"V{len(visuals) + 1:02d}"
        seen.add(vid)
        kind = str(v.get("kind") or "diagram").lower()
        from agents.image_gen import images_enabled
        if kind == "image" and not images_enabled():
            kind = "diagram"                 # pictures are switched off: draw it as a flow diagram instead
        visuals.append({
            "visual_id": vid,
            "parent_card_id": v["parent_card_id"],
            "kind": kind if kind in VISUAL_KIND_TO_TYPE else "diagram",
            "title": v.get("title") or parent.get("title") or vid,
            "serves_agenda_items": v.get("serves_agenda_items") or parent.get("agenda_items") or [],
            "serves_outcomes": v.get("serves_outcomes") or parent.get("outcomes") or [],
            "prompt": v.get("prompt") or v.get("title") or "",
            "elements": [str(e) for e in (v.get("elements") or [])][:LIMITS["max_diagram_nodes"]],
            "status": "planned",
            **({"promised": True} if v.get("promised") else {}),
        })
    limit = max(LIMITS["min_diagrams"], (len(cards) + 1) // 2)
    promised = [v for v in visuals if v.get("promised")]            # a visual the card's own plan note promises is never cut by the cap: the card would talk about a picture that is not there
    visuals = [v for v in visuals if not v.get("promised")][:max(0, limit - len(promised))] + promised
    visuals.sort(key=lambda v: v["visual_id"])
    outline["visual_cards"] = visuals
    for c in cards.values():
        c["visuals_planned"] = [v["visual_id"] for v in visuals if v["parent_card_id"] == c.get("card_id")]
    return outline


_PROMISES_VISUAL = re.compile(r"\b(?:diagrams?|flow\s?charts?|flows?\s+diagrams?|matrix|pictures?|illustrations?|visuali[sz](?:e|es|ed|ing|ation))\b", re.I)
_NO_VISUAL = re.compile(r"\b(?:no|without|free of|not|never)\s+(?:a\s+|any\s+)?(?:diagrams?|pictures?|visuals?|images?)\b", re.I)
_VISUAL_CARD_TYPES = ("concept", "problem", "walkthrough", "faq", "recap")


def promises_visual(*texts: Any) -> bool:
    """True when a card's plan note says the card shows a diagram, picture, matrix or flow chart (and does not say it has none)."""
    text = " ".join(str(t or "") for t in texts)
    return bool(_PROMISES_VISUAL.search(text)) and not _NO_VISUAL.search(text)


def plan_promised_visuals(outline: Dict[str, Any]) -> Dict[str, Any]:
    """A teaching card whose plan note promises a diagram gets one planned, outside the cap on how many visuals a class has. Without it the written card says "here is the diagram" and
    nothing is drawn. By code, no model call; the visual writer expands the plain request later."""
    if not isinstance(outline, dict) or not outline.get("sections"):
        return outline
    visuals = list(outline.get("visual_cards") or [])
    taken = {str(v.get("visual_id")) for v in visuals}
    added = []
    for c in _cards_in_order(outline):
        if str(c.get("card_type") or "").lower() not in _VISUAL_CARD_TYPES or c.get("visuals_planned"):
            continue
        if any(v.get("parent_card_id") == c.get("card_id") for v in visuals):
            continue
        note = " ".join(str(c.get(k) or "") for k in ("teaching_shape_note", "ai_summary"))
        if not promises_visual(note):
            continue
        n = 1
        while f"V{n:02d}" in taken:
            n += 1
        vid = f"V{n:02d}"
        taken.add(vid)
        topic = str(c.get("title") or "this card").split(":")[0].strip()
        visuals.append({"visual_id": vid, "parent_card_id": c.get("card_id"), "kind": "diagram", "title": f"{topic}: the picture", "promised": True,
                        "prompt": f"A simple flow diagram for this card, using the class's running example. The card's plan says: {note.strip()[:300]}", "elements": []})
        added.append(vid)
    if added:
        outline["visual_cards"] = visuals
        outline.setdefault("auto_adjustments", []).append(f"Planned visual card(s) {', '.join(added)}, because the plan notes of those cards promise a diagram.")
        outline = normalize_visual_cards(outline)
    return outline


INTRO_TITLE = "Instructor Introduction"


def merge_opening_cards(outline: Dict[str, Any], target_minutes: int, program_opening: bool = True, first_of_module: bool = False,
                        previous_module: Optional[str] = None, earlier_class: Optional[str] = None, drop_note: bool = False) -> Dict[str, Any]:
    """Every class opens the same way: the mandatory setup, then three cards. Card 1 is a short instructor note "Instructor Introduction" (the instructor
    prepares to introduce themselves). Card 2 is "Welcome & Introductions" (card_type welcome): the spoken welcome and the introduction. Card 3 is
    "Today's Agenda" (card_type agenda): only the agenda with its times. The Outliner's own first note card becomes card 1 and an agenda card it made
    becomes card 3 (it keeps the agenda items); whatever of the three is missing is made. Safe to run twice."""
    sections = outline.get("sections") or []
    if not sections:
        return outline
    cards = [c for s_ in sections for c in s_.get("cards", [])]
    if not cards:
        return outline
    host_cards = sections[0].setdefault("cards", [])

    def put_after(anchor, card):
        for s_ in sections:
            if anchor in s_.get("cards", []):
                s_["cards"].insert(s_["cards"].index(anchor) + 1, card)
                return
        host_cards.insert(0, card)
    first = cards[0]
    if first.get("card_type") != "instructor_note":
        first = {"card_id": "INTRO", "card_type": "instructor_note", "title": INTRO_TITLE, "duration_sec": 60, "agenda_items": [], "outcomes": []}
        host_cards.insert(0, first)
    first["title"], first["duration_sec"] = INTRO_TITLE, 60
    first["teaching_shape_note"] = "A note for the instructor, written by the system: prepare your introduction; you give it right after the welcome."
    carried = list(first.get("agenda_items") or [])
    first["agenda_items"] = []
    cards = [c for s_ in sections for c in s_.get("cards", [])]
    idx = cards.index(first)
    rest = cards[idx + 1: idx + 3]
    later = cards[idx + 1:]
    welcome = next((c for c in later if c.get("card_type") == "welcome"), None)         # the Outliner may have put its welcome or agenda anywhere: the first of each is the class's
    agenda = next((c for c in later if c.get("card_type") == "agenda"), None)
    if welcome is not None:
        for s_ in sections:                                   # the welcome comes straight after the note, never after a teaching card
            if welcome in s_.get("cards", []):
                s_["cards"].remove(welcome)
        put_after(first, welcome)
    new_module = first_of_module and not program_opening            # the first class of a module that is not the track's first: nothing of this module came before it
    follow_up = bool(earlier_class) and not program_opening           # the learners already took a lower-level version of this class
    welcome_title = "Welcome & Introductions" if program_opening else "Welcome back" if follow_up else "Welcome back: A New Module Begins" if new_module else "Welcome back"
    if welcome is None:
        welcome = {"card_id": "WELCOME", "card_type": "welcome", "title": welcome_title, "duration_sec": 120, "agenda_items": [], "outcomes": []}
        put_after(first, welcome)
    if agenda is None:
        agenda = {"card_id": "AGENDA", "card_type": "agenda", "title": "Today's Agenda", "duration_sec": 90, "agenda_items": [], "outcomes": []}
    else:
        for s_ in sections:                                   # the agenda card comes straight after the welcome, wherever the Outliner put it
            if agenda in s_.get("cards", []):
                s_["cards"].remove(agenda)
    for s_ in sections:                                       # a class has one agenda card: a second one the Outliner made is dropped, its agenda items stay on the first
        for extra in [c for c in s_.get("cards", []) if c.get("card_type") == "agenda" and c is not agenda]:
            for item in extra.get("agenda_items") or []:
                if item not in (agenda.get("agenda_items") or []):
                    agenda.setdefault("agenda_items", []).append(item)
            s_["cards"].remove(extra)
    put_after(welcome, agenda)
    welcome["title"], welcome["card_type"] = welcome_title, "welcome"
    welcome["agenda_items"] = []
    welcome["teaching_shape_note"] = ("The approved spoken welcome, a first question in chat, then the instructor's introduction." if program_opening
                                      else f"A warm welcome back. In one or two spoken sentences say that this class builds on '{earlier_class}', which the learners already took, and goes deeper. Do not teach it again here."
                                      if follow_up else "A warm welcome back: the learners are already part of the program, so never say it is their first session. Then welcome them to this new module and its first class. In one or two spoken sentences say how it follows on from the previous module"
                                           + (f" ('{previous_module}')" if previous_module else "") + ". Do not refer to a previous class of this module, do not teach or define anything, do not preview the topics or outcomes (the agenda card does that), make no claim about the module you were not given, keep every paragraph to 4 sentences or fewer, and end by leading into the agenda card."
                                      if new_module else "A warm welcome back that opens with something specific to today's topic (a surprising number, a short puzzle or a problem the learners will meet today), then one or two sentences on how it follows the last class. No stock opening, not the class's running-example story, no teaching or definitions, no preview of the topics or outcomes (the agenda card does that), and end by leading into the agenda card.")
    agenda["title"] = "Today's Agenda"
    agenda["duration_sec"] = min(float(agenda.get("duration_sec") or 90), 120)
    agenda["teaching_shape_note"] = "Only the agenda: read aloud as a short numbered list, each item with about how many minutes it takes."
    agenda["agenda_items"] = list(dict.fromkeys(carried + list(agenda.get("agenda_items") or [])))
    if program_opening and not drop_note:                     # the track's first class: the instructor introduces themself once, inside the welcome, so there is no separate note card
        for s_ in sections:
            if first in s_.get("cards", []):
                s_["cards"].remove(first)
        welcome["duration_sec"] = max(float(welcome.get("duration_sec") or 0), 180.0)         # the welcome and the instructor's own introduction: three minutes, the longest a welcome card runs
    if drop_note:                                             # a class that is not the track's first: the instructor does not introduce themself, so no note card
        for s_ in sections:
            if first in s_.get("cards", []):
                s_["cards"].remove(first)
        welcome["duration_sec"] = min(float(welcome.get("duration_sec") or 120), 120.0)       # a welcome back that only welcomes and moves on takes about two minutes: the note's minute goes to the teaching cards
        welcome["teaching_shape_note"] = welcome["teaching_shape_note"] + " The instructor does not introduce themself in this class."
    extra = [c for c in _cards_in_order(outline) if c is not first and c is not welcome and c is not agenda and not is_break_card(c) and (
             c.get("card_type") == "welcome"                                                               # a second welcome card of any wording
             or (c.get("card_type") in ("instructor_note", "custom", "announcement") and re.search(r"welcome|introduc|hello|greet", c.get("title") or "", re.I))
             or (c.get("card_type") in ("concept", "faq") and not c.get("agenda_items") and re.search(r"welcome|hello|greet", c.get("title") or "", re.I)))]
    for c in extra:                                           # the Outliner drafted a second welcome of its own; the class has one welcome card, so it goes
        for s_ in sections:
            if c in s_.get("cards", []):
                s_["cards"].remove(c)
    if extra:
        outline.setdefault("auto_adjustments", []).append("Took out a second welcome note: the class opens with one welcome card.")
    adj = outline.setdefault("auto_adjustments", [])
    note = ("The class opens with the spoken Welcome & Introductions card (the instructor introduces themself there, once), then a card with only the agenda." if program_opening and not drop_note
            else "The class opens with the instructor note (Instructor Introduction), the spoken Welcome & Introductions card, then a card with only the agenda.")
    if note not in adj:
        adj.append(note)
    return _normalize_outline_duration(outline, target_minutes)


# ---- the SME's inputs, turned into a plan for every card -------------------------------------------------------------------------------------
LEVEL_CARD_TYPES = ("concept", "problem", "walkthrough")      # the cards that teach, so the ones that have a level and can carry code
LEVELS = ("beginner", "bridge", "advanced")


def _cards_in_order(outline: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [c for s_ in outline.get("sections", []) for c in s_.get("cards", [])]


def _plan_levels_by_proportion(outline: Dict[str, Any], beginner_pct: Optional[int]) -> Dict[str, Any]:
    """Give every teaching card a level so the class climbs from beginner to advanced in the SME's proportion, measured in minutes.
    The first `beginner_pct` percent of the teaching minutes is beginner, the card that crosses the boundary is the one bridge (where the class steps
    up), the rest is advanced. 100 means all beginner, 0 means all advanced. A quiz takes the level of the card before it; notes, agenda, FAQ and
    recap have none. The order of the cards is not changed: the Outliner is told to order them from basics to depth, and the Writer is told each
    card's level."""
    cards = _cards_in_order(outline)
    teaching = [c for c in cards if c.get("card_type") in LEVEL_CARD_TYPES]
    for c in cards:
        c.pop("level", None)
    total = sum(float(c.get("duration_sec") or 0) for c in teaching)
    if beginner_pct is None or not teaching or total <= 0:
        return outline
    b = max(0, min(100, int(beginner_pct))) / 100.0
    elapsed = 0.0
    for c in teaching:
        start, end = elapsed / total, (elapsed + float(c.get("duration_sec") or 0)) / total
        elapsed += float(c.get("duration_sec") or 0)
        if b >= 0.999 or end <= b + 1e-9:
            c["level"] = "beginner"
        elif b <= 0.001 or start >= b - 1e-9:
            c["level"] = "advanced"
        else:
            c["level"] = "bridge"                                     # this card crosses the boundary
    last = None
    for c in cards:                                                   # a quiz tests what was just taught, so it has that card's level
        if c.get("card_type") in LEVEL_CARD_TYPES:
            last = c.get("level")
        elif c.get("card_type") == "quiz" and last:
            c["level"] = last
    return outline


def plan_levels(outline: Dict[str, Any], beginner_pct: Optional[int]) -> Dict[str, Any]:
    """The class's levels by the SME's beginner/advanced split; a card whose level the SME chose when adding it (`sme_level`) keeps that choice."""
    cards = _cards_in_order(outline) if isinstance(outline, dict) and outline.get("sections") else []
    mine = [(c, c["sme_level"]) for c in cards if c.get("sme_level") in ("beginner", "bridge", "advanced")]
    outline = _plan_levels_by_proportion(outline, beginner_pct)
    for c, lv in mine:
        c["level"] = lv
    return outline


def _spread(items: List[Any], k: int) -> List[Any]:
    """k of the items, evenly spaced from first to last."""
    if k <= 0 or not items:
        return []
    if k >= len(items):
        return list(items)
    if k == 1:
        return [items[len(items) // 2]]
    return [items[round(i * (len(items) - 1) / (k - 1))] for i in range(k)]


_CODE_WORDS = re.compile(r"\b(query|queries|sql|select|code|coding|program|programs|script|function|functions|variable|variables|loop|loops|print|syntax|command|commands|install|"
                         r"index|indexes|indices|join|joins|table|tables|schema|insert|python|java|javascript|trace|debug|debugging|error|errors|compile|api|class|classes|method|"
                         r"array|arrays|list|string|strings|algorithm|implement|build|b-tree|run|execute|statement)\b", re.I)
_ORIENT_WORDS = re.compile(r"\b(welcome|agenda|career|careers|expectation|expectations|dashboard|journey|close|closing|recap|roadmap|motivation|story|history|hook|session|"
                           r"introduction to the program|what is dsml)\b", re.I)


_LOGISTICS_WORDS = re.compile(r"\b(psp|attendance|contests?|faqs?|dashboard|chat norms|session flow|assignments?\b.*\bnotes|how this program works)\b", re.I)


_UNITS = [False]                  # set while a DSA class is shaped: an agenda item may be taught by a problem unit of several cards, so each card keeps the item
_QUIZ_AFTER = [False]             # set while a DSA class is shaped: a quiz checks what was just taught (it comes after its topic) instead of asking first
_LOGISTICS_OFF = [False]          # set while a class that is itself about contests or program topics is shaped: its cards are the class, not logistics around it


def class_is_about_logistics(class_title: Optional[str]) -> bool:
    """A class named "Beginner Contest 1" or "Contest discussion" teaches that topic: every one of its cards would look like program logistics, and the 14% cap for
    logistics would squeeze the whole class."""
    return bool(class_title and _LOGISTICS_WORDS.search(class_title))


def is_logistics(card: Dict[str, Any]) -> bool:
    """A card about how the program runs (PSP, attendance, contests, FAQs, dashboard), judged from its title. It never carries code."""
    if _LOGISTICS_OFF[0]:
        return False
    return bool(_LOGISTICS_WORDS.search(card.get("title") or "")) or card.get("card_type") == "faq"


def _code_fit(card: Dict[str, Any]) -> int:
    """How well a teaching card suits having code: walkthroughs and problems most, a concept card that is about something you can run, then the rest;
    a card about the program, careers or expectations least. Judged from the card's type, title, note and agenda items."""
    text = " ".join([card.get("title") or "", card.get("teaching_shape_note") or ""] + [str(x) for x in (card.get("agenda_items") or [])])
    score = {"walkthrough": 4, "problem": 3}.get(card.get("card_type"), 0)
    score += 2 * min(2, len(_CODE_WORDS.findall(text)))
    if _ORIENT_WORDS.search(text) and not _CODE_WORDS.search(text):
        score -= 3
    if card.get("level") in ("advanced", "bridge"):               # the deeper part of a class carries more of its code
        score += 1
    return score


_QUIZ_SHOWS_CODE = re.compile(r"\b(this|the|these|following|given|below)\s+(code|loops?|snippets?|functions?|programs?|calls?|nested loops?|recursion)\b", re.I)


def plan_code(outline: Dict[str, Any], code_ratio: Optional[int]) -> Dict[str, Any]:
    """Decide exactly which cards carry code, so the share matches the SME's ratio. The target is that percent of ALL cards (the rule checker measures it
    the same way). Only teaching cards can carry code. Cards are taken best-suited first (see _code_fit), and within the same suitability evenly spread
    through the class. The Writer is told, per card, whether it must have code or must not."""
    cards = _cards_in_order(outline)
    for c in cards:
        c["has_code"] = False
    if code_ratio is None or not cards:
        return outline
    target = round(max(0, min(100, int(code_ratio))) / 100.0 * len(cards))
    eligible = [c for c in cards if c.get("card_type") in LEVEL_CARD_TYPES and not is_logistics(c)]
    quizzes = [c for c in cards if c.get("card_type") == "quiz"]
    shows_code = [q for q in quizzes if _QUIZ_SHOWS_CODE.search(q.get("title") or "")][:target]     # "which Big-O fits this code?" cannot be asked without the code: it carries code, and counts toward the share               # a quiz can show a short piece of code and ask what it prints or costs
    tiers: Dict[int, List[Dict[str, Any]]] = {}
    for c in eligible:
        tiers.setdefault(_code_fit(c), []).append(c)
    chosen: List[Dict[str, Any]] = list(shows_code)
    for score in sorted(tiers, reverse=True):
        if len(chosen) >= target:
            break
        chosen += _spread(tiers[score], min(len(tiers[score]), target - len(chosen)))
    if len(chosen) < target and quizzes:                                      # the teaching cards cannot carry the share the SME asked for: code-reading quizzes make up the rest
        chosen += _spread(quizzes, min(len(quizzes), target - len(chosen)))
    for c in chosen:
        c["has_code"] = True
    return outline


def quiz_after_topic(outline: Dict[str, Any], agendas: Optional[List[str]] = None) -> Dict[str, Any]:
    """A DSA class teaches first and then checks: each quiz card sits right after the last concept, problem or walkthrough card of its own topic, wherever it was.
    The same sizes and times as quiz_before_topic; only call it when no card of the script is written yet."""
    if not isinstance(outline, dict) or not outline.get("sections"):
        return outline
    sizes = [len(s_.get("cards", [])) for s_ in outline["sections"]]
    cards = _cards_in_order(outline)
    teaching_types = ("concept", "problem", "walkthrough")
    real = {str(a).strip().lower() for a in (agendas or []) if str(a).strip()}
    items = lambda c: ({str(a).strip().lower() for a in (c.get("agenda_items") or []) if str(a).strip()} & real) if real else {str(a).strip().lower() for a in (c.get("agenda_items") or []) if str(a).strip()}
    for quiz in [c for c in cards if c.get("card_type") == "quiz"]:
        mine = items(quiz)
        if not mine:
            continue
        here = next(k for k, c in enumerate(cards) if c is quiz)
        last = max((k for k, c in enumerate(cards) if c.get("card_type") in teaching_types and mine & items(c)), default=None)
        if last is None or last == here - 1:
            continue
        cards.pop(here)
        cards.insert(last if last > here else last + 1, quiz)
    n = 0
    for s_, size in zip(outline["sections"], sizes):
        s_["cards"] = cards[n:n + size]
        n += size
    return outline


_PREFIX = re.compile(r"^\s*(predict|quiz|check|bridge|recall|test yourself)\s*:\s*", re.I)


_TOPIC_STOP = set("""check checks quiz predict bridge recall test yourself which what when where why how does did this that these those with without from into than then
there here have has had are was were will would should could can the and for not you your our their its who whom whose each every one two three more most less some any
many much same different about after before first last next also only just like over under all both either use used using look looks line lines run runs step steps code result
output value values give gives get gets make makes take takes need needs fits fit fast faster slow slower right wrong true false tell show shows pick choose option options answer""".split())


def _terms(text: str) -> set:
    """The words of a title that name a topic: lower case, a plural reduced to its singular, the words every title uses left out. 'Big-O' stays one word."""
    out = set()
    for w in re.findall(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", str(text or "").lower()):
        w = w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w
        if len(w) >= 3 and w not in _TOPIC_STOP:
            out.add(w)
    return out


def _taught_later_by(outline_cards: List[Dict[str, Any]], k: int) -> Optional[Dict[str, Any]]:
    """The first teaching card AFTER position k whose agenda items name a topic the quiz at k asks about, when no card up to k mentions that topic at all (so the quiz tests
    something nobody has taught yet). None when the quiz asks only about what came before it."""
    quiz = outline_cards[k]
    asked = _terms(quiz.get("title"))
    last = next((c for c in reversed(outline_cards[:k]) if c.get("card_type") in ("concept", "problem", "walkthrough")), None)
    if last is not None and asked & (_terms(last.get("title")) | set().union(*[_terms(a) for a in (last.get("agenda_items") or [])] or [set()])):
        return None                                                  # it shares words with the card just before it: it asks about that card
    before = set()
    for c in outline_cards[:k]:
        if c.get("card_type") in ("concept", "problem", "walkthrough"):
            before |= _terms(c.get("title")) | set().union(*[_terms(a) for a in (c.get("agenda_items") or [])] or [set()])
    for c in outline_cards[k + 1:]:
        if c.get("card_type") not in ("concept", "problem", "walkthrough"):
            continue
        topic = set().union(*[_terms(a) for a in (c.get("agenda_items") or [])] or [set()])
        if (asked & topic) - before:
            return c
    return None


def fix_foreshadowing_quizzes(outline: Dict[str, Any]) -> Dict[str, Any]:
    """A DSA quiz checks what was just taught. A quiz that asks about a topic taught only AFTER it (a "Bridge:" quiz that looks ahead, or a "Check:" quiz that names a term
    the next cards introduce) is handed to the topic it really asks about, and quiz_after_topic then places it after that topic's teaching. When that topic already has a
    quiz of its own, the look-ahead quiz is dropped, because two quizzes on one topic are the same question asked twice. Only call it before cards are written."""
    if not isinstance(outline, dict) or not outline.get("sections"):
        return outline
    teaching = ("concept", "problem", "walkthrough")
    cards = _cards_in_order(outline)
    dropped = []
    for q in list(cards):
        if q.get("card_type") != "quiz" or q not in cards:
            continue
        k = cards.index(q)
        nxt = _taught_later_by(cards, k)
        if nxt is None and re.match(r"^\s*bridge\s*:", q.get("title") or "", re.I):
            nxt = next((c for c in cards[k + 1:] if c.get("card_type") in teaching), None)       # a "Bridge:" quiz looks ahead by its own name
        if nxt is None or not nxt.get("agenda_items"):
            continue
        own = {str(a).strip().lower() for a in (nxt.get("agenda_items") or [])}
        mine = {str(a).strip().lower() for a in (q.get("agenda_items") or [])}
        if mine & own:
            continue                                                 # it already belongs to the topic that follows
        has_quiz = any(c is not q and c.get("card_type") == "quiz" and own & {str(a).strip().lower() for a in (c.get("agenda_items") or [])} for c in cards)
        if has_quiz:
            for s_ in outline["sections"]:
                if q in s_.get("cards", []):
                    s_["cards"].remove(q)
            dropped.append(q.get("title") or "")
            cards = _cards_in_order(outline)
        else:
            q["agenda_items"] = list(nxt.get("agenda_items") or [])
    if dropped:
        outline.setdefault("auto_adjustments", []).append("Removed a quiz that asked about a topic taught after it (that topic has its own quiz): " + "; ".join(dropped) + ".")
        total = sum(int(c.get("duration_sec") or 0) for c in cards)
        outline["total_duration_sec"] = total
    return outline


def quiz_before_topic(outline: Dict[str, Any], agendas: Optional[List[str]] = None) -> Dict[str, Any]:
    """A quiz asks first and the teaching answers it. Each quiz card sits just before the first concept, problem or walkthrough card of its own topic, wherever it was
    (after the teaching, or stacked with other quizzes at the start). The topic is told by the agenda items, not by an outcome that nearly every card serves:
    a broad outcome such as "derive the complexity of loops and recursion" is on most teaching cards, and matching on it would pull every quiz up to the first card.
    Sections keep their sizes and every card keeps its time. Only call this when no card of the script is written yet, because card numbers change."""
    if not isinstance(outline, dict) or not outline.get("sections"):
        return outline
    sizes = [len(s_.get("cards", [])) for s_ in outline["sections"]]
    cards = _cards_in_order(outline)
    teaching_types = ("concept", "problem", "walkthrough")

    real = {str(a).strip().lower() for a in (agendas or []) if str(a).strip()}

    def items(c):
        got = {str(a).strip().lower() for a in (c.get("agenda_items") or []) if str(a).strip()}
        return got & real if real else got              # an outcome is not a topic: it can be listed on a card that has nothing to do with where the topic starts
    teaching = [c for c in cards if c.get("card_type") in teaching_types]
    counts: Dict[str, int] = {}
    for c in teaching:
        for i in items(c):
            counts[i] = counts.get(i, 0) + 1
    broad = {i for i, n in counts.items() if len(teaching) >= 5 and n / len(teaching) > 0.5}      # an item on most teaching cards tells nothing about where a topic starts
    for quiz in [c for c in cards if c.get("card_type") == "quiz"]:
        mine = items(quiz) - broad
        if not mine:
            continue
        here = next(k for k, c in enumerate(cards) if c is quiz)
        target = next((k for k, c in enumerate(cards) if c.get("card_type") in teaching_types and mine & items(c)), None)
        if target is None or (target > here and all(c.get("card_type") == "quiz" for c in cards[here + 1:target])):      # it tests nothing taught here, or only quizzes sit between it and its topic
            continue
        cards.pop(here)
        cards.insert(target - 1 if target > here else target, quiz)
    n = 0
    for s_, size in zip(outline["sections"], sizes):
        s_["cards"] = cards[n:n + size]
        n += size
    return outline


def one_card_per_agenda_item(outline: Dict[str, Any], agendas: Optional[List[str]]) -> Dict[str, Any]:
    """An agenda item is taught in ONE concept, problem or walkthrough card. The Outliner often lists the same item on several of them, so the card writers each
    teach it again. The item stays on the card whose title is closest to it (the earliest on a tie) and is taken off the other teaching cards, which keep what is
    left; a card that would be left with nothing keeps it. Quizzes, the FAQ and the recap may still name it. No model call. Safe to run twice."""
    from agents.rule_checker import words
    real = [str(a).strip() for a in (agendas or []) if str(a).strip()]
    if not real or not isinstance(outline, dict) or not outline.get("sections") or _UNITS[0]:      # a DSA problem unit: each of its cards keeps the item it belongs to
        return outline
    teaching = [c for c in _cards_in_order(outline) if c.get("card_type") in ("concept", "problem", "walkthrough")]
    moved = 0
    for item in real:
        holders = [c for c in teaching if item in [str(a).strip() for a in (c.get("agenda_items") or [])]]
        if len(holders) < 2:
            continue
        need = words(item)
        best = max(holders, key=lambda c: (len(need & words(c.get("title") or "")), -holders.index(c)))
        for c in holders:
            if c is best:
                continue
            left = [a for a in (c.get("agenda_items") or []) if str(a).strip() != item]
            if left:
                c["agenda_items"] = left
                moved += 1
    if moved:
        outline.setdefault("auto_adjustments", []).append("Each agenda item is now taught in one card; the other cards that listed it no longer teach it again.")
    return outline


def ensure_agenda_taught(outline: Dict[str, Any], agendas: Optional[List[str]], target_minutes: int) -> Dict[str, Any]:
    """Every agenda item the SME wrote is taught by a concept, problem or walkthrough card of its own. An item that only a quiz, the agenda card or the recap names gets a
    walkthrough card (6 minutes), placed right after the quiz that asks about it (or before the recap), and the minutes are rebalanced so the class still adds up. No model call.
    Safe to run twice."""
    from agents.rule_checker import covered
    agendas = [str(a).strip() for a in (agendas or []) if str(a).strip()]
    if not agendas or not isinstance(outline, dict) or not outline.get("sections"):
        return outline
    teaching = ("concept", "problem", "walkthrough")
    names = lambda item, c: any(covered(item, [str(x)], threshold=0.6) for x in (c.get("agenda_items") or []))      # one listed string at a time: an outcome sharing a few words must not count
    added = []
    for item in agendas:
        if is_break_text(item):
            continue                                                                  # a break is one break card, never a worked example
        cards = _cards_in_order(outline)
        if any(c.get("card_type") in teaching and names(item, c) for c in cards):
            continue
        quiz = next((c for c in cards if c.get("card_type") == "quiz" and names(item, c)), None)
        recap = next((c for c in reversed(cards) if c.get("card_type") == "recap"), None)
        anchor, after = (quiz, True) if quiz is not None else (recap, False)
        if anchor is None and cards:
            anchor, after = cards[-1], True
        ids = {str(c.get("card_id")) for c in cards}
        n = 1
        while f"TC{n}" in ids:
            n += 1
        short = item if len(item) <= 60 else item[:57].rstrip() + "..."
        card = {"card_id": f"TC{n}", "card_type": "walkthrough", "title": f"{short} (worked example)", "duration_sec": 360, "agenda_items": [item], "outcomes": [],
                "teaching_shape_note": "Teach this agenda item with one worked example on the shared data: the idea, the steps, the code and what it prints."}
        for sec in outline["sections"]:
            if anchor in sec.get("cards", []):
                at = sec["cards"].index(anchor) + (1 if after else 0)
                sec["cards"].insert(at, card)
                break
        added.append(short)
    if added:
        outline.setdefault("auto_adjustments", []).append("Added a teaching card for: " + "; ".join(added) + " (only a quiz or the recap named it).")
        outline = _normalize_outline_duration(outline, target_minutes)
    return outline


def ensure_topic_quizzes(outline: Dict[str, Any], agendas: Optional[List[str]], target_minutes: int, max_cards: Optional[int] = None) -> Dict[str, Any]:
    """The instructor asks first and then teaches, for every agenda topic. A topic that has teaching cards but no quiz of its own gets a short quiz card (2.5 minutes)
    planned right before its first teaching card. The durations are then rebalanced so the class still adds up. The quiz is written later like any other card.
    No model call. Safe to run twice."""
    from agents.rule_checker import covered
    agendas = [str(a).strip() for a in (agendas or []) if str(a).strip()]
    if not agendas or not isinstance(outline, dict) or not outline.get("sections"):
        return outline
    teaching = ("concept", "problem", "walkthrough")
    names = lambda item, c: any(covered(item, [str(x)], threshold=0.6) for x in (c.get("agenda_items") or []))
    added = []
    for item in agendas:
        cards = _cards_in_order(outline)
        serving = [c for c in cards if c.get("card_type") in teaching and names(item, c)]
        if not serving or any(c.get("card_type") == "quiz" and names(item, c) for c in cards):
            continue
        if max_cards is not None and len(cards) >= max_cards and sum(1 for c in cards if c.get("card_type") == "quiz") >= LIMITS["min_quizzes"]:
            break                                                    # the class has no room for more cards: teaching cards come first, quizzes fill what is left
        first = serving[0]
        ids = {str(c.get("card_id")) for c in cards}
        n = 1
        while f"QZ{n}" in ids:
            n += 1
        short = item if len(item) <= 60 else item[:57].rstrip() + "..."
        quiz = {"card_id": f"QZ{n}", "card_type": "quiz", "title": (f"Check: quick question on {short}" if _QUIZ_AFTER[0] else f"Predict: {short}"), "duration_sec": 150, "agenda_items": [item], "outcomes": [],
                "teaching_shape_note": ("Check what was just taught: one short question about this topic, with tempting wrong options. The cards before it taught the answer."
                                        if _QUIZ_AFTER[0] else
                                        "Ask first: one short predict question about this topic, with tempting wrong options. The cards right after it answer it, so do not explain the answer here.")}
        anchor = serving[-1] if _QUIZ_AFTER[0] else first
        for sec in outline["sections"]:
            if anchor in sec.get("cards", []):
                sec["cards"].insert(sec["cards"].index(anchor) + (1 if _QUIZ_AFTER[0] else 0), quiz)
                break
        added.append(short)
    if added:
        outline.setdefault("auto_adjustments", []).append(("Added a short quiz after: " + "; ".join(added) + " (each topic is taught, then checked)." if _QUIZ_AFTER[0] else
                                                         "Added a short quiz before: " + "; ".join(added) + " (the instructor asks first, then teaches each topic)."))
        outline = _normalize_outline_duration(outline, target_minutes)
    return outline


_KIND_WORDS = re.compile(r"^(walkthrough|concept|problem|code along|worked example|recap|quiz|faq)$", re.I)


def _card_subject(title: str) -> str:
    """What a card is about: "Walkthrough: Which seat-counting method is faster" is about "Which seat-counting method is faster", not "Walkthrough"."""
    parts = re.split(r":\s+", title or "", maxsplit=1)
    if len(parts) == 2 and _KIND_WORDS.match(parts[0].strip()):
        return parts[1].strip().rstrip("?!. ") or _short_topic(title)
    return _short_topic(title)


def _short_topic(title: str) -> str:
    """The first part of a card title, before a colon, a dash or a bracket: "AI Awareness — Your Coding Co-Pilot (and Its Limits)" gives "AI Awareness"."""
    head = re.split(r"\s+[\u2014\u2013-]\s+|:\s+|\s*\(", title or "", maxsplit=1)[0].strip()
    return head or (title or "").strip()


def fit_outline_to_rules(outline: Dict[str, Any], target_minutes: int, agendas: Optional[List[str]] = None, kit_topics: Optional[List[str]] = None) -> Dict[str, Any]:
    """Repair, by code, the outline problems that have one right answer, so the author does not have to: logistics cards that cannot fit under 14% of the class are
    merged into one another; opening-kit topics no card names are added to the logistics card; logistics cards are cut to 14% of the class and quizzes to 20%, a recap
    is held to about 6 minutes, the freed minutes go to the teaching cards, and the total is brought back to exactly the class length with every card inside its range;
    a quiz named after an agenda item gets a question title. No model call."""
    from agents.rule_checker import covered, words
    cards = _cards_in_order(outline)
    if not cards or not target_minutes:
        return outline
    sections = outline.get("sections") or []
    lo_hi = {"teach": LIMITS["teaching_card_minutes"], "quiz": LIMITS["quiz_card_minutes"]}
    secs = lambda c: int(c.get("duration_sec") or 0)
    changed = False
    # 1. more logistics cards than the class can afford at their minimum length: the last ones are folded into the one before
    logistics = [c for c in cards if is_logistics(c)]
    cap_logistics = int(0.14 * target_minutes * 60)
    while len(logistics) > 2 and len(logistics) * lo_hi["teach"][0] * 60 > cap_logistics:
        foldable = [c for c in logistics if c.get("card_type") not in ("concept", "problem", "walkthrough")]      # a card that teaches an agenda item is never folded away: "Dashboard walkthrough" is an agenda item
        if not foldable:
            break
        gone = foldable[-1]
        at = logistics.index(gone)
        host = logistics[at - 1] if at > 0 else logistics[at + 1]
        host["agenda_items"] = list(dict.fromkeys(list(host.get("agenda_items") or []) + list(gone.get("agenda_items") or [])))
        note = (host.get("teaching_shape_note") or "").rstrip(". ")
        host["teaching_shape_note"] = ((note + ". " if note else "") + "Also cover: " + (gone.get("title") or "").rstrip("."))[:600]
        host["duration_sec"] = secs(host) + secs(gone)
        for s_ in sections:
            if gone in s_.get("cards", []):
                s_["cards"].remove(gone)
        logistics.remove(gone)
        cards = _cards_in_order(outline)
        changed = True
    # 2. kit topics no card names go onto the logistics card that suits them
    if kit_topics and logistics:
        text = [" ".join([c.get("title") or "", c.get("teaching_shape_note") or ""] + [str(x) for x in (c.get("agenda_items") or [])]) for c in cards]
        missing = [t for t in kit_topics if not covered(t, text, threshold=0.5)]
        if missing:
            host = next((c for c in logistics if c.get("card_type") == "faq"), logistics[0])
            note = (host.get("teaching_shape_note") or "").rstrip(". ")
            host["teaching_shape_note"] = (note + ". Also cover: " + "; ".join(t.rstrip(".") for t in missing))[:600].lstrip(". ")
    # 2b. two quizzes in a row before the same topic are one quiz asked twice: the second is folded into the first
    k = 0
    while k < len(cards) - 1:
        first, second = cards[k], cards[k + 1]
        if first.get("card_type") == "quiz" and second.get("card_type") == "quiz":
            mine = {str(x).strip().lower() for x in (first.get("agenda_items") or [])}
            theirs = {str(x).strip().lower() for x in (second.get("agenda_items") or [])}
            nxt_first = next((c for c in cards[k + 2:] if c.get("card_type") in ("concept", "problem", "walkthrough")), None)
            nxt_items = {str(x).strip().lower() for x in ((nxt_first or {}).get("agenda_items") or [])}
            if (mine & theirs) or ((mine & nxt_items) and (theirs & nxt_items)):
                first["agenda_items"] = list(dict.fromkeys(list(first.get("agenda_items") or []) + list(second.get("agenda_items") or [])))
                for s_ in sections:
                    if second in s_.get("cards", []):
                        s_["cards"].remove(second)
                cards = _cards_in_order(outline)
                changed = True
                continue
        k += 1
    # 3. a quiz is a question, not an agenda item: it asks about the topic of the card it comes before
    for k, q in enumerate(cards):
        if q.get("card_type") != "quiz":
            continue
        asked = (_PREFIX if _QUIZ_AFTER[0] else re.compile(r"^\s*(predict|quiz)\s*:\s*", re.I)).sub("", q.get("title") or "").strip()
        if asked and any(words(asked) and len(words(asked) & words(a)) / len(words(asked)) >= 0.8 for a in (agendas or [])):
            nxt = next((c for c in cards[k + 1:] if c.get("card_type") in ("concept", "problem", "walkthrough")), None)
            ref = (_QUIZ_AFTER[0] and next((c for c in reversed(cards[:k]) if c.get("card_type") in ("concept", "problem", "walkthrough")), None)) or nxt
            topic = _card_subject(ref.get("title")) if ref else " ".join(asked.split()[:5])
            topic = re.sub(r"^(?:what|why|how)\s+(?:is|are|do|does)\s+", "", topic.strip().rstrip("?!. "), flags=re.I) or topic   # "What Is Logic?" asks about "Logic", with no second question mark
            q["title"] = (f"Check: quick question on {topic}" if _QUIZ_AFTER[0] else f"Predict: What Do You Already Know About {topic}?")[:120]
        elif _QUIZ_AFTER[0] and asked:
            q["title"] = ("Check: " + asked)[:120]                  # one prefix for every DSA quiz, whatever the model wrote (Quiz, Predict, Bridge)
    # 4. minutes: caps first, then the total
    quizzes = [c for c in cards if c.get("card_type") == "quiz"]
    step = 6
    for group, cap_share, floor in ((logistics, 0.14, lo_hi["teach"][0]), (quizzes, 0.20, lo_hi["quiz"][0])):
        cap = int(cap_share * target_minutes * 60)
        for _ in range(5000):
            if sum(secs(c) for c in group) <= cap:
                break
            big = max((c for c in group if secs(c) - step >= floor * 60), key=secs, default=None)
            if big is None:
                break
            big["duration_sec"] = secs(big) - step
            changed = True
    for c in cards:                                                          # a recap is a recap: about 6 minutes, the rest goes to teaching
        if c.get("card_type") == "recap" and secs(c) > int(6.5 * 60):
            c["duration_sec"] = 6 * 60
            changed = True
    if not changed:
        outline["total_duration_sec"] = sum(secs(c) for c in cards)
        return outline                      # nothing needed repair, so the author's minutes stay as they are
    receivers = [c for c in cards if c.get("card_type") in ("concept", "problem", "walkthrough") and c not in logistics]
    want = int(round(target_minutes * 60))
    for _ in range(20000):
        diff = want - sum(secs(c) for c in cards)
        if abs(diff) < step // 2 + 1 or not receivers:
            break
        if diff > 0:
            pick = min((c for c in receivers if secs(c) + step <= lo_hi["teach"][1] * 60), key=secs, default=None)
            if pick is None:
                break
            pick["duration_sec"] = secs(pick) + step
        else:
            pick = max((c for c in receivers if secs(c) - step >= lo_hi["teach"][0] * 60), key=secs, default=None)
            if pick is None:
                break
            pick["duration_sec"] = secs(pick) - step
    # the teaching cards are full and minutes are still missing: the opening cards and the recap take them (within their own ranges), so the class still adds up
    for kinds, cap in ((("welcome", "agenda", "instructor_note"), 150), (("recap",), int(6.5 * 60)), (("quiz",), int(0.22 * want))):
        group = [c for c in cards if c.get("card_type") in kinds]
        for _ in range(20000):
            diff = want - sum(secs(c) for c in cards)
            if diff < step // 2 + 1 or not group:
                break
            room = [c for c in group if secs(c) + step <= (cap if kinds != ("quiz",) else min(lo_hi["quiz"][1] * 60, cap // max(1, len(group))))]
            if not room:
                break
            pick = min(room, key=secs)
            pick["duration_sec"] = secs(pick) + step
    outline["total_duration_sec"] = sum(secs(c) for c in cards)
    return outline


_QUIZ_FIRST_WORDS = re.compile(r"before (?:any )?teaching|think first|then teach(?:es|ing)?|predict first|asks? first|before the (?:concept|topic|card) is taught|before it is taught", re.I)
_QUIZ_AFTER_WORDS = re.compile(r"after teaching|just taught|was just taught|checks? what was taught", re.I)


def quiz_notes_follow_placement(outline: Dict[str, Any]) -> Dict[str, Any]:
    """A quiz's plan note says what the quiz does. When the SME chose quizzes AFTER the concept, a note the model wrote in the quiz-first way ("predict before teaching", "think first, then teach") would make the
    writer ask a predict-first question after the concept; it is replaced by the note that fits. When quizzes go BEFORE the concept, a note that says it checks what was just taught is replaced the same way.
    Notes that fit are left as they are. No model call."""
    after = _QUIZ_AFTER[0]
    fix = ("Check what was just taught: one short question about this topic, with tempting wrong options. The cards before it taught the answer." if after else
           "Ask first: one short predict question about this topic, with tempting wrong options. The cards right after it answer it, so do not explain the answer here.")
    for c in _cards_in_order(outline):
        if c.get("card_type") != "quiz":
            continue
        note = c.get("teaching_shape_note") or ""
        if (after and _QUIZ_FIRST_WORDS.search(note)) or (not after and _QUIZ_AFTER_WORDS.search(note)):
            c["teaching_shape_note"] = fix
    return outline


def finalize_plan(outline: Dict[str, Any], beginner_pct: Optional[int], code_ratio: Optional[int], reorder: bool = True, agendas: Optional[List[str]] = None,
                  target_minutes: Optional[int] = None, kit_topics: Optional[List[str]] = None) -> Dict[str, Any]:
    """Apply the SME's beginner/advanced split and code ratio to the finished outline. Run it after the card list is final (after any merge or edit).
    `reorder` puts each quiz before the topic it tests; turn it off when cards are already written."""
    if not isinstance(outline, dict) or not outline.get("sections"):
        return outline
    if reorder:
        if _QUIZ_AFTER[0]:
            before = len(_cards_in_order(outline))
            fix_foreshadowing_quizzes(outline)
            if target_minutes and len(_cards_in_order(outline)) < before:
                _normalize_outline_duration(outline, int(target_minutes))        # a dropped quiz frees its minutes: they go back to the cards that stay
        (quiz_after_topic if _QUIZ_AFTER[0] else quiz_before_topic)(outline, agendas)
        quiz_notes_follow_placement(outline)
    if target_minutes:
        fit_outline_to_rules(outline, int(target_minutes), agendas, kit_topics)
    plan_levels(outline, beginner_pct)
    plan_code(outline, code_ratio)
    cards = _cards_in_order(outline)
    minutes = {lv: round(sum(float(c.get("duration_sec") or 0) for c in cards if c.get("level") == lv and c.get("card_type") in LEVEL_CARD_TYPES) / 60.0, 1) for lv in LEVELS}
    outline["plan_summary"] = {"beginner_pct": beginner_pct, "advanced_pct": None if beginner_pct is None else 100 - int(beginner_pct), "code_ratio": code_ratio,
                               "coded_cards": sum(1 for c in cards if c.get("has_code")), "cards": len(cards), "level_minutes": minutes}
    return outline


def _displayed_concept(card: Dict[str, Any]) -> str:
    """What the outline screen shows as a card's 'key concept'. A save sends it back, and only a change from this is the SME's edit."""
    shown = ", ".join(card.get("agenda_items") or []) or card.get("teaching_shape_note") or card.get("title", "")
    return card.get("title", "") if shown == "Why -> What -> How -> Where -> What breaks" else shown


def apply_flat_edits(outline: Dict[str, Any], edits: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Fold the outline screen's edits (a flat list: card_index, title, duration_mins, pedagogical_phase, key_concept, visual_type) into
    the structured outline, so everything the Writer is prompted with survives: sections, running example, agenda and outcome mapping,
    visual cards. Only what the SME changed is applied: a new title, time or card type, their own words for the card (which become the
    card's teaching note, so the Writer follows them), or 'none' to drop its visual."""
    cards = [c for s_ in outline.get("sections", []) for c in s_.get("cards", [])]
    for e in edits:
        try:
            card = cards[int(e["card_index"]) - 1]
        except (KeyError, TypeError, ValueError, IndexError):
            continue
        if e.get("title") and e["title"].strip() != card.get("title"):
            card["title"] = e["title"].strip()[:200]
        if e.get("duration_mins"):
            secs = int(round(float(e["duration_mins"]) * 60))
            if secs > 0 and round(secs / 60.0, 1) != round((card.get("duration_sec") or 0) / 60.0, 1):     # the screen shows tenths of a minute
                card["duration_sec"] = secs
        phase = str(e.get("pedagogical_phase") or "")
        if phase and phase.lower().replace(" ", "_") != str(card.get("card_type") or "").lower():
            norm = phase.lower().replace(" ", "_")
            card["card_type"] = norm if (norm in CARD_TYPES or norm in SME_SECTION_TYPES) else _phase_to_card_type(phase)
        concept = (e.get("key_concept") or "").strip()
        if concept and concept != _displayed_concept(card):
            card["teaching_shape_note"] = concept[:600]
        if str(e.get("visual_type") or "").lower() == "none":
            outline["visual_cards"] = [v for v in outline.get("visual_cards") or [] if v.get("parent_card_id") != card.get("card_id")]
            card["visuals_planned"] = []
    if outline.get("visual_cards") is not None:
        outline = normalize_visual_cards(outline)
    return outline


def enforce_card_count(outline: Dict[str, Any], target_minutes: int, agendas: Optional[List[str]] = None) -> Dict[str, Any]:
    """When the outline still has more cards than the class length allows (rule S1), merge the weakest cards into a neighbour until it fits.
    A merged card's agenda items, outcomes and visual move to the card that takes it over, so nothing in the scope is lost. Never touches
    the first two cards or the closing recap and FAQ, and keeps enough quizzes. Durations are rebalanced afterwards. No model call."""
    from agents.shared_context import HOUSEKEEPING_CARDS, card_limit_for, housekeeping_minutes
    sections = outline.get("sections", [])
    flat = lambda: [(si, ci, c) for si, s_ in enumerate(sections) for ci, c in enumerate(s_.get("cards", []))]
    n_items = len([a for a in (agendas or []) if str(a).strip()])
    lo, hi = card_limit_for(target_minutes, sum(1 for _, _, c in flat() if c.get("card_type") in HOUSEKEEPING_CARDS), n_items, housekeeping_minutes([c for _, _, c in flat()])) if n_items else cards_for_duration(target_minutes)
    notes = []
    for _ in range(60):
        cards = flat()
        if len(cards) <= hi:
            break
        quizzes = sum(1 for _, _, c in cards if c.get("card_type") == "quiz")
        protected = {0, 1, len(cards) - 1, len(cards) - 2}
        scored = []
        for n, (si, ci, c) in enumerate(cards):
            kind = c.get("card_type")
            if n in protected or kind in ("instructor_note", "welcome", "agenda", "recap", "faq") or (kind == "quiz" and quizzes <= LIMITS["min_quizzes"]):
                continue
            weakness = -len(c.get("agenda_items") or []) - len(c.get("outcomes") or []) - (2 if c.get("predict_moment") else 0) \
                       - (3 if kind == "quiz" else 0) \
                       - (1 if any(v.get("parent_card_id") == c.get("card_id") for v in outline.get("visual_cards") or []) else 0) \
                       - (c.get("duration_sec") or 300) / 600.0
            scored.append((weakness, n, si, ci, c))
        if not scored:
            break
        _, n, si, ci, weak = max(scored, key=lambda t: t[0])
        # the card that takes it over is always a teaching card (never a quiz, which would lose the only card that teaches the topic): the nearest one before it, else after it
        order = [c for _, _, c in cards]
        before = [c for c in order[:n] if c.get("card_type") in TEACHING_CARD_TYPES and c.get("card_type") not in ("recap", "faq")]
        after = [c for c in order[n + 1:] if c.get("card_type") in TEACHING_CARD_TYPES and c.get("card_type") not in ("recap", "faq")]
        into = before[-1] if before else (after[0] if after else None)
        sibling = sections[si]["cards"]
        if into is None or into is weak:
            break
        for key in ("agenda_items", "outcomes"):
            into[key] = list(dict.fromkeys(list(into.get(key) or []) + list(weak.get(key) or [])))
        into["teaching_shape_note"] = (into.get("teaching_shape_note") or "").rstrip(". ") + f". Also cover: {weak.get('title')}."
        into["duration_sec"] = (into.get("duration_sec") or 300) + (weak.get("duration_sec") or 300)
        for v in list(outline.get("visual_cards") or []):
            if v.get("parent_card_id") == weak.get("card_id"):
                if any(o.get("parent_card_id") == into.get("card_id") for o in outline["visual_cards"]):
                    outline["visual_cards"].remove(v)
                else:
                    v["parent_card_id"] = into.get("card_id")
        sibling.remove(weak)
        sections[:] = [s_ for s_ in sections if s_.get("cards")]
        notes.append(f"Merged \"{weak.get('title')}\" into \"{into.get('title')}\" to fit {hi} cards.")
    if notes:
        outline.setdefault("auto_adjustments", []).extend(notes)
        outline = _normalize_outline_duration(outline, target_minutes)
        outline = normalize_visual_cards(outline)
    return outline


def ensure_min_visuals(outline: Dict[str, Any]) -> Dict[str, Any]:
    """The outline needs at least LIMITS["min_diagrams"] visual cards. When merging cards or a failed planner left it short, plan the missing ones by code: one flow
    diagram for each teaching card (then quiz, then other card) that has none yet. The wording is a plain request that the visual writer expands later. No model call."""
    visuals = list(outline.get("visual_cards") or [])
    need = LIMITS["min_diagrams"] - len(visuals)
    cards = _cards_in_order(outline)
    if need <= 0 or not cards:
        return outline
    taken = {v.get("parent_card_id") for v in visuals}
    rank = {"walkthrough": 0, "concept": 0, "problem": 0, "recap": 1, "quiz": 2, "faq": 3}
    eligible = sorted((c for c in cards if c.get("card_id") not in taken and c.get("card_type") in rank), key=lambda c: rank[c["card_type"]])
    eligible += [c for c in cards if c.get("card_id") in taken and c.get("card_type") in ("concept", "walkthrough", "problem")]
    added = []
    for c in eligible[:need]:
        topic = _short_topic(c.get("title") or "this topic")
        used = {str(v.get("visual_id")) for v in visuals}
        n = len(visuals) + 1
        while f"V{n:02d}" in used:
            n += 1
        vid = f"V{n:02d}"
        visuals.append({"visual_id": vid, "parent_card_id": c.get("card_id"), "kind": "diagram", "title": f"{topic}: how it works",
                        "prompt": f"A simple flow diagram of how {topic} works, using the class's running example.", "elements": []})
        added.append(vid)
    if added:
        outline["visual_cards"] = visuals
        outline.setdefault("auto_adjustments", []).append(f"Planned visual card(s) {', '.join(added)} to reach the {LIMITS['min_diagrams']} diagrams a class needs.")
        outline = normalize_visual_cards(outline)
    return outline


def _beginner_share(outline: Dict[str, Any]) -> Optional[float]:
    """The share of teaching minutes at beginner level, counted as the outline check counts it (a bridge card is half beginner)."""
    teaching = [c for c in _cards_in_order(outline) if c.get("card_type") in LEVEL_CARD_TYPES]
    total = sum(float(c.get("duration_sec") or 0) for c in teaching)
    if not teaching or total <= 0:
        return None
    return 100.0 * sum(float(c.get("duration_sec") or 0) * {"beginner": 1.0, "bridge": 0.5}.get(c.get("level"), 0.0) for c in teaching) / total


def split_for_levels(outline: Dict[str, Any], agendas: Optional[List[str]], beginner_pct: Optional[int], target_minutes: int) -> Dict[str, Any]:
    """The SME's beginner/advanced split cannot be met when one teaching card carries several agenda items: a card has one level. Split the biggest such card in two,
    the first agenda items in the first part (the order of the agenda), until the split is within the check's tolerance or no card can be split. Never splits below
    the minimum card length, and keeps the card count inside what the class can hold. No model call."""
    from agents.shared_context import HOUSEKEEPING_CARDS, card_limit_for, housekeeping_minutes
    if beginner_pct is None or not isinstance(outline, dict) or not outline.get("sections"):
        return outline
    items = [str(a).strip() for a in (agendas or []) if str(a).strip()]
    order = {a.lower(): i for i, a in enumerate(items)}
    min_secs = LIMITS["teaching_card_minutes"][0] * 60
    for _ in range(3):
        plan_levels(outline, beginner_pct)
        share = _beginner_share(outline)
        cards = _cards_in_order(outline)
        _, hi = card_limit_for(target_minutes, sum(1 for c in cards if c.get("card_type") in HOUSEKEEPING_CARDS), len(items), housekeeping_minutes(cards))
        if share is None or abs(share - beginner_pct) <= 12 or len(cards) >= hi:
            break
        real = lambda c: sorted({str(a).strip() for a in (c.get("agenda_items") or []) if str(a).strip().lower() in order}, key=lambda a: order[a.lower()])
        candidates = [c for c in cards if c.get("card_type") in LEVEL_CARD_TYPES and not is_logistics(c) and len(real(c)) >= 2 and float(c.get("duration_sec") or 0) >= 2 * min_secs]
        if not candidates:
            break
        big = max(candidates, key=lambda c: float(c.get("duration_sec") or 0))
        mine = real(big)
        first_items, rest = mine[:1], mine[1:]
        total = float(big.get("duration_sec") or 0)
        first_secs = int(round(max(min_secs, min(total - min_secs, total * len(first_items) / len(mine))) / 6.0) * 6)
        ids = {str(c.get("card_id")) for c in cards}
        new_id = f"{big.get('card_id')}b"
        while new_id in ids:
            new_id += "b"
        others = [a for a in (big.get("agenda_items") or []) if str(a).strip().lower() not in order]
        second = dict(big, card_id=new_id, title=_short_topic(rest[0]) if len(rest) == 1 else big.get("title"), duration_sec=int(total - first_secs),
                      agenda_items=rest + others, visuals_planned=[])
        big["agenda_items"] = first_items
        big["title"] = _short_topic(first_items[0])
        big["duration_sec"] = first_secs
        second["teaching_shape_note"] = (big.get("teaching_shape_note") or "").rstrip(". ") + f". This card covers: {', '.join(rest)}."
        for sec in outline["sections"]:
            if big in sec.get("cards", []):
                sec["cards"].insert(sec["cards"].index(big) + 1, second)
                break
        for v in outline.get("visual_cards") or []:                         # a visual goes with the part that teaches what it shows
            if v.get("parent_card_id") == big.get("card_id"):
                serves = {str(x).strip().lower() for x in (v.get("serves_agenda_items") or [])}
                if serves & {r.lower() for r in rest} and not serves & {f.lower() for f in first_items}:
                    v["parent_card_id"] = new_id
        outline.setdefault("auto_adjustments", []).append(f"Split \"{big.get('title')}\" into two cards so the beginner/advanced split can be met.")
        outline = normalize_visual_cards(outline)
    plan_levels(outline, beginner_pct)
    return outline


def tidy_quiz_items(outline: Dict[str, Any], agendas: Optional[List[str]]) -> Dict[str, Any]:
    """A quiz asks about one topic. After cards were merged, a quiz can list every agenda item and outcome of the class, which puts it in the wrong place in the order. Keep
    only the first agenda item it lists."""
    order = {str(a).strip().lower(): str(a).strip() for a in (agendas or []) if str(a).strip()}
    for c in _cards_in_order(outline):
        if c.get("card_type") != "quiz":
            continue
        real = [x for x in (c.get("agenda_items") or []) if str(x).strip().lower() in order]
        if len(real) > 1 or (real and len(c.get("agenda_items") or []) > len(real)):
            c["agenda_items"] = real[:1]
    return outline


def align_visuals(outline: Dict[str, Any]) -> Dict[str, Any]:
    """A visual belongs on the card that teaches what it shows. After cards were merged or split, one can sit on a card that does not teach its topic, and a diagram on a quiz card
    gives the answer away before the question is asked. Move such a visual to the teaching card that names the agenda items it serves. No model call."""
    cards = _cards_in_order(outline)
    by_id = {c.get("card_id"): c for c in cards}
    norm = lambda items: {str(x).strip().lower() for x in (items or []) if str(x).strip()}
    teaching = [c for c in cards if c.get("card_type") in ("concept", "problem", "walkthrough")]
    moved = []
    for v in outline.get("visual_cards") or []:
        parent = by_id.get(v.get("parent_card_id"))
        serves = norm(v.get("serves_agenda_items"))
        if parent is None or not serves:
            continue
        overlap = lambda c: len(serves & norm(c.get("agenda_items")))
        if parent.get("card_type") in ("recap", "agenda", "faq") or (parent.get("card_type") in ("concept", "problem", "walkthrough") and overlap(parent)):
            continue
        best = max(teaching, key=lambda c: (overlap(c), -abs(cards.index(c) - cards.index(parent))), default=None)
        if best is not None and overlap(best) and best is not parent:
            v["parent_card_id"] = best.get("card_id")
            moved.append(str(v.get("visual_id")))
    # a teaching card with two visuals while another teaching card has none: the plainer visual (a generic one, with no elements) is replanned for the card without one
    visuals = outline.get("visual_cards") or []
    for _ in range(4):
        count = {c.get("card_id"): sum(1 for v in visuals if v.get("parent_card_id") == c.get("card_id")) for c in teaching}
        empty = next((c for c in teaching if count.get(c.get("card_id")) == 0), None)
        crowded = [c for c in teaching if count.get(c.get("card_id"), 0) >= 2]
        if empty is None or not crowded:
            break
        host = crowded[0]
        mine = [v for v in visuals if v.get("parent_card_id") == host.get("card_id")]
        plain = min(mine, key=lambda v: (len(v.get("elements") or []), v.get("kind") == "animation"))
        topic = _short_topic(empty.get("title") or "this topic")
        plain.update({"parent_card_id": empty.get("card_id"), "title": f"{topic}: how it works", "kind": "diagram",
                      "prompt": f"A simple flow diagram of how {topic} works, using the class's running example.",
                      "serves_agenda_items": list(empty.get("agenda_items") or []), "elements": []})
        moved.append(str(plain.get("visual_id")))
    if moved:
        outline.setdefault("auto_adjustments", []).append(f"Moved visual card(s) {', '.join(moved)} onto the card that teaches what they show.")
        outline = normalize_visual_cards(outline)
    return outline


def _wording_ratio(a: str, b: str) -> float:
    """How much of the shorter of two titles appears in the other (significant words, plurals folded)."""
    from agents.rule_checker import _topic_words
    wa, wb = _topic_words(a), _topic_words(b)
    return len(wa & wb) / min(len(wa), len(wb)) if wa and wb else 0.0


def _program_faq(card: Dict[str, Any]) -> bool:
    """An FAQ card about how the program runs (PSP, attendance, contests, the dashboard). A class that is itself about those topics (the switch is off) has none."""
    return card.get("card_type") == "faq" and is_logistics(card)


def snap_agenda_wording(outline: Dict[str, Any], agendas: Optional[List[str]]) -> Dict[str, Any]:
    """The SME's agenda items keep the SME's own words. The model sometimes rewrites them ("Common Pitfalls, Hallucinations, and Best Practices" becomes "Common AI Pitfalls:
    Hallucinations, Bias, and Context Window Limits"). Every listed item that is a rewording of one agenda item (at least half its significant words in common, and clearly closer
    to that item than to any other) is put back to the SME's text, and the agenda card lists the SME's items exactly, in the SME's order. A rewording that is too far from any item
    is left for the outline check to report. No model call."""
    items = [str(a).strip() for a in (agendas or []) if str(a).strip()]
    if not items or not isinstance(outline, dict) or not outline.get("sections"):
        return outline
    from agents.card_summary import fresh as _summary_fresh, signature as _summary_sig
    exact = {re.sub(r"\s+", " ", a).lower(): a for a in items}
    fixed = 0
    all_cards = _cards_in_order(outline)
    had_summary = {id(c): _summary_fresh(c) is not None for c in all_cards}          # a summary that was current stays current when only the agenda wording is put back
    for c in all_cards:
        if c.get("card_type") == "agenda":
            if list(c.get("agenda_items") or []) != items:
                c["agenda_items"] = list(items)
                fixed += 1
            continue
        new = []
        for x in c.get("agenda_items") or []:
            key = re.sub(r"\s+", " ", str(x).strip()).lower()
            if key in exact:
                new.append(exact[key])
                continue
            scored = sorted(((_wording_ratio(str(x), a), a) for a in items), reverse=True)
            best, runner = scored[0], (scored[1][0] if len(scored) > 1 else 0.0)
            if best[0] >= 0.5 and best[0] - runner >= 0.15:
                new.append(best[1])
                fixed += 1
            else:
                new.append(x)
        c["agenda_items"] = list(dict.fromkeys(new))
    # a card about how the program runs (PSP, attendance, contests, the dashboard) teaches none of the class's agenda items: when other cards already carry them, it lists none
    taught = {a for c in all_cards if c.get("card_type") not in ("agenda",) and not _program_faq(c) for a in (c.get("agenda_items") or [])}
    for c in all_cards:
        if _program_faq(c) and c.get("agenda_items") and all(a in taught for a in c["agenda_items"]):
            c["agenda_items"] = []
            fixed += 1
    for c in all_cards:
        if had_summary.get(id(c)) and c.get("ai_summary"):
            c["summary_sig"] = _summary_sig(c)
    if fixed:
        outline.setdefault("auto_adjustments", []).append("Put the SME's own wording back on the agenda items the model had reworded.")
    return outline


def ensure_kit_card(outline: Dict[str, Any], kit_topics: Optional[List[str]], target_minutes: int) -> Dict[str, Any]:
    """The first class of a track must cover its opening kit (terms, expectations, FAQs, dashboard). When the model planned no program FAQ card to hold them, plan one right after
    the agenda: "How This Program Works", 4 minutes, with the kit topics in its plan note. No model call. Safe to run twice."""
    if not kit_topics or not isinstance(outline, dict) or not outline.get("sections"):
        return outline
    cards = _cards_in_order(outline)
    if any(is_logistics(c) for c in cards):
        return outline
    host = next((c for c in cards if c.get("card_type") == "agenda"), cards[0])
    ids = {str(c.get("card_id")) for c in cards}
    new_id = "KIT1"
    while new_id in ids:
        new_id += "x"
    card = {"card_id": new_id, "card_type": "faq", "title": "How This Program Works", "duration_sec": 240, "agenda_items": [], "outcomes": [],
            "teaching_shape_note": "Cover: " + "; ".join(t.rstrip(".") for t in kit_topics)[:560]}
    for sec in outline["sections"]:
        if host in sec.get("cards", []):
            sec["cards"].insert(sec["cards"].index(host) + 1, card)
            break
    outline.setdefault("auto_adjustments", []).append("Planned a program FAQ card for the opening kit topics (the outline had none).")
    return _normalize_outline_duration(outline, target_minutes)


from contextlib import contextmanager


@contextmanager
def quiz_placement(after: bool):
    """Shape or finish a plan with quizzes after (True) or before (False) the concept they check, then put the setting back."""
    was = _QUIZ_AFTER[0]
    _QUIZ_AFTER[0] = bool(after)
    try:
        yield
    finally:
        _QUIZ_AFTER[0] = was


def _dsa_welcome_note(outline: Dict[str, Any]) -> None:
    """A DSA class's welcome card follows the DSA blueprint (data/blueprints/dsa.md), so its plan note says so instead of the general welcome note. The first class of a program keeps
    its approved welcome and never comes here."""
    from agents import blueprint
    if not blueprint.block("dsa", "welcome"):
        return
    welcome = next((c for c in _cards_in_order(outline) if c.get("card_type") == "welcome"), None)
    if welcome is None:
        return
    welcome["teaching_shape_note"] = ("The DSA welcome, in the order the DSA welcome blueprint gives (it is in the style rules): a warm greeting with a short check-in question, an everyday hook in plain words, "
                                      "a bridge to the previous class (or a fresh start when none is given), one line saying the class moves one small step at a time, and a clean one-line lead into the agenda. "
                                      "Short spoken paragraphs; no code, no formulas, no jargon, no preview of the topics (the agenda card does that). The instructor does not introduce themself in this class.")


def shape_outline(outline: Dict[str, Any], agendas: Optional[List[str]], target_minutes: int, *, program_opening: bool, drop_note: bool, first_of_module: bool,
                  previous_module: Optional[str], earlier_class: Optional[str], beginner_pct: Optional[int], code_ratio: Optional[int],
                  kit_topics: Optional[List[str]], min_animations: int, class_title: Optional[str] = None, outcomes: Optional[str] = None, profile: str = "",
                  quiz_after: Optional[bool] = None, running_example: Optional[str] = None) -> Dict[str, Any]:
    """See _shape_outline. A class that is itself about contests is shaped without the program-logistics rules. A DSA class (`profile` "dsa") has no running story,
    and its quizzes come after the topic they check. The SME's own choices win: `quiz_after` says where every quiz goes (after the concept it checks, or before it) and
    `running_example` is the one example they named."""
    was, was_quiz, was_units = _LOGISTICS_OFF[0], _QUIZ_AFTER[0], _UNITS[0]
    _UNITS[0] = profile == "dsa"
    _LOGISTICS_OFF[0] = class_is_about_logistics(class_title)
    _QUIZ_AFTER[0] = (profile == "dsa") if quiz_after is None else bool(quiz_after)
    if profile == "dsa" and isinstance(outline, dict):
        outline["running_example"] = None                      # a DSA class is taught on the problem's own numbers and code, not one story carried through every card
    if running_example and isinstance(outline, dict):
        outline["running_example"] = running_example           # the example the SME named is the class's preferred example
        outline["running_example_soft"] = True                 # a preference: used where it helps an idea, never forced into a card that does not need one
    try:
        shaped = _shape_outline(outline, agendas, target_minutes, program_opening=program_opening, drop_note=drop_note, first_of_module=first_of_module, previous_module=previous_module,
                                earlier_class=earlier_class, beginner_pct=beginner_pct, code_ratio=code_ratio, kit_topics=kit_topics, min_animations=min_animations)
        if isinstance(shaped, dict) and profile != "dsa":                        # several examples: each teaching part of the class gets one (see agents/example_plan.py)
            from agents import example_plan as _ep
            _ep.assign(shaped, _ep.example_list(running_example), _QUIZ_AFTER[0])
        if isinstance(shaped, dict) and profile == "dsa" and not program_opening:
            _dsa_welcome_note(shaped)
        return map_outcomes(shaped, outcomes)
    finally:
        _LOGISTICS_OFF[0], _QUIZ_AFTER[0], _UNITS[0] = was, was_quiz, was_units


def _shape_outline(outline: Dict[str, Any], agendas: Optional[List[str]], target_minutes: int, *, program_opening: bool, drop_note: bool, first_of_module: bool,
                   previous_module: Optional[str], earlier_class: Optional[str], beginner_pct: Optional[int], code_ratio: Optional[int],
                   kit_topics: Optional[List[str]], min_animations: int) -> Dict[str, Any]:
    """Everything done to an outline after the model drafts it, in one place so a new outline and a regenerated one are treated alike. By code, no model call:
    the opening cards, an own teaching card and a quiz for every agenda item, the card count, animations, the minimum visuals, and the SME's split and code ratio."""
    if not isinstance(outline, dict) or not outline.get("sections"):
        return outline
    outline = merge_opening_cards(outline, target_minutes, program_opening=program_opening, drop_note=drop_note, first_of_module=first_of_module,
                                  previous_module=previous_module, earlier_class=earlier_class)
    outline = ensure_kit_card(outline, kit_topics, target_minutes)
    outline = snap_agenda_wording(outline, agendas)
    outline = ensure_agenda_taught(outline, agendas, target_minutes)
    outline = tidy_quiz_items(outline, agendas)
    from agents.shared_context import HOUSEKEEPING_CARDS, card_limit_for, housekeeping_minutes
    _cards = _cards_in_order(outline)
    _, room = card_limit_for(target_minutes, sum(1 for c in _cards if c.get("card_type") in HOUSEKEEPING_CARDS), len([a for a in (agendas or []) if str(a).strip()]), housekeeping_minutes(_cards))
    outline = ensure_topic_quizzes(outline, agendas, target_minutes, max_cards=room)
    outline = enforce_card_count(outline, target_minutes, agendas)
    outline = ensure_agenda_taught(outline, agendas, target_minutes)             # a merge must never leave an agenda item without its own teaching card
    outline = one_card_per_agenda_item(outline, agendas)
    outline = split_for_levels(outline, agendas, beginner_pct, target_minutes)
    outline = align_visuals(outline)
    outline = ensure_min_visuals(outline)
    outline = ensure_animations(outline, min_animations)
    outline = finalize_plan(outline, beginner_pct, code_ratio, agendas=agendas, target_minutes=target_minutes, kit_topics=kit_topics)
    if sum(1 for c in _cards_in_order(outline) if c.get("card_type") == "quiz") < LIMITS["min_quizzes"]:
        # finishing the plan folds two quizzes that sit before the same card into one, which can leave fewer quizzes than the class needs: add one before a topic that has none, then trim again
        outline = ensure_topic_quizzes(outline, agendas, target_minutes, max_cards=None)
        outline = enforce_card_count(outline, target_minutes, agendas)
        outline = ensure_agenda_taught(outline, agendas, target_minutes)
        outline = ensure_min_visuals(outline)
        outline = ensure_animations(outline, min_animations)
        outline = finalize_plan(outline, beginner_pct, code_ratio, agendas=agendas, target_minutes=target_minutes, kit_topics=kit_topics)
    outline = one_card_per_agenda_item(outline, agendas)                         # finishing the plan can fold a card into another: an item is still taught in one card only
    outline = settle_break(outline, agendas, target_minutes)
    return plan_promised_visuals(outline)


NOTE_LIKE_TYPES = ("announcement", "instructor_note", "custom")      # sections the SME adds that are not agenda topics: an announcement, a note for the instructor, any other section
ADDABLE_CARD_TYPES = ("concept", "problem", "walkthrough", "quiz") + NOTE_LIKE_TYPES
_OPENING_TYPES = ("instructor_note", "welcome", "agenda", "faq")


def card_is_protected(card: Dict[str, Any], cards_before: Optional[List[Dict[str, Any]]] = None) -> bool:
    """The opening cards and the recap are the class's frame: the SME edits them but cannot delete them. A break can be deleted. An instructor note is part of the frame
    only while it opens the class (no welcome or agenda card before it); a note the SME added later in the class is theirs to delete."""
    if is_break_card(card):
        return False
    if card.get("card_type") == "instructor_note" and cards_before is not None:
        return not any(c.get("card_type") in ("welcome", "agenda") for c in cards_before)
    return card.get("card_type") in ("instructor_note", "welcome", "agenda", "recap")


def first_free_position(cards: List[Dict[str, Any]]) -> int:
    """How many cards at the start are the opening (note, welcome, agenda, program FAQ): a new card goes after them, never before."""
    n = 0
    for c in cards:
        if c.get("card_type") in _OPENING_TYPES and not is_break_card(c):
            n += 1
        else:
            break
    return n


def add_card(outline: Dict[str, Any], after_index: int, title: str, card_type: str, minutes: float, agenda_item: Optional[str] = None) -> Dict[str, Any]:
    """Put a new teaching or quiz card of the SME's own after card number `after_index` (1 is the first card). Returns the new card; the caller rebalances the minutes.
    The new card keeps to the opening and the recap: it cannot go before the agenda card or after the recap. Raises ValueError with a sentence the SME can read."""
    cards = _cards_in_order(outline)
    title = re.sub(r"\s+", " ", str(title or "")).strip()
    if not title:
        raise ValueError("Give the card a title.")
    if len(title) > 140:
        raise ValueError("Keep the title under 140 characters.")
    if card_type not in ADDABLE_CARD_TYPES:
        raise ValueError("A new card can be a concept, problem, walkthrough, quiz, announcement, instructor note or custom section.")
    lo = first_free_position(cards)
    hi = len(cards) - (1 if cards and cards[-1].get("card_type") == "recap" else 0)
    if not lo <= int(after_index) <= hi:
        raise ValueError("A new card goes after the agenda card and before the recap.")
    anchor = cards[int(after_index) - 1]
    ids = {str(c.get("card_id")) for c in cards}
    n = 1
    while f"U{n}" in ids:
        n += 1
    rng = LIMITS["quiz_card_minutes"] if card_type == "quiz" else LIMITS["note_card_minutes"] if card_type in NOTE_LIKE_TYPES else LIMITS["teaching_card_minutes"]
    secs = int(round(max(rng[0], min(rng[1], float(minutes or rng[0]))) * 60))
    neighbour = next((c for c in (anchor, *cards) if c.get("level")), {})
    card = {"card_id": f"U{n}", "card_type": card_type, "title": title, "duration_sec": secs, "agenda_items": [agenda_item] if agenda_item else [], "outcomes": [],
            "teaching_shape_note": (f"Added by the SME: {title}. A section of the SME's own, not an agenda topic: say only what the SME gives for it." if card_type in NOTE_LIKE_TYPES
                                    else f"Added by the SME: {title}. Teach exactly this, in the class's plain style."), "has_code": False, "added_by_sme": True}
    if neighbour.get("level"):
        card["level"] = neighbour["level"]
    for sec in outline["sections"]:
        if anchor in sec.get("cards", []):
            sec["cards"].insert(sec["cards"].index(anchor) + 1, card)
            break
    outline.setdefault("auto_adjustments", []).append(f'You added the card "{title}".')
    return card


def related_cards(outline: Dict[str, Any], card_index: int) -> List[Dict[str, Any]]:
    """What goes with a card when it is deleted: the quiz cards that test only this card's topic (no other teaching card teaches it), by the agenda items they share. The card's planned
    pictures are removed with it anyway. Only a teaching card has related cards. No model call."""
    cards = _cards_in_order(outline)
    if not 1 <= int(card_index) <= len(cards):
        return []
    gone = cards[int(card_index) - 1]
    teaching = ("concept", "problem", "walkthrough")
    if gone.get("card_type") not in teaching:
        return []
    mine = {str(a).strip().lower() for a in (gone.get("agenda_items") or []) if str(a).strip()}
    if not mine:
        return []
    others = [c for c in cards if c is not gone and c.get("card_type") in teaching]
    out = []
    for n, c in enumerate(cards, 1):
        if c.get("card_type") != "quiz" or card_is_protected(c, cards[:n - 1]):
            continue
        items = {str(a).strip().lower() for a in (c.get("agenda_items") or []) if str(a).strip()}
        if items and items <= mine and not any(items & {str(a).strip().lower() for a in (o_.get("agenda_items") or [])} for o_ in others):
            out.append({"card_index": n, "title": c.get("title"), "reason": "a quiz that tests only this card"})
    return out


def uncovered_after(outline: Dict[str, Any], removed: List[int], agendas: Optional[List[str]]) -> List[str]:
    """The agenda items that would have NO teaching card (concept, problem or walkthrough) if the cards numbered in `removed` were taken out. A quiz or the recap naming an item is not teaching."""
    from agents.rule_checker import covered
    cards = [c for n, c in enumerate(_cards_in_order(outline), 1) if n not in set(removed)]
    teaching = [c for c in cards if c.get("card_type") in ("concept", "problem", "walkthrough")]
    return [a for a in (str(x).strip() for x in (agendas or [])) if a and not is_break_text(a)
            and not any(covered(a, [str(x)], threshold=0.6) for c in teaching for x in (c.get("agenda_items") or []))]


def delete_card(outline: Dict[str, Any], card_index: int) -> Dict[str, Any]:
    """Take card number `card_index` (1 is the first card) out of the outline, with the visual cards planned for it. Returns the removed card; the caller rebalances the minutes.
    Raises ValueError for a card the class cannot do without (the opening cards and the recap)."""
    cards = _cards_in_order(outline)
    if not 1 <= int(card_index) <= len(cards):
        raise ValueError("That card is not in the outline.")
    gone = cards[int(card_index) - 1]
    if card_is_protected(gone, cards[:int(card_index) - 1]):
        raise ValueError("The opening cards and the recap stay in every class. Edit this card instead.")
    for sec in outline["sections"]:
        if gone in sec.get("cards", []):
            sec["cards"].remove(gone)
    outline["sections"] = [s_ for s_ in outline["sections"] if s_.get("cards")]
    outline["visual_cards"] = [v for v in (outline.get("visual_cards") or []) if v.get("parent_card_id") != gone.get("card_id")]
    outline.setdefault("auto_adjustments", []).append(f'You deleted the card "{gone.get("title")}".')
    return gone


def refresh_plan(outline: Dict[str, Any]) -> Dict[str, Any]:
    """Work the plan line out again from the cards as they are now: each card's level (the SME's beginner/advanced split, measured in the cards' current minutes), the minutes at each
    level, the number of cards and how many carry code. Run it whenever the minutes or the card list change, so the plan the SME reads is the plan of the cards on screen.
    Which cards carry code is left as it is. No model call. Safe to run twice."""
    plan = outline.get("plan_summary") if isinstance(outline, dict) else None
    if not isinstance(plan, dict) or not outline.get("sections"):
        return outline
    plan_levels(outline, plan.get("beginner_pct"))
    cards = _cards_in_order(outline)
    plan["level_minutes"] = {lv: round(sum(float(c.get("duration_sec") or 0) for c in cards if c.get("level") == lv and c.get("card_type") in LEVEL_CARD_TYPES) / 60.0, 1) for lv in LEVELS}
    plan["cards"] = len(cards)
    plan["coded_cards"] = sum(1 for c in cards if c.get("has_code"))
    return outline


def map_outcomes(outline: Dict[str, Any], outcomes: Optional[str]) -> Dict[str, Any]:
    """Every learning outcome the SME wrote is listed on the teaching card that fits it best (the one sharing the most words with it), so the outline check can see it is covered.
    An outcome some card already names is left alone. No model call. Safe to run twice."""
    from agents.rule_checker import _real_outcomes, covered, split_items, words
    lines = split_items(_real_outcomes(outcomes))
    cards = _cards_in_order(outline) if isinstance(outline, dict) and outline.get("sections") else []
    teaching = [c for c in cards if c.get("card_type") in ("concept", "problem", "walkthrough")]
    if not lines or not teaching:
        return outline
    mapped = lambda: [" ".join([c.get("title") or ""] + [str(a) for a in (c.get("agenda_items") or [])] + [str(o) for o in (c.get("outcomes") or [])]) for c in cards]
    added = 0
    for line in lines:
        if covered(line, mapped(), threshold=0.6):
            continue
        need = words(line)
        best = max(teaching, key=lambda c: len(need & words(" ".join([c.get("title") or "", c.get("teaching_shape_note") or ""] + [str(a) for a in (c.get("agenda_items") or [])]))))
        best["outcomes"] = list(dict.fromkeys(list(best.get("outcomes") or []) + [line]))
        added += 1
    if added:
        outline.setdefault("auto_adjustments", []).append(f"{added} learning outcome{'s were' if added != 1 else ' was'} listed on the card that teaches it, so each one is covered.")
    return outline


def settle_break(outline: Dict[str, Any], agendas: Optional[List[str]], target_minutes: int) -> Dict[str, Any]:
    """The SME's break ("Break (5 min)") is one break card of exactly those minutes, placed where the agenda puts it, with nothing else made from it: a stray
    card the break item produced is removed, a second break card is dropped, and the minutes it holds come out of the other cards so the class still adds up. No model call."""
    items = [str(a) for a in (agendas or []) if is_break_text(a)]
    sections = outline.get("sections") or []
    if not items or not sections:
        return outline
    minutes = break_minutes(items[0])
    stray = [c for s_ in sections for c in s_.get("cards", []) if c.get("card_type") != "instructor_note" and is_break_text(re.sub(r"\s*\(worked example\)\s*$", "", c.get("title") or ""))]
    for s_ in sections:
        s_["cards"] = [c for c in s_.get("cards", []) if c not in stray]
    breaks = [c for s_ in sections for c in s_.get("cards", []) if is_break_card(c)]
    if not breaks:
        return outline                                                               # the model drew no break card: nothing to place
    for extra in breaks[1:]:
        for s_ in sections:
            if extra in s_.get("cards", []):
                s_["cards"].remove(extra)
    keep = breaks[0]
    keep["is_break"] = True
    keep["title"] = f"Break ({minutes} Minutes)"
    keep["duration_sec"] = minutes * 60
    keep["agenda_items"] = [items[0]]
    sections[:] = [s_ for s_ in sections if s_.get("cards")]
    outline.setdefault("auto_adjustments", []).append(f"The break is one {minutes} minute card; no other card was made from it.")
    return _normalize_outline_duration(outline, target_minutes) if target_minutes else outline


def _normalize_outline_duration(outline: Dict[str, Any], target_duration_mins: int) -> Dict[str, Any]:
    """Make card durations sum to the class duration, with every card inside the range for its type (rule S1)."""
    all_cards = [c for s in outline.get("sections", []) for c in s.get("cards", [])]
    if not all_cards:
        return outline
    from agents.moderator import rebalance_durations
    rows = [{"pedagogical_phase": c.get("card_type"), "duration_mins": (c.get("duration_sec") or 300) / 60.0, "fixed": is_break_card(c)} for c in all_cards]
    rebalance_durations(rows, target_duration_mins)
    for card, row in zip(all_cards, rows):
        card["duration_sec"] = int(round(row["duration_mins"] * 60))
    total = sum(c["duration_sec"] for c in all_cards)
    outline["total_duration_sec"] = total
    return outline


def _wrap_flat_cards_as_sections(
    flat_cards: List[Dict[str, Any]],
    class_title: str,
    duration_minutes: int
) -> Dict[str, Any]:
    """Wraps legacy flat card list into the new section-based Outliner schema."""
    sections = []
    section_cards = []
    section_idx = 1

    for i, card in enumerate(flat_cards):
        card_entry = {
            "card_id": f"C{i+1:02d}",
            "card_type": _phase_to_card_type(card.get("pedagogical_phase", "concept")),
            "title": card.get("title", f"Card {i+1}"),
            "agenda_items": [card.get("key_concept", "")],
            "outcomes": [],
            "teaching_shape_note": card.get("key_concept") or card.get("concept") or card.get("title", ""),
            "analogy": None,
            "predict_moment": card.get("pedagogical_phase") == "Quiz",
            "visuals_planned": [card.get("visual_type", "none")] if card.get("visual_type", "none") != "none" else [],
            "duration_sec": int(card.get("duration_mins", 5.0) * 60)
        }
        section_cards.append(card_entry)

        # Group into sections of 3-4 cards
        if len(section_cards) >= 4 or i == len(flat_cards) - 1:
            sections.append({
                "section_id": f"S{section_idx:02d}",
                "goal": f"Section {section_idx}: {section_cards[0]['title']} through {section_cards[-1]['title']}",
                "cards": section_cards
            })
            section_cards = []
            section_idx += 1

    total_sec = sum(
        c["duration_sec"]
        for s in sections
        for c in s["cards"]
    )

    from agents.memory_engine import _infer_domain_anchor_from_title
    running_example = _infer_domain_anchor_from_title(class_title)

    return {
        "assumptions": [f"Outline for {class_title}"],
        "running_example": running_example,
        "sections": sections,
        "overlap_flags": [],
        "coverage_check": {"agenda_items_unmapped": [], "outcomes_unmapped": []},
        "rule_counts_planned": {
            "predict_moments": 3,
            "tricky_quizzes": 2,
            "diagrams": 4,
            "traces": 2
        },
        "total_duration_sec": total_sec
    }


def _phase_to_card_type(phase: str) -> str:
    """Maps legacy pedagogical_phase to card_type enum."""
    mapping = {
        "Instructor Note": "instructor_note",
        "Metadata & Lock": "instructor_note",
        "Agenda": "agenda",
        "Welcome": "welcome",
        "Concept": "concept",
        "Everyday Analogy": "concept",
        "Why/What": "concept",
        "Failure Mode": "problem",
        "Code Along": "walkthrough",
        "Code Trace": "walkthrough",
        "Tracing": "walkthrough",
        "Quiz": "quiz",
        "FAQ": "faq",
        "Recap": "recap",
    }
    return mapping.get(phase, "concept")
