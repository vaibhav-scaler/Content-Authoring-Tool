"""Script blueprints: the flow and instructions for one kind of class, kept in a plain text file that the Module Owners can read and edit.

A blueprint is data/blueprints/<name>.md (today: dsa.md). It holds blocks, each starting with a header line in square brackets. The word before CARD in the header names the card
type the block applies to ("[WELCOME CARD GENERATION RULE ...]" is for the welcome card); a header about a DIAGRAM or VISUAL is the "visual" block (used when a card has a picture), "CLASS FLOW" is the "flow" block (the shape of the whole class), and any other header is "general" (rules for every card).
Text inside <!-- --> is a note for the people who edit the file and is never sent to the model.

This module only reads the files and checks a card against them. Which blueprint a class gets (today: a DSA class gets dsa) is decided in main.py."""
import os
import re
from typing import Dict, List, Optional

BLUEPRINT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "blueprints")
_CACHE: Dict[str, Dict[str, str]] = {}
_HEADER = re.compile(r"^\[(?P<head>[^\]\n]+)\]\s*$", re.M)
_ROLE = re.compile(r"^\s*(?P<role>[A-Za-z_ ]+?)\s+CARD\b", re.I)


def _parse(text: str) -> Dict[str, str]:
    text = re.sub(r"<!--.*?-->", "", text or "", flags=re.S)
    blocks: Dict[str, str] = {}
    marks = list(_HEADER.finditer(text))
    for i, m in enumerate(marks):
        body = text[m.end(): marks[i + 1].start() if i + 1 < len(marks) else len(text)].strip()
        role = _ROLE.match(m.group("head"))
        if role:
            key = re.sub(r"\s+", "_", role.group("role").strip().lower())
        else:
            head = m.group("head")
            key = ("visual" if re.search(r"\b(diagram|visual)s?\b", head, re.I)           # "[DIAGRAM / VISUAL GENERATION RULE ...]": every diagram and picture
                   else "flow" if re.search(r"\b(class|session)\s+flow\b", head, re.I)      # "[CLASS FLOW ...]": the order and parts of the whole class (the outline)
                   else "outline" if re.search(r"\boutline\b", head, re.I)                  # "[OUTLINE PLANNING ...]": planning rules, sent to the outline stage only
                   else "correctness" if re.search(r"\bcorrectness\b", head, re.I)           # "[TEACHING CORRECTNESS ...]": accuracy and teachability rules for every teaching card
                   else "general")                                                          # anything else: rules for every card
        header = f"[{m.group('head').strip()}]"
        blocks[key] = (blocks[key] + "\n\n" if key in blocks else "") + header + "\n" + body
    return blocks


def load(name: str, directory: str = BLUEPRINT_DIR) -> Dict[str, str]:
    """The blocks of one blueprint, by card type ("welcome") or "general". An unknown or unreadable file is an empty blueprint, so a class is then written as before."""
    key = f"{directory}|{name}"
    if key not in _CACHE:
        try:
            with open(os.path.join(directory, f"{name}.md"), encoding="utf-8") as fh:
                _CACHE[key] = _parse(fh.read())
        except OSError:
            _CACHE[key] = {}
    return _CACHE[key]


def block(name: str, role: str, directory: str = BLUEPRINT_DIR) -> Optional[str]:
    """The text of a blueprint block for one card type, or None."""
    return load(name, directory).get(str(role or "").strip().lower()) or None


# ---- the welcome card of a DSA class ----
_CODE = re.compile(r"```|`[^`\n]+`|\b\w+\[[^\]\n]+\]|\bO\(\s*[^)]*\)|\w\s*[=<>]+\s*\w|\bdef \w+|\bfor\s*\(|\bint\s+\w+\s*[=;(]")
_BEATS = (("question", "ask a short check-in question to the learners near the start (for example \"How was your day?\" or \"Type yes in chat if you can see this\")"),
          ("agenda", "end with one clean line that leads into the agenda"),
          ("step", "say that the class moves one small step at a time so everyone can follow"))
_STEP = re.compile(r"\b(one (?:small )?step at a time|step by step|small steps?|one step at a time|at your own pace|no one (?:gets|is) left behind|everyone can follow|nobody (?:gets )?left behind)\b", re.I)
_AGENDA = re.compile(r"\bagenda\b|\bplan for (?:today|the class)\b|\bwhat we (?:will|'ll) (?:cover|do)\b", re.I)


_NUM = r"(?:\d+(?:\.\d+)?|a|an|one|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty|thirty|forty|sixty|half a)"
_UNIT = r"(?:seconds?|secs?|minutes?|mins?)"
# A pause, wait or silence with a length: "pause for 5 seconds", "wait 2 minutes", "give them 30 sec", "a 10-second pause". A bare "pause" or [pause for replies] has no length and is fine,
# and a number that is not a pause ("a 2 minute class", "in 5 minutes we start") is left alone: the pause word and the length must sit in the same sentence, close together.
_TIMED_PAUSE = re.compile(
    rf"\b(?:pause|pausing|wait|waiting|hold|silence|quiet|give (?:them|the learners|learners|everyone|the class|yourself)|take)\b[^.!?\n]{{0,25}}?\b{_NUM}[\s-]*{_UNIT}\b"
    rf"|\b{_NUM}[\s-]*{_UNIT}\s+(?:pause|wait|silence|break)\b", re.I)
# An analogy or real-world comparison, and a note on where it stops. Any wording of the limit counts: it is not one literal phrase.
_ANALOGY = re.compile(r"\b(?:think of|imagine|picture|it(?:'s| is) (?:a bit |a little |just |much )?like|just like|works (?:a lot |much )?like|is (?:a lot |much )?like|similar to|same as|as if|compare[sd]? (?:it )?(?:to|with))\b", re.I)
_BOUNDARY = re.compile(
    r"\b(?:only goes so far|goes only so far|(?:is|are|isn't|aren't|is not|are not) (?:exactly |quite |always )?(?:the same|identical)|not (?:exactly|quite) the same|not the same as|unlike|differs?\b|different from|"
    r"(?:analogy|comparison|picture|example|idea|story)\b[^.!?]{0,40}\b(?:stops?|ends?|breaks?|falls? short|limit|only|differs?)|"
    r"(?:stops?|ends?) (?:there|here|working)|breaks? down|where (?:it|that|this|the \w+) (?:stops|ends|differs|breaks)|"
    r"(?:code|a computer|the computer|a program|programs|computers|dsa|algorithms?)\b[^.!?]{0,50}\b(?:does not|doesn't|do not|don't|never|cannot|can't|differs?|is different|are different|has no|have no))", re.I)


def wording_problems(text: str, cue: Optional[str] = None) -> List[str]:
    """The two wording rules of a DSA welcome as short sentences for the writer: no length on a pause (in the spoken text or the staging cue) and an analogy says where it stops."""
    t = (text or "").strip()
    out: List[str] = []
    if _TIMED_PAUSE.search(t) or (cue and _TIMED_PAUSE.search(str(cue))):
        out.append("The welcome card (its spoken text or its staging cue) gives a pause or wait a length, such as '5 seconds' or '2 minutes'. Remove the length: say only 'pause' or use [pause for replies].")
    if _ANALOGY.search(t) and not _BOUNDARY.search(t):
        out.append("The welcome card uses an analogy or real-world comparison but does not say where it stops. Add one short sentence saying where the comparison differs from how code or the algorithm behaves.")
    return out


_LENGTH = re.compile(rf"\b{_NUM}[\s-]*{_UNIT}\b", re.I)


def untime_pauses(text: str) -> str:
    """The text with the length taken off each timed pause ("pause for 5 seconds" -> "pause for a moment", "a 10-second pause" -> "a brief pause"). Other numbers are left alone."""
    def fix(m):
        word = m.group(0)
        if re.search(rf"\b{_NUM}[\s-]*{_UNIT}\s+(?:pause|wait|silence|break)\b", word, re.I):
            return _LENGTH.sub("brief", word, count=1)
        return _LENGTH.sub("a moment", word, count=1)
    return _TIMED_PAUSE.sub(fix, text or "")


_TICKED = re.compile(r"`([A-Za-z_]\w*)(?:\[[^\]`]*\]|\([^)`]*\))?`")
_EXPLAINS = re.compile(r"\b(?:stores?|holds?|starts?|begins?|stands? for|means|keeps|represents|tracks)\b", re.I)


def intro_problems(text: str) -> List[str]:
    """Rule 5 of the DSA general block ("introduce before you use"), kept narrow: a backticked variable that is asked about in a question sentence (ending with ?) before any earlier
    sentence mentions it together with a word such as stores, holds or starts. Code blocks, markers and everything that is not a question are not looked at."""
    t = re.sub(r"```.*?```", " ", text or "", flags=re.S)
    t = re.sub(r"\[\[[^\]]*\]\]", " ", t)
    sentences = [x.strip() for x in re.split(r"(?<=[.!?])\s+|\n+", t) if x.strip()]
    explained: set = set()
    asked: List[str] = []
    for sent in sentences:
        names = {m.group(1) for m in _TICKED.finditer(sent)}
        if sent.endswith("?"):
            for n in sorted(names):
                if n not in explained and n not in asked:
                    asked.append(n)
        if _EXPLAINS.search(sent):
            explained |= {n for n in re.findall(r"[A-Za-z_]\w*", sent)}
            explained |= names
    return [f"The card asks about `{n}` before it says in plain words what `{n}` stands for, what it stores and what it starts as. Explain `{n}` first (one sentence with 'stores' or 'starts'), and only then ask about it."
            for n in asked]

# A small everyday sum with real numbers ("1 + 4 + 2 = 7") is how a welcome hook shows its question and answer, so it is not counted as a formula; letters, brackets and symbols still are.
_PLAIN_SUM = re.compile(r"\b\d+(?:\.\d+)?(?:\s*[+\-\u2212\u00d7x*/]\s*\d+(?:\.\d+)?)+\s*=\s*\d+(?:\.\d+)?\b")


def welcome_problems(text: str, previous_title: Optional[str] = None, cue: Optional[str] = None) -> List[str]:
    """What is missing from a DSA welcome card, as short sentences for the writer. Empty when the card follows the flow. A card with no text has nothing to check.
    `cue` is the instructor's staging cue, checked for timed pauses along with the spoken text."""
    t = (text or "").strip()
    if not t:
        return []
    out = wording_problems(t, cue)
    paragraphs = [p for p in re.split(r"\n\s*\n", t) if p.strip()]
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", t)) if s.strip()]
    if _CODE.search(_PLAIN_SUM.sub("", t)):
        out.append("The welcome card has code, a formula or a symbol-heavy line. Write plain spoken words only.")
    if not any("?" in s for s in sentences[:4]):
        out.append("The welcome card has no check-in question in its first sentences. After the greeting, ask the learners one short question they can answer in chat.")
    if not _STEP.search(t):
        out.append("The welcome card has no reassurance that the class moves one small step at a time. Add one friendly line saying so.")
    if sentences and not (_AGENDA.search(" ".join(sentences[-2:])) or "agenda" in sentences[-1].lower()):
        out.append("The welcome card does not end with a line that leads into the agenda. Make the last sentence a clean lead-in to the agenda.")
    if len(paragraphs) < 3:
        out.append("The welcome card should be written as short spoken paragraphs with a blank line between them (at least three). Split it.")
    if previous_title:
        words = [w for w in re.findall(r"[a-z]{4,}", previous_title.lower()) if w not in ("class", "introduction", "with", "from", "into", "part")]
        if words and not any(w[:5] in t.lower() for w in words) and not re.search(r"\b(last|previous|earlier|before) (class|session|time)|\blast time\b|\bwe (?:did|saw|learned|looked)", t, re.I):
            out.append(f'A previous class ("{previous_title}") was given, but the welcome card does not link to it. Link to what the learners did there in one or two sentences.')
    return out
