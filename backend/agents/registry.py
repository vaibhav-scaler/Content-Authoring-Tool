"""Every agent in the tool in one list: what it does, where in the app it runs, and its output limit.

The statistics page (GET /api/llm/stats) reads this list and adds the model each agent really uses (agents.llm.openrouter_model)
and what it has cost so far. An agent that appears in the usage log but is not listed here is shown too, as "not in the list",
so a new agent cannot go missing from the page. Keep this list in step with the agent="..." names in the code.
"""
from typing import Dict, List, Optional

# The two models in use. The model of each agent is the "model" field of its entry below; to change one, change it here.
# OPENROUTER_AGENT_MODELS in backend/.env still overrides an agent (a test, or a fix in a hurry), and an agent not listed here uses OPENROUTER_MODEL.
SONNET = "anthropic/claude-sonnet-5.5"
HAIKU = "anthropic/claude-haiku-4.5"

# group, agent name (reviewer lenses share the prefix "reviewer_"), what it does, where it runs, output limit (max_tokens)
AGENTS: List[Dict[str, str]] = [
    {"agent": "syllabus_parser", "group": "Plan", "role": "Turns a pasted syllabus into classes with agenda, outcomes and duration",
     "where": "Module > Upload syllabus (POST /api/modules/{id}/syllabus)", "max_tokens": "4000", "model": SONNET,
     "why": "Structured output; one mistake spreads to every class. Needs the strongest model."},
    {"agent": "outliner", "group": "Plan", "role": "Plans the class outline: the cards, their order, time and agenda items",
     "where": "Create script > Initialize (and Regenerate outline)", "max_tokens": "10000", "model": SONNET, "why": 'The plan every card follows; a mistake repeats in each card.'},
    {"agent": "card_summary", "group": "Plan", "role": "Writes a short summary of what each outline card is for",
     "where": "Outline screen (after Initialize, Regenerate and card edits)", "max_tokens": "1800", "model": HAIKU,
     "why": "Short plain text from a few given facts; a wrong word costs nothing because the SME sees the card beside it."},
    {"agent": "outline_assist", "group": "Plan", "role": "Helps the author edit the outline",
     "where": "Outline editor > AI help", "max_tokens": "2000", "model": SONNET, "why": "Edits the outline, so it must match the outliner's quality."},
    {"agent": "outline_instruction_check", "group": "Plan", "role": "Checks that Regenerate outline did what the author asked",
     "where": "Outline > Regenerate outline, after the new outline", "max_tokens": "small", "model": HAIKU, "why": 'A yes/no check with a very short answer, so the cheaper model is enough.'},
    {"agent": "outline_overlap_check", "group": "Plan", "role": "Checks that a card the author adds does not repeat another card or a class",
     "where": "Outline > Add extra card, before the card is added", "max_tokens": "small", "model": HAIKU, "why": 'A short yes/no style judgement over card summaries, so the cheaper model is enough.'},
    {"agent": "writer_card", "group": "Write", "role": "Writes the spoken script of one card",
     "where": "Generate cards, and when a card is revised", "max_tokens": "1500 to 6000 by card", "model": SONNET, "why": 'The text the learner hears. Quality matters most.'},
    {"agent": "writer_section", "group": "Write", "role": "Writes one section of a card",
     "where": "Card editor > rewrite a section", "max_tokens": "4000", "model": SONNET, "why": 'Same text as writer_card.'},
    {"agent": "writer_inline", "group": "Write", "role": "Small inline rewrites inside a card",
     "where": "Card editor > inline AI edit", "max_tokens": "1500", "model": SONNET, "why": 'Same text as writer_card.'},
    {"agent": "chat_assist", "group": "Write", "role": "The Chat button on a card: answers and edits the card",
     "where": "Card > Chat", "max_tokens": "1500 to 3500", "model": SONNET, "why": 'Edits a card on request; wrong edits reach the learner.'},
    {"agent": "chat_assist_check", "group": "Write", "role": "Checks that a chat edit kept the card correct",
     "where": "Card > Chat, after an edit", "max_tokens": "small", "model": HAIKU, "why": 'A yes/no check with a very short answer. Haiku gave the same speed at about half the price.'},
    {"agent": "quiz_regenerate", "group": "Write", "role": "Writes a quiz again",
     "where": "Quiz card > Regenerate", "max_tokens": "1500", "model": SONNET, "why": 'Quiz answers must be correct; small cost, so no risk taken.'},
    {"agent": "visual_planner", "group": "Visuals", "role": "Plans which diagram, animation or image each card needs",
     "where": "Generate cards > visuals step", "max_tokens": "2000 to 3000", "model": SONNET, "why": 'Structured output that must be valid.'},
    {"agent": "mermaid", "group": "Visuals", "role": "Draws a diagram as Mermaid code",
     "where": "Generate cards > diagrams, and Regenerate diagram", "max_tokens": "1500", "model": HAIKU, "why": 'Short Mermaid text. Haiku made a valid diagram at $0.0005 against $0.0052, same speed.'},
    {"agent": "animation", "group": "Visuals", "role": "Writes the animation code of a card",
     "where": "Generate cards > animations", "max_tokens": "7000", "model": SONNET, "why": 'Writes code that must run.'},
    {"agent": "code_repair", "group": "Visuals", "role": "Fixes code that does not run",
     "where": "Code card checks", "max_tokens": "2500", "model": SONNET, "why": 'Fixes code; accuracy over price.'},
    {"agent": "image_pick", "group": "Visuals", "role": "Chooses an image for a card",
     "where": "Images (only when IMAGES_ENABLED is on)", "max_tokens": "small", "model": SONNET, "why": 'Rarely used; follows the default.'},
    {"agent": "reviewer_", "group": "Review", "role": "The reviewer lenses, one call each per round: Learner Clarity, Syllabus Coverage & SOP Rules, Technical Accuracy (and Advanced Reviewer on advanced classes)",
     "where": "AI review, every round", "max_tokens": "3500 each", "prefix": "1", "model": SONNET, "why": 'Tested: Haiku was 3 times slower and found fewer problems; Sonnet 4.6 was 2 to 4 times slower and added false majors.'},
    {"agent": "reviewer_verify", "group": "Review", "role": "Confirms each review finding before it is shown",
     "where": "AI review, after the lenses", "max_tokens": "2000", "model": SONNET, "why": 'Tested: Haiku and 4.6 let false findings through.'},
    {"agent": "fit_checker", "group": "Review", "role": "Checks that diagrams, animations and quizzes say the right thing",
     "where": "AI review, every round", "max_tokens": "1200 to 1800", "model": SONNET, "why": 'Tested: Haiku and 4.6 added major findings that Sonnet 5.5 did not.'},
    {"agent": "consistency", "group": "Review", "role": "Checks that the cards agree with each other",
     "where": "AI review, every round", "max_tokens": "4000", "model": SONNET, "why": 'Tested: Haiku gave a false blocker and was slower.'},
    {"agent": "moderator", "group": "Fix", "role": "Decides what to change and rewrites the cards (the AI fixes)",
     "where": "Apply AI fixes", "max_tokens": "2500", "model": SONNET, "why": 'Rewrites card text, so it needs the strongest model.'},
    {"agent": "class_setup", "group": "Helpers", "role": "Before-the-class setup checklist",
     "where": "Programming classes, on AI fixes or on request", "max_tokens": "2800", "model": SONNET, "why": "Small cost; a wrong setup list wastes the instructor's time."},
    {"agent": "class_data", "group": "Helpers", "role": "Facts shared by every card of a class",
     "where": "Outline and review (consistency)", "max_tokens": "1400", "model": SONNET, "why": 'Tested: Haiku was slow on outputs of this size and the saving is about one cent.'},
    {"agent": "plain_english", "group": "Helpers", "role": "Explains a finding in plain English",
     "where": "AI review findings", "max_tokens": "900", "model": HAIKU, "why": 'Very short answers. Haiku gave the same speed at about half the price.'},
    {"agent": "ai_test", "group": "Helpers", "role": "The AI check button in settings",
     "where": "/api/system/ai-test (admin)", "max_tokens": "small", "model": SONNET, "why": 'A connection check; follows the default.'},
]

GROUP_ORDER = ["Plan", "Write", "Visuals", "Review", "Fix", "Helpers"]
GROUP_DESCRIPTION = {
    "Plan": "Outline and syllabus", "Write": "Card text and chat", "Visuals": "Diagrams, animations, images, code",
    "Review": "AI review", "Fix": "AI fixes", "Helpers": "Small helpers",
}


def entry_for(agent: str) -> Optional[Dict[str, str]]:
    """The list entry for an agent name as it appears in the usage log, or None. Any reviewer_<lens> is the lenses entry."""
    for e in AGENTS:
        if e["agent"] == agent and not e.get("prefix"):
            return e
    if agent.startswith("reviewer_"):
        return next((e for e in AGENTS if e.get("prefix")), None)
    return None
