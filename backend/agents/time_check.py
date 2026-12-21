"""Does the class add up to the length the author chose? A plain message when it does not, saying how far off it is and what to do."""
from typing import Any, Dict, Optional

ROUNDING = 0.5          # minutes: a gap this small is rounding, not a problem


def check(minutes: float, target: float, what: str = "outline") -> Dict[str, Any]:
    """How the minutes compare to the class length. status is "ok", "under" or "over"; message is for the author and says what to do."""
    minutes, target = round(float(minutes or 0), 1), round(float(target or 0), 1)
    gap = round(target - minutes, 1)
    if abs(gap) <= ROUNDING:
        return {"status": "ok", "what": what, "minutes": minutes, "target": target, "gap": 0.0,
                "message": f"The {what} adds up to your {target:g}-minute class."}
    if gap > 0:
        return {"status": "under", "what": what, "minutes": minutes, "target": target, "gap": gap,
                "message": (f"The {what} adds up to {minutes:g} min, which is {gap:g} min under your {target:g}-minute class. "
                            f"Add about {gap:g} min to another card (use its Chat, for example \"make it {gap + 4:g} minutes\", or Edit its minutes) or add a card, so the class fills its time.")}
    return {"status": "over", "what": what, "minutes": minutes, "target": target, "gap": gap,
            "message": (f"The {what} adds up to {minutes:g} min, which is {abs(gap):g} min over your {target:g}-minute class. "
                        f"Take about {abs(gap):g} min off another card (use its Chat, for example \"make it 4 minutes\", or Edit its minutes) or delete a card, so the class ends on time.")}


def spoken(words: int, words_per_minute: float, target: float, written: int, planned: Optional[int], minutes: Optional[float] = None, slack: float = 0.0) -> Optional[Dict[str, Any]]:
    """How long the written words take to say, against the class length. None until every planned card is written, because a part of a script says nothing about the whole.
    `minutes` is the time already worked out card by card at each card's own pace (a DSA class says its cards at two paces); without it the words are divided by one pace."""
    if not words_per_minute or (planned is not None and written < planned):
        return None
    out = check(minutes if minutes is not None else words / float(words_per_minute), target, "words of your cards")
    if out["status"] == "under" and out["gap"] <= slack * float(target):          # a DSA class spends part of its time tracing, drawing and asking, so words that fill most of it are enough
        out = {**out, "status": "ok"}
    if out["status"] == "under":
        out["message"] = (f"The words in your cards take about {out['minutes']:g} min to say, {out['gap']:g} min under your {out['target']:g}-minute class. "
                          f"Make a card longer (ask its Chat to add an example or a step) so the class fills its time.")
    elif out["status"] == "over":
        out["message"] = (f"The words in your cards take about {out['minutes']:g} min to say, {abs(out['gap']):g} min over your {out['target']:g}-minute class. "
                          f"Make a card shorter (ask its Chat to shorten it) or delete one, so the class ends on time.")
    else:
        out["message"] = f"The words in your cards take about {out['minutes']:g} min to say, which fits your {out['target']:g}-minute class."
    return out
