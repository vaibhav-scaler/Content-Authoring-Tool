"""Publishes a script's FINAL animations, pictures, code walkthroughs and quizzes to a public GitHub Pages repo, so each one has a link that plays anywhere without signing in.

Files are laid out by where the class sits: <program>/<module>/<class>/<visual>.html (or .svg, .png), card<N>-code.html and card<N>-quiz.html. Only a visual or a quiz that has
been approved is published, and a code walkthrough only when its code ran and passed. Each is published again when it changes. Never diagrams, the script text or the tool's code. It is OFF until both settings exist (in backend/.env or the host's settings):
  GITHUB_VISUALS_TOKEN   a fine-grained token with "Contents: Read and write" on that one repo and nothing else
  GITHUB_VISUALS_REPO    "owner/name" of the public repo that has GitHub Pages turned on (for example vaibhav-scaler/script-visuals)
Optional: GITHUB_VISUALS_BRANCH (default main) and GITHUB_VISUALS_URL (default https://<owner>.github.io/<name>).

Publishing never slows or breaks writing a script: it runs in the background, a failure is only logged, and the card keeps working without a link."""
import base64
import hashlib
import json
import os
import re
import threading
from typing import Any, Dict, Optional

import requests

API = "https://api.github.com"
_LOCK = threading.Lock()


def config() -> Optional[Dict[str, str]]:
    """The settings, or None when publishing is not set up."""
    token, repo = (os.getenv("GITHUB_VISUALS_TOKEN") or "").strip(), (os.getenv("GITHUB_VISUALS_REPO") or "").strip().strip("/")
    if not token or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        return None
    owner, name = repo.split("/", 1)
    base = (os.getenv("GITHUB_VISUALS_URL") or f"https://{owner.lower()}.github.io/{name}").rstrip("/")
    return {"token": token, "repo": repo, "branch": (os.getenv("GITHUB_VISUALS_BRANCH") or "main").strip(), "base": base}


def _safe(part: str) -> str:
    """One folder or file name: letters, digits, dashes and underscores only, so a title with spaces, colons or slashes can never change the path."""
    return re.sub(r"[^A-Za-z0-9_-]+", "_", str(part or "")).strip("_")[:80] or "x"


def folder_for(db, script) -> str:
    """program/module/class for a script, for example Academy/Advanced_DSA/DSA_Arrays_Techniques_Live."""
    from models import Class, Module, Program, Track
    cls = db.query(Class).filter(Class.id == script.class_id).first()
    mod = db.query(Module).filter(Module.id == cls.module_id).first() if cls else None
    trk = db.query(Track).filter(Track.id == mod.track_id).first() if mod else None
    prog = db.query(Program).filter(Program.id == trk.program_id).first() if trk else None
    return "/".join(_safe(x) for x in (prog.name if prog else "Program", mod.name if mod else "Module", cls.title if cls else f"script-{script.id}"))


# On its own page an animation would sit at the top with the rest of the window empty. This puts it in the middle of the window, across and down, without changing its
# own layout: its width limit is kept, and a tall one simply grows the page.
_CENTER_CSS = "<style>html{display:flex!important;min-height:100vh!important;box-sizing:border-box!important;padding:clamp(20px,5vmin,56px)!important;align-items:center;justify-content:center}body{flex:1 1 auto;margin:0;background:transparent!important}</style>"


def centered(doc: str) -> str:
    """An animation page with the centring style added (before the closing head, or at the start when it has none)."""
    low = doc.lower()
    at = low.find("</head>")
    return doc[:at] + _CENTER_CSS + doc[at:] if at >= 0 else _CENTER_CSS + doc


def file_for(asset: Dict[str, Any]) -> Optional[tuple]:
    """(extension, bytes) for what is published: an animation as a complete page, a picture as itself. None for what is not published (a diagram, a link to
    somewhere else, an empty or cut-off animation)."""
    kind, content = asset.get("type"), asset.get("content") or ""
    if kind == "animation":
        from agents.safe_html import animation_document, animation_is_complete
        if not animation_is_complete(content):
            return None
        return "html", centered(animation_document(content)).encode("utf-8")
    if kind == "image":
        text = content.strip()
        if text.startswith("<"):
            return "svg", text.encode("utf-8")
        m = re.match(r"^data:image/(png|jpeg|jpg|webp|gif);base64,(.+)$", text, re.S)
        if m:
            return ("jpg" if m.group(1) == "jpeg" else m.group(1)), base64.b64decode(m.group(2))
    return None


def public_url(cfg: Dict[str, str], folder: str, visual_id: str, ext: str) -> str:
    return f"{cfg['base']}/{folder}/{_safe(visual_id)}.{ext}"


def _headers(cfg: Dict[str, str]) -> Dict[str, str]:
    return {"Authorization": f"Bearer {cfg['token']}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "script-visuals-publisher"}


def put_file(cfg: Dict[str, str], path: str, data: bytes) -> bool:
    """Create or update one file in the repo. True when it is there."""
    url = f"{API}/repos/{cfg['repo']}/contents/{path}"
    sha = None
    got = requests.get(url, headers=_headers(cfg), params={"ref": cfg["branch"]}, timeout=20)
    if got.status_code == 200:
        sha = (got.json() or {}).get("sha")
    elif got.status_code != 404:
        return False
    body = {"message": f"Publish {path}", "content": base64.b64encode(data).decode("ascii"), "branch": cfg["branch"]}
    if sha:
        body["sha"] = sha
    put = requests.put(url, headers=_headers(cfg), data=json.dumps(body), timeout=40)
    return put.status_code in (200, 201)


def publish_asset(asset: Dict[str, Any], folder: str) -> Optional[Dict[str, str]]:
    """Publish one approved visual into its class folder if it needs it. {"url", "hash"} when it is online (also when it already was, unchanged), else None."""
    cfg = config()
    made = file_for(asset) if cfg and asset.get("approved") else None          # a draft is not final: nothing is published until the visual is approved
    if not cfg or not made or not asset.get("id"):
        return None
    ext, data = made
    digest = hashlib.sha256(data).hexdigest()[:16]
    url = public_url(cfg, folder, asset["id"], ext)
    if asset.get("public_url") == url and asset.get("published_hash") == digest:
        return {"url": url, "hash": digest}
    try:
        if put_file(cfg, f"{folder}/{_safe(asset['id'])}.{ext}", data):
            return {"url": url, "hash": digest}
    except (requests.RequestException, ValueError) as exc:
        print(f"Publishing a visual failed ({type(exc).__name__}).")
    return None


# ---- code walkthroughs and quizzes: one self-contained page each ------------------------------------------------------------------

def _frontend_file(name: str) -> str:
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(os.path.dirname(here), "frontend", name), encoding="utf-8") as fh:
        return fh.read()


_PAGE_CSS = ("html{box-sizing:border-box}*,*:before,*:after{box-sizing:inherit}body{margin:0;background:#f1f5f9;color:#0f172a;font-family:'Plus Jakarta Sans',system-ui,-apple-system,Segoe UI,sans-serif;"
             "line-height:1.55}.wrap{max-width:900px;margin:0 auto;padding:clamp(20px,5vmin,48px)}h1{font-size:1.15rem;margin:0 0 16px}"
             "@media (prefers-color-scheme: dark){body{background:#0b1220;color:#e2e8f0}}")


def trace_page(title: str, run: Dict[str, Any]) -> Optional[str]:
    """The step-by-step code walkthrough as a page of its own, or None when the card has no walkthrough or its code did not pass."""
    from agents.safe_html import esc
    trace = run.get("trace") if isinstance(run, dict) else None
    if not isinstance(trace, dict) or run.get("status") != "passed":
        return None
    payload = {**trace, "stdout": run.get("stdout") or "", "status": run.get("status"), "error": run.get("stderr") or ""}
    js = _frontend_file("code_trace.js").replace("</script", "<\\/script")
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{esc(title)}</title>'
            f'<style>{_PAGE_CSS}</style></head><body><div class="wrap"><h1>{esc(title)}</h1><div class="code-trace" data-trace="{esc(json.dumps(payload))}"></div></div>'
            f'<script>{js}</script><script>initCodeTrace(document)</script></body></html>')


_QUIZ_CSS = (".q{background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:20px}@media (prefers-color-scheme: dark){.q{background:#111a2e;border-color:#1e293b}}"
             ".opt{display:flex;gap:12px;align-items:flex-start;width:100%;text-align:left;margin:10px 0;padding:12px 14px;border:1px solid #cbd5e1;border-radius:10px;background:transparent;"
             "color:inherit;font:inherit;cursor:pointer}.opt:hover{border-color:#2563eb}.letter{font-weight:700;min-width:1.4em}.opt.right{border-color:#16a34a;background:rgba(22,163,74,.12)}"
             ".opt.wrong{border-color:#dc2626;background:rgba(220,38,38,.1)}.why{display:none;margin-top:6px;font-size:.9rem;opacity:.9}.shown .why{display:block}"
             ".bar{display:flex;gap:10px;margin:14px 0 0}.btn{border:1px solid #2563eb;background:#2563eb;color:#fff;border-radius:8px;padding:8px 14px;font:inherit;cursor:pointer}"
             ".expl{display:none;margin-top:14px;padding:12px 14px;border-radius:10px;background:rgba(37,99,235,.1)}.shown .expl{display:block}pre{white-space:pre-wrap;overflow:auto}"
             "code{font-family:ui-monospace,Menlo,Consolas,monospace}")


def quiz_page(title: str, quiz: Dict[str, Any]) -> Optional[str]:
    """The quiz as a page of its own. Learners pick an answer and see at once if it is right; Show answer reveals every reason. Everything is escaped."""
    from agents.quiz_format import quiz_view
    from agents.safe_html import _inline, esc, format_card_text
    v = quiz_view(quiz)
    if not v or not v["options"] or not v["answer_letter"]:
        return None
    opts = "".join(
        f'<button type="button" class="opt" data-right="{1 if o["correct"] else 0}"><span class="letter">{esc(o["letter"])}</span>'
        f'<span><span>{_inline(o["text"])}</span><span class="why">{("&#10003; Correct." if o["correct"] else ("Not this one. " + _inline(o["why"]) if o["why"] else "Not this one."))}</span></span></button>'
        for o in v["options"])
    expl = f'<div class="expl"><b>Why {esc(v["answer_letter"])} is right:</b> {_inline(v["explanation"])}</div>' if v["explanation"] else ""
    script = ("document.querySelectorAll('.opt').forEach(function(b){b.addEventListener('click',function(){b.classList.add(b.dataset.right==='1'?'right':'wrong');"
              "b.querySelector('.why').style.display='block';if(b.dataset.right==='1'){document.querySelector('.q').classList.add('done')}})});"
              "document.getElementById('show').addEventListener('click',function(){document.querySelector('.q').classList.add('shown');document.querySelectorAll('.opt').forEach(function(b){"
              "if(b.dataset.right==='1')b.classList.add('right')})});")
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{esc(title)}</title>'
            f'<style>{_PAGE_CSS}{_QUIZ_CSS}</style></head><body><div class="wrap"><h1>{esc(title)}</h1><div class="q"><div class="qt">{format_card_text(v["question"])}</div>{opts}{expl}'
            f'<div class="bar"><button type="button" class="btn" id="show">Show answer</button></div></div></div><script>{script}</script></body></html>')


def publish_page(holder: Dict[str, Any], doc: Optional[str], path: str) -> Optional[Dict[str, str]]:
    """Publish one generated page to path (relative to the repo) unless it is unchanged. {"url", "hash"} when it is online, else None. holder carries the last link."""
    cfg = config()
    if not cfg or not doc:
        return None
    data = doc.encode("utf-8")
    digest = hashlib.sha256(data).hexdigest()[:16]
    url = f"{cfg['base']}/{path}"
    if holder.get("public_url") == url and holder.get("published_hash") == digest:
        return {"url": url, "hash": digest}
    try:
        if put_file(cfg, path, data):
            return {"url": url, "hash": digest}
    except (requests.RequestException, ValueError) as exc:
        print(f"Publishing a page failed ({type(exc).__name__}).")
    return None


def _publish_card(db, card, folder: str) -> int:
    """Publish what one card has that is final: its animation or picture, its code walkthrough and its quiz. The link is kept inside each one's own saved data."""
    online = 0
    jobs = (("visual_asset_json", None), ("code_run_json", "code"), ("quiz_json", "quiz"))
    for column, kind in jobs:
        raw = getattr(card, column, None)
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue
        if kind is None:
            done = publish_asset(data, folder)
        elif kind == "code":
            done = publish_page(data, trace_page(f"Card {card.card_index}: {card.title}", data), f"{folder}/card{card.card_index}-code.html")
        else:
            done = publish_page(data, quiz_page(f"Card {card.card_index}: {card.title}", data), f"{folder}/card{card.card_index}-quiz.html") if data.get("approved") else None
        if done:
            online += 1
            if data.get("public_url") != done["url"] or data.get("published_hash") != done["hash"]:
                data["public_url"], data["published_hash"] = done["url"], done["hash"]
                setattr(card, column, json.dumps(data))
                db.commit()
    return online


def publish_script(script_id: int, session_factory) -> int:
    """Publish every approved animation and picture of a script that is new or changed, into its class folder, and keep the link beside each one. Returns how many are online."""
    if not config():
        return 0
    from models import Script, ScriptCard
    online = 0
    with _LOCK:                                                              # one script at a time, so two quick requests do not write the same file together
        db = session_factory()
        try:
            script = db.query(Script).filter(Script.id == script_id).first()
            if not script:
                return 0
            folder = folder_for(db, script)
            for card in db.query(ScriptCard).filter(ScriptCard.script_id == script_id).all():
                online += _publish_card(db, card, folder)
        except Exception as exc:                                             # background work: never let it raise
            print(f"Publishing visuals failed ({type(exc).__name__}: {exc}).")
            db.rollback()
        finally:
            db.close()
    return online


def publish_in_background(script_id: int, session_factory) -> None:
    """Start publishing without making the request wait. Does nothing when publishing is not set up."""
    if not config():
        return
    threading.Thread(target=publish_script, args=(script_id, session_factory), daemon=True).start()
