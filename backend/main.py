import os
import json
import re
import uuid
import datetime
from typing import Any, Dict, List, Optional
from fastapi import FastAPI, Depends, HTTPException, Query, status, Body
from pydantic import BaseModel
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session
from sqlalchemy import select, or_, func, text

from database import Base, sync_engine, SyncSessionLocal
from models import Program, Track, Module, Class, Script, ScriptCard, ReviewAudit, MemoryLedger, VisualAsset, User, UserActivity, ScriptEvent, APIUsageLog, CardHistory, HelpFeedback
import agents.card_history  # noqa: F401  (registers the hook that saves a card's earlier words for Undo)
from schemas import (
    LoginRequest, QuizEditRequest, QuizRegenerateRequest, CodeTryRequest,
    ProgramOut, TrackOut, ModuleOut, ClassOut,
    ScriptCreateRequest, OutlineResponse, OutlineApprovalRequest, OutlineCardAddRequest,
    MultiAgentReviewResponse, ScriptDetailResponse, RequestChangesBody, SourceReviewRequest, ScriptCardOut,
    CardUpdateRequest, ChatAssistRequest, AssignmentResponse,
    ClassUpdate, ClassCreate, ModuleUpdate,
    ProgramCreate, ProgramUpdate, TrackCreate, TrackUpdate, ModuleCreate,
    UserOut, UserCreate, UserUpdate, ActivityLogCreate, ActivityBatch, UserActivityOut,
    OutlineCardAssistRequest, ScriptCardAddRequest
)
from agents.memory_engine import retrieve_context_memory, save_memory_ledger
from agents.writer import generate_outline, draft_card_batch
from agents.reviewer import run_multi_lens_reviews, run_single_lens_review
from agents.moderator import reconcile_and_repair
from agents.attributes_generator import generate_mermaid_diagram, generate_html_animation, generate_image_asset

# Create DB tables
Base.metadata.create_all(bind=sync_engine)

def _add_missing_columns(engine) -> list:
    """create_all() builds tables that do not exist but never adds a column to one that does. A database made before a column was added (a deployed PostgreSQL one, for example) then fails on
    every query that names it ("column scripts.prog_language does not exist"). Add every column the models have and the table lacks, as a nullable column (with its plain default when it has
    one), each in its own step so one failure leaves the others. Safe to run on every start: nothing is changed when nothing is missing. Returns the "table.column" names it added."""
    from sqlalchemy import inspect, text
    added = []
    try:
        insp = inspect(engine)
    except Exception as e:
        print(f"Column check skipped: {e}")
        return added
    sqlite = engine.dialect.name == "sqlite"
    q = engine.dialect.identifier_preparer.quote
    for table in Base.metadata.sorted_tables:
        try:
            if not insp.has_table(table.name):
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
        except Exception as e:
            print(f"Column check skipped for {table.name}: {e}")
            continue
        for col in table.columns:
            if col.name in have:
                continue
            ddl = f"ALTER TABLE {q(table.name)} ADD COLUMN {q(col.name)} {col.type.compile(engine.dialect)}"
            d = getattr(col.default, "arg", None) if col.default is not None and getattr(col.default, "is_scalar", False) else None
            if isinstance(d, bool):
                ddl += " DEFAULT " + (("1" if d else "0") if sqlite else ("TRUE" if d else "FALSE"))
            elif isinstance(d, (int, float)):
                ddl += f" DEFAULT {d}"
            elif isinstance(d, str):
                ddl += " DEFAULT '" + d.replace("'", "''") + "'"
            try:
                with engine.begin() as conn:
                    conn.execute(text(ddl))
                added.append(f"{table.name}.{col.name}")
            except Exception as e:
                print(f"Could not add {table.name}.{col.name}: {str(e)[:160]}")
    if added:
        print("Added missing database columns: " + ", ".join(added))
    return added


_add_missing_columns(sync_engine)

# Lightweight migration for FR-3/4/6 module columns
def _migrate_module_columns():
    from sqlalchemy import text, inspect
    from database import is_sqlite
    if not is_sqlite:
        return  # On fresh PostgreSQL/Supabase create_all() already builds the full schema accurately
    with sync_engine.begin() as conn:
        existing = {row[1] for row in conn.execute(text("PRAGMA table_info(modules)"))}
        for col, ddl in [
            ("plan_source", "ALTER TABLE modules ADD COLUMN plan_source VARCHAR(20) DEFAULT 'manual'"),
            ("plan_status", "ALTER TABLE modules ADD COLUMN plan_status VARCHAR(20) DEFAULT 'Locked'"),
            ("owner_name", "ALTER TABLE modules ADD COLUMN owner_name VARCHAR(255)"),
            ("segment", "ALTER TABLE modules ADD COLUMN segment VARCHAR(100)"),
            ("duration_months", "ALTER TABLE modules ADD COLUMN duration_months FLOAT"),
            ("kickoff_at", "ALTER TABLE modules ADD COLUMN kickoff_at DATETIME"),
        ]:
            if col not in existing:
                conn.execute(text(ddl))
        for table, col, ddl in [
            ("classes", "content_change_description", "ALTER TABLE classes ADD COLUMN content_change_description TEXT"),
            ("programs", "tat_target_days", "ALTER TABLE programs ADD COLUMN tat_target_days INTEGER"),
            ("classes", "reference_script", "ALTER TABLE classes ADD COLUMN reference_script TEXT"),
            ("classes", "reference_script_name", "ALTER TABLE classes ADD COLUMN reference_script_name VARCHAR(255)"),
        ]:
            cols = {row[1] for row in conn.execute(text(f"PRAGMA table_info({table})"))}
            if col not in cols:
                conn.execute(text(ddl))
        track_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(tracks)"))}
        if "mapped" not in track_cols:
            conn.execute(text("ALTER TABLE tracks ADD COLUMN mapped BOOLEAN DEFAULT 0"))
        script_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(scripts)"))}
        if "share_expires_at" not in script_cols:
            conn.execute(text("ALTER TABLE scripts ADD COLUMN share_expires_at DATETIME"))
        ledger_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(memory_ledgers)"))}
        if ledger_cols and "summary_json" not in ledger_cols:
            conn.execute(text("ALTER TABLE memory_ledgers ADD COLUMN summary_json TEXT"))
        if "learning_outcomes" not in script_cols:
            conn.execute(text("ALTER TABLE scripts ADD COLUMN learning_outcomes TEXT"))
        if "setup_json" not in script_cols:
            conn.execute(text("ALTER TABLE scripts ADD COLUMN setup_json TEXT"))
        if "share_revoked_at" not in script_cols:
            conn.execute(text("ALTER TABLE scripts ADD COLUMN share_revoked_at DATETIME"))
        for col, ddl in (("prog_language", "VARCHAR(40)"), ("quiz_types", "TEXT"), ("quiz_placement", "VARCHAR(10)"), ("running_example", "TEXT"), ("explain_style", "VARCHAR(20)")):
            if col not in script_cols:
                conn.execute(text(f"ALTER TABLE scripts ADD COLUMN {col} {ddl}"))
        for col, ddl in (("revision_note", "TEXT"), ("revision_by", "VARCHAR(255)"), ("revision_at", "DATETIME"), ("regenerate_pending", "BOOLEAN DEFAULT 0"),
                          ("review_lenses", "TEXT"), ("review_json", "TEXT"), ("review_at", "DATETIME"), ("review_passed", "BOOLEAN"), ("review_score", "FLOAT")):
            if col not in script_cols:
                conn.execute(text(f"ALTER TABLE scripts ADD COLUMN {col} {ddl}"))
        usage_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(api_usage_logs)"))}
        if usage_cols:
            if "cost_source" not in usage_cols:
                conn.execute(text("ALTER TABLE api_usage_logs ADD COLUMN cost_source VARCHAR(20) DEFAULT 'table'"))
            if "error_message" not in usage_cols:
                conn.execute(text("ALTER TABLE api_usage_logs ADD COLUMN error_message VARCHAR(300)"))
        card_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(script_cards)"))}
        if "sources_json" not in card_cols:
            conn.execute(text("ALTER TABLE script_cards ADD COLUMN sources_json TEXT"))
        if "code_run_json" not in card_cols:
            conn.execute(text("ALTER TABLE script_cards ADD COLUMN code_run_json TEXT"))
        if "learner_faqs" not in card_cols:
            conn.execute(text("ALTER TABLE script_cards ADD COLUMN learner_faqs TEXT"))
        class_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(classes)"))}
        if "junction_number" not in class_cols:
            conn.execute(text("ALTER TABLE classes ADD COLUMN junction_number INTEGER"))
        user_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(users)"))}
        for col, ddl in (("status", "VARCHAR(20) NOT NULL DEFAULT 'active'"), ("requested_role", "VARCHAR(50)"), ("requested_program_ids", "TEXT"),
                         ("requested_at", "DATETIME"), ("decided_by", "VARCHAR(255)"), ("decided_at", "DATETIME"), ("reject_reason", "VARCHAR(300)")):
            if col not in user_cols:
                conn.execute(text(f"ALTER TABLE users ADD COLUMN {col} {ddl}"))      # everyone already in the system stays active

_migrate_module_columns()

# Automatically seed programs, modules, classes, and users if database is empty/new
def _ensure_initial_curriculum_seeded():
    try:
        from seed_curriculum import seed_database
        seed_database()
    except Exception as e:
        print(f"Warning: automatic curriculum seed encountered: {e}")
    try:
        from seed_curriculum import ensure_cybersecurity_program
        ensure_cybersecurity_program()
    except Exception as e:
        print(f"Warning: Cyber Security program was not added: {e}")

_ensure_initial_curriculum_seeded()


def _heal_class_memories():
    """A saved record of what an approved class taught can be empty (approved before records were written). Rebuild each such record from the approved script, so the next class is
    never told that nothing is known. Safe to run on every start: records that already have content are left alone."""
    try:
        from agents.class_memory import heal_memory_ledgers
        db = SyncSessionLocal()
        try:
            n = heal_memory_ledgers(db)
            if n:
                print(f"Rebuilt {n} empty class memory record(s) from approved scripts.")
        finally:
            db.close()
    except Exception as e:
        print(f"Warning: class memory repair skipped: {e}")


_heal_class_memories()

from fastapi.responses import JSONResponse
from agents.llm import LLMUnavailable, bind_usage_script, call_llm_chat, call_llm_json, llm_configured
_check_llm_json = call_llm_json            # the small "did the rewrite do what was asked" request; a name of its own so the chat tests that replace call_llm_json do not see it

app = FastAPI(
    title="Scaler AI Lecture Script Generator API",
    description="Multi-agent authoring, memory ledger, and quality audit engine for Scaler masterclass scripts.",
    version="1.0.0"
)

def _ai_failure_kind(message: str) -> str:
    """What sort of AI failure this is, so the page can say the right thing: busy (a rate limit, an overload or a timeout: worth retrying), budget, setup (key or credit) or failed."""
    low = (message or "").lower()
    if "spending limit" in low or "budget" in low:
        return "ai_budget"
    if "api key" in low or "no credit" in low or "add credit" in low or "not configured" in low or "not set" in low:
        return "ai_setup"
    if any(k in low for k in ("busy", "rate limit", "lot of requests", "timed out", "timeout", "overloaded", "try again shortly", "try again in a minute")):
        return "ai_busy"
    return "ai_failed"


@app.exception_handler(LLMUnavailable)
async def llm_unavailable_handler(request, exc):
    kind = _ai_failure_kind(str(exc))
    headers = {"Retry-After": "30"} if kind == "ai_busy" else None
    return JSONResponse(status_code=503, content={"detail": str(exc), "code": kind}, headers=headers)


@app.exception_handler(Exception)
async def unexpected_error_handler(request, exc):
    """Anything a route did not handle: the screen gets a clear message with a reference instead of a bare "Internal Server Error", and the full error goes to the log under
    that reference so it can be found."""
    import traceback
    ref = uuid.uuid4().hex[:8]
    print(f"[error {ref}] {request.method} {request.url.path}: {type(exc).__name__}: {str(exc)[:300]}")
    traceback.print_exception(type(exc), exc, exc.__traceback__)
    return JSONResponse(status_code=500, content={"detail": f"Something went wrong on the server, and it was logged (reference {ref}). Try again. If it keeps happening, send this reference.",
                                                  "reference": ref})

# Compress what the server sends (the curriculum tree is 1.8 MB of JSON and app.js is 535 KB; compressed they are about a tenth of that over the network).
from starlette.middleware.gzip import GZipMiddleware
app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=5)

# CORS configuration. CORS_ORIGINS (comma separated) limits which websites may call the API; the page is served from the same address, so it is not needed for it
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()] or ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Static files for visual assets
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
os.makedirs(STATIC_DIR, exist_ok=True)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
from agents.image_gen import GENERATED_DIR as _GENERATED_DIR
os.makedirs(_GENERATED_DIR, exist_ok=True)
app.mount("/generated", StaticFiles(directory=_GENERATED_DIR), name="generated")     # pictures made by the image model

def get_db():
    db = SyncSessionLocal()
    try:
        yield db
    finally:
        db.close()

# ==============================================================================
# 1. CURRICULUM & CASCADING SELECTION ENDPOINTS
# ==============================================================================

def _app_version() -> str:
    """The deployed build: Render's commit when it is there, otherwise the local git commit, otherwise blank."""
    sha = (os.getenv("RENDER_GIT_COMMIT") or os.getenv("SOURCE_VERSION") or os.getenv("GIT_COMMIT") or "").strip()
    if not sha:
        try:
            import subprocess
            sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=os.path.dirname(os.path.abspath(__file__)), capture_output=True, text=True, timeout=2).stdout.strip()
        except Exception:
            sha = ""
    return sha[:7]

@app.get("/api/health")
def health_check():
    """Up/down for the sign-in page and for Render. The database is asked a trivial question, so a lost connection shows as "degraded" instead of "ok"."""
    database = "ok"
    try:
        db = SyncSessionLocal()
        try:
            db.execute(text("SELECT 1"))
        finally:
            db.close()
    except Exception:
        database = "down"
    return {"status": "ok" if database == "ok" else "degraded", "database": database, "service": "Scaler Script Generator API", "version": "1.0.0", "build": _app_version()}

# ---- the bell in the header: what happened to this person's scripts

@app.get("/api/notifications")
def my_notifications(actor_id: Optional[int] = None, db: Session = Depends(get_db)):
    """What the signed-in person should hear about: an author is told when a script is approved or sent back with changes, and a Module Owner when a
    script is waiting for their review. Worked out from the scripts themselves, so nothing extra is stored. The page remembers what was already read."""
    import datetime as _dt
    actor = _require_actor(db, actor_id)
    since = _dt.datetime.utcnow() - _dt.timedelta(days=60)
    items = []

    def where(s):
        c = s.class_entity
        prog = c.module.track.program.name if c and c.module and c.module.track and c.module.track.program else ""
        return (s.custom_class_title or (c.title if c else "") or f"Script {s.id}"), prog

    def add(kind, s, at, text, by=""):
        title, prog = where(s)
        items.append({"id": f"{kind}-{s.id}-{int(at.timestamp())}", "kind": kind, "script_id": s.id, "title": title, "program": prog,
                      "text": text, "by": by, "at": at.isoformat() + "Z"})

    if actor.role == "sme":
        for s in db.query(Script).filter(Script.user_id == actor.id).all():
            if s.status == "GTG" and s.approved_at and s.approved_at >= since:
                add("approved", s, s.approved_at, f"Approved{(' by ' + s.approved_by_name) if s.approved_by_name else ''}.", by=re.sub(r"\s*\((?:SME|MO|PM|Admin)\)\s*$", "", s.approved_by_name or "", flags=re.I).strip())
            if (s.revision_note or "").strip() and s.status != "GTG":
                at = s.revision_at or s.updated_at or _dt.datetime.utcnow()
                if at >= since:
                    note = " ".join(s.revision_note.split())
                    short = f"{note[:140]}{'…' if len(note) > 140 else ''}"
                    by = (s.revision_by or "").strip()
                    asked = bool(by) and not by.lower().startswith("approval")
                    add("changes", s, at, f"{by} asked for changes: {short}" if asked else short, by=re.sub(r"\s*\((?:SME|MO|PM|Admin)\)\s*$", "", by, flags=re.I).strip() if asked else "")       # a person asked, or the tool itself withdrew the approval
    elif actor.role == "mo":
        prog_ids = [p.id for p in actor.programs]
        if prog_ids:
            waiting = db.query(Script).join(Class, Script.class_id == Class.id).join(Module, Class.module_id == Module.id).join(Track, Module.track_id == Track.id) \
                .filter(Track.program_id.in_(prog_ids), Script.status == "MO Approval").all()
            sent = {sid: at for sid, at in db.query(ScriptEvent.script_id, func.max(ScriptEvent.created_at))
                    .filter(ScriptEvent.script_id.in_([s.id for s in waiting] or [0]), ScriptEvent.event_type == "Submitted for MO Review").group_by(ScriptEvent.script_id).all()}
            for s in waiting:
                at = sent.get(s.id) or s.updated_at or _dt.datetime.utcnow()
                add("review", s, at, f"{s.sme_name + ' sent' if s.sme_name else 'Sent'} this script for your review.", by=s.sme_name or "")
    items.sort(key=lambda i: i["at"], reverse=True)
    return {"items": items[:30]}

# ---- AI providers: what is configured, and a one-call check that each key works (Administrators only)

@app.get("/api/system/ai-status")
def ai_status(actor_id: Optional[int] = None, db: Session = Depends(get_db)):
    """Which provider does which job, its model, and whether its key is set. Never returns a key."""
    _require_admin(db, actor_id, "view the AI settings")
    from agents.llm import provider_status
    return {
        **provider_status(),
        "execution_mode": os.getenv("EXECUTION_MODE", "hybrid"),
        "how_to_switch_on": "Add OPENROUTER_API_KEY (recommended for Sonnet) or ANTHROPIC_API_KEY to backend/.env and restart.",
    }


@app.get("/api/llm/usage")
def get_llm_usage(actor_id: Optional[int] = None, days: int = 0, db: Session = Depends(get_db)):
    """Token use, time and cost of the model calls, by script, agent and model. days=0 is all time, otherwise the last N days. Administrators only: it is the tool's spending.
    Every call is counted exactly once: calls that belong to no script are shown on their own 'not linked' row, so the rows add up
    to the totals."""
    _require_admin(db, actor_id, "view the AI usage and cost")
    import datetime as _dt
    from sqlalchemy import case, func
    from models import APIUsageLog
    from agents.llm import budget_status, price_list

    days = max(0, min(int(days or 0), 3650))
    since = _dt.datetime.utcnow() - _dt.timedelta(days=days) if days else None

    def scoped(query):
        return query.filter(APIUsageLog.created_at >= since) if since else query

    failed = APIUsageLog.status != "success"
    t = scoped(db.query(
        func.count(APIUsageLog.id), func.coalesce(func.sum(APIUsageLog.prompt_tokens), 0),
        func.coalesce(func.sum(APIUsageLog.completion_tokens), 0), func.coalesce(func.sum(APIUsageLog.total_tokens), 0),
        func.coalesce(func.sum(APIUsageLog.estimated_cost_usd), 0.0), func.coalesce(func.avg(case((failed, None), else_=APIUsageLog.latency_seconds)), 0.0),
        func.coalesce(func.sum(case((failed, 1), else_=0)), 0),
        func.coalesce(func.sum(case(((APIUsageLog.cost_source == "unknown") & ~failed, 1), else_=0)), 0),
    )).one()
    total_calls, total_prompt, total_completion, total_tokens, total_cost, avg_latency, error_calls, unknown_price_calls = t

    def agg(*group_cols):
        return scoped(db.query(
            *group_cols, func.count(APIUsageLog.id).label("calls"),
            func.coalesce(func.sum(APIUsageLog.prompt_tokens), 0).label("prompt_tokens"),
            func.coalesce(func.sum(APIUsageLog.completion_tokens), 0).label("completion_tokens"),
            func.coalesce(func.sum(APIUsageLog.total_tokens), 0).label("total_tokens"),
            func.coalesce(func.sum(APIUsageLog.estimated_cost_usd), 0.0).label("cost_usd"),
            func.coalesce(func.sum(case((failed, 1), else_=0)), 0).label("errors"),
        )).group_by(*group_cols)

    def row_out(row, **extra):
        return {**extra, "calls": row.calls, "prompt_tokens": int(row.prompt_tokens), "completion_tokens": int(row.completion_tokens),
                "total_tokens": int(row.total_tokens), "cost_usd": round(float(row.cost_usd), 5), "errors": int(row.errors)}

    by_agent = [row_out(r, agent=r.agent or "general") for r in agg(APIUsageLog.agent).all()]
    by_agent.sort(key=lambda r: r["cost_usd"], reverse=True)

    by_model_rows = agg(APIUsageLog.provider, APIUsageLog.model, APIUsageLog.cost_source).all()
    by_model = [row_out(r, provider=r.provider, model=r.model, cost_source=r.cost_source or "table") for r in by_model_rows]
    by_model.sort(key=lambda r: r["cost_usd"], reverse=True)

    # per script, with what each agent did for it
    script_rows = agg(APIUsageLog.script_id).filter(APIUsageLog.script_id.isnot(None)).all()
    touch_rows = agg(APIUsageLog.script_id, APIUsageLog.agent).filter(APIUsageLog.script_id.isnot(None)).all()
    touchpoints: Dict[int, List[Dict[str, Any]]] = {}
    for r in touch_rows:
        touchpoints.setdefault(r.script_id, []).append(row_out(r, agent=r.agent or "general"))
    scripts = {sc.id: sc for sc in db.query(Script).filter(Script.id.in_([r.script_id for r in script_rows])).all()} if script_rows else {}
    by_script = []
    for r in script_rows:
        sc = scripts.get(r.script_id)
        title = (sc.class_entity.title if sc is not None and sc.class_entity is not None else f"Script #{r.script_id} (deleted)")
        by_script.append(row_out(r, script_id=r.script_id, title=title, status=(sc.status if sc is not None else "Deleted"),
                                 agent_touchpoints=sorted(touchpoints.get(r.script_id, []), key=lambda x: -x["cost_usd"])))
    by_script.sort(key=lambda r: r["cost_usd"], reverse=True)
    attributed_calls = sum(r["calls"] for r in by_script)
    attributed_cost = sum(r["cost_usd"] for r in by_script)
    unlinked = agg(APIUsageLog.script_id).filter(APIUsageLog.script_id.is_(None)).first()
    if unlinked is not None and unlinked.calls:
        by_script.append(row_out(unlinked, script_id=None, title="Not linked to a script (setup checks, syllabus import, anything outside a script)",
                                 status="-", agent_touchpoints=[]))

    recent_rows = scoped(db.query(APIUsageLog)).order_by(APIUsageLog.id.desc()).limit(25).all()
    recent = [{
        "id": l.id, "script_id": l.script_id, "provider": l.provider, "model": l.model, "agent": l.agent,
        "prompt_tokens": l.prompt_tokens, "completion_tokens": l.completion_tokens, "total_tokens": l.total_tokens,
        "estimated_cost_usd": round(l.estimated_cost_usd or 0.0, 6), "cost_source": l.cost_source or "table",
        "latency_seconds": round(l.latency_seconds or 0.0, 2), "status": l.status, "error_message": l.error_message,
        "created_at": l.created_at.isoformat() if l.created_at else None,
    } for l in recent_rows]

    # the prices behind the numbers: only for models that actually appear
    prices = price_list()
    pricing = []
    for m in by_model:
        known = prices.get(m["model"])
        pricing.append({"model": m["model"], "provider": m["provider"], "calls": m["calls"], "source": m["cost_source"],
                        "input_per_million": known[0] if known else None, "output_per_million": known[1] if known else None})

    return {
        "summary": {
            "days": days, "since": since.isoformat() if since else None,
            "total_scripts_in_system": db.query(Script).count(), "total_scripts_measured": len(scripts),
            "total_calls": total_calls, "total_prompt_tokens": int(total_prompt), "total_completion_tokens": int(total_completion),
            "total_tokens": int(total_tokens), "total_cost_usd": round(float(total_cost), 4), "avg_latency_seconds": round(float(avg_latency), 2),
            "error_calls": int(error_calls), "error_rate": round(error_calls / total_calls, 3) if total_calls else 0.0,
            "unknown_price_calls": int(unknown_price_calls),
            "budget": budget_status(),
            "unlinked_calls": total_calls - attributed_calls, "unlinked_cost_usd": round(float(total_cost) - attributed_cost, 5),
        },
        "pricing": pricing,
        "by_script": by_script,
        "by_agent": by_agent,
        "by_model": by_model,
        "recent_logs": recent,
    }


_KEY_INFO_CACHE: Dict[str, Any] = {"at": 0.0, "data": None}


def _openrouter_key_info() -> Dict[str, Any]:
    """What the OpenRouter key allows: its spending limit and the models it can use. Asked at most once every 10 minutes and never
    allowed to break the page: if OpenRouter cannot be reached, the reason is returned instead."""
    import time as _time
    import requests as _requests
    from agents.llm import get_openrouter_api_key
    if _KEY_INFO_CACHE["data"] is not None and _time.time() - _KEY_INFO_CACHE["at"] < 600:
        return _KEY_INFO_CACHE["data"]
    key = get_openrouter_api_key()
    if not key:
        return {"available": False, "reason": "OPENROUTER_API_KEY is not set in backend/.env.", "models": []}
    headers = {"Authorization": f"Bearer {key}"}
    try:
        info = _requests.get("https://openrouter.ai/api/v1/key", headers=headers, timeout=10).json().get("data") or {}
        listed = _requests.get("https://openrouter.ai/api/v1/models/user", headers=headers, timeout=15).json().get("data") or []
    except Exception as e:           # a timeout, no network, or an answer that is not JSON
        return {"available": False, "reason": f"OpenRouter could not be reached ({type(e).__name__}).", "models": []}
    models = []
    for m in listed:
        price, top = m.get("pricing") or {}, m.get("top_provider") or {}
        try:
            models.append({"id": m.get("id"), "name": m.get("name") or m.get("id"), "context": m.get("context_length"),
                           "max_output": top.get("max_completion_tokens"),
                           "input_per_million": round(float(price.get("prompt", 0)) * 1e6, 2),
                           "output_per_million": round(float(price.get("completion", 0)) * 1e6, 2)})
        except (TypeError, ValueError):
            models.append({"id": m.get("id"), "name": m.get("name") or m.get("id"), "context": m.get("context_length"),
                           "max_output": top.get("max_completion_tokens"), "input_per_million": None, "output_per_million": None})
    data = {"available": True, "limit_usd": info.get("limit"), "remaining_usd": info.get("limit_remaining"),
            "spent_usd": info.get("usage"), "expires_at": info.get("expires_at"), "models": models}
    _KEY_INFO_CACHE.update({"at": _time.time(), "data": data})
    return data


def _env_model_override(agent: str) -> bool:
    try:
        overrides = json.loads(os.getenv("OPENROUTER_AGENT_MODELS") or "{}")
    except ValueError:
        return False
    return isinstance(overrides, dict) and any(k == agent or (k.endswith("*") and agent.startswith(k[:-1])) for k in overrides)


@app.get("/api/llm/stats")
def get_llm_stats(days: int = 0, actor_id: Optional[int] = None, db: Session = Depends(get_db)):
    """The statistics page: which models the key can use, which model each agent uses, and what each agent and each stage costs.
    Agents that have not run yet are listed too (with zero calls), so the page shows every agent the tool has."""
    _require_admin(db, actor_id, "view the AI usage and cost")
    import datetime as _dt
    from sqlalchemy import case, func
    from models import APIUsageLog
    from agents.llm import openrouter_model, budget_status, reasoning_effort_setting
    from agents.registry import AGENTS, GROUP_ORDER, GROUP_DESCRIPTION, entry_for

    days = max(0, min(int(days or 0), 3650))
    since = _dt.datetime.utcnow() - _dt.timedelta(days=days) if days else None
    failed = APIUsageLog.status != "success"
    q = db.query(APIUsageLog.agent, APIUsageLog.script_id, func.count(APIUsageLog.id), func.coalesce(func.sum(case((failed, 0), else_=1)), 0),
                 func.coalesce(func.sum(APIUsageLog.prompt_tokens), 0), func.coalesce(func.sum(APIUsageLog.completion_tokens), 0),
                 func.coalesce(func.sum(APIUsageLog.estimated_cost_usd), 0.0), func.max(APIUsageLog.created_at))
    if since:
        q = q.filter(APIUsageLog.created_at >= since)
    rows = q.group_by(APIUsageLog.agent, APIUsageLog.script_id).all()

    seen: Dict[str, Dict[str, Any]] = {}
    per_script: Dict[Any, Dict[str, float]] = {}
    for agent, script_id, calls, ok, p_tok, c_tok, cost, last in rows:
        agent = agent or "general"
        a = seen.setdefault(agent, {"calls": 0, "ok": 0, "prompt": 0, "completion": 0, "cost": 0.0, "last": None})
        a["calls"] += calls
        a["ok"] += int(ok)
        a["prompt"] += int(p_tok)
        a["completion"] += int(c_tok)
        a["cost"] += float(cost)
        stamps = [x for x in (a["last"], last) if x]
        a["last"] = max(stamps) if stamps else None
        if script_id is not None:
            entry = entry_for(agent)
            group = entry["group"] if entry else "Other"
            per_script.setdefault(script_id, {})
            per_script[script_id][group] = per_script[script_id].get(group, 0.0) + float(cost)
    total_cost = sum(a["cost"] for a in seen.values())

    def out_row(name: str, entry: Optional[Dict[str, str]]) -> Dict[str, Any]:
        a = seen.get(name) or {"calls": 0, "ok": 0, "prompt": 0, "completion": 0, "cost": 0.0, "last": None}
        ok = a["ok"]
        return {"agent": name, "group": entry["group"] if entry else "Other", "role": entry["role"] if entry else "Not in the agent list (agents/registry.py)",
                "where": entry["where"] if entry else "", "max_tokens": entry["max_tokens"] if entry else "",
                "why": entry.get("why", "") if entry else "", "model_source": "set in backend/.env" if _env_model_override(name) else ("set in agents/registry.py" if entry and entry.get("model") else "default"),
                "model": openrouter_model(name), "calls": a["calls"], "errors": a["calls"] - ok,
                "avg_prompt_tokens": round(a["prompt"] / ok) if ok else 0, "avg_completion_tokens": round(a["completion"] / ok) if ok else 0,
                "avg_cost_per_call": round(a["cost"] / ok, 5) if ok else 0.0, "total_cost": round(a["cost"], 4),
                "share_percent": round(100 * a["cost"] / total_cost, 1) if total_cost else 0.0,
                "last_used": a["last"].isoformat() if a["last"] else None}

    agents_out: List[Dict[str, Any]] = []
    for e in AGENTS:
        if e.get("prefix"):                                  # the reviewer lenses: one row per lens that has run
            lenses = sorted(n for n in seen if n.startswith("reviewer_") and n != "reviewer_verify")
            agents_out += [out_row(n, e) for n in lenses] or [out_row("reviewer_<lens>", e)]
        else:
            agents_out.append(out_row(e["agent"], e))
    listed = {r["agent"] for r in agents_out}
    agents_out += [out_row(n, entry_for(n)) for n in sorted(seen) if n not in listed]
    order = {g: i for i, g in enumerate(GROUP_ORDER + ["Other"])}
    agents_out.sort(key=lambda r: (order.get(r["group"], 99), -r["total_cost"]))

    groups = []
    for g in GROUP_ORDER + ["Other"]:
        members = [r for r in agents_out if r["group"] == g]
        if members:
            gc = sum(r["total_cost"] for r in members)
            groups.append({"group": g, "description": GROUP_DESCRIPTION.get(g, ""), "agents": len(members), "calls": sum(r["calls"] for r in members),
                           "cost": round(gc, 4), "share_percent": round(100 * gc / total_cost, 1) if total_cost else 0.0})

    key = _openrouter_key_info()
    model_use: Dict[str, List[str]] = {}
    for r in agents_out:
        model_use.setdefault(r["model"], []).append(r["agent"])
    default_model = openrouter_model()
    models_out = [{**m, "default": m["id"] == default_model, "agents": model_use.get(m["id"], [])} for m in key.get("models", [])]
    known_ids = {m["id"] for m in models_out}
    models_out += [{"id": mid, "name": mid, "context": None, "max_output": None, "input_per_million": None, "output_per_million": None,
                    "default": mid == default_model, "agents": users, "not_listed": True} for mid, users in model_use.items() if mid not in known_ids]

    script_ids = list(per_script)
    titles = {}
    if script_ids:
        for sc in db.query(Script).filter(Script.id.in_(script_ids)).all():
            titles[sc.id] = sc.class_entity.title if sc.class_entity is not None else f"Script #{sc.id}"
    scripts_out = [{"script_id": sid, "title": titles.get(sid, f"Script #{sid} (deleted)"), "total": round(sum(parts.values()), 4),
                    "by_group": {g: round(v, 4) for g, v in parts.items()}} for sid, parts in per_script.items()]
    scripts_out.sort(key=lambda r: -r["total"])

    return {
        "days": days, "default_model": default_model, "reasoning_effort": reasoning_effort_setting(),
        "key": {k: v for k, v in key.items() if k != "models"}, "budget": budget_status(),
        "total_cost": round(total_cost, 4), "total_calls": sum(a["calls"] for a in seen.values()),
        "models": models_out, "groups": groups, "agents": agents_out, "scripts": scripts_out[:12],
        "agent_models_setting": os.getenv("OPENROUTER_AGENT_MODELS") or "",
    }


@app.post("/api/system/ai-test")
def ai_test(actor_id: Optional[int] = None, image: bool = False, db: Session = Depends(get_db)):
    """Sends one tiny request to Claude and to Gemini (and makes one small picture when image=true). Use it right after
    adding a key. Reports what answered and how long it took, or why it could not."""
    import time as _time
    _require_admin(db, actor_id, "run the AI check")
    from agents.llm import LLMUnavailable as _Down, call_llm_chat, claude_model, gemini_text_model

    def ping(provider: str, model: str):
        started = _time.time()
        try:
            reply = call_llm_chat(messages=[{"role": "user", "content": "Reply with exactly the word OK."}],
                                  max_tokens=50, temperature=0, provider=provider, agent="ai_test")
            return {"ok": True, "model": model, "seconds": round(_time.time() - started, 1), "reply": reply[:40]}
        except _Down as e:
            return {"ok": False, "model": model, "problem": str(e)}

    result = {"script_and_animation": ping("anthropic", claude_model()), "mermaid_flows": ping("gemini", gemini_text_model()), "images": None}
    if image:
        from agents.image_gen import ImageUnavailable, build_image_prompt, generate_image, image_configured, image_model
        started = _time.time()
        if not image_configured():
            result["images"] = {"ok": False, "model": image_model(), "problem": "GEMINI_API_KEY is not configured."}
        else:
            try:
                data, mime = generate_image(build_image_prompt({"intent": "a simple three-box flow: Question, Query, Answer", "nodes": ["Question", "Query", "Answer"]}))
                result["images"] = {"ok": True, "model": image_model(), "bytes": len(data), "mime": mime, "seconds": round(_time.time() - started, 1)}
            except ImageUnavailable as e:
                result["images"] = {"ok": False, "model": image_model(), "problem": str(e)}
    return result


# ==============================================================================
# DASHBOARD METRICS & SCRIPTS QUEUE ENDPOINTS (PRD USERS & ROLES)
# ==============================================================================

@app.get("/api/metrics/tat")
def script_turnaround(user_id: Optional[int] = None, db: Session = Depends(get_db)):
    """Script TAT and author effort per program (PRD Success metrics). Administrators and Program Managers see every program, a Module Owner their own."""
    import tat
    actor = _require_actor(db, user_id)
    if actor.role not in ("admin", "pm", "mo"):
        raise HTTPException(status_code=403, detail="Turnaround figures are for Administrators, Program Managers and Module Owners.")
    ids = [p.id for p in actor.programs] if actor.role == "mo" else None
    return tat.compute(db, ids)


@app.get("/api/dashboard/stats")
def get_dashboard_stats(db: Session = Depends(get_db)):
    """Returns high-level curriculum and script progress metrics for PM/Admin/MO dashboards."""
    total_progs = db.query(Program).count()
    total_tracks = db.query(Track).count()
    total_mods = db.query(Module).filter(or_(Module.module_type.is_(None), Module.module_type != "Archived")).count()
    total_classes = (
        db.query(Class).join(Module, Module.id == Class.module_id)
        .filter(or_(Class.class_type.is_(None), Class.class_type != "Archived"),
                or_(Module.module_type.is_(None), Module.module_type != "Archived"))
        .count()
    )
    total_scripts = db.query(Script).count()
    gtg_scripts = db.query(Script).filter(Script.status == "GTG").count()
    wip_scripts = db.query(Script).filter(Script.status.in_(["Script WIP", "SME Review", "Not Started"])).count()
    
    return {
        "total_programs": total_progs,
        "total_tracks": total_tracks,
        "total_modules": total_mods,
        "total_classes": total_classes,
        "total_scripts": total_scripts,
        "gtg_scripts": gtg_scripts,
        "wip_scripts": wip_scripts,
        "gtg_completion_pct": round((gtg_scripts / max(1, total_classes)) * 100, 2)
    }

# ==============================================================================
# USER AND ROLE ACCESS MANAGEMENT (PRD USERS & ROLES)
# ==============================================================================

@app.get("/api/users", response_model=List[UserOut])
def list_users(role: Optional[str] = None, actor_id: Optional[int] = None, db: Session = Depends(get_db)):
    """Lists registered users with their programs and tracks. Admin only: it exposes every email address."""
    _require_admin(db, actor_id, "view the user directory")
    query = db.query(User)
    if role:
        query = query.filter(User.role == role)
    return [_user_out(u) for u in query.order_by(User.id).all()]

@app.post("/api/auth/login", response_model=UserOut)
def login_by_email(payload: LoginRequest, db: Session = Depends(get_db)):
    """Looks up one account by company email, so the browser never has to download the user directory."""
    import auth
    if auth.enforced():
        raise HTTPException(status_code=403, detail="Sign in with your Google account.")
    email = (payload.email or "").strip().lower()
    u = db.query(User).filter(func.lower(User.email) == email).first() if email else None
    if not u and email:
        try:
            from seed_curriculum import seed_default_users
            seed_default_users(db)
            u = db.query(User).filter(func.lower(User.email) == email).first()
        except Exception:
            pass
    if not u:
        raise HTTPException(status_code=404, detail="No account found for that email.")
    return _user_out(u)

@app.get("/api/users/{user_id}", response_model=UserOut)
def get_user(user_id: int, actor_id: Optional[int] = None, db: Session = Depends(get_db)):
    """Returns one user. A user can read their own profile; Admins can read anyone's."""
    actor = _require_actor(db, actor_id)
    if actor.id != user_id and actor.role != "admin":
        raise HTTPException(status_code=403, detail="You can only view your own profile.")
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise HTTPException(status_code=404, detail="User not found")
    return _user_out(u)

@app.post("/api/users", response_model=UserOut)
def create_user(payload: UserCreate, actor_id: Optional[int] = None, db: Session = Depends(get_db)):
    """Creates a new user with role and joined programs. Admin only."""
    _require_admin(db, actor_id, "manage users")
    existing = db.query(User).filter(User.email == payload.email).first()
    if existing:
        raise HTTPException(status_code=400, detail="User with this email already exists")
    if payload.role not in ("sme", "mo", "pm", "admin"):
        raise HTTPException(status_code=400, detail="Role must be sme, mo, pm or admin.")
    user = User(
        name=payload.name,
        email=payload.email,
        role=payload.role
    )
    _apply_memberships(db, user, payload.program_ids, payload.track_ids)
    db.add(user)
    db.commit()
    db.refresh(user)
    log_activity(db, user_name="Admin", user_role="admin", action_type="User Created", description=f"Enrolled new user '{user.name}' ({user.role.upper()}) with {len(user.programs)} programs and {len(user.tracks)} tracks")
    return _user_out(user)

@app.put("/api/users/{user_id}", response_model=UserOut)
def update_user(user_id: int, payload: UserUpdate, actor_id: Optional[int] = None, db: Session = Depends(get_db)):
    """Updates user details, role, and joined program memberships. Admin only."""
    _require_admin(db, actor_id, "manage users")
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if payload.role is not None and payload.role != "admin" and user.role == "admin" \
            and db.query(User).filter(User.role == "admin", User.id != user.id).count() == 0:
        raise HTTPException(status_code=400, detail="At least one Administrator must remain.")
    if payload.role is not None and payload.role not in ("sme", "mo", "pm", "admin"):
        raise HTTPException(status_code=400, detail="Role must be sme, mo, pm or admin.")
    if payload.name is not None:
        user.name = payload.name
    if payload.email is not None:
        user.email = payload.email
    if payload.role is not None:
        user.role = payload.role
    if payload.program_ids is not None or payload.track_ids is not None or payload.role is not None:
        program_ids = payload.program_ids if payload.program_ids is not None else [p.id for p in user.programs]
        track_ids = payload.track_ids if payload.track_ids is not None else [t.id for t in user.tracks]
        _apply_memberships(db, user, program_ids, track_ids)
    db.commit()
    db.refresh(user)
    log_activity(db, user_name="Admin", user_role="admin", action_type="User Updated", description=f"Updated scope for user '{user.name}' ({user.role.upper()})")
    return _user_out(user)

@app.delete("/api/users/{user_id}")
def delete_user(user_id: int, actor_id: Optional[int] = None, db: Session = Depends(get_db)):
    """Removes a user. Admin only."""
    _require_admin(db, actor_id, "manage users")
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if user.role == "admin" and db.query(User).filter(User.role == "admin", User.id != user.id).count() == 0:
        raise HTTPException(status_code=400, detail="At least one Administrator must remain.")
    name = user.name
    db.delete(user)
    db.commit()
    log_activity(db, user_name="Admin", user_role="admin", action_type="User Deleted", description=f"Deleted user account: {name}")
    return {"success": True, "message": f"User '{name}' deleted successfully."}

def log_activity(db: Session, user_name: str, action_type: str, description: str, user_role: Optional[str] = None, details: Optional[str] = None):
    try:
        act = UserActivity(
            user_name=user_name,
            user_role=user_role,
            action_type=action_type,
            description=description,
            details=details
        )
        db.add(act)
        db.commit()
    except Exception as e:
        print(f"Error logging activity: {e}")

@app.middleware("http")
async def one_ai_job_per_script(request, call_next):
    """A second AI request of the same kind on the same script (a double click, two tabs, two authors) is turned away with a clear message instead of doing the work twice.
    Different scripts never wait for each other. See agents/concurrency.py."""
    from agents.concurrency import busy_message, job_key, jobs
    key = job_key(request.method, request.url.path)
    if key is None:
        return await call_next(request)
    if not jobs.try_start(key):
        return JSONResponse(status_code=409, content={"detail": busy_message(key)})
    try:
        return await call_next(request)
    finally:
        jobs.finish(key)


@app.middleware("http")
async def always_revalidate_the_page(request, call_next):
    """The page and its scripts are checked with the server every time (a short "not modified" answer when nothing changed), so a browser never keeps running an old version after an update."""
    response = await call_next(request)
    p = request.url.path
    if request.method == "GET" and not p.startswith("/api/") and (p == "/" or p.endswith((".html", ".js", ".css"))):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.middleware("http")
async def track_user_activity(request, call_next):
    """Record what each signed-in person does (see activity_tracker.py), with what changed and a link to the item. It never changes the response."""
    from activity_tracker import classify, entity_name, record, snapshot, diff, enrich_explicit
    path, method = request.url.path, request.method
    found = classify(method, path) if path.startswith("/api/") else None
    name, before = "", None
    if found and (method == "DELETE" or found[5]):          # after a delete the name is gone, and an edit needs the old values: read them first
        db0 = SyncSessionLocal()
        try:
            if method == "DELETE":
                name = entity_name(db0, found[2], found[3])
            before = snapshot(db0, found[5], found[6]) if found[5] else None
        finally:
            db0.close()
    response = await call_next(request)
    if found:
        db1 = SyncSessionLocal()
        try:
            if not name:
                name = entity_name(db1, found[2], found[3])
            ok = response.status_code < 400
            changes = diff(before, snapshot(db1, found[5], found[6])) if (before and ok) else None
            if found[4] and ok:                              # the server wrote its own entry; add the link and what changed to it
                ref = (found[2], found[3]) if (found[2] and found[3] is not None and "delet" not in found[0].lower()) else None
                enrich_explicit(db1, found[0], ref, changes)
            else:
                record(db1, method, path, dict(request.query_params), name, response.status_code, request.headers.get("x-actor-id"), changes)
        except Exception as e:
            print(f"Activity tracking skipped: {e}")
        finally:
            db1.close()
    return response


def _activity_program_id(db: Session, act: UserActivity, cache: dict) -> Optional[int]:
    """The program an activity entry is about: from the thing it links to (script, class, module, track, program), else from "script #N" in its sentence.
    None when it cannot be told (sign-ins, clicks, things since deleted), and such entries are never shown to a Module Owner."""
    import json
    kind = ref_id = None
    try:
        info = json.loads(act.details) if act.details else {}
        ref = info.get("ref") or {}
        kind, ref_id = ref.get("kind"), ref.get("id")
    except (ValueError, AttributeError):
        pass
    if not kind:
        m = re.search(r"script #(\d+)", act.description or "", re.I)
        if m:
            kind, ref_id = "script", int(m.group(1))
    if not kind or not isinstance(ref_id, int):
        return None
    key = (kind, ref_id)
    if key in cache:
        return cache[key]
    prog = None
    if kind == "program":
        prog = ref_id if db.query(Program.id).filter(Program.id == ref_id).first() else None
    elif kind == "track":
        t = db.query(Track).filter(Track.id == ref_id).first()
        prog = t.program_id if t else None
    elif kind == "module":
        mo = db.query(Module).filter(Module.id == ref_id).first()
        prog = mo.track.program_id if mo and mo.track else None
    elif kind == "class":
        c = db.query(Class).filter(Class.id == ref_id).first()
        prog = c.module.track.program_id if c and c.module and c.module.track else None
    elif kind == "script":
        sc = db.query(Script).filter(Script.id == ref_id).first()
        prog = _script_program_id(sc) if sc else None
    cache[key] = prog
    return prog


@app.get("/api/activities", response_model=List[UserActivityOut])
def get_user_activities(limit: int = 200, since_id: Optional[int] = None, types: Optional[str] = None, for_user: Optional[int] = None, db: Session = Depends(get_db)):
    """Returns recent activities done across the platform. `since_id` returns only entries newer than that id; `types` is a comma-separated list of
    action-type beginnings (for example "Script Initialized,Official GTG"), so a screen can ask for just the work it shows.
    `for_user` narrows the list for a Module Owner to entries about the programs that person is assigned to."""
    query = db.query(UserActivity)
    if since_id:
        query = query.filter(UserActivity.id > since_id)
    prefixes = [t.strip().lower() for t in (types or "").split(",") if t.strip()]
    if prefixes:
        query = query.filter(or_(*[func.lower(UserActivity.action_type).like(pre.replace("%", "") + "%") for pre in prefixes]))
    limit = max(1, min(limit, 5000))
    viewer = db.query(User).filter(User.id == for_user).first() if for_user else None
    if for_user and viewer is None:
        raise HTTPException(status_code=401, detail="Sign in required: unknown user.")
    if viewer is None or viewer.role != "mo":
        return query.order_by(UserActivity.id.desc()).limit(limit).all()
    mine = {p.id for p in viewer.programs}
    out, cache, last_id = [], {}, None
    while len(out) < limit:                                      # read the log in pages, newest first, keeping only this owner's programs
        page_q = query if last_id is None else query.filter(UserActivity.id < last_id)
        page = page_q.order_by(UserActivity.id.desc()).limit(500).all()
        if not page:
            break
        last_id = page[-1].id
        out += [a for a in page if _activity_program_id(db, a, cache) in mine][:limit - len(out)]
        if len(page) < 500 or len(cache) > 20000:
            break
    return out

@app.post("/api/activities", response_model=UserActivityOut)
def record_user_activity(payload: ActivityLogCreate, db: Session = Depends(get_db)):
    """Allows front-end clients to log notable user actions directly."""
    import auth
    who = db.query(User).filter(User.id == auth.current_user_id.get()).first() if auth.enforced() else None      # signed in with Google: the name and role are the account's, not the browser's
    act = UserActivity(
        user_name=who.name if who else payload.user_name,
        user_role=who.role if who else payload.user_role,
        action_type=payload.action_type,
        description=payload.description,
        details=payload.details
    )
    db.add(act)
    db.commit()
    db.refresh(act)
    return act

CLIENT_ACTIVITY_TYPES = ("Click", "Filter Changed", "Search")      # what the browser may report in bulk; approvals and the like are only ever written by the server


@app.post("/api/activities/batch")
def record_activity_batch(payload: ActivityBatch, db: Session = Depends(get_db)):
    """The clicks, filter changes and searches a signed-in person makes on the screens, sent a few at a time.
    The name and role come from the user's account, not from the browser."""
    import auth
    actor = db.query(User).filter(User.id == (auth.current_user_id.get() or payload.actor_id)).first()      # with Google sign-in on, the signed-in person, not what the browser says
    if actor is None:
        raise HTTPException(status_code=401, detail="Sign in required: no such user.")
    written = 0
    for item in payload.items[:50]:
        if item.action_type not in CLIENT_ACTIVITY_TYPES or not item.description.strip():
            continue
        db.add(UserActivity(user_name=actor.name, user_role=actor.role, action_type=item.action_type, description=item.description.strip()[:300]))
        written += 1
    db.commit()
    return {"recorded": written}


@app.get("/api/dashboard/scripts")
def list_dashboard_scripts(
    user_id: Optional[int] = None,
    program_id: Optional[int] = None,
    status: Optional[str] = None,
    db: Session = Depends(get_db)
):
    """Returns detailed scripts list with hierarchy, scoped by user role and joined programs."""
    query = db.query(Script).join(Class, Script.class_id == Class.id)\
                            .join(Module, Class.module_id == Module.id)\
                            .join(Track, Module.track_id == Track.id)\
                            .join(Program, Track.program_id == Program.id)
    
    if user_id:
        user = db.query(User).filter(User.id == user_id).first()
        if user and user.role in ["sme", "mo"]:
            prog_ids = [p.id for p in user.programs]
            query = query.filter(Program.id.in_(prog_ids))

    if program_id:
        query = query.filter(Program.id == program_id)
    if status:
        query = query.filter(Script.status == status)
    viewer = db.query(User).filter(User.id == user_id).first() if user_id else None
    if not (viewer and viewer.role == "admin"):
        # An outline with no script written yet is not a draft: only scripts that have cards (or were approved) are listed. Administrators still see every row.
        query = query.filter(or_(Script.status == "GTG", db.query(ScriptCard.id).filter(ScriptCard.script_id == Script.id).exists()))

    scripts = query.order_by(Script.id.desc()).all()
    all_users = db.query(User).all()
    role_by_name = {u.name.strip().lower(): u.role for u in all_users if u.name}      # for scripts that only kept the person's name
    owners_by_program = {}                                                          # the Module Owners each program has, so a waiting script can say who it is waiting for
    for u in all_users:
        if u.role == "mo":
            for pr in u.programs:
                owners_by_program.setdefault(pr.id, []).append(u.name)
    actor = db.query(User).filter(User.id == user_id).first() if user_id else None
    is_admin = bool(actor and actor.role == "admin")
    plain = lambda n: re.sub(r"\s*\((?:SME|MO|PM|Admin)\)\s*$", "", n or "", flags=re.I).strip() or None      # older scripts saved "Ankit Sharma (SME)"
    import tat as _tat_module
    kicks = _tat_module.module_kickoffs(db)                   # when each module's work began, for script TAT
    ids = [s.id for s in scripts]
    cost_by, usage_last, event_last, basis_by, submitted_at = {}, {}, {}, {}, {}
    if ids:
        if is_admin:                                    # what a script cost to generate is shown to administrators only
            for sid, total, last in db.query(APIUsageLog.script_id, func.sum(APIUsageLog.estimated_cost_usd), func.max(APIUsageLog.created_at)) \
                    .filter(APIUsageLog.script_id.in_(ids)).group_by(APIUsageLog.script_id).all():
                cost_by[sid], usage_last[sid] = float(total or 0), last
            for sid, source, n in db.query(APIUsageLog.script_id, APIUsageLog.cost_source, func.count(APIUsageLog.id)) \
                    .filter(APIUsageLog.script_id.in_(ids), APIUsageLog.cost_source != "provider").group_by(APIUsageLog.script_id, APIUsageLog.cost_source).all():
                basis_by.setdefault(sid, {})[source or "unknown"] = n          # calls the provider did not price itself
        else:
            for sid, last in db.query(APIUsageLog.script_id, func.max(APIUsageLog.created_at)).filter(APIUsageLog.script_id.in_(ids)).group_by(APIUsageLog.script_id).all():
                usage_last[sid] = last
        for sid, last in db.query(ScriptEvent.script_id, func.max(ScriptEvent.created_at)).filter(ScriptEvent.script_id.in_(ids)).group_by(ScriptEvent.script_id).all():
            event_last[sid] = last
        for sid, at in db.query(ScriptEvent.script_id, func.max(ScriptEvent.created_at)).filter(ScriptEvent.script_id.in_(ids), ScriptEvent.event_type == "Submitted for MO Review").group_by(ScriptEvent.script_id).all():
            submitted_at[sid] = at
    out = []
    for s in scripts:
        c = s.class_entity
        mod = c.module if c else None
        trk = mod.track if mod else None
        prog = trk.program if trk else None
        out.append({
            "id": s.id,
            "uuid": s.shareable_uuid,
            "status": s.status,
            "duration_minutes": s.duration_minutes,
            "class_id": s.class_id,
            "class_title": c.title if c else "Unknown",
            "module_name": mod.name if mod else "Unknown",
            "track_name": trk.name if trk else "Unknown",
            "program_name": prog.name if prog else "Unknown",
            "program_id": prog.id if prog else None,
            "owners": sorted(owners_by_program.get(prog.id, [])) if prog else [],
            "user_id": s.user_id,
            "sme_name": plain(s.sme_name) or (s.user.name if s.user else None),
            "sme_role": (s.user.role if s.user else role_by_name.get((plain(s.sme_name) or "").lower())),
            "approved_by_role": role_by_name.get((plain(s.approved_by_name) or "").lower()) if s.status == "GTG" else None,
            "created_at": s.created_at.isoformat() if s.created_at else None,
            "submitted_at": submitted_at[s.id].isoformat() if s.id in submitted_at else None,       # when it was last sent to the Module Owner
            "approved_at": s.approved_at.isoformat() if s.approved_at else None,
            "approved_by_name": plain(s.approved_by_name) if (s.status == "GTG") else None,
            "cards_count": len(s.cards) if s.cards else 0,
            "cards_planned": _planned_cards(s),
            "outline_approved": bool(s.outline_approved),
            "last_activity_at": (max([t for t in (s.updated_at, s.created_at, usage_last.get(s.id), event_last.get(s.id)) if t]).isoformat()),
            "approved_by_mo": (s.status == "GTG"),
            "tat_days": _tat_module.tat_days(s.approved_at, kicks.get(mod.id, (None, None))[0]) if s.status == "GTG" and mod else None,
            "review_passed": s.review_passed, "review_score": s.review_score, "review_at": s.review_at.isoformat() if s.review_at else None,
            "review_open": _open_findings(s),
            "revision_note": s.revision_note if s.status != "GTG" else None,          # set while the author still owes the changes the Module Owner asked for
            "revision_by": plain(s.revision_by) if (s.revision_note and s.status != "GTG") else None,
            "revision_at": s.revision_at.isoformat() if (s.revision_note and s.revision_at and s.status != "GTG") else None,
            **({"cost_usd": round(cost_by.get(s.id, 0.0), 4),
                # "reported": every call was priced by the provider itself (the real charge); "estimated": some came from our price list; "partial": some had no price at all
                "cost_basis": ("partial" if basis_by.get(s.id, {}).get("unknown") else "estimated" if basis_by.get(s.id) else "reported")} if is_admin else {})
        })
    return out


def _planned_cards(script) -> Optional[int]:
    """How many cards the approved outline plans for this script (None when there is no outline yet)."""
    try:
        outline = json.loads(script.outline_json) if script.outline_json else None
    except ValueError:
        return None
    return len(_outline_card_list(outline)) if isinstance(outline, dict) and outline.get("sections") else None

@app.get("/api/programs", response_model=List[ProgramOut])
def list_programs(user_id: Optional[int] = None, db: Session = Depends(get_db)):
    """Returns Scaler programs. Filtered to joined programs for SME and MO roles."""
    if user_id:
        user = db.query(User).filter(User.id == user_id).first()
        if user and user.role in ["sme", "mo"]:
            return sorted(user.programs, key=lambda p: p.id)
    return db.query(Program).order_by(Program.id).all()

@app.get("/api/tracks", response_model=List[TrackOut])
def list_tracks(program_id: int, db: Session = Depends(get_db)):
    """Cascading Selector: Tracks for a selected program."""
    return db.query(Track).filter(Track.program_id == program_id).order_by(Track.id).all()

# Official Metadata mapping for all Scaler programs modules (Segments, Types, Durations)
SCALER_MODULE_META = {
    # Program 1: Scaler Academy (modules 1..29)
    1: {"segment": "Programming Fundamentals", "type": "Core", "duration": "1 month"},
    2: {"segment": "Programming Fundamentals", "type": "Core", "duration": "1 month"},
    3: {"segment": "Programming Fundamentals", "type": "Core", "duration": "1 month"},
    4: {"segment": "Agentic AI", "type": "Core", "duration": "1 month"},
    5: {"segment": "Advanced DSA", "type": "Core", "duration": "1 month"},
    6: {"segment": "Advanced DSA", "type": "Core", "duration": "1 month"},
    7: {"segment": "Advanced DSA", "type": "Core", "duration": "1 month"},
    8: {"segment": "Advanced DSA", "type": "Core", "duration": "1 month"},
    9: {"segment": "Databases & SQL", "type": "Core", "duration": "1 month"},
    10: {"segment": "Backend", "type": "Specialisation", "duration": "1 month"},
    11: {"segment": "Backend", "type": "Specialisation", "duration": "1 month"},
    12: {"segment": "Backend", "type": "Specialisation", "duration": "1 month"},
    13: {"segment": "Backend", "type": "Specialisation", "duration": "1 month"},
    14: {"segment": "Backend", "type": "Elective", "duration": "1.5 months"},
    15: {"segment": "Backend", "type": "Elective", "duration": "1 month"},
    16: {"segment": "Fullstack", "type": "Specialisation", "duration": "0.5 month"},
    17: {"segment": "Fullstack", "type": "Specialisation", "duration": "1.5 months"},
    18: {"segment": "Fullstack", "type": "Specialisation", "duration": "1 month"},
    19: {"segment": "Fullstack", "type": "Specialisation", "duration": "1 month"},
    20: {"segment": "Fullstack", "type": "Elective", "duration": "0.5 month"},
    21: {"segment": "Fullstack", "type": "Elective", "duration": "0.5 month"},
    22: {"segment": "Fullstack", "type": "Elective", "duration": "0.5 month"},
    23: {"segment": "Fullstack", "type": "Elective", "duration": "1 month"},
    24: {"segment": "System Design", "type": "Elective", "duration": "1.5 months"},
    25: {"segment": "Interview Preparation", "type": "Core", "duration": "1.5 weeks"},
    26: {"segment": "Data Engineering", "type": "Data Engineering", "duration": "2 months"},
    27: {"segment": "Advanced DSA", "type": "Elective", "duration": "1 month"},
    28: {"segment": "Product Management", "type": "Elective", "duration": "1 month"},
    29: {"segment": "Gen AI", "type": "Elective", "duration": "1.5 months"},

    # Program 2: Scaler DSML (modules 30..51)
    30: {"segment": "Data Foundations", "type": "Core", "duration": "2 months"},
    31: {"segment": "Data Foundations", "type": "Core", "duration": "1 month"},
    32: {"segment": "Programming", "type": "Core", "duration": "1.5 months"},
    33: {"segment": "Analytics", "type": "Core", "duration": "1 month"},
    34: {"segment": "AI & GenAI", "type": "Core", "duration": "1 month"},
    35: {"segment": "Career", "type": "Core", "duration": "1 month"},
    36: {"segment": "Analytics", "type": "Core", "duration": "1.5 months"},
    37: {"segment": "Math & Stats", "type": "Core", "duration": "1.5 months"},
    38: {"segment": "Analytics", "type": "Core", "duration": "1 month"},
    39: {"segment": "Math & Stats", "type": "Core", "duration": "1 month"},
    40: {"segment": "Machine Learning", "type": "Core", "duration": "1.5 months"},
    41: {"segment": "Cloud & Data", "type": "Elective", "duration": "1 month"},
    42: {"segment": "Analytics", "type": "Elective", "duration": "1 month"},
    43: {"segment": "AI Foundations", "type": "Elective", "duration": "1 month"},
    44: {"segment": "Deep ML", "type": "Core", "duration": "1.5 months"},
    45: {"segment": "Deep ML", "type": "Core", "duration": "1.5 months"},
    46: {"segment": "Specialized ML", "type": "Core", "duration": "1 month"},
    47: {"segment": "MLOps", "type": "Core", "duration": "1 month"},
    48: {"segment": "Deep Learning", "type": "Core", "duration": "1.5 months"},
    49: {"segment": "Vision & NLP", "type": "Specialisation", "duration": "1.5 months"},
    50: {"segment": "Vision & NLP", "type": "Specialisation", "duration": "1.5 months"},
    51: {"segment": "Agentic AI", "type": "Specialisation", "duration": "2 months"},

    # Program 3: Scaler DevOps & Cloud (modules 130..146)
    130: {"segment": "Programming", "type": "Core", "duration": "1 month"},
    131: {"segment": "Linux & Systems", "type": "Core", "duration": "1 month"},
    132: {"segment": "Linux & Systems", "type": "Core", "duration": "1 month"},
    133: {"segment": "CI/CD & Containers", "type": "Core", "duration": "1.5 months"},
    134: {"segment": "Kubernetes & IaC", "type": "Core", "duration": "1.5 months"},
    135: {"segment": "Cloud Infrastructure", "type": "Core", "duration": "1 month"},
    136: {"segment": "Cloud Infrastructure", "type": "Core", "duration": "1 month"},
    137: {"segment": "SRE & Security", "type": "Core", "duration": "1 month"},
    138: {"segment": "MLOps", "type": "Core", "duration": "1 month"},
    139: {"segment": "GenAI & Agents", "type": "Core", "duration": "1 month"},
    140: {"segment": "GenAI & Agents", "type": "Core", "duration": "1 month"},
    141: {"segment": "DSA & Problem Solving", "type": "Elective", "duration": "1 month"},
    142: {"segment": "DSA & Problem Solving", "type": "Elective", "duration": "1 month"},
    143: {"segment": "DSA & Problem Solving", "type": "Elective", "duration": "1 month"},
    144: {"segment": "DSA & Problem Solving", "type": "Elective", "duration": "1 month"},
    145: {"segment": "DSA & Problem Solving", "type": "Elective", "duration": "1.5 months"},
    146: {"segment": "System Design", "type": "Elective", "duration": "1.5 months"},

    # Program 4: Scaler AI FDE (modules 147..160)
    147: {"segment": "Data & Ingestion", "type": "Core", "duration": "1 month"},
    148: {"segment": "Data & Ingestion", "type": "Core", "duration": "1 month"},
    149: {"segment": "Backend Systems", "type": "Core", "duration": "1 month"},
    150: {"segment": "Frontend Engineering", "type": "Core", "duration": "1 month"},
    151: {"segment": "Enterprise AI & RAG", "type": "Core", "duration": "1 month"},
    152: {"segment": "Agentic Systems", "type": "Core", "duration": "1 month"},
    153: {"segment": "Scale & System Design", "type": "Core", "duration": "1 month"},
    154: {"segment": "Scale & System Design", "type": "Core", "duration": "1 month"},
    155: {"segment": "Infra & Containers", "type": "Core", "duration": "1 month"},
    156: {"segment": "Infra & Containers", "type": "Core", "duration": "1 month"},
    157: {"segment": "Cloud & Reliability", "type": "Elective", "duration": "1.5 months"},
    158: {"segment": "Cloud & Reliability", "type": "Elective", "duration": "1 month"},
    159: {"segment": "Security & Governance", "type": "Elective", "duration": "1 month"},
    160: {"segment": "Capstone", "type": "Elective", "duration": "1 month"},

    # Program 5: Scaler AI/ML & Agentic AI
    109: {"segment": "Generative AI", "type": "Core", "duration": "2 months"},
    110: {"segment": "Programming Fundamentals", "type": "Core", "duration": "1 month"},
    102: {"segment": "Data Foundations", "type": "Core", "duration": "1 month"},
    113: {"segment": "Machine Learning & Deep Learning", "type": "Core", "duration": "5 months"},
    114: {"segment": "Big Data", "type": "Core", "duration": "1 month"},
    115: {"segment": "Reinforcement Learning", "type": "Core", "duration": "1 month"},
    116: {"segment": "DSA", "type": "Optional", "duration": "4 months"},
}
SCALER_ACADEMY_MODULE_META = SCALER_MODULE_META

def _segment_key(value: Optional[str]) -> str:
    return "".join(ch for ch in (value or "").lower() if ch.isalpha())

def _meta_by_name(db: Session, program_id: int) -> dict:
    """Built-in module metadata looked up by module name, for modules whose ID is not in it
    (for example copies made when a mapping was synced). Cached per request session."""
    cache = db.info.setdefault("meta_by_name", {})
    if program_id not in cache:
        rows = (
            db.query(Module.id, Module.name).join(Track)
            .filter(Track.program_id == program_id, Module.id.in_(list(SCALER_MODULE_META)))
            .order_by(Module.id).all()
        )
        cache[program_id] = {}
        for mid, name in rows:
            cache[program_id].setdefault(" ".join((name or "").lower().split()), SCALER_MODULE_META[mid])
    return cache[program_id]

def _module_display_meta(m: Module, db: Session):
    """(segment, module type, duration label) shown for a module."""
    track = m.track
    meta = SCALER_MODULE_META.get(m.id)
    if track is not None and track.mapped:
        # Mapped tracks: the database wins for segment, duration and the Core/Elective/Specialisation tag.
        if meta is None:
            meta = _meta_by_name(db, track.program_id).get(" ".join((m.name or "").lower().split()))
        seg = m.segment or (meta or {}).get("segment") or track.name
        mod_type = m.module_type or (meta or {}).get("type") or "Core"
        duration = (meta or {}).get("duration", "1 month")
    elif meta:
        seg, mod_type, duration = meta["segment"], (m.module_type or meta["type"]), meta["duration"]
    else:
        seg = m.segment or (track.name if track else "Core")
        mod_type = m.module_type or "Core"
        duration = "1 month"
    if m.duration_months:
        duration = f"{m.duration_months:g} month" + ("" if m.duration_months == 1 else "s")
    return seg, mod_type, duration

def get_track_modules(db: Session, track: Track, specialisation: Optional[str] = None) -> List[Module]:
    """Returns the progressive curriculum modules for a given track/level, optionally filtered by specialisation."""
    if not track:
        return []

    if track.mapped:
        # Synced from an official mapping: the track owns its modules, in the mapped order.
        mods = (
            db.query(Module)
            .filter(Module.track_id == track.id, or_(Module.module_type.is_(None), Module.module_type != "Archived"))
            .order_by(Module.sequence_order, Module.id)
            .all()
        )
        if track.program_id == 1 and specialisation:
            # One specialisation per learner: hide the other one's modules.
            spec_key, hide = _segment_key(specialisation), None
            if "backend" in spec_key:
                hide = "fullstack"
            elif "fullstack" in spec_key:
                hide = "backend"
            if hide:
                mods = [m for m in mods if _segment_key(m.segment) != hide]
        return mods

    prog_id = track.program_id
    track_name_lower = (track.name or "").lower()
    track_slug_lower = (track.slug or "").lower()

    target_ids = None

    if prog_id == 1:  # Scaler Academy (3 Levels: Beginner, Intermediate, Advanced + 2 Specialisations)
        if "beginner" in track_slug_lower or "beginner" in track_name_lower:
            # Beginner attends all 29 modules from Fundamentals through Electives
            target_ids = list(range(1, 30))
        elif "intermediate" in track_slug_lower or "intermediate" in track_name_lower:
            # Intermediate skips beginner foundation (modules 1 & 2), starts at Intermediate DSA (3 to 29)
            target_ids = list(range(3, 30))
        elif "advanced" in track_slug_lower or "advanced" in track_name_lower:
            # Advanced skips foundation & Intermediate DSA, starts at AI & Agents (4 to 29)
            target_ids = list(range(4, 30))
        elif "backend" in track_slug_lower or "backend" in track_name_lower:
            target_ids = [10, 11, 12, 13, 14, 15]
        elif "fullstack" in track_slug_lower or "fullstack" in track_name_lower:
            target_ids = [16, 17, 18, 19, 20, 21, 22, 23]

        # Apply Specialisation filtering for Scaler Academy
        if target_ids is not None and specialisation:
            spec_lower = specialisation.lower().strip()
            if "backend" in spec_lower:
                # Learner opted for Backend Specialisation: exclude Fullstack modules 16..23
                fullstack_ids = set(range(16, 24))
                target_ids = [mid for mid in target_ids if mid not in fullstack_ids]
            elif "fullstack" in spec_lower:
                # Learner opted for Fullstack Specialisation: exclude Backend modules 10..15
                backend_ids = set(range(10, 16))
                target_ids = [mid for mid in target_ids if mid not in backend_ids]

    elif prog_id == 2:  # Scaler DSML (2 Levels: Beginner Track, Intermediate Track)
        if "beginner" in track_slug_lower or "beginner" in track_name_lower:
            # All 22 modules: 6 foundational (30..35) + 16 analytics/ML (36..51)
            target_ids = list(range(30, 52))
        elif "intermediate" in track_slug_lower or "intermediate" in track_name_lower:
            # 16 modules: skips 6 foundational, starts at 36..51
            target_ids = list(range(36, 52))

    elif prog_id == 3:  # Scaler DevOps & Cloud (1 Track: Core & Electives Track)
        # All 17 modules (130 to 146)
        target_ids = list(range(130, 147))

    elif prog_id == 4:  # Scaler AI FDE (1 Track: Enterprise Deployment Track)
        # All 14 modules (147 to 160)
        target_ids = list(range(147, 161))

    elif prog_id == 5:  # Scaler AI/ML & Agentic AI (2 Levels: Beginner Track, Advanced Track)
        if "beginner" in track_slug_lower or "beginner" in track_name_lower:
            # All active deep-dive modules
            target_ids = [109, 110, 102, 113, 114, 115, 116]
        elif "advanced" in track_slug_lower or "advanced" in track_name_lower:
            # Skips no-code AI & basic python
            target_ids = [102, 113, 114, 115, 116]

    if target_ids is not None:
        modules = db.query(Module).filter(Module.id.in_(target_ids)).all()
        id_map = {m.id: m for m in modules}
        return [id_map[mid] for mid in target_ids if mid in id_map]
    
    return db.query(Module).filter(Module.track_id == track.id).order_by(Module.sequence_order).all()

def annotate_module_meta(m: Module, db: Session) -> ModuleOut:
    seg, mod_type, duration = _module_display_meta(m, db)

    type_rows = (
        db.query(Class.class_type, func.count(Class.id))
        .filter(Class.module_id == m.id, or_(Class.class_type.is_(None), Class.class_type != "Archived"))
        .group_by(Class.class_type).all()
    )
    class_type_counts = {(t or "Live"): n for t, n in type_rows}
    count = sum(class_type_counts.values())

    return ModuleOut(
        id=m.id,
        track_id=m.track_id,
        name=m.name,
        slug=m.slug,
        sequence_order=m.sequence_order,
        is_locked=m.is_locked,
        module_type=mod_type,
        segment=seg,
        class_count=count,
        class_type_counts=class_type_counts,
        duration_label=duration
    )

@app.get("/api/modules", response_model=List[ModuleOut])
def list_modules(
    track_id: Optional[int] = None,
    program_id: Optional[int] = None,
    specialisation: Optional[str] = None,
    db: Session = Depends(get_db)
):
    """Cascading Selector: Locked modules for a selected track/level or program with progressive level and specialisation mapping."""
    if track_id is not None:
        track = db.query(Track).filter(Track.id == track_id).first()
        if track:
            mods = get_track_modules(db, track, specialisation=specialisation)
            return [annotate_module_meta(m, db) for m in mods]
        return []

    if program_id is not None:
        if program_id == 1:
            target_ids = list(range(1, 30))
            if specialisation:
                spec_lower = specialisation.lower().strip()
                if "backend" in spec_lower:
                    target_ids = [mid for mid in target_ids if mid not in set(range(16, 24))]
                elif "fullstack" in spec_lower:
                    target_ids = [mid for mid in target_ids if mid not in set(range(10, 16))]
            mods = db.query(Module).filter(Module.id.in_(target_ids)).order_by(Module.id).all()
        else:
            mods = db.query(Module).join(Track).filter(Track.program_id == program_id).order_by(Module.sequence_order).all()
        return [annotate_module_meta(m, db) for m in mods]

    mods = db.query(Module).order_by(Module.id).all()
    return [annotate_module_meta(m, db) for m in mods]

@app.get("/api/classes", response_model=List[ClassOut])
def list_classes(module_id: int, db: Session = Depends(get_db)):
    """Cascading Selector: Classes within a locked module."""
    classes = (
        db.query(Class)
        .filter(Class.module_id == module_id, or_(Class.class_type.is_(None), Class.class_type != "Archived"))
        .order_by(Class.sequence_number).all()
    )
    results = []
    for c in classes:
        try:
            agendas_list = json.loads(c.agendas) if c.agendas else []
        except:
            agendas_list = [c.agendas]
        results.append(ClassOut(
            id=c.id,
            module_id=c.module_id,
            sequence_number=c.sequence_number,
            title=c.title,
            duration_minutes=c.duration_minutes,
            agendas=agendas_list,
            learning_outcomes=c.learning_outcomes,
            class_type=c.class_type,
            module_type=c.module_type,
            junction_number=c.junction_number,
            content_change_pct=c.content_change_pct or 0,
            content_change_description=c.content_change_description
        ))
    return results

@app.get("/api/class/{class_id}")
def get_class_details(class_id: int, db: Session = Depends(get_db)):
    """Returns class agendas + automated Class N-1 continuity memory preview."""
    cls = db.query(Class).filter(Class.id == class_id).first()
    if not cls:
        raise HTTPException(status_code=404, detail="Class not found")

    try:
        agendas = json.loads(cls.agendas) if cls.agendas else []
    except:
        agendas = [cls.agendas]

    memory_preview = retrieve_context_memory(db, class_id)

    latest_script = db.query(Script).filter(Script.class_id == class_id).order_by(Script.id.desc()).first()
    latest_script_data = None
    if latest_script:
        latest_script_data = {
            "id": latest_script.id,
            "status": latest_script.status,
            "is_gtg": (latest_script.status == "GTG"),
            "shareable_uuid": latest_script.shareable_uuid,
            "duration_minutes": latest_script.duration_minutes,
            "cards_count": len(latest_script.cards) if latest_script.cards else 0
        }

    return {
        "class_id": cls.id,
        "title": cls.title,
        "sequence_number": cls.sequence_number,
        "duration_minutes": cls.duration_minutes,
        "agendas": agendas,
        "learning_outcomes": cls.learning_outcomes,
        "class_type": cls.class_type,
        "module_type": cls.module_type,
        "junction_number": cls.junction_number,
        "content_change_pct": cls.content_change_pct or 0,
        "content_change_description": cls.content_change_description,
        "reference_script_name": cls.reference_script_name,
        "has_reference_script": bool((cls.reference_script or "").strip()),
        "context_memory_preview": memory_preview,
        "latest_script": latest_script_data
    }

# ==============================================================================
# 1.1 MODULE OWNER (MO) / ADMIN CURRICULUM MANAGEMENT ENDPOINTS
# ==============================================================================

@app.get("/api/curriculum/full-tree")
def get_full_curriculum_tree(user_id: Optional[int] = None, program_id: Optional[int] = None, db: Session = Depends(get_db)):
    """Returns structured curriculum hierarchy for Module Owner (MO) management, scoped to joined programs."""
    query = db.query(Program)
    if user_id:
        user = db.query(User).filter(User.id == user_id).first()
        if user and user.role in ["sme", "mo"]:
            prog_ids = [p.id for p in user.programs]
            query = query.filter(Program.id.in_(prog_ids))
    if program_id:
        query = query.filter(Program.id == program_id)
    programs = query.order_by(Program.id).all()

    # Few queries on purpose: a deployed copy talks to its database over the network, so every query costs a round trip.
    # All tracks in one query, then the modules of each track, then the classes of every module together in one more.
    from sqlalchemy.orm import selectinload
    tracks_by_program: Dict[int, List[Track]] = {}
    if programs:
        for trk in db.query(Track).filter(Track.program_id.in_([p.id for p in programs])).order_by(Track.id).all():
            tracks_by_program.setdefault(trk.program_id, []).append(trk)
    modules_by_track = {trk.id: get_track_modules(db, trk) for trks in tracks_by_program.values() for trk in trks}
    module_ids = {m.id for mods in modules_by_track.values() for m in mods}
    if module_ids:
        db.query(Module).options(selectinload(Module.classes)).filter(Module.id.in_(module_ids)).all()     # fills Module.classes for the modules already loaded

    tree = []
    for prog in programs:
        tracks = tracks_by_program.get(prog.id, [])
        track_list = []
        for trk in tracks:
            modules = modules_by_track.get(trk.id, [])
            mod_list = []
            for mod in modules:
                classes = sorted((c for c in (mod.classes or []) if c.class_type != "Archived"), key=lambda c: (c.sequence_number or 0, c.id))
                gaps = _plan_gaps(mod)             # the same list both gap fields below carry
                cls_list = []
                for c in classes:
                    try:
                        agendas_arr = json.loads(c.agendas) if c.agendas else []
                    except:
                        agendas_arr = [c.agendas]
                    cls_list.append({
                        "id": c.id,
                        "sequence_number": c.sequence_number,
                        "title": c.title,
                        "duration_minutes": c.duration_minutes,
                        "agendas": agendas_arr,
                        "learning_outcomes": c.learning_outcomes,
                        "class_type": c.class_type,
                        "module_type": c.module_type,
                        "junction_number": c.junction_number,
                        "content_change_pct": c.content_change_pct or 0,
                        "content_change_description": c.content_change_description,
                        "reference_script_name": c.reference_script_name
                    })
                seg, mod_type, duration = _module_display_meta(mod, db)
                mod_list.append({
                    "id": mod.id,
                    "name": mod.name,
                    "segment": seg,
                    "duration_label": duration,
                    "module_type": mod_type,
                    "is_locked": mod.is_locked,
                    "plan_status": mod.plan_status or ("Locked" if mod.is_locked else "Draft"),
                    "plan_source": mod.plan_source or "manual",
                    "owner_name": mod.owner_name,
                    "segment_label": mod.segment,
                    "duration_months": mod.duration_months,
                    "approved_sources": mod.approved_sources or "",
                    "kickoff_date": mod.kickoff_at.date().isoformat() if mod.kickoff_at else None,
                    "completeness_issues": gaps,
                    "plan_gaps": gaps if module_is_locked(mod) else [],
                    "class_count": len(cls_list),
                    "class_type_counts": {t: sum(1 for x in cls_list if (x["class_type"] or "Live") == t)
                                          for t in sorted({(x["class_type"] or "Live") for x in cls_list})},
                    "classes": cls_list
                })
            track_list.append({
                "id": trk.id,
                "name": trk.name,
                "module_count": len(mod_list),
                "modules": mod_list
            })
        tree.append({
            "id": prog.id,
            "name": prog.name,
            "tat_target_days": prog.tat_target_days,
            "slug": prog.slug,
            "description": prog.description,
            "track_count": len(track_list),
            "tracks": track_list
        })
    return tree

def _require_actor(db: Session, user_id: Optional[int]) -> User:
    """The signed-in user behind a write request. There is no login token yet, so this trusts the user_id
    the client sends; it enforces the PRD role rules for honest clients but is not authentication."""
    if not user_id:
        raise HTTPException(status_code=401, detail="Sign in required: no user was identified for this request.")
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=401, detail="Sign in required: unknown user.")
    return user

def _require_admin(db: Session, user_id: Optional[int], action: str) -> User:
    user = _require_actor(db, user_id)
    if user.role != "admin":
        raise HTTPException(status_code=403, detail=f"Only Administrators can {action}.")
    return user

def _user_out(u: User) -> UserOut:
    return UserOut(
        id=u.id, name=u.name, email=u.email, role=u.role,
        program_ids=[p.id for p in u.programs], program_names=[p.name for p in u.programs],
        track_ids=[t.id for t in u.tracks],
        track_names=[f"{t.program.name} / {t.name}" for t in u.tracks],
        status=u.status or "active", requested_role=u.requested_role,
    )

def _apply_memberships(db: Session, user: User, program_ids: List[int], track_ids: List[int]):
    """FR-1: SMEs and Program Managers join a program and, where the program has tracks, a track in it.
    Single-track programs are joined automatically. Access itself stays program-wide (FR-2)."""
    progs = db.query(Program).filter(Program.id.in_(program_ids)).all() if program_ids else []
    joined = {p.id for p in progs}
    tracks = db.query(Track).filter(Track.id.in_(track_ids)).all() if track_ids else []
    for t in tracks:
        if t.program_id not in joined:
            raise HTTPException(status_code=400, detail=f"Track '{t.name}' belongs to a program this user has not joined.")
    chosen = {t.id: t for t in tracks}
    if user.role in ("sme", "pm"):
        for p in progs:
            if len(p.tracks) == 1:
                chosen[p.tracks[0].id] = p.tracks[0]
            elif len(p.tracks) > 1 and not any(t.program_id == p.id for t in chosen.values()):
                raise HTTPException(status_code=400, detail=f"Choose at least one track in '{p.name}'.")
    user.programs = progs
    user.tracks = list(chosen.values())

def _tell_author(script, event: str, actor_name: str, note: str = "") -> None:
    """Email / Slack the author that their script was approved or sent back. Only when notify.py has a channel set up; never raises."""
    try:
        import notify
        author = script.user
        if not author or not author.email:
            return
        cls = script.class_entity
        prog = cls.module.track.program.name if cls and cls.module and cls.module.track and cls.module.track.program else ""
        notify.notify_author(event, to_email=author.email, class_title=script.custom_class_title or (cls.title if cls else ""), program=prog, actor=actor_name, note=note)
    except Exception as err:                                   # telling someone must never undo the approval itself
        print(f"[notify] could not tell the author: {err}")


def _script_program_id(script: Script) -> Optional[int]:
    cls = script.class_entity
    return cls.module.track.program_id if cls and cls.module and cls.module.track else None

def _reopen_if_approved(db: Session, script_id: int, actor: User) -> bool:
    """A script that was approved and is then changed is no longer the version the Module Owner approved: it becomes a draft again, with a note, and has to be
    submitted for approval again. Nothing happens to a script that is not approved."""
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script or script.status != "GTG":
        return False
    script.status = "Script WIP"
    script.revision_note = "The script was edited after it was approved. Review the changes, then submit it to the Module Owner for approval again."
    script.revision_by = "Approval withdrawn"
    script.revision_at = datetime.datetime.utcnow()
    db.add(ScriptEvent(script_id=script.id, user_id=actor.id if actor else None, user_name=actor.name if actor else None, user_role=actor.role if actor else None, event_type="Edited After Approval"))
    log_activity(db, user_name=actor.name if actor else "Someone", user_role=actor.role if actor else None, action_type="Approved Script Edited",
                 description=f"Edited the approved script #{script.id} for '{_effective_title(script)}'. It is a draft again and needs the Module Owner's approval")
    return True


def _require_script_access(db: Session, user_id: Optional[int], script: Script, write: bool, allow_admin_write: bool = False) -> User:
    """Scripts depend on the programs a person has joined (PRD). Admins and PMs can read every script; only
    SMEs and MOs of the script's program can change it. Admins may delete scripts but not author them."""
    user = _require_actor(db, user_id)
    if user.role == "admin":
        if write and not allow_admin_write:
            raise HTTPException(status_code=403, detail="Administrators manage the platform and cannot author or change scripts.")
        return user
    if user.role == "pm":
        if write:
            raise HTTPException(status_code=403, detail="Program Managers have read-only access.")
        return user
    prog_id = _script_program_id(script)
    if prog_id and prog_id not in [p.id for p in user.programs]:
        raise HTTPException(status_code=403, detail="You have not joined the program of this script.")
    return user

# ---- One run at a time: a second request to make the same outline, or to approve it, is refused while the first is still running ----
# The server runs as one process, so a note kept in memory is enough. A note always goes when its request ends (even on an error) and expires after a few minutes, so nobody is ever locked out for long.
import threading as _threading
import time as _time
_FLIGHTS: dict = {}
_FLIGHTS_LOCK = _threading.Lock()
_FLIGHT_SECONDS = {"outline": 420, "approve": 900}
_FLIGHT_WORDS = {"outline": "The outline for this script is already being made. Please wait for it to finish.",
                 "approve": "This outline is already being approved and written. Please wait for it to finish."}


def _take_flight(script_id: int, kind: str) -> None:
    now = _time.time()
    with _FLIGHTS_LOCK:
        started = _FLIGHTS.get((script_id, kind))
        if started is not None and now - started < _FLIGHT_SECONDS.get(kind, 600):
            raise HTTPException(status_code=409, detail=_FLIGHT_WORDS.get(kind, "This is already running. Please wait for it to finish."))
        _FLIGHTS[(script_id, kind)] = now


def _drop_flight(script_id: int, kind: str) -> None:
    with _FLIGHTS_LOCK:
        _FLIGHTS.pop((script_id, kind), None)


def single_flight(kind: str):
    """Dependency: only one request of this kind per script at a time."""
    def dep(script_id: int):
        _take_flight(script_id, kind)
        try:
            yield
        finally:
            _drop_flight(script_id, kind)
    return dep


def single_flight_action():
    """The outline action route: approving (GTG) and regenerating (RETHINK) call the AI and write things, so they run one at a time; saving an edit does not wait for them."""
    def dep(script_id: int, payload: OutlineApprovalRequest):
        action = (payload.action or "").upper()
        kind = "approve" if action == "GTG" else "outline" if action == "RETHINK" else None
        if kind:
            _take_flight(script_id, kind)
        try:
            yield
        finally:
            if kind:
                _drop_flight(script_id, kind)
    return dep


def script_guard(write: bool, allow_admin_write: bool = False):
    """Dependency for script endpoints: loads the script from the path and checks the signed-in user's access."""
    def dep(script_id: int, user_id: Optional[int] = None, db: Session = Depends(get_db)) -> User:
        script = db.query(Script).filter(Script.id == script_id).first()
        if not script:
            raise HTTPException(status_code=404, detail="Script not found")
        return _require_script_access(db, user_id, script, write, allow_admin_write)
    return dep

def module_is_locked(mod) -> bool:
    return (mod.plan_status or ("Locked" if mod.is_locked else "Draft")) == "Locked"


def _norm_outcomes(text: Optional[str]) -> str:
    """Learning outcomes as they count for comparing: the generic text written when nobody gave any is the same as empty."""
    from agents.shared_context import _PLACEHOLDER_OUTCOME_PREFIX
    t = (text or "").strip()
    return "" if t.startswith(_PLACEHOLDER_OUTCOME_PREFIX) else t


def reopen_for_plan_edit(db: Session, mod, user_id: Optional[int], what: str = "changed") -> bool:
    """FR-5: Module Owners and Admins can change a module and its classes after it is locked. The plan then goes back to review and has to be locked again
    (FR-4), so a locked plan is never silently different from the one that was reviewed. Returns True when the plan was reopened."""
    if mod is None or not module_is_locked(mod):
        return False
    mod.plan_status = "In Review"
    mod.is_locked = False
    actor = db.query(User).filter(User.id == user_id).first() if user_id else None
    db.add(UserActivity(user_name=actor.name if actor else "Someone", user_role=actor.role if actor else None, action_type="Locked Module Edited",
                        description=f"{what}. The plan of module '{mod.name}' went back to In Review and needs to be locked again"))
    return True


def verify_curriculum_edit_permission(db: Session, user_id: Optional[int], program_id: Optional[int] = None):
    """Enforces PRD role permissions: PM is read-only, MO within assigned programs, Admin global."""
    user = _require_actor(db, user_id)
    if user.role == "pm":
        raise HTTPException(status_code=403, detail="Program Managers have read-only access and cannot edit curriculum.")
    if user.role == "sme":
        raise HTTPException(status_code=403, detail="SMEs cannot modify curriculum structures.")
    if user.role == "mo" and program_id:
        user_prog_ids = [p.id for p in user.programs]
        if program_id not in user_prog_ids:
            raise HTTPException(status_code=403, detail="Module Owners can only make edits within programs assigned to them by the Administrator.")

@app.put("/api/classes/{class_id}")
def update_class_by_mo(class_id: int, payload: ClassUpdate, user_id: Optional[int] = None, db: Session = Depends(get_db)):
    """Allows MO/Admin to edit class title, agendas, duration, and metadata."""
    cls = db.query(Class).filter(Class.id == class_id).first()
    if not cls:
        raise HTTPException(status_code=404, detail="Class not found")

    prog_id = cls.module.track.program_id if cls.module and cls.module.track else None
    verify_curriculum_edit_permission(db, user_id, prog_id)
    def _same_agendas() -> bool:
        try:
            return payload.agendas is None or list(payload.agendas) == list(json.loads(cls.agendas or "[]"))
        except ValueError:
            return False
    plan_changed = (not _same_agendas()
                    or (payload.title is not None and payload.title != cls.title)
                    or (payload.duration_minutes is not None and payload.duration_minutes != cls.duration_minutes)
                    or (payload.learning_outcomes is not None and _norm_outcomes(payload.learning_outcomes) != _norm_outcomes(cls.learning_outcomes))
                    or (payload.class_type is not None and payload.class_type != cls.class_type)
                    or (payload.module_type is not None and payload.module_type != cls.module_type)
                    or (payload.sequence_number is not None and payload.sequence_number != cls.sequence_number)
                    or (payload.module_id is not None and payload.module_id != cls.module_id)
                    or (payload.content_change_pct is not None and payload.content_change_pct != (cls.content_change_pct or 0)))
    if plan_changed:                                          # saving with nothing changed, or attaching reference material, does not touch a locked plan
        reopen_for_plan_edit(db, cls.module, user_id, f"Class '{cls.title}' was changed")
    new_pct = payload.content_change_pct if payload.content_change_pct is not None else (cls.content_change_pct or 0)
    new_desc = payload.content_change_description if payload.content_change_description is not None else cls.content_change_description
    if new_pct > 0 and not (new_desc or "").strip():
        raise HTTPException(status_code=400, detail="Describe what changed when the content change is above 0%.")
    cls.content_change_pct = new_pct
    cls.content_change_description = (new_desc or "").strip() or None
    
    if payload.title is not None:
        cls.title = payload.title
    if payload.duration_minutes is not None:
        cls.duration_minutes = payload.duration_minutes
    if payload.agendas is not None:
        cls.agendas = json.dumps(payload.agendas)
    if payload.learning_outcomes is not None and _norm_outcomes(payload.learning_outcomes) != _norm_outcomes(cls.learning_outcomes):
        cls.learning_outcomes = payload.learning_outcomes.strip() or None      # the generic text nobody wrote stays until real outcomes replace it
    if payload.class_type is not None:
        if payload.class_type != cls.class_type and payload.class_type not in CLASS_TYPES:
            raise HTTPException(status_code=400, detail="Class type must be Live, Lab or Inverted.")
        cls.class_type = payload.class_type
    if payload.module_type is not None:
        cls.module_type = payload.module_type
    if payload.sequence_number is not None:
        cls.sequence_number = payload.sequence_number
    if payload.module_id is not None:
        cls.module_id = payload.module_id
    if payload.reference_script is not None:                      # the Module Owner attaches (or removes) a previous script of this class
        cls.reference_script = payload.reference_script.strip() or None
        cls.reference_script_name = (payload.reference_script_name or "").strip()[:255] or None if cls.reference_script else None

    db.commit()
    db.refresh(cls)
    
    try:
        agendas_arr = json.loads(cls.agendas) if cls.agendas else []
    except:
        agendas_arr = [cls.agendas]
        
    return {
        "success": True,
        "message": f"Class '{cls.title}' updated successfully.",
        "class": {
            "id": cls.id,
            "module_id": cls.module_id,
            "sequence_number": cls.sequence_number,
            "title": cls.title,
            "duration_minutes": cls.duration_minutes,
            "agendas": agendas_arr,
            "learning_outcomes": cls.learning_outcomes,
            "class_type": cls.class_type,
            "module_type": cls.module_type,
            "content_change_pct": cls.content_change_pct or 0,
            "content_change_description": cls.content_change_description,
            "reference_script_name": cls.reference_script_name
        }
    }

CLASS_TYPES = ("Live", "Lab", "Inverted")        # the only types an author can choose; classes that arrived with another type keep it


@app.post("/api/classes")
def create_class_by_mo(payload: ClassCreate, user_id: Optional[int] = None, db: Session = Depends(get_db)):
    """Allows MO/Admin to append a new class to an existing module."""
    mod = db.query(Module).filter(Module.id == payload.module_id).first()
    if not mod:
        raise HTTPException(status_code=404, detail="Module not found")

    prog_id = mod.track.program_id if mod.track else None
    verify_curriculum_edit_permission(db, user_id, prog_id)
    reopen_for_plan_edit(db, mod, user_id, f"A class was added to '{mod.name}'")
    if payload.content_change_pct > 0 and not (payload.content_change_description or "").strip():
        raise HTTPException(status_code=400, detail="Describe what changed when the content change is above 0%.")
        
    if payload.class_type not in CLASS_TYPES:
        raise HTTPException(status_code=400, detail="Class type must be Live, Lab or Inverted.")
    seq = payload.sequence_number
    if not seq or seq >= 99:          # the screen sends 99 for "at the end": number it after the module's last class
        seq = (db.query(func.max(Class.sequence_number)).filter(Class.module_id == payload.module_id).scalar() or 0) + 1
    new_cls = Class(
        module_id=payload.module_id,
        sequence_number=seq,
        title=payload.title,
        duration_minutes=payload.duration_minutes,
        agendas=json.dumps(payload.agendas),
        learning_outcomes=payload.learning_outcomes,
        class_type=payload.class_type,
        module_type=payload.module_type,
        content_change_pct=payload.content_change_pct,
        content_change_description=(payload.content_change_description or "").strip() or None,
        reference_script=(payload.reference_script or "").strip() or None,
        reference_script_name=((payload.reference_script_name or "").strip()[:255] or None) if (payload.reference_script or "").strip() else None
    )
    db.add(new_cls)
    db.commit()
    db.refresh(new_cls)

    editor_name = "Admin/MO"
    editor_role = "mo"
    if user_id:
        u = db.query(User).filter(User.id == user_id).first()
        if u:
            editor_name = u.name
            editor_role = u.role
    log_activity(
        db,
        user_name=editor_name,
        user_role=editor_role,
        action_type="Class Created",
        description=f"Added new class '{new_cls.title}' (#{new_cls.sequence_number}) under module '{mod.name}'"
    )

    return {
        "success": True,
        "class_id": new_cls.id,
        "class": {
            "id": new_cls.id,
            "module_id": new_cls.module_id,
            "sequence_number": new_cls.sequence_number,
            "title": new_cls.title,
            "duration_minutes": new_cls.duration_minutes
        },
        "message": f"Class '{new_cls.title}' created."
    }

@app.delete("/api/classes/{class_id}")
def delete_class_by_mo(class_id: int, user_id: Optional[int] = None, confirm_name: Optional[str] = None, db: Session = Depends(get_db)):
    """Allows MO/Admin to remove a class from a module."""
    cls = db.query(Class).filter(Class.id == class_id).first()
    if not cls:
        raise HTTPException(status_code=404, detail="Class not found")

    prog_id = cls.module.track.program_id if cls.module and cls.module.track else None
    verify_curriculum_edit_permission(db, user_id, prog_id)
    reopen_for_plan_edit(db, cls.module, user_id, f"Class '{cls.title}' was deleted")
    _require_delete_confirmation(_delete_impact(db, "class", cls), confirm_name)
    title = cls.title
    db.delete(cls)
    db.commit()

    editor_name = "Admin/MO"
    editor_role = "mo"
    if user_id:
        u = db.query(User).filter(User.id == user_id).first()
        if u:
            editor_name = u.name
            editor_role = u.role
    log_activity(
        db,
        user_name=editor_name,
        user_role=editor_role,
        action_type="Class Deleted",
        description=f"Deleted canonical class '{title}' (ID: #{class_id})"
    )
    return {"success": True, "message": f"Class '{title}' deleted."}

@app.put("/api/modules/{module_id}")
def update_module_by_mo(module_id: int, payload: ModuleUpdate, user_id: Optional[int] = None, db: Session = Depends(get_db)):
    """Allows MO/Admin to update module details, lock status, level/track assignment, and approved sources."""
    mod = db.query(Module).filter(Module.id == module_id).first()
    if not mod:
        raise HTTPException(status_code=404, detail="Module not found")

    prog_id = mod.track.program_id if mod.track else None
    verify_curriculum_edit_permission(db, user_id, prog_id)
    plan_changed = ((payload.name is not None and payload.name != mod.name) or (payload.module_type is not None and payload.module_type != mod.module_type)
                    or (payload.segment is not None and (payload.segment.strip() or None) != mod.segment)
                    or (payload.duration_months is not None and payload.duration_months != mod.duration_months)
                    or (payload.track_id is not None and payload.track_id != mod.track_id) or (payload.sequence_order is not None and payload.sequence_order != mod.sequence_order))
    if plan_changed:
        reopen_for_plan_edit(db, mod, user_id, f"Module '{mod.name}' was changed")        # the approved sources, the owner and the kickoff date are not part of the plan, so they do not reopen it
    if payload.module_type is not None and payload.module_type != mod.module_type:
        _require_admin(db, user_id, "change module-type tags (Core, Elective, Specialisation)")
    if payload.segment is not None and (payload.segment.strip() or None) != mod.segment:
        _require_admin(db, user_id, "change a module's segment label")
    if payload.duration_months is not None and payload.duration_months != mod.duration_months:
        _require_admin(db, user_id, "change a module's duration")
    if payload.track_id is not None and payload.track_id != mod.track_id:
        target = db.query(Track).filter(Track.id == payload.track_id).first()
        if not target:
            raise HTTPException(status_code=404, detail="Target track not found")
        verify_curriculum_edit_permission(db, user_id, target.program_id)
        
    if payload.name is not None:
        mod.name = payload.name
    if payload.module_type is not None:
        mod.module_type = payload.module_type
    if payload.is_locked is not None:
        if payload.is_locked:
            report = evaluate_module_completeness(mod, ignore_lock=True)       # the plan is locked only when it has no gaps
            if not report["is_complete"]:
                raise HTTPException(status_code=400, detail={"message": "Module plan cannot be locked", "issues": report["gaps"]})
            mod.plan_status = "Locked"
        else:
            mod.plan_status = "In Review"
        mod.is_locked = payload.is_locked
    if payload.approved_sources is not None:
        mod.approved_sources = payload.approved_sources
    if payload.owner_name is not None:
        mod.owner_name = payload.owner_name.strip() or None
    if payload.kickoff_date is not None:
        if payload.kickoff_date.strip():
            try:
                mod.kickoff_at = datetime.datetime.strptime(payload.kickoff_date.strip()[:10], "%Y-%m-%d")
            except ValueError:
                raise HTTPException(status_code=400, detail="The kickoff date must look like 2026-10-16.")
        else:
            mod.kickoff_at = None
    if payload.segment is not None:
        mod.segment = payload.segment.strip() or None
    if payload.duration_months is not None:
        mod.duration_months = payload.duration_months
    if payload.track_id is not None:
        mod.track_id = payload.track_id
    if payload.sequence_order is not None:
        mod.sequence_order = payload.sequence_order
        
    db.commit()
    db.refresh(mod)
    return {"success": True, "message": f"Module '{mod.name}' updated successfully."}

@app.post("/api/modules")
def create_module_by_mo(payload: ModuleCreate, user_id: Optional[int] = None, db: Session = Depends(get_db)):
    """Allows MO/Admin to append a new module to a track."""
    track = db.query(Track).filter(Track.id == payload.track_id).first()
    if not track:
        raise HTTPException(status_code=404, detail="Track not found")

    verify_curriculum_edit_permission(db, user_id, track.program_id)
        
    slug_val = payload.slug or payload.name.lower().strip().replace(" ", "-")
    existing_mod = db.query(Module).filter(Module.track_id == payload.track_id, Module.slug == slug_val).first()
    if existing_mod:
        slug_val = f"{slug_val}-{uuid.uuid4().hex[:6]}"

    new_mod = Module(
        track_id=payload.track_id,
        name=payload.name.strip(),
        slug=slug_val,
        module_type=payload.module_type,
        is_locked=payload.is_locked,
        plan_status="Locked" if payload.is_locked else "In Review",
        approved_sources=payload.approved_sources,
        owner_name=(payload.owner_name or "").strip() or None
    )
    if payload.segment or payload.duration_months:
        _require_admin(db, user_id, "set a module's segment or duration")
        new_mod.segment = (payload.segment or "").strip() or None
        new_mod.duration_months = payload.duration_months
    db.add(new_mod)
    db.commit()
    db.refresh(new_mod)
    return {"success": True, "module_id": new_mod.id, "message": f"Module '{new_mod.name}' created."}

def _delete_impact(db: Session, kind: str, entity) -> dict:
    """What deleting a program, track or module would remove, so the UI can warn before it happens."""
    if kind == "class":
        scripts_q = db.query(Script).filter(Script.class_id == entity.id)
        return {"kind": "class", "name": entity.title, "tracks": None, "modules": 0, "classes": 1,
                "scripts": scripts_q.count(), "approved_scripts": scripts_q.filter(Script.status == "GTG").count(),
                "users_enrolled": None}
    if kind == "program":
        modules = [m for t in entity.tracks for m in t.modules]
    elif kind == "track":
        modules = list(entity.modules)
    else:
        modules = [entity]
    mod_ids = [m.id for m in modules]
    classes = scripts = approved = 0
    if mod_ids:
        classes = db.query(Class).filter(Class.module_id.in_(mod_ids)).count()
        scripts_q = db.query(Script).join(Class, Class.id == Script.class_id).filter(Class.module_id.in_(mod_ids))
        scripts = scripts_q.count()
        approved = scripts_q.filter(Script.status == "GTG").count()
    return {
        "kind": kind, "name": entity.name,
        "tracks": len(entity.tracks) if kind == "program" else None,
        "modules": len(modules), "classes": classes,
        "scripts": scripts, "approved_scripts": approved,
        "users_enrolled": len(entity.users) if kind in ("program", "track") else None,
    }

def _require_delete_confirmation(impact: dict, confirm_name: Optional[str]):
    """Anything that holds scripts is only deleted when the caller types its exact name."""
    if impact["scripts"] > 0 and (confirm_name or "").strip().lower() != impact["name"].strip().lower():
        raise HTTPException(status_code=400, detail=(
            f"Deleting '{impact['name']}' would also delete {impact['modules']} modules, {impact['classes']} classes and "
            f"{impact['scripts']} scripts ({impact['approved_scripts']} approved). Confirm by passing its exact name as confirm_name."))

@app.get("/api/tracks/{track_id}/impact")
def track_delete_impact(track_id: int, user_id: Optional[int] = None, db: Session = Depends(get_db)):
    track = db.query(Track).filter(Track.id == track_id).first()
    if not track:
        raise HTTPException(status_code=404, detail="Track not found")
    _require_admin(db, user_id, "configure tracks and levels")
    return _delete_impact(db, "track", track)

@app.get("/api/modules/{module_id}/impact")
def module_delete_impact(module_id: int, user_id: Optional[int] = None, db: Session = Depends(get_db)):
    mod = db.query(Module).filter(Module.id == module_id).first()
    if not mod:
        raise HTTPException(status_code=404, detail="Module not found")
    verify_curriculum_edit_permission(db, user_id, mod.track.program_id if mod.track else None)
    return _delete_impact(db, "module", mod)

@app.get("/api/classes/{class_id}/impact")
def class_delete_impact(class_id: int, user_id: Optional[int] = None, db: Session = Depends(get_db)):
    cls = db.query(Class).filter(Class.id == class_id).first()
    if not cls:
        raise HTTPException(status_code=404, detail="Class not found")
    verify_curriculum_edit_permission(db, user_id, cls.module.track.program_id if cls.module and cls.module.track else None)
    return _delete_impact(db, "class", cls)

@app.get("/api/programs/{program_id}/impact")
def program_delete_impact(program_id: int, user_id: Optional[int] = None, db: Session = Depends(get_db)):
    prog = db.query(Program).filter(Program.id == program_id).first()
    if not prog:
        raise HTTPException(status_code=404, detail="Program not found")
    _require_admin(db, user_id, "delete curriculum programs")
    return _delete_impact(db, "program", prog)

@app.delete("/api/modules/{module_id}")
def delete_module_by_mo(module_id: int, user_id: Optional[int] = None, confirm_name: Optional[str] = None, db: Session = Depends(get_db)):
    """Allows MO/Admin to remove a module and its classes."""
    mod = db.query(Module).filter(Module.id == module_id).first()
    if not mod:
        raise HTTPException(status_code=404, detail="Module not found")

    prog_id = mod.track.program_id if mod.track else None
    verify_curriculum_edit_permission(db, user_id, prog_id)
    _require_delete_confirmation(_delete_impact(db, "module", mod), confirm_name)

    name = mod.name
    db.delete(mod)
    db.commit()
    return {"success": True, "message": f"Module '{name}' deleted."}

@app.post("/api/tracks")
def create_track_by_mo(payload: TrackCreate, user_id: Optional[int] = None, db: Session = Depends(get_db)):
    """Allows MO/Admin to add a new track to a program."""
    prog = db.query(Program).filter(Program.id == payload.program_id).first()
    if not prog:
        raise HTTPException(status_code=404, detail="Program not found")

    _require_admin(db, user_id, "configure tracks and levels")
        
    slug_val = payload.slug or payload.name.lower().strip().replace(" ", "-")
    existing_track = db.query(Track).filter(Track.program_id == payload.program_id, Track.slug == slug_val).first()
    if existing_track:
        slug_val = f"{slug_val}-{uuid.uuid4().hex[:6]}"

    new_track = Track(
        program_id=payload.program_id,
        name=payload.name.strip(),
        slug=slug_val
    )
    db.add(new_track)
    db.commit()
    db.refresh(new_track)
    return {"success": True, "track_id": new_track.id, "message": f"Track '{new_track.name}' created."}

@app.put("/api/tracks/{track_id}")
def update_track_by_mo(track_id: int, payload: TrackUpdate, user_id: Optional[int] = None, db: Session = Depends(get_db)):
    """Allows MO/Admin to rename or update track details."""
    track = db.query(Track).filter(Track.id == track_id).first()
    if not track:
        raise HTTPException(status_code=404, detail="Track not found")

    _require_admin(db, user_id, "configure tracks and levels")
        
    if payload.name is not None and payload.name.strip():
        track.name = payload.name.strip()
    if payload.slug is not None:
        track.slug = payload.slug
        
    db.commit()
    db.refresh(track)
    return {"success": True, "message": f"Track '{track.name}' updated successfully."}

@app.delete("/api/tracks/{track_id}")
def delete_track_by_mo(track_id: int, user_id: Optional[int] = None, confirm_name: Optional[str] = None, db: Session = Depends(get_db)):
    """Allows MO/Admin to delete a track and its modules."""
    track = db.query(Track).filter(Track.id == track_id).first()
    if not track:
        raise HTTPException(status_code=404, detail="Track not found")

    _require_admin(db, user_id, "configure tracks and levels")
    _require_delete_confirmation(_delete_impact(db, "track", track), confirm_name)

    name = track.name
    db.delete(track)
    db.commit()
    return {"success": True, "message": f"Track '{name}' deleted."}

@app.post("/api/programs")
def create_program_by_admin(payload: ProgramCreate, user_id: Optional[int] = None, db: Session = Depends(get_db)):
    """Only Administrators can create a new curriculum program. Module Owners manage assigned programs."""
    _require_admin(db, user_id, "create curriculum programs")
    if db.query(Program).filter(Program.name == payload.name.strip()).first():
        raise HTTPException(status_code=400, detail=f"A program named '{payload.name.strip()}' already exists.")

    slug_val = payload.slug or payload.name.lower().strip().replace(" ", "-")
    existing_prog = db.query(Program).filter(Program.slug == slug_val).first()
    if existing_prog:
        slug_val = f"{slug_val}-{uuid.uuid4().hex[:6]}"

    new_prog = Program(
        name=payload.name.strip(),
        slug=slug_val,
        description=payload.description or ""
    )
    db.add(new_prog)
    db.commit()
    db.refresh(new_prog)

    # Automatically associate with all Admins and PMs for visibility
    all_gov_users = db.query(User).filter(User.role.in_(["admin", "pm"])).all()
    for u in all_gov_users:
        if new_prog not in u.programs:
            u.programs.append(new_prog)
    db.commit()

    return {"success": True, "program_id": new_prog.id, "message": f"Program '{new_prog.name}' created."}

@app.put("/api/programs/{program_id}")
def update_program_by_admin(program_id: int, payload: ProgramUpdate, user_id: Optional[int] = None, db: Session = Depends(get_db)):
    """Only Administrators can update program details."""
    _require_admin(db, user_id, "edit curriculum programs")

    prog = db.query(Program).filter(Program.id == program_id).first()
    if not prog:
        raise HTTPException(status_code=404, detail="Program not found")
        
    if payload.name is not None and payload.name.strip():
        prog.name = payload.name.strip()
    if payload.slug is not None:
        prog.slug = payload.slug
    if payload.description is not None:
        prog.description = payload.description
    if payload.tat_target_days is not None:
        prog.tat_target_days = payload.tat_target_days or None

    db.commit()
    db.refresh(prog)
    return {"success": True, "message": f"Program '{prog.name}' updated successfully."}

@app.delete("/api/programs/{program_id}")
def delete_program_by_admin(program_id: int, user_id: Optional[int] = None, confirm_name: Optional[str] = None, db: Session = Depends(get_db)):
    """Only Administrators can delete a program."""
    _require_admin(db, user_id, "delete curriculum programs")

    prog = db.query(Program).filter(Program.id == program_id).first()
    if not prog:
        raise HTTPException(status_code=404, detail="Program not found")
    _require_delete_confirmation(_delete_impact(db, "program", prog), confirm_name)
    name = prog.name
    
    prog.users.clear()
    db.delete(prog)
    db.commit()
    return {"success": True, "message": f"Program '{name}' deleted."}

# ==============================================================================
# FR-3 / FR-4 / FR-6: MODULE PLAN INTAKE, REVIEW LOCK, AND COMPLETENESS GATE
# ==============================================================================

def _parse_agendas(raw) -> list:
    if not raw:
        return []
    try:
        val = json.loads(raw)
        return [a for a in val if str(a).strip()] if isinstance(val, list) else [str(val)]
    except Exception:
        return [raw] if str(raw).strip() else []

def _plan_gaps(module: Module) -> list:
    """FR-6: what stops a module being complete. Every class needs a title and an agenda list, and the module needs an owner or an SME. Learning outcomes are optional."""
    from agents.shared_context import _PLACEHOLDER_OUTCOME_PREFIX
    gaps = []
    classes = [c for c in (module.classes or []) if (c.sequence_number or 0) < 1000 and c.class_type != "Archived"]
    if not classes:
        gaps.append("Module has no classes")
    for c in classes:
        label = f"Class {c.sequence_number}"
        if not (c.title or "").strip():
            gaps.append(f"{label}: missing title")
        if not _parse_agendas(c.agendas):
            gaps.append(f"{label}: missing agenda list")
    owner = (module.owner_name or "").strip()
    if not owner and module.track and module.track.program:
        owner = next((u.name for u in module.track.program.users if u.role in ("sme", "mo")), "")
    if not owner:
        gaps.append("No owner or SME is assigned to this module")
    return gaps


def evaluate_module_completeness(module: Module, ignore_lock: bool = False) -> dict:
    """FR-6. A module is complete when its plan is Locked, and a plan can only be Locked once it has no gaps (so the lock check itself uses ignore_lock=True).
    Modules locked before this check existed stay complete, so scripts keep working, and show what they are missing as `gaps`."""
    status_val = module.plan_status or ("Locked" if module.is_locked else "Draft")
    classes = list(module.classes or [])
    gaps = _plan_gaps(module)
    owner = (module.owner_name or "").strip()
    if not owner and module.track and module.track.program:
        owner = next((u.name for u in module.track.program.users if u.role in ("sme", "mo")), "")
    locked = (module.is_locked or status_val == "Locked") and not ignore_lock
    issues = [] if locked else list(gaps) + ([f"Plan is '{status_val}', must be reviewed and Locked"] if status_val != "Locked" and not ignore_lock else [])
    return {
        "module_id": module.id,
        "module_name": module.name,
        "plan_status": "Locked" if locked else status_val,
        "plan_source": module.plan_source or "manual",
        "owner": owner or None,
        "class_count": len(classes),
        "is_complete": not issues,
        "issues": issues,
        "gaps": gaps,
    }

@app.get("/api/programs/{program_id}/generation-gate")
def get_generation_gate(program_id: int, db: Session = Depends(get_db)):
    """FR-6: tells the UI whether script creation is enabled for this program and why."""
    prog = db.query(Program).filter(Program.id == program_id).first()
    if not prog:
        raise HTTPException(status_code=404, detail="Program not found")
    reports = [evaluate_module_completeness(m) for t in prog.tracks for m in t.modules]
    complete = [r for r in reports if r["is_complete"]]
    return {
        "program_id": prog.id,
        "program_name": prog.name,
        "script_creation_enabled": bool(complete),
        "complete_modules": len(complete),
        "total_modules": len(reports),
        "incomplete_modules": [r for r in reports if not r["is_complete"]][:25],
    }

@app.get("/api/modules/{module_id}/completeness")
def get_module_completeness(module_id: int, db: Session = Depends(get_db)):
    mod = db.query(Module).filter(Module.id == module_id).first()
    if not mod:
        raise HTTPException(status_code=404, detail="Module not found")
    return evaluate_module_completeness(mod)

def _require_plan_editor(db: Session, user_id: Optional[int], module: Optional[Module] = None) -> str:
    """Only Admin or an enrolled MO may edit/review/lock module plans."""
    user = _require_actor(db, user_id)
    if user.role not in ("admin", "mo"):
        raise HTTPException(status_code=403, detail="Only Admins or Module Owners can manage module plans.")
    if user.role == "mo" and module and module.track:
        if module.track.program_id not in [p.id for p in user.programs]:
            raise HTTPException(status_code=403, detail="Module Owner has not joined this program.")
    return user.name

def _parse_syllabus_text(text_in: str) -> list:
    """
    FR-3: AI syllabus parser. Uses Claude when available; otherwise a deterministic
    parser that understands 'Class N: Title', '- agenda', and 'LO:' / 'Outcomes:' lines.
    """
    execution_mode = os.getenv("EXECUTION_MODE", "hybrid")

    if llm_configured() and execution_mode != "mock":
        try:
            prompt_content = (
                "Parse this syllabus into a JSON array of classes. Each item: "
                '{"title": str, "agendas": [str], "learning_outcomes": str, "duration_minutes": int}. '
                "Return ONLY JSON.\n\nSYLLABUS:\n" + text_in
            )
            raw = call_llm_chat(messages=[{"role": "user", "content": prompt_content}], max_tokens=4000, agent="syllabus_parser")

            if "```" in raw:
                raw = raw.split("```")[1].removeprefix("json").strip()
            parsed = json.loads(raw)
            if isinstance(parsed, list) and parsed:
                return parsed
        except Exception as e:
            print(f"Syllabus AI parse failed, using rule-based parser: {e}")

    import re
    classes, current = [], None
    for line in text_in.splitlines():
        s = line.strip()
        if not s:
            continue
        m = re.match(r"^(?:class|lecture|session|day)\s*\d+\s*[:.\-]\s*(.+)$", s, re.I)
        if m:
            current = {"title": m.group(1).strip(), "agendas": [], "learning_outcomes": "", "duration_minutes": 90}
            classes.append(current)
            continue
        if current is None:
            continue
        lo = re.match(r"^(?:lo|los|outcomes?|learning outcomes?)\s*[:\-]\s*(.+)$", s, re.I)
        if lo:
            current["learning_outcomes"] = (current["learning_outcomes"] + " " + lo.group(1)).strip()
        elif re.match(r"^[-*\u2022]|^\d+[.)]", s):
            current["agendas"].append(re.sub(r"^([-*\u2022]|\d+[.)])\s*", "", s))
    return classes

@app.post("/api/modules/{module_id}/syllabus")
def upload_module_syllabus(module_id: int, payload: dict, user_id: Optional[int] = None, db: Session = Depends(get_db)):
    """
    FR-3: Upload syllabus text; AI parses it into classes.
    mode='replace' -> parsed plan only (source=syllabus); mode='merge' -> keep manual classes (source=both).
    The module moves to 'In Review' (FR-4) and cannot be used for generation until locked.
    """
    mod = db.query(Module).filter(Module.id == module_id).first()
    if not mod:
        raise HTTPException(status_code=404, detail="Module not found")
    actor = _require_plan_editor(db, user_id, mod)

    text_in = (payload.get("syllabus_text") or "").strip()
    if not text_in:
        raise HTTPException(status_code=400, detail="syllabus_text is required")
    mode = (payload.get("mode") or "merge").lower()

    parsed = _parse_syllabus_text(text_in)
    if not parsed:
        raise HTTPException(status_code=422, detail="Could not parse any classes from the syllabus.")

    had_manual = len(mod.classes) > 0
    if mode == "replace":
        for c in list(mod.classes):
            if not c.scripts:
                db.delete(c)
        db.flush()
    start_seq = max([c.sequence_number for c in mod.classes] or [0]) + 1

    for i, item in enumerate(parsed):
        db.add(Class(
            module_id=mod.id,
            sequence_number=start_seq + i,
            title=str(item.get("title", "")).strip() or f"Class {start_seq + i}",
            agendas=json.dumps(item.get("agendas") or []),
            learning_outcomes=item.get("learning_outcomes") or None,
            duration_minutes=int(item.get("duration_minutes") or 90),
        ))

    mod.plan_source = "both" if (had_manual and mode == "merge") else "syllabus"
    mod.plan_status = "In Review"
    mod.is_locked = False
    db.commit()
    db.refresh(mod)

    log_activity(db, user_name=actor, user_role="mo", action_type="Syllabus Parsed",
                 description=f"Parsed {len(parsed)} classes into module '{mod.name}' ({mod.plan_source}); sent to review")
    return {"parsed_classes": len(parsed), "completeness": evaluate_module_completeness(mod)}

@app.post("/api/modules/{module_id}/plan/submit-review")
def submit_module_plan_for_review(module_id: int, user_id: Optional[int] = None, db: Session = Depends(get_db)):
    """FR-4: manual or parsed plan enters review. Unlocks the module for edits."""
    mod = db.query(Module).filter(Module.id == module_id).first()
    if not mod:
        raise HTTPException(status_code=404, detail="Module not found")
    actor = _require_plan_editor(db, user_id, mod)
    mod.plan_status = "In Review"
    mod.is_locked = False
    db.commit()
    log_activity(db, user_name=actor, user_role="mo", action_type="Module Plan In Review",
                 description=f"Module '{mod.name}' plan submitted for review")
    return evaluate_module_completeness(mod)

@app.post("/api/modules/{module_id}/plan/lock")
def lock_module_plan(module_id: int, payload: Optional[dict] = None, user_id: Optional[int] = None, db: Session = Depends(get_db)):
    """FR-4: reviewer locks the plan. Lock is refused unless all FR-6 content checks pass."""
    mod = db.query(Module).filter(Module.id == module_id).first()
    if not mod:
        raise HTTPException(status_code=404, detail="Module not found")
    actor = _require_plan_editor(db, user_id, mod)

    if payload and payload.get("owner_name"):
        mod.owner_name = payload["owner_name"].strip()

    # Evaluate as if locked, so the only remaining issues are content/ownership
    prev_status = mod.plan_status
    mod.plan_status = "Locked"
    report = evaluate_module_completeness(mod)
    if not report["is_complete"]:
        mod.plan_status = prev_status
        db.rollback()
        raise HTTPException(status_code=400, detail={"message": "Module plan cannot be locked", "issues": report["issues"]})

    mod.is_locked = True
    db.commit()
    log_activity(db, user_name=actor, user_role="mo", action_type="Module Plan Locked",
                 description=f"Reviewed and locked module '{mod.name}' ({report['class_count']} classes)")
    return report

def _parse_form_start(text_value: Optional[str], created_at) -> Optional[datetime.datetime]:
    """The time the page says the author first touched the form, as a naive UTC time, or None when it is missing, unreadable, after the script was created, or more than a day earlier
    (a form left open overnight is not working time)."""
    if not text_value or created_at is None:
        return None
    try:
        t = datetime.datetime.fromisoformat(str(text_value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is not None:
        t = t.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    if t > created_at or (created_at - t) > datetime.timedelta(hours=24):
        return None
    return t


@app.get("/api/scripts/{script_id}/timing")
def get_script_timing(script_id: int, _actor: User = Depends(script_guard(False)), db: Session = Depends(get_db)):
    """The script's clock: from the moment the author first touched the form to the moment it was submitted to the Module Owner (or now), with the author's working time."""
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")
    import tat
    return tat.script_timing(db, script)


# ---- "Was this section helpful?" in the help guide. Answers are counted per section; no name is stored.
HELP_SECTIONS = ("start", "dashboard", "how", "stage1", "stage2", "stage3", "stage4", "statuses", "review", "download", "alerts", "keys", "problems")


class HelpFeedbackBody(BaseModel):
    section: str
    helpful: bool


@app.post("/api/help/feedback")
def send_help_feedback(body: HelpFeedbackBody, user_id: Optional[int] = None, db: Session = Depends(get_db)):
    """Records one answer. Only a signed-in person can send one, which keeps the guide from being flooded by strangers."""
    _require_actor(db, user_id)
    if body.section not in HELP_SECTIONS:
        raise HTTPException(status_code=400, detail="Unknown section of the help guide.")
    db.add(HelpFeedback(section=body.section, helpful=body.helpful))
    db.commit()
    return {"saved": True}


@app.get("/api/help/feedback/summary")
def help_feedback_summary(actor_id: Optional[int] = None, db: Session = Depends(get_db)):
    """How many people found each section helpful, and how many did not. Administrators only. The sections where "No" is most common come first."""
    _require_admin(db, actor_id, "see the help guide feedback")
    counts = {sec: {"section": sec, "yes": 0, "no": 0} for sec in HELP_SECTIONS}
    for sec, helpful, n in db.query(HelpFeedback.section, HelpFeedback.helpful, func.count(HelpFeedback.id)).group_by(HelpFeedback.section, HelpFeedback.helpful).all():
        if sec in counts:
            counts[sec]["yes" if helpful else "no"] = n
    rows = []
    for row in counts.values():
        total = row["yes"] + row["no"]
        rows.append({**row, "total": total, "no_share": round(row["no"] * 100 / total) if total else None})
    rows.sort(key=lambda r: (-(r["no_share"] or 0), -r["total"], r["section"]))
    return {"sections": rows, "total_answers": sum(r["total"] for r in rows)}


# The walkthroughs were introduced on this date. Only people who joined on or after it see them.
TOURS_FOR_NEW_MEMBERS_FROM = datetime.datetime(2026, 12, 11)
ALL_TOUR_KEYS = ("generator", "dashboard", "outline", "script")


@app.get("/api/tours/seen")
def get_tours_seen(user_id: Optional[int] = None, db: Session = Depends(get_db)):
    """The walkthroughs this person has already finished, from the activity log, so a walkthrough shows once for every person on whatever browser they use."""
    actor = _require_actor(db, user_id)
    # The walkthroughs are for new members. Anyone who joined before they were introduced already uses the tool, so they are treated as having seen every one.
    if actor.created_at and actor.created_at < TOURS_FOR_NEW_MEMBERS_FROM:
        return {"seen": list(ALL_TOUR_KEYS)}
    import tat
    mine = tat._plain(actor.name)
    seen = []
    for name, description in db.query(UserActivity.user_name, UserActivity.description).filter(UserActivity.action_type == "Tour Seen").all():
        if tat._plain(name) == mine and ":" in (description or ""):
            key = description.split(":", 1)[1].strip()
            if key and key not in seen:
                seen.append(key)
    return {"seen": seen}


@app.post("/api/scripts/init")
def initialize_script(payload: ScriptCreateRequest, user_id: Optional[int] = None, db: Session = Depends(get_db)):
    """Accepts the 10 Canonical Inputs and creates a WIP script record."""
    cls = db.query(Class).filter(Class.id == payload.class_id).first()
    if not cls:
        raise HTTPException(status_code=404, detail="Class not found")

    actor = _require_actor(db, user_id)
    if actor.role == "pm":
        raise HTTPException(status_code=403, detail="Program Managers have read-only access and cannot generate scripts.")
    if actor.role == "admin":
        raise HTTPException(status_code=403, detail="Administrators manage the platform and cannot author scripts.")
    prog = cls.module.track.program if cls.module and cls.module.track else None
    if prog and prog.id not in [p.id for p in actor.programs]:
        raise HTTPException(status_code=403, detail=f"User has not joined program '{prog.name}'. Access denied.")

    # FR-6 Gate: program must have at least one complete, locked module
    if not cls.module or not cls.module.track:
        raise HTTPException(status_code=400, detail="Cannot initialize script: Class does not belong to a valid module.")

    program = cls.module.track.program
    complete_modules = [
        m for t in program.tracks for m in t.modules
        if evaluate_module_completeness(m)["is_complete"]
    ]
    if not complete_modules:
        raise HTTPException(
            status_code=400,
            detail=f"Script creation is disabled for '{program.name}': no complete module exists yet. "
                   "A module is complete when every class has a title and agendas, "
                   "an SME/owner is assigned, and the plan is locked after review."
        )

    this_module = evaluate_module_completeness(cls.module)
    if not this_module["is_complete"]:
        raise HTTPException(
            status_code=400,
            detail=f"Module '{cls.module.name}' is not complete: " + "; ".join(this_module["issues"][:5])
        )

    # Pull Class N-1 memory
    # a previous script the author uploads wins; otherwise the one the Module Owner attached to the class is the reference (FR-19)
    memory = retrieve_context_memory(db, payload.class_id, (payload.previous_script_context or "").strip() or cls.reference_script)

    # The SME's learning outcomes are kept with THIS script. The class keeps the Module Owner's, and is not changed by a script.

    author_user = db.query(User).filter(User.id == user_id).first() if user_id else None
    sme_author_name = author_user.name if author_user else "Aryan (SME)"

    custom_agendas_json = json.dumps(payload.custom_agendas) if payload.custom_agendas else None
    effective_title = payload.custom_class_title or (cls.title if cls else "Lecture Script")

    chosen = _settings_from_payload(payload)
    script = Script(
        class_id=cls.id,
        duration_minutes=payload.duration_minutes,
        content_mix_beginner=payload.content_mix_beginner,
        content_mix_advanced=payload.content_mix_advanced,
        code_ratio=payload.code_ratio,
        additional_resources=payload.additional_resources,
        learning_outcomes=(payload.learning_outcomes or "").strip() or None,
        api_docs=payload.api_docs,
        reference_urls=payload.reference_urls,
        previous_script_context=json.dumps(memory),
        custom_agendas=custom_agendas_json,
        custom_class_title=payload.custom_class_title,
        prog_language=chosen["language"], quiz_types=json.dumps(chosen["quiz_types"]) if chosen["quiz_types"] else None, quiz_placement=chosen["placement"],
        running_example=chosen["example"], explain_style=chosen["style"],
        review_lenses=json.dumps(_clean_lenses(payload.review_lenses)) if payload.review_lenses else None,      # none picked: the track decides (see _script_lenses)
        user_id=author_user.id if author_user else None,
        sme_name=sme_author_name,
        status="Script WIP"
    )
    db.add(script)
    db.commit()
    db.refresh(script)
    started = _parse_form_start(payload.form_started_at, script.created_at)
    if started is not None:                                          # the clock starts when the author first touched the form, not when they pressed Create
        db.add(ScriptEvent(script_id=script.id, user_id=author_user.id if author_user else None, user_name=sme_author_name, user_role="sme", event_type="Form Started", created_at=started))
        db.commit()

    log_activity(
        db,
        user_name=sme_author_name,
        user_role="sme",
        action_type="Script Initialized",
        description=f"Initialized draft script #{script.id} for '{effective_title}' ({cls.duration_minutes} mins)"
    )

    return {
        "script_id": script.id,
        "shareable_uuid": script.shareable_uuid,
        "status": script.status,
        "message": "Script initialized with 10 canonical inputs. Ready for outline generation.",
        "memory_ledger": memory
    }

# ==============================================================================
# 3. OUTLINE GENERATION & HUMAN GATE ([GTG], [Edit], [ReThink])
# ==============================================================================

@app.post("/api/scripts/{script_id}/outline", response_model=OutlineResponse)
def create_script_outline(script_id: int, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db), _flight=Depends(single_flight("outline"))):
    """Outliner Agent generates card outline grouped into sections summing to exact duration."""
    bind_usage_script(script_id)       # every model call in this request is recorded against this script
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")

    cls = script.class_entity
    effective_title = script.custom_class_title or (cls.title if cls else "Lecture Script")

    if script.custom_agendas:
        try:
            agendas = json.loads(script.custom_agendas)
        except:
            agendas = [script.custom_agendas]
    else:
        try:
            agendas = json.loads(cls.agendas) if cls and cls.agendas else []
        except:
            agendas = [cls.agendas] if cls else []

    try:
        memory = json.loads(script.previous_script_context) if script.previous_script_context else {}
    except:
        memory = {}

    from agents.shared_context import build_block_a_context
    from agents.outliner import generate_outline as generate_sections_outline

    block_a = build_block_a_context(
        db=db,
        class_id=script.class_id,
        duration_minutes=script.duration_minutes,
        content_mix_beginner=script.content_mix_beginner,
        code_ratio=script.code_ratio,
        custom_title=effective_title,
        custom_agendas=agendas,
        learning_outcomes=_effective_outcomes(script),
        api_docs=script.api_docs,
        reference_urls=script.reference_urls,
        additional_resources=_resources_with_feedback(script),
        previous_script_context=script.previous_script_context
    )

    trk_name = cls.module.track.name if cls and cls.module and cls.module.track else "Core"

    # Call the Outliner agent directly to get section-grouped outline
    outline_data = generate_sections_outline(
        class_title=effective_title,
        agendas=agendas,
        duration_minutes=script.duration_minutes,
        content_mix_beginner=script.content_mix_beginner,
        code_ratio=script.code_ratio,
        memory_context=memory,
        block_a_context=block_a,
        learning_outcomes=_effective_outcomes(script),
        additional_resources=_resources_with_feedback(script),
        api_docs=script.api_docs,
        reference_urls=script.reference_urls,
        track=trk_name,
        profile=_script_profile(script)
    )

    # The outline is checked by code. When it fails on something that matters, ask for a corrected one (up to twice) and keep the
    # best. What is still wrong on the card count is then fixed by code, by merging the weakest cards into their neighbours.
    from agents.outliner import enforce_card_count, ensure_animations, min_animations_for, _normalize_outline_duration, normalize_visual_cards
    best, best_serious = outline_data, [c for c in _outline_checks(script, outline_data) if c.get("level") in ("blocker", "major")]
    for _attempt in range(2):
        if not best_serious:
            break
        try:
            retry = generate_sections_outline(
                class_title=effective_title, agendas=agendas, duration_minutes=script.duration_minutes,
                content_mix_beginner=script.content_mix_beginner, code_ratio=script.code_ratio, memory_context=memory,
                block_a_context=block_a, learning_outcomes=_effective_outcomes(script),
                additional_resources=_resources_with_feedback(script), api_docs=script.api_docs,
                reference_urls=script.reference_urls, fix_problems=[c["problem"] for c in
                                                                     _outline_checks(script, best) if c.get("level") in ("blocker", "major")],
                track=trk_name, script_id=script.id, profile=_script_profile(script))
            retry_serious = [c for c in _outline_checks(script, retry) if c.get("level") in ("blocker", "major")]
            if len(retry_serious) < len(best_serious):
                best, best_serious = retry, retry_serious
        except Exception as e:      # a failed retry keeps the best outline so far, with its checks shown
            print(f"Outline correction skipped: {e}")
            break
    outline_data = best
    if isinstance(outline_data, dict) and outline_data.get("sections"):
        from agents.outliner import shape_outline
        _first, _prev_mod = _module_start(script, db)
        outline_data = shape_outline(outline_data, _script_scope(script)[1], int(script.duration_minutes), program_opening=_program_opening(script),
                                     drop_note=not _program_opening(script), first_of_module=_first, previous_module=_prev_mod, earlier_class=_earlier_title(script, db),
                                     beginner_pct=script.content_mix_beginner, code_ratio=script.code_ratio, kit_topics=_opening_kit_topics(script),
                                     min_animations=min_animations_for(trk_name), class_title=_script_scope(script)[0], outcomes=_script_scope(script)[2], profile=_script_profile(script), quiz_after=_quiz_after_for(script), running_example=_script_settings.of(script)["example"])

    _write_card_summaries(script, outline_data)
    # Save outline JSON to database (stores sections, cards, and running example)
    _stamp_plan(script, outline_data)
    script.outline_json = json.dumps(outline_data)
    db.commit()

    # Flatten cards for legacy OutlineCardItem response compatibility
    flat_cards = []
    card_idx = 1
    sections = outline_data.get("sections", [])
    for sec in sections:
        for c in sec.get("cards", []):
            dur_mins = round(c.get("duration_sec", 300) / 60.0, 1)
            agendas_preview = ", ".join(c.get("agenda_items", [])) if c.get("agenda_items") else ""
            concept_val = agendas_preview or c.get("teaching_shape_note") or c.get("title", "")
            if concept_val == "Why -> What -> How -> Where -> What breaks":
                concept_val = c.get("title", "")

            flat_cards.append({
                "card_index": card_idx,
                "title": c.get("title", f"Card {card_idx}"),
                "duration_mins": dur_mins,
                "pedagogical_phase": c.get("card_type", "Concept").title(),
                "key_concept": concept_val,
                "visual_type": "mermaid" if c.get("visuals_planned") else "none",
                "level": c.get("level"), "has_code": c.get("has_code"), "description": _card_description(outline_data, c)
            })
            card_idx += 1

    total_target = float(script.duration_minutes)
    total_shown, time_note = _outline_minutes(flat_cards, total_target)

    return OutlineResponse(
        script_id=script.id,
        class_title=effective_title,
        total_duration_mins=total_shown, time_check=time_note,
        total_cards=len(flat_cards),
        cards=flat_cards,
        sections=sections,
        visual_cards=outline_data.get('visual_cards') if isinstance(outline_data, dict) else None,
        checks=_outline_checks(script, outline_data),
        overlap_flags=_outline_overlaps(script, outline_data),
        plan_summary=outline_data.get("plan_summary") if isinstance(outline_data, dict) else None,
        agenda_items=[a for a in _script_scope(script)[1] if str(a).strip()],
        continuity=_continuity_summary(script, db),
        running_example=outline_data.get("running_example"),
        examples=outline_data.get("examples") if isinstance(outline_data, dict) else None, examples_unused=outline_data.get("examples_unused") if isinstance(outline_data, dict) else None,
        assumptions=outline_data.get("assumptions"),
        overlap_analysis=f"{len(outline_data.get('overlap_flags', []))} overlap flags. {len(outline_data.get('visual_cards') or [])} visual cards planned."
    )


SOFT_EXAMPLE_NOTE = " (the SME's preferred example: use it only where it helps explain an idea, with the same names and data; a card that is clear without an example uses none)"


SOFT_EXAMPLES_NOTE = (" (the SME named several examples: use all of them across the class, one per concept or section, with each example's names and data kept the same wherever it appears; "
                      "never mix two examples in one card; a card that is clear without an example uses none; if this is really one example described in detail, treat it as one)")


def _soft_example(example: str) -> str:
    """The running example as the writer is told it: a preference, not a rule to put it in every card. A list of examples is spread across the class."""
    from agents import script_settings as _ss
    return f"{example}{SOFT_EXAMPLES_NOTE if _ss.names_several(example) else SOFT_EXAMPLE_NOTE}"


def _example_for_review(script):
    """The running example the whole-script check measures. None when the SME's example is only a preference: the check would otherwise ask for it in half the cards, which forces it in."""
    try:
        o = json.loads(script.outline_json) if script.outline_json else None
    except ValueError:
        return None
    if not isinstance(o, dict) or o.get("running_example_soft"):
        return None
    return o.get("running_example")


def _settings_from_payload(payload) -> dict:
    """The script-wide choices of the request, checked. A value that is not one of the options is a 422 with a sentence the SME can read."""
    from agents import script_settings as _ss
    try:
        return _ss.clean(payload.prog_language, payload.quiz_types, payload.quiz_placement, payload.running_example, payload.explain_style)
    except ValueError as err:
        raise HTTPException(status_code=422, detail=str(err))


def _stamp_plan(script, outline) -> None:
    """Remember which script settings this outline was planned under, so a later change of the settings can say exactly which cards still carry the old plan."""
    from agents import script_settings as _ss
    if isinstance(outline, dict):
        outline["plan_settings"] = _ss.of(script)


def _save_settings(script, st: dict) -> None:
    script.prog_language = st["language"]
    script.quiz_types = json.dumps(st["quiz_types"]) if st["quiz_types"] else None
    script.quiz_placement = st["placement"]
    script.running_example = st["example"]
    script.explain_style = st["style"]


def _quiz_after_for(script) -> bool:
    """Do this script's quizzes come after the concept they check? The SME's choice, else the class's own profile (a DSA class: after; the usual class: before)."""
    from agents import script_settings as _ss
    chosen = _ss.quiz_after(script)
    return chosen if chosen is not None else _script_profile(script) == "dsa"


class ScriptSettingsUpdate(BaseModel):
    prog_language: Optional[str] = None
    quiz_types: Optional[List[str]] = None
    quiz_placement: Optional[str] = None
    running_example: Optional[str] = None
    explain_style: Optional[str] = None


@app.put("/api/scripts/{script_id}/settings")
def update_script_settings(script_id: int, payload: ScriptSettingsUpdate, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Change the script-wide choices (language, quiz types and placement, running example, style) of an existing script. Every later AI action uses them.
    Cards already written are not rewritten; the reply says how many were written before the change so the SME can redo the ones that matter."""
    from agents import script_settings as _ss
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")
    before = _ss.of(script)
    chosen = _settings_from_payload(payload)
    _save_settings(script, chosen)
    after = _ss.of(script)
    written = db.query(ScriptCard).filter(ScriptCard.script_id == script_id).count()
    changed = before != after
    if changed:
        db.commit()
    note = None
    if changed and written:
        note = f"Saved. {written} card{'s were' if written != 1 else ' was'} written before this change and {'are' if written != 1 else 'is'} not rewritten. Cards you write or make again from now on follow the new settings."
    elif changed:
        note = "Saved. The outline and every card from now on follow the new settings."
    reset = _reset_outline_example(script, before, after) if changed else False
    if reset:
        db.commit()
    stale = _plan_made_under_old_settings(script, before, after, written) if changed else None
    if reset:
        note = (note or "Saved.") + " The outline's running example and its shared example data were reset, so the cards you write next use your new choice (written cards keep theirs)."
    if stale:
        note = (note or "Saved.") + " " + stale
    try:
        _o = json.loads(script.outline_json) if script.outline_json else None
        if _snap_to_sme_agenda(script, _o):
            script.outline_json = json.dumps(_o)
            db.commit()
    except ValueError:
        pass
    clash = _agenda_language_clash(script)
    if clash and changed:
        note = (note or "Saved.") + " " + clash
    return {"settings": after, "changed": changed, "cards_written_before": written if changed else 0, "message": note or "Nothing changed.", "plan_note": stale}

def _snap_to_sme_agenda(script, outline) -> bool:
    """The outline lists the SME's agenda items in the SME's own words. A card whose agenda line is a reworded version of one (for example "How a Python program prints text" for the
    SME's "How a Java program prints text", written while another language was set) is put back to the SME's text, so every card, the agenda card and the checks agree with the agenda the
    SME entered. Changes the outline in place and says whether anything changed. No model call."""
    from agents.outliner import snap_agenda_wording
    if not isinstance(outline, dict) or not outline.get("sections"):
        return False
    before = json.dumps(outline.get("sections"), sort_keys=True)
    snap_agenda_wording(outline, _script_scope(script)[1])
    return json.dumps(outline.get("sections"), sort_keys=True) != before


def _settings_labels(script) -> Dict[str, Any]:
    """The saved script settings as the words the SME saw in the settings dialog, not the stored codes."""
    from agents import script_settings as _ss
    st = _ss.of(script)
    lab = lambda rows, k: dict(rows).get(k, k) if k else None
    return {"language": lab(_ss.LANGUAGES, st["language"]), "quiz_types": [lab(_ss.QUIZ_TYPES, k) for k in st["quiz_types"]],
            "placement": lab(_ss.PLACEMENTS, st["placement"]), "style": lab(_ss.STYLES, st["style"]), "example": st["example"]}


_LANG_WORDS = {"python": r"python", "java": r"java(?!script)|scanner|jdk", "javascript": r"javascript", "typescript": r"typescript", "c": r"(?<![\w+#])c(?![\w+#])language",
               "cpp": r"c\+\+", "csharp": r"c#", "go": r"golang", "rust": r"rust", "kotlin": r"kotlin", "swift": r"swift", "ruby": r"ruby", "php": r"php", "sql": r"\bsql\b"}
# calls that belong to one language: a plan or a picture prompt that names them is still written for that language
_LANG_CALLS = {"java": r"System\.out\.print|\bnextInt\(|\bScanner\b|InputMismatchException", "python": r"\bprint\(|\binput\(|\bdef \b", "cpp": r"\bcout\b|\bcin\b|std::",
               "javascript": r"console\.log|\bconst \b", "csharp": r"Console\.Write"}


def _naming_other_language(text: str, chosen: str) -> Optional[str]:
    """The other language a piece of plan text names (by name or by its own calls), or None when it names only the chosen one or none."""
    import re
    for lang in list(_LANG_WORDS):
        if lang == chosen:
            continue
        if re.search(_LANG_WORDS[lang], text or "", re.I) or (lang in _LANG_CALLS and re.search(_LANG_CALLS[lang], text or "")):
            return lang
    return None


def _visuals_of(outline, plan_card):
    return [v for v in (outline.get("visual_cards") or []) if v.get("parent_card_id") and v.get("parent_card_id") == plan_card.get("card_id")]


def _stale_language_parts(db: Session, script, outline) -> Dict[str, Any]:
    """For each written card that carries code: the plan note or visual prompts of its outline entry that still name another language. {card_index: {language, parts}}.
    No model call; the same words the agenda check uses, plus the calls that belong to one language (System.out.println, cout, print())."""
    from agents import script_settings as _ss
    from agents.code_runner import normalise_language
    if not isinstance(outline, dict) or not outline.get("sections"):
        return {}
    planned = [c for _sid, c in _outline_card_list(outline)]
    out: Dict[str, Any] = {}
    for r in db.query(ScriptCard).filter(ScriptCard.script_id == script.id).order_by(ScriptCard.card_index).all():
        if not (r.code_snippet or "").strip() or not 1 <= r.card_index <= len(planned):
            continue
        chosen = normalise_language(r.code_language, r.code_snippet or "")
        if not chosen:
            continue
        pc = planned[r.card_index - 1]
        parts = []
        if _naming_other_language(str(pc.get("teaching_shape_note") or ""), chosen):
            parts.append("plan note")
        for v in _visuals_of(outline, pc):
            if _naming_other_language(" ".join([str(v.get("title") or ""), str(v.get("prompt") or "")] + [str(e) for e in (v.get("elements") or [])]), chosen):
                parts.append(str(v.get("visual_id")))
        if parts:
            out[str(r.card_index)] = {"language": dict(_ss.LANGUAGES).get(chosen, chosen), "parts": parts}
    return out


def _agenda_language_clash(script) -> Optional[str]:
    """The class's agenda items are the curriculum's own words. When one names a programming language other than the one chosen in the script settings (or a feature only that
    language has, such as Java's Scanner), say so plainly, so the SME changes the agenda items to match instead of getting cards in one language under an agenda in another."""
    import re
    from agents import script_settings as _ss
    chosen = _ss.of(script)["language"]
    if not chosen or chosen in ("none", "pseudocode"):
        return None
    try:
        outline = json.loads(script.outline_json) if script.outline_json else None
    except ValueError:
        return None
    _snap_to_sme_agenda(script, outline)                         # the outline's lines are the SME's own agenda items, so a rewording from an older language is not reported as the agenda's
    items = []
    for _sid, c in (_outline_card_list(outline) if isinstance(outline, dict) and outline.get("sections") else []):
        items += [str(a) for a in (c.get("agenda_items") or [])]
    items = list(dict.fromkeys(items))
    words = _LANG_WORDS
    hits = {}
    for lang, rx in words.items():
        if lang == chosen:
            continue
        for a in items:
            if re.search(rx, a, re.I):
                hits.setdefault(lang, []).append(a)
    if not hits:
        return None
    label = dict(_ss.LANGUAGES)
    lang, found = next(iter(hits.items()))
    return (f"Agenda check: you chose {label.get(chosen, chosen)}, but the agenda items still name {label.get(lang, lang)} (for example \"{found[0]}\"). "
            "Change those agenda items in the outline to match your language before you write more cards, or the new cards will not agree with the agenda.")


def _card_own_note(*cards) -> str:
    """Regenerating a part of a card (its quiz, animation, image, or a chat change) follows the card, not today's script settings: a card written in Java keeps getting Java parts even after the SME
    changes the script's language. The first of these cards that carries code names the language; the card's text and example are the ones to use. Empty when none of them has code."""
    from agents import script_settings as _ss
    from agents.code_runner import normalise_language
    for c in cards:
        if c is not None and (c.code_snippet or c.code_language):
            lang = normalise_language(c.code_language, c.code_snippet or "")
            if lang:
                name = dict(_ss.LANGUAGES).get(lang, lang)
                return (f"FOLLOW THE CARD, NOT THE SCRIPT SETTINGS: this card is written in {name}, with its own names and example. Use {name}, the card's own code and its own example. "
                        "If any setting above names another programming language or running example, ignore that part for this card (the quiz kinds and the explanation style still apply).")
    return ""


def _reset_outline_example(script, before: dict, after: dict) -> bool:
    """The outline keeps its own copy of the running example and one shared example dataset (made around that example, in that language), and the writer reads those two, not the script's
    setting. After the SME changes the language or the example they are reset here: the example is the new one and the dataset is made again, from the new choices, when the next card is written."""
    if before.get("language") == after.get("language") and before.get("example") == after.get("example"):
        return False
    try:
        outline = json.loads(script.outline_json) if script.outline_json else None
    except ValueError:
        return False
    if not isinstance(outline, dict) or not outline.get("sections"):
        return False
    outline.setdefault("plan_settings", before)                                    # an older outline: the plan was made under what the settings were before this change
    if after.get("example"):
        outline["running_example"], outline["running_example_soft"] = after["example"], True
    from agents import example_plan as _epr
    if _script_profile(script) != "dsa":                                           # a new list of examples is spread over the class again; one example clears the plan
        _epr.assign(outline, _epr.example_list(after.get("example")), (script.quiz_placement or "") == "after")
    outline.pop("shared_data", None)
    outline.pop("shared_data_by", None)
    outline.pop("shared_data_for_by", None)
    script.outline_json = json.dumps(outline)
    return True


def _plan_made_under_old_settings(script, before: dict, after: dict, written: int) -> Optional[str]:
    """The cards not written yet keep the plan made under the settings the outline was drafted with (a note that names a language, a quiz planned before or after its concept). Said plainly
    when the settings now differ from those, so the script does not come out in one language with a plan for another. Nothing is said after the SME changes back to the planned settings."""
    try:
        outline = json.loads(script.outline_json) if script.outline_json else None
    except ValueError:
        return None
    planned = [c for _sid, c in _outline_card_list(outline)] if isinstance(outline, dict) and outline.get("sections") else []
    waiting = planned[written:] if written < len(planned) else []
    base = (outline.get("plan_settings") if isinstance(outline, dict) else None) or before
    shaped = [k for k in ("language", "placement", "quiz_types", "example") if base.get(k) != after.get(k)]
    if not waiting or not shaped:
        return None
    names = {"language": "the programming language", "placement": "where quizzes sit", "quiz_types": "the quiz types", "example": "the running example"}
    what = ", ".join(names[k] for k in shaped)
    first, last = written + 1, len(planned)
    return (f"Cards {first} to {last} are not written yet and were planned with different settings ({what}), so their plan notes may still name the old choice. "
            "Read their notes in the outline and change any that no longer fit before you write them.")


@app.get("/api/script-settings/options")
def script_settings_options() -> dict:
    """What the class inputs form offers for the script-wide choices. The page draws the form from this, so the lists are defined in one place."""
    from agents import script_settings as _ss
    return _ss.options()


def _resources_with_feedback(script, for_card: bool = False) -> Optional[str]:
    """The SME's reference material, plus what the Module Owner asked to change while the script is being revised, so the outline and the cards answer it. `for_card`: a card being written
    is told its own example separately, so the class-wide list of examples is left out of what it reads."""
    from agents import script_settings as _ss
    base = script.additional_resources
    _several = False
    if for_card:
        try:
            from agents import example_plan as _epf
            _several = bool(_epf.active(json.loads(script.outline_json) if script.outline_json else None))
        except ValueError:
            _several = False
    block = _ss.prompt_block(script, with_example=not _several)
    if block:
        base = ((base or "").rstrip() + "\n\n" + block).strip()                     # the SME's script-wide choices go to the outline, the writer and every card
    if script.revision_note and script.status != "GTG":
        ask = (f"\n\nMODULE OWNER FEEDBACK ON THE PREVIOUS VERSION (this version must fix every point; do not repeat the problem):\n{script.revision_note.strip()}")
        return ((base or "").rstrip() + ask).strip()
    return base


def _effective_outcomes(script) -> Optional[str]:
    """The learning outcomes this script works to: the Module Owner's for the class, plus the SME's own for this script (each line once)."""
    from agents.shared_context import _PLACEHOLDER_OUTCOME_PREFIX
    cls = script.class_entity
    mo = ((cls.learning_outcomes or "") if cls else "").strip()
    if mo.startswith(_PLACEHOLDER_OUTCOME_PREFIX):
        mo = ""                                              # the generic text written when nobody gave any
    sme = (getattr(script, "learning_outcomes", None) or "").strip()
    if mo and sme and sme.lower() not in mo.lower():
        return mo + "\nThe SME also wants: " + sme
    return mo or sme or None


def _continuity_context(script, db: Session) -> dict:
    """What the classes around this one mean for it: the class before (and whether its script is approved, with the record of what it taught),
    the classes after (their topics, which this script must not teach), and every term the earlier classes taught."""
    from agents.shared_context import agenda_is_placeholder, _loads_list
    cls = script.class_entity
    mod = cls.module if cls is not None else None
    if mod is None:
        return {"previous": None, "upcoming": [], "known_terms": set()}
    siblings = [c for c in db.query(Class).filter(Class.module_id == mod.id).order_by(Class.sequence_number).all() if c.class_type != "Archived" and c.sequence_number < 1000]
    past = [c for c in siblings if c.sequence_number < cls.sequence_number]
    upcoming = []
    for c in siblings:
        if c.sequence_number > cls.sequence_number:
            lines = _loads_list(c.agendas)
            upcoming.append({"number": c.sequence_number, "title": c.title, "items": [] if agenda_is_placeholder(lines) else [str(x) for x in lines if isinstance(x, str)]})
    ledgers = {l.class_id: l for l in db.query(MemoryLedger).filter(MemoryLedger.class_id.in_([c.id for c in past])).all()} if past else {}
    known = set()
    for l in ledgers.values():
        try:
            known |= {str(t).strip().lower() for t in json.loads(l.terms_mastered or "[]") if str(t).strip()}
        except ValueError:
            pass
    previous = None
    if past:
        last = past[-1]
        from agents.class_memory import previous_class_record
        memory, approved = previous_class_record(db, last.id, cls.title, ledgers.get(last.id))
        previous = {"number": last.sequence_number, "title": last.title, "approved": approved is not None, "draft": bool(memory and memory.get("draft_status")),
                    "approved_by": approved.approved_by_name if approved is not None else None,
                    "approved_at": approved.approved_at.strftime("%Y-%m-%d") if approved is not None and approved.approved_at else None,
                    "ending": (memory or {}).get("ending") or "", "has_record": bool(memory and memory.get("points"))}
        if memory and memory.get("draft_status"):
            known |= {str(t).strip().lower() for t in memory.get("terms") or [] if str(t).strip()}      # a draft's terms count as known too
    return {"previous": previous, "upcoming": upcoming, "known_terms": known}


def _module_start(script, db: Session):
    """(is this the first class of its module, the name of the module before it). The first class of a module has no class before it in the module; a welcome that
    says "where the last class stopped" would invent one."""
    first = _continuity_context(script, db)["previous"] is None
    prev_name = None
    if first:
        try:
            bridge = (json.loads(script.previous_script_context) if script.previous_script_context else {}).get("previous_module_bridge") or {}
            prev_name = bridge.get("previous_module_name")
        except (ValueError, AttributeError):
            prev_name = None
    return first, prev_name


def _next_class_preview(script, db: Session) -> Optional[dict]:
    """The class after this one in the module, for the closing card: its title and its real agenda items (none when its agenda is only the generic filler text)."""
    upcoming = _continuity_context(script, db)["upcoming"]
    return {"title": upcoming[0]["title"], "items": upcoming[0].get("items") or []} if upcoming else None


def _earlier_title(script, db: Session) -> Optional[str]:
    """The title of the lower-level version of this class the learners already took, if the program has one (see class_memory.earlier_version_of)."""
    from agents.class_memory import earlier_version_of
    cls = script.class_entity
    ev = earlier_version_of(db, cls) if cls is not None else None
    return ev["title"] if ev else None


def _continuity_summary(script, db: Session) -> dict:
    """The part of the continuity the outline screen shows."""
    c = _continuity_context(script, db)
    return {"previous": {k: v for k, v in (c["previous"] or {}).items() if k in ("number", "title", "approved", "approved_by", "approved_at", "has_record", "draft")} or None,
            "upcoming": [{"number": u["number"], "title": u["title"]} for u in c["upcoming"]]}


def _quiz_asked(card) -> str:
    """The question (and right answer) a quiz card already asks, in one line, for the writer and the quiz maker to avoid repeating."""
    q = _load_quiz(getattr(card, "quiz_json", None))
    if not isinstance(q, dict) or not str(q.get("question") or "").strip():
        return ""
    opts, i = q.get("options") or [], q.get("correct_option_index")
    right = opts[i] if isinstance(i, int) and 0 <= i < len(opts) else ""
    return f"{re.sub(r'```.*?```', ' ', str(q['question']), flags=re.S).strip()[:140]} (answer: {str(right)[:60]})"


def _quiz_guard(script, db: Session, card_indexes: list, outline_raw) -> list:
    """After cards are written: each new quiz must be about what this class teaches, must not repeat another quiz in the script, and must not be sample text. A quiz that
    fails is made again once by the quiz maker; the new one is kept only if it passes. Returns notes about what was done. Best effort: a failure leaves the quiz as it was."""
    from agents.quiz_guard import problem_with
    from agents.rule_checker import spoken_text
    notes = []
    title, agendas, outcomes = _script_scope(script)
    scope = " ".join(list(agendas or []) + [outcomes or "", title or ""])
    flat = [c for _sid, c in _outline_card_list(outline_raw)] if isinstance(outline_raw, dict) else []
    plan_of = lambda c: " ".join([c.get("title") or "", c.get("teaching_shape_note") or ""] + [str(x) for x in (c.get("agenda_items") or [])] + [str(x) for x in (c.get("outcomes") or [])])
    for idx in card_indexes:
        card = db.query(ScriptCard).filter(ScriptCard.script_id == script.id, ScriptCard.card_index == idx).first()
        if card is None or not card.quiz_json:
            continue
        for attempt in range(2):
            quiz = _quiz_of(card)
            all_cards = db.query(ScriptCard).filter(ScriptCard.script_id == script.id).order_by(ScriptCard.card_index).all()
            around = [c for c in all_cards if abs(c.card_index - idx) <= 2 and c.id != card.id]
            plans = []
            if 1 <= idx <= len(flat):
                plans.append(plan_of(flat[idx - 1]))
                nxt = next((c for c in flat[idx:] if c.get("card_type") in ("concept", "problem", "walkthrough")), None)
                if nxt:
                    plans.append(plan_of(nxt))
            context = [scope, spoken_text(card.content_script)] + plans + [spoken_text(c.content_script) + " " + (c.title or "") for c in around]
            others = [q for q in (_quiz_of(c) for c in all_cards if c.id != card.id) if q]
            why = problem_with(quiz, context, others)
            if not why:
                break
            if attempt == 1:
                notes.append(f"Card {idx}: the quiz is still weak ({why}); check it.")
                break
            try:
                _regenerate_quiz_core(script.id, idx, f"The first quiz was rejected because {why}. Ask about what the next card teaches, and ask about a different idea than the other quizzes.", None, db)
                db.refresh(card)
                notes.append(f"Card {idx}: the quiz was made again because {why}.")
            except Exception as e:
                print(f"Quiz guard could not remake the quiz of card {idx}: {str(e)[:120]}")
                break
    return notes


def _welcome_guard(script, db: Session, card_indexes: list) -> list:
    """A welcome card of a class that is not the track's first only welcomes: no preview, no teaching, no claims nobody gave, short paragraphs, a lead into the agenda. After it is
    written the free checks look at it; if it still has such problems the AI rewrites it once, with the list, and the card's time is set to what its words take (about 85 words a minute,
    at most two minutes), the other cards taking the difference. Returns notes about what was done."""
    from agents.rule_checker import spoken_text
    if _program_opening(script):
        return []                                                     # the first class of a track uses the approved opening text
    notes = []
    for idx in card_indexes:
        card = db.query(ScriptCard).filter(ScriptCard.script_id == script.id, ScriptCard.card_index == idx).first()
        if card is None or (card.pedagogical_phase or "").lower() != "welcome" or not (card.content_script or "").strip():
            continue
        if _script_profile(script) == "dsa":
            from agents import blueprint as _bpw
            fixed, fixed_cue = _bpw.untime_pauses(card.content_script), _bpw.untime_pauses(getattr(card, "stage_directions", "") or "")          # a length on a pause is taken off in code, in the text and in the cue
            if fixed != card.content_script or fixed_cue != (getattr(card, "stage_directions", "") or ""):
                card.content_script = fixed
                if getattr(card, "stage_directions", None):
                    card.stage_directions = fixed_cue
                notes.append(f"Card {idx}: the length was taken off a pause, as a pause is written without one.")
        text = card.content_script
        found = _chat_problems(script, card, text)
        if found:
            if _script_profile(script) == "dsa":
                # A DSA welcome follows the DSA blueprint (a greeting with a check-in question, an everyday hook, a bridge or a fresh start, one small step at a time, a lead into the agenda).
                # The rewrite fixes only what was found and keeps all of that; it never cuts the welcome down to a greeting.
                instruction = ("Fix only these problems in this welcome: " + "; ".join(found) + ". Keep everything else: the greeting with a short check-in question for the chat, the everyday hook, "
                               "the bridge to the previous class (or the fresh start), the line that the class moves one small step at a time, and the one-line lead into the agenda. Keep it 3 to 5 "
                               "short paragraphs of 100 to 160 words with a blank line between them, in simple English. Do not shorten it, and add no teaching, no code and no preview of the topics.")
            else:
                instruction = ("Rewrite this welcome so it only welcomes the learners back and leads into the agenda: no preview of topics or outcomes, no teaching or definitions, no claims about the "
                               "module that the agenda or curriculum do not give, paragraphs of at most 4 sentences, simple English, and end by moving on to the agenda card.")
            new, _left = _chat_answer_without_problems(script.id, db, card, text, instruction, before=text)
            keep_old = False
            if _script_profile(script) == "dsa" and new.strip():
                from agents import blueprint as _bp
                keep_old = len(_bp.welcome_problems(new)) > len(_bp.welcome_problems(text))          # a rewrite that loses more of the blueprint flow than it fixes is dropped
            if new.strip() and new != text and not keep_old:
                card.content_script = new
                notes.append(f"Card {idx}: the welcome was rewritten because it previewed the class or taught.")
        words = len(spoken_text(card.content_script).split())
        minutes = max(1.0, min(2.0, round(words / 85.0, 1)))
        if abs(minutes - float(card.duration_mins or 0)) > 0.05:
            _apply_card_minutes(db, script, card, minutes)
            notes.append(f"Card {idx}: its time is now {minutes} minutes, which is what its words take.")
    return notes


def _plain_english_ask(script_id: int):
    """The small request that rewrites a card's long sentences (see agents/plain_english.py)."""
    return lambda prompt: call_llm_json(messages=[{"role": "user", "content": prompt}], max_tokens=900, temperature=0.2, agent="plain_english", script_id=script_id)


def _style_rules_for(script) -> list:
    """Extra writing rules for a kind of class. A DSA class is taught without naming a language, with a fresh everyday story for each idea, a different welcome each
    class, and an agenda with no times (the SME's review of the DSA scripts)."""
    if _script_profile(script) != "dsa":                    # one decision: the profile that sets the word budgets also sets these rules
        return []
    from agents import script_settings as _ss
    lang = _ss.of(script)["language"]
    if lang and lang not in ("none", "pseudocode"):
        lang_rule = (f"Write every code_snippet in {dict(_ss.LANGUAGES).get(lang, lang)}, the language the SME chose, with code_language \"{lang}\". Keep it simple and readable, and describe each part of it in plain words. "
                     "Name the language freely.")
    else:
        lang_rule = ("No programming language is chosen, so write every code_snippet as pseudocode in this style, code_language \"pseudocode\": Function name(Array[], L, R){ ... }, for(i -> 0 to N-1){ ... }, "
                     "sum += Array[j], print(sum); no real-language syntax, and describe the code in plain words. Stage directions say walk through or trace it, not run it (pseudocode cannot run).")
    return [
        lang_rule,
        "Use a short everyday analogy (a library, deliveries, a cricket scoreboard, a bank, a cinema) where the card's blueprint asks for one, and say where it stops fitting. Keep names and data the same inside one card. A new idea may bring a new analogy.",
        "Never use, compare with or name an idea or formula before the card that teaches it. Teach it first, then use it.",
        "The welcome is different every class: open with something specific to today's topic, such as a surprising number, a short puzzle or a problem from the last class. No stock opening, no recap list, and not the cinema story.",
        "Every card with code says its time and space complexity (a bold \"Time and space.\" lead-in, not a sub-heading), and says whether a faster or leaner way exists or this is already the optimised one. A quiz card gives this after the answer.",
        "The agenda lists only today's topics in order: no times and no welcome item.",
    ]


def _untimed_agenda(script) -> bool:
    return _script_profile(script) == "dsa" or any("no times" in r for r in _style_rules_for(script))       # a DSA agenda is its topics in order, never with minutes (the DSA blueprint)


_PACED_AS_USUAL = ("welcome", "agenda", "quiz", "instructor_note", "instructor note")


def _faqs_text(written: dict) -> Optional[str]:
    """The instructor-only "If a learner asks" list the writer returned for a card, as the text kept in the card's column."""
    from agents.learner_faqs import dump
    return dump(written.get("learner_faqs"))


def _faqs_dump(items) -> Optional[str]:
    from agents.learner_faqs import dump
    return dump(items)


def _faq_list(text) -> list:
    from agents.learner_faqs import load
    return load(text)


def _card_profile(card, profile: str) -> str:
    """The length profile a card is measured with. In a DSA class only the teaching cards are the short, trace-and-draw kind: a welcome, an agenda and a quiz card are spoken at the usual pace."""
    return "" if (card.pedagogical_phase or "").strip().lower() in _PACED_AS_USUAL else profile


def _previous_class_for_welcome(script, db: Session) -> Optional[dict]:
    """What the DSA welcome may say about the class before it: {"title", "ending", "known"} when a previous class of the module exists, or the SME's own previous-class text
    ({"title": None, "ending": <text>, "known": True}); None when nothing was given, and the welcome then starts fresh and invents no recap."""
    prev = _continuity_context(script, db)["previous"]
    if prev:
        ending = (prev.get("ending") or "").strip()
        return {"title": prev.get("title"), "ending": ending, "known": bool(ending or prev.get("has_record"))}
    from agents.shared_context import _previous_script_text
    text = _previous_script_text(script.previous_script_context)
    if text and text.strip():
        return {"title": None, "ending": text.strip()[:1500], "known": True}
    return None


def _welcome_blueprint_rules(script, db: Session) -> list:
    """The DSA welcome flow from data/blueprints/dsa.md, with what is known about the previous class, as the style rules of the welcome card. Empty for any other class, and for the
    first class of a program (that welcome is approved and said word for word)."""
    if _script_profile(script) != "dsa" or _program_opening(script):
        return []
    from agents import blueprint
    text = blueprint.block("dsa", "welcome")
    if not text:
        return []
    prev = _previous_class_for_welcome(script, db)
    if prev is None:
        bridge = "PREVIOUS CLASS FOR THIS WELCOME: none was given. Start fresh on today's topic. Do not say or imply there was an earlier class, and do not invent a recap."
    elif prev["known"]:
        bridge = ("PREVIOUS CLASS FOR THIS WELCOME: " + (f'"{prev["title"]}". ' if prev.get("title") else "") +
                  (f"What it ended with: {prev['ending']}. " if prev.get("ending") else "") +
                  "Link to this in the bridge, using only what is written here. If today is a completely new topic, bridge through a shared problem-solving habit or bottleneck from that class.")
    else:
        bridge = (f'PREVIOUS CLASS FOR THIS WELCOME: "{prev["title"]}", but no summary of it is available. You may name it as the last class, but say nothing about what it covered. '
                  "Bridge through a general problem-solving habit instead.")
    return [text, bridge]


def _agenda_without_times(script) -> bool:
    """True when the SME asked for the agenda card to list its items without minutes (Chat or Edit on the agenda card): the plan remembers it, so nothing puts the times back."""
    try:
        o = json.loads(script.outline_json) if script.outline_json else None
    except ValueError:
        return False
    return bool(isinstance(o, dict) and o.get("agenda_untimed"))


_AGENDA_ITEM_LINE = re.compile(r"^\s*(?:\d+[.)]|[-*])\s+(.*)$")
_AGENDA_MINUTES = re.compile(r"\b\d+(?:\.\d+)?\s*(?:minutes?|mins?|min)\b|time to be decided", re.I)


_MINUTES_TAIL = re.compile(r"\s*\((?:about\s+)?(?:\d+(?:\.\d+)?\s*(?:minutes?|mins?|min)|time to be decided)\)\s*$", re.I)


_ASKS_NO_TIMES = re.compile(r"\b(?:remove|without|no|hide|drop|delete|skip|don'?t\s+(?:show|say|mention|read|give|want)|do\s+not\s+(?:show|say|mention|read|give|want)|stop\s+(?:showing|saying))\b[^.\n]*\b(?:times?|timings?|minutes?|mins?|duration)\b"
                            r"|\b(?:times?|timings?|minutes?|duration)\b[^.\n]*\b(?:remove|removed|not\s+(?:needed|required|show)|don'?t\s+(?:want|need))", re.I)
_MIN = r"\d+(?:\.\d+)?\s*(?:minutes?|mins?)"
_TIME_SENTENCE = re.compile(r"[^.!?\n]*(?:times?\s+add\s+up|how\s+long\s+(?:it|each|every)[^.!?\n]*take|each\s+item\s+has\s+about)[^.!?\n]*[.!?][ \t]*", re.I)


def _asks_for_no_times(message: str) -> bool:
    return bool(_ASKS_NO_TIMES.search(message or ""))


def _without_minutes(text: str) -> str:
    """The agenda card's words with every minute given to an item taken out, however the list is written: "(7 minutes)" after an item, ", about 8 minutes." in a sentence,
    "About 10 minutes." as a sentence of its own, and the lines that only explain the times. The total of the class ("the full 120 minutes") stays."""
    out = _TIME_SENTENCE.sub("", text or "")
    out = re.sub(r"\s*\((?:about\s+)?" + _MIN + r"\)", "", out, flags=re.I)
    out = re.sub(r",?\s*\b(?:about|around|roughly)\s+" + _MIN + r"(?=\s*[.!;,]|\s*$)", "", out, flags=re.I | re.M)
    out = re.sub(r",\s*(?:" + _MIN + r"|time to be decided)(?=\s*[.!;]|\s*$)", "", out, flags=re.I | re.M)       # "Printing, 7 minutes." the way the timed list is written
    out = re.sub(r"\s*\(time to be decided\)", "", out, flags=re.I)
    out = re.sub(r"(?<=[?!.:])\s+(?:About|Around|Roughly)\s+" + _MIN + r"\s*\.", "", out)
    out = re.sub(r"(?m)^(\s*(?:\d+[.)]|[-*])\s+.*?)\s*[-\u2013\u2014:,]\s*" + _MIN + r"\s*$", r"\1", out)
    out = re.sub(r"([?!])\.", r"\1", out)
    return re.sub(r"[ \t]+\n", "\n", out)


def _agenda_choice_after_change(db: Session, script_id: int, card, rewrite: bool = True) -> None:
    """Called right after a card's words were set and before anything is saved. Nothing is saved while it runs, so the SME's change and the clean rewrite of the agenda list that follows
    from it are ONE entry in the card's Undo history (a second entry would make the first Undo seem to do nothing)."""
    if str(card.pedagogical_phase or "").lower() != "agenda":
        return
    with db.no_autoflush:
        script = db.query(Script).filter(Script.id == script_id).first()
        if script is not None:
            _note_agenda_timing_choice(db, script, card, rewrite=rewrite)


def _note_agenda_timing_choice(db: Session, script, card, rewrite: bool = True) -> None:
    """The SME changed the agenda card by hand or with Chat. Two choices are remembered in the plan so nothing undoes them later (a card's time change rebuilds the list):
    1. the list has no minutes: the items are listed without times; 2. the list has other items than the plan's (one removed, one added, or reordered): the SME's list is the agenda
    card's list. When the list gives minutes again, or matches the plan again, the choice is forgotten. No model call."""
    if str(card.pedagogical_phase or "").lower() != "agenda":
        return
    labels = [_MINUTES_TAIL.sub("", m.group(1)).strip() for m in (_AGENDA_ITEM_LINE.match(l) for l in (card.content_script or "").split("\n")) if m]
    raw = [m.group(1) for m in (_AGENDA_ITEM_LINE.match(l) for l in (card.content_script or "").split("\n")) if m]
    if len(labels) < 2:
        return
    try:
        outline = json.loads(script.outline_json) if script.outline_json else None
    except ValueError:
        return
    if not isinstance(outline, dict):
        return
    untimed = not any(_AGENDA_MINUTES.search(i) for i in raw)
    from agents.timeline import agenda_timing, with_class_segments
    from agents.rule_checker import covered
    cards_ = [c for _sid, c in _outline_card_list(outline)]
    base = [t["item"] for t in with_class_segments(cards_, agenda_timing(cards_, _script_scope(script)[1]))]
    same = len(labels) == len(base) and all(covered(l, [b], threshold=0.6) or covered(b, [l], threshold=0.6) for l, b in zip(labels, base))
    custom = None if same else labels
    if bool(outline.get("agenda_untimed")) == untimed and outline.get("agenda_custom_items") == custom:
        return
    outline["agenda_untimed"] = untimed
    if custom:
        outline["agenda_custom_items"] = custom
    else:
        outline.pop("agenda_custom_items", None)
    script.outline_json = json.dumps(outline)
    if rewrite:
        _refresh_agenda_card(db, script)                           # written cleanly from the remembered choice: the SME's items, with or without minutes


def _agenda_timing_for(script, outline, whole_class: bool = False) -> list:
    """The class agenda, each item with the minutes of the cards that teach it, for the agenda card. whole_class adds the opening and the recap,
    so the minutes read aloud add up to the class length."""
    from agents.timeline import agenda_timing, with_class_segments
    if not isinstance(outline, dict) or not outline.get("sections"):
        return []
    _title, agendas, _outcomes = _script_scope(script)
    cards = [c for _sid, c in _outline_card_list(outline)]
    timing = agenda_timing(cards, agendas)
    if _untimed_agenda(script):
        return [{**t, "untimed": True} for t in timing]
    full = with_class_segments(cards, timing) if whole_class else timing
    custom = outline.get("agenda_custom_items")
    if isinstance(custom, list) and custom:                          # the SME's own list for the agenda card: their items in their order, with the minutes of the ones the plan has
        from agents.rule_checker import covered
        mine = []
        for label in custom:
            m = next((t for t in full if covered(str(label), [t["item"]], threshold=0.6) or covered(t["item"], [str(label)], threshold=0.6)), None)
            mine.append({**m, "item": str(label)} if m else {"item": str(label), "minutes": 0, "untimed": True})
        full = mine
    if _agenda_without_times(script):                              # the SME asked for the agenda card without minutes: the same list, items only
        return [{**t, "untimed": True} for t in full]
    return full



def _second_try_if_broken(sec_out: dict, spec: dict, write_again, block) -> dict:
    """The writer's card is checked before it is saved (agents/card_guard.py). When it broke a fixable rule the writer is asked once more, told what to fix, and the answer with fewer
    problems is kept. Does nothing in mock mode or when the first answer is clean."""
    from agents import card_guard
    try:
        lead = (sec_out.get("cards") or [None])[0]
        if isinstance(lead, dict) and isinstance(lead.get("body_markdown"), str):
            lead["body_markdown"] = card_guard.trim_stray_lead(lead["body_markdown"])
    except Exception:
        pass
    if os.getenv("EXECUTION_MODE", "hybrid") == "mock" or not llm_configured():
        return sec_out
    try:
        first = (sec_out.get("cards") or [None])[0]
        if not isinstance(first, dict):
            return sec_out
        bad = card_guard.problems(first, spec)
        if not bad:
            return sec_out
        again = write_again(block, card_guard.fix_note(bad))
        second = (again.get("cards") or [None])[0]
        if isinstance(second, dict) and len(card_guard.problems(second, spec)) < len(bad):
            second["card_id"] = spec.get("card_id")
            return again
    except LLMUnavailable:
        raise
    except Exception as e:
        print(f"The second try of a card was skipped ({e}).")
    return sec_out



def _quiz_off_topic(quiz: dict, topic: set) -> bool:
    """A quiz must be about what the class just taught: its question and options share at least two word stems with the topic (the card's title, agenda items, plan note and the terms the cards just
    before it put in bold). Judged only when the topic has words enough to judge."""
    from agents.relevance import off_topic
    text = " ".join([str(quiz.get("question") or "")] + [str(o) for o in (quiz.get("options") or [])])
    return off_topic(text, topic, need=2, min_topic=6)


def _write_card_summaries(script, outline_data) -> None:
    """Short AI summaries of what each outline card is for (agents/card_summary.py): one small request for the cards that have none or whose plan changed. Best effort."""
    if not (isinstance(outline_data, dict) and outline_data.get("sections")) or not llm_configured() or os.getenv("EXECUTION_MODE", "hybrid") == "mock":
        return
    try:
        from agents.card_summary import ensure_summaries
        ensure_summaries(outline_data, lambda prompt: call_llm_json(messages=[{"role": "user", "content": prompt}], max_tokens=1800, temperature=0.2,
                                                                    agent="card_summary", script_id=script.id))
    except Exception as err:
        print(f"Card summaries skipped ({str(err)[:100]})")


def _card_description(outline_data, card) -> Optional[str]:
    """What the card is for and what it will contain, for the outline screen. Never fails the outline: no description is shown if it cannot be made."""
    try:
        from agents.outliner import describe_card
        return describe_card(card, outline_data)
    except Exception as err:
        print(f"Card description not made ({str(err)[:100]})")
        return None


def _script_profile(script) -> str:
    """"dsa" when the class is about data structures and algorithms (its title, or its module), whose cards are short; "" otherwise. See shared_context.DSA_LIMITS."""
    from agents.shared_context import profile_of
    cls = getattr(script, "class_entity", None)
    mod = getattr(cls, "module", None) if cls is not None else None
    if profile_of(getattr(script, "custom_class_title", None), getattr(cls, "title", None), getattr(mod, "name", None)):
        return "dsa"
    # The persona list (data/class_personas.json) also knows some DSA words the title test does not ("array", "sorting", "complexity"): such a class gets the same profile,
    # so its word budgets, checks and style rules come from one decision and never split between the two.
    from agents.reviewer import class_persona
    track = getattr(mod, "track", None) if mod is not None else None
    program = getattr(getattr(track, "program", None), "name", None) if track is not None else None
    persona = class_persona(getattr(script, "custom_class_title", None) or getattr(cls, "title", None), program)
    return "dsa" if persona and str(persona.get("persona", "")).startswith("Algorithms") else ""


def _effective_title(script) -> str:
    cls = script.class_entity
    return script.custom_class_title or (cls.title if cls else "Lecture Script")


def _script_scope(script):
    """(title, agenda lines, learning outcomes) the script must stay inside."""
    cls = script.class_entity
    title = script.custom_class_title or (cls.title if cls else "Lecture Script")
    try:
        agendas = json.loads(script.custom_agendas) if script.custom_agendas else (json.loads(cls.agendas) if cls and cls.agendas else [])
    except Exception:
        agendas = [cls.agendas] if cls and cls.agendas else []
    from agents.shared_context import agenda_is_placeholder
    agendas = [a for a in agendas if isinstance(a, str)]
    if agenda_is_placeholder(agendas):
        agendas = []                       # a template agenda is not a scope to check against
    outcomes = _effective_outcomes(script) or ""
    return title, agendas, outcomes


def _opening_kit(script):
    """The program kit when this class is a track opening that has one, else None."""
    from sqlalchemy.orm import object_session
    from agents.shared_context import gather_block_a
    db = object_session(script)
    if db is None or script.class_entity is None:
        return None
    data = gather_block_a(db, script.class_id, duration_minutes=script.duration_minutes,
                          content_mix_beginner=script.content_mix_beginner, code_ratio=script.code_ratio)
    return data.get("opening_kit") if data else None


def _open_findings(script) -> Optional[int]:
    """How many blocker and major findings the last AI review left open (None when it was never run)."""
    if not script.review_json:
        return None
    try:
        reviews = json.loads(script.review_json).get("reviews") or []
    except ValueError:
        return None
    return sum(1 for r in reviews for f in (r.get("findings") or []) if f.get("severity") in ("blocker", "major"))


def _clean_lenses(chosen) -> list:
    """The review lenses the SME picked, only real ones, in the usual order; none picked means all of them."""
    from agents.reviewer import ALL_LENSES, DEFAULT_LENSES
    picked = [k for k in ALL_LENSES if k in (chosen or [])]
    return picked or list(DEFAULT_LENSES)


def _program_of(script) -> Optional[str]:
    cls = script.class_entity
    return cls.module.track.program.name if cls is not None and cls.module is not None and cls.module.track is not None else None


def _track_of(script) -> Optional[str]:
    cls = script.class_entity
    return cls.module.track.name if cls is not None and cls.module is not None and cls.module.track is not None else None


def _script_lenses(script) -> list:
    """The reviewers the author picked; when none were picked, the ones that fit the script's track (a Beginner Track gets the beginner reader, and so on)."""
    from agents.reviewer import lenses_for_track
    try:
        chosen = json.loads(script.review_lenses) if script.review_lenses else None
    except ValueError:
        chosen = None
    if chosen:
        return _clean_lenses(chosen)
    return list(lenses_for_track(_track_of(script), _program_of(script)))


def _opening_welcome(script) -> str:
    """The welcome that opens this class if it is the first class of its track (each track has its own), else the program's approved one."""
    from sqlalchemy.orm import object_session
    from agents.shared_context import gather_block_a, OPENING_WELCOME
    db = object_session(script)
    if db is None or script.class_entity is None:
        return OPENING_WELCOME
    data = gather_block_a(db, script.class_id, duration_minutes=script.duration_minutes,
                          content_mix_beginner=script.content_mix_beginner, code_ratio=script.code_ratio)
    return (data or {}).get("opening_welcome") or OPENING_WELCOME


def _program_opening(script) -> bool:
    """True when this class is the first class of its whole program (learners have never been in a Scaler class)."""
    from sqlalchemy.orm import object_session
    from agents.shared_context import gather_block_a
    db = object_session(script)
    if db is None or script.class_entity is None:
        return False
    data = gather_block_a(db, script.class_id, duration_minutes=script.duration_minutes,
                          content_mix_beginner=script.content_mix_beginner, code_ratio=script.code_ratio)
    return bool(data and data.get("program_opening"))


def _opening_kit_topics(script):
    """The topics an opening class must cover, when this class is a track opening that has a kit."""
    kit = _opening_kit(script)
    return list(kit.get("onboarding_cards", [])) if kit else None


def _track_name(script) -> str:
    cls = script.class_entity
    return cls.module.track.name if cls is not None and cls.module is not None and cls.module.track is not None else ""


from sqlalchemy.orm import object_session


def _outline_overlaps(script, outline_data) -> list:
    """FR-10: what in this outline is also taught by another class of the module. For each teaching card: a topic that belongs to an UPCOMING class (the
    card must not teach it) or one an EARLIER class already covered (learners know it, so it should be a reminder at most). The Outliner's own flags are kept too."""
    from sqlalchemy.orm import object_session
    from agents.rule_checker import upcoming_overlap, covered, _topic_words, _without_exclusions, class_scope_words
    out = []
    db = object_session(script)
    if not isinstance(outline_data, dict) or db is None:
        return out
    title, agendas, outcomes = _script_scope(script)
    cont = _continuity_context(script, db)
    own = class_scope_words(agendas, outcomes, title, cont["upcoming"])
    cls = script.class_entity
    past = []
    if cls is not None and cls.module is not None:
        from agents.shared_context import agenda_is_placeholder, _loads_list
        for c in db.query(Class).filter(Class.module_id == cls.module_id, Class.sequence_number < cls.sequence_number).order_by(Class.sequence_number).all():
            lines = _loads_list(c.agendas)
            if c.class_type != "Archived" and not agenda_is_placeholder(lines):
                past.append({"number": c.sequence_number, "title": c.title, "items": [str(x) for x in lines if isinstance(x, str)]})
    n = 0
    for sec in outline_data.get("sections", []) or []:
        for card in sec.get("cards", []) or []:
            n += 1
            if card.get("card_type") not in ("concept", "problem", "walkthrough"):
                continue
            text = " ".join([card.get("title") or "", _without_exclusions(card.get("teaching_shape_note"))] + list(card.get("agenda_items") or []))     # a sentence that says what NOT to teach is no overlap
            hit = upcoming_overlap(text, cont["upcoming"], own, sentences_needed=0) if cont["upcoming"] else None
            if hit:
                out.append({"kind": "upcoming", "card_index": n, "card_title": card.get("title"), "class_number": hit["number"], "class_title": hit["class"], "topic": hit["item"],
                            "note": f"Class {hit['number']} \"{hit['class']}\" has \"{hit['item']}\" on its agenda and teaches it later, so this class should not."})
                continue
            for pc in past:
                item = next((i for i in pc["items"] if covered(i, [text], threshold=0.75) and not covered(i, [" ".join(agendas or [])], threshold=0.75)), None)
                if item:
                    out.append({"kind": "past", "card_index": n, "card_title": card.get("title"), "class_number": pc["number"], "class_title": pc["title"], "topic": item,
                                "note": f"Class {pc['number']} \"{pc['title']}\" already covered this, so learners know it. Keep it to a reminder."})
                    break
    for f in outline_data.get("overlap_flags") or []:               # what the Outliner itself noticed
        if isinstance(f, str) and f.strip():
            out.append({"kind": "outliner", "note": f.strip()})
        elif isinstance(f, dict):
            out.append({"kind": "outliner", "note": str(f.get("note") or f.get("problem") or f.get("overlap") or f.get("description") or json.dumps(f))[:300]})
    return out


def _outline_minutes(flat_cards: list, target: float):
    """(minutes to show, the time check). A gap of rounding size is put on the middle card so the list adds up exactly; a real gap is never hidden: it is reported."""
    from agents.time_check import check, ROUNDING
    if not flat_cards:
        return target, None
    total = round(sum(c.get("duration_mins", 0) for c in flat_cards), 1)
    rem = round(target - total, 1)
    if rem and abs(rem) <= ROUNDING:
        mid = len(flat_cards) // 2
        flat_cards[mid]["duration_mins"] = round(flat_cards[mid]["duration_mins"] + rem, 1)
        total = round(target, 1)
    return total, check(total, target, "outline")


def _outline_checks(script, outline_data):
    if not isinstance(outline_data, dict):
        return []
    from agents.rule_checker import check_outline
    from agents.outliner import min_animations_for
    title, agendas, outcomes = _script_scope(script)
    found = check_outline(outline_data, int(script.duration_minutes), agendas, outcomes, title,
                          required_topics=_opening_kit_topics(script), min_animations=min_animations_for(_track_name(script)),
                          beginner_pct=script.content_mix_beginner, code_ratio=script.code_ratio,
                          upcoming=_continuity_context(script, object_session(script))["upcoming"] if object_session(script) is not None else None)
    if _script_profile(script) == "dsa":                      # the DSA class flow (data/blueprints/dsa.md) names what a DSA class holds: what is missing is said, not invented
        from agents.outliner import dsa_flow_gaps
        found = list(found) + [{"level": "minor", "problem": g, "rule": "FLOW"} for g in dsa_flow_gaps(outline_data)]
    return found

class OutlineBalanceBody(BaseModel):
    undo: bool = False


@app.post("/api/scripts/{script_id}/outline/balance")
def balance_outline_minutes(script_id: int, body: OutlineBalanceBody, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Spreads the minutes the outline is short of (or over) across its cards, so it adds up to the class length. No AI is called. The minutes it had before are kept, so Undo puts them back exactly."""
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")
    try:
        outline = json.loads(script.outline_json) if script.outline_json else None
    except ValueError:
        outline = None
    if not (isinstance(outline, dict) and outline.get("sections")):
        raise HTTPException(status_code=409, detail="There is no outline to balance yet.")
    cards = [c for s in outline.get("sections", []) or [] for c in s.get("cards", []) or []]
    if body.undo:
        before = outline.pop("_minutes_before_balance", None)
        if not before or len(before) != len(cards):
            raise HTTPException(status_code=409, detail="There is nothing to undo.")
        for c, secs in zip(cards, before):
            c["duration_sec"] = secs
    else:
        if "_minutes_before_balance" not in outline:                 # a second balance keeps the first snapshot, so Undo returns to the outline as it was before balancing
            outline["_minutes_before_balance"] = [int(c.get("duration_sec") or 0) for c in cards]
        _rebalance_total(outline, int(script.duration_minutes), pinned=[])
    script.outline_json = json.dumps(outline)
    _refresh_saved_plan(script)
    db.commit()
    return {"ok": True, "can_undo": bool(outline.get("_minutes_before_balance")), "time_check": _script_time_check(db, script)}


@app.post("/api/scripts/{script_id}/outline/repair", response_model=OutlineResponse)
def repair_script_outline(script_id: int, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Fix the saved outline by code, with no AI call: the same repairs that run after the AI drafts it (an own teaching card for every agenda item, the card count, the minutes,
    the minimum visuals, the beginner/advanced split). Only an outline that has not been turned into cards yet can be repaired."""
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")
    if not script.outline_json:
        raise HTTPException(status_code=404, detail="No outline found for this script")
    if db.query(ScriptCard).filter(ScriptCard.script_id == script_id).count():
        raise HTTPException(status_code=409, detail="The cards are already written, so the outline can no longer be repaired. Edit the cards instead.")
    outline = json.loads(script.outline_json)
    if isinstance(outline, dict) and outline.get("sections"):
        from agents.outliner import shape_outline, min_animations_for
        first, prev = _module_start(script, db)
        outline = shape_outline(outline, _script_scope(script)[1], int(script.duration_minutes), program_opening=_program_opening(script),
                                drop_note=not _program_opening(script), first_of_module=first, previous_module=prev, earlier_class=_earlier_title(script, db),
                                beginner_pct=script.content_mix_beginner, code_ratio=script.code_ratio, kit_topics=_opening_kit_topics(script),
                                min_animations=min_animations_for(_track_name(script)), class_title=_script_scope(script)[0], outcomes=_script_scope(script)[2], profile=_script_profile(script), quiz_after=_quiz_after_for(script), running_example=_script_settings.of(script)["example"])
        _stamp_plan(script, outline)
        script.outline_json = json.dumps(outline)
        db.commit()
    return get_script_outline(script_id, _actor, db)


def _refresh_saved_plan(script) -> None:
    """After the SME's edits are saved: the levels (which the Writer is told per card) and the plan line are worked out again from the saved cards."""
    try:
        outline = json.loads(script.outline_json) if script.outline_json else None
        if isinstance(outline, dict) and outline.get("sections"):
            from agents.outliner import refresh_plan
            script.outline_json = json.dumps(refresh_plan(outline))
    except Exception as err:
        print(f"Plan line not refreshed ({str(err)[:100]})")


def _outline_for_edit(script_id: int, actor_db):
    """The saved outline of a script whose cards are not written yet, for the Add and Delete card routes."""
    script = actor_db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")
    if not script.outline_json:
        raise HTTPException(status_code=404, detail="No outline found for this script")
    if actor_db.query(ScriptCard).filter(ScriptCard.script_id == script_id).count():
        raise HTTPException(status_code=409, detail="The cards are already written, so cards can no longer be added or deleted here. Edit the cards instead.")
    outline = json.loads(script.outline_json)
    if not (isinstance(outline, dict) and outline.get("sections")):
        raise HTTPException(status_code=409, detail="This outline cannot be changed card by card.")
    return script, outline


def _finish_card_edit(script, outline: dict, pinned: list, db) -> None:
    """Keep the class at its length, refresh the plan's counts, and save."""
    _rebalance_total(outline, int(script.duration_minutes), pinned=pinned)
    script.outline_json = json.dumps(outline)
    db.commit()


from agents import card_fields as _card_fields
from agents import script_settings as _script_settings
NOTE_KINDS = _card_fields.NOTE_KINDS
_LEVELS_OK = ("beginner", "advanced")


@app.get("/api/outline/card-kinds")
def outline_card_kinds() -> dict:
    """The kinds of card an SME can add to the outline and the questions each one asks. The page draws its form from this, so a question is changed in one place."""
    return {k: {"label": v["label"], "teaching": v["teaching"], "minutes": v["minutes"], "covers_label": v["covers_label"], "covers_placeholder": v["covers_placeholder"], "fields": v["fields"]}
            for k, v in _card_fields.KINDS.items()}


def _clean_add_request(script, outline: dict, payload) -> dict:
    """The SME's few answers, checked and tidied, with the place the card goes: where, the kind, the agenda item, the minutes, the level and the instruction (what the card should cover). The title is
    the SME's own when they typed one; otherwise the AI names the card. Raises 422 with a sentence the SME can read."""
    from agents.outliner import _cards_in_order
    agendas = [a for a in _script_scope(script)[1] if str(a).strip()]
    kind = (payload.card_type or "concept").strip().lower()
    if kind not in _card_fields.KINDS:
        raise HTTPException(status_code=422, detail="A new card can be a concept, walkthrough, problem, quiz, announcement, instructor note or custom section.")
    where = str(payload.position or "after").strip().lower()
    if where not in ("before", "after"):
        raise HTTPException(status_code=422, detail="Choose before or after.")
    title = re.sub(r"\s+", " ", payload.title or "").strip()
    learn = re.sub(r"[ \t]+", " ", (payload.learn or "")).strip()
    note_kind = kind in NOTE_KINDS
    if note_kind and (not learn or not title):
        raise HTTPException(status_code=422, detail="Give the card a title and write what it says." if not title and not learn else ("Give the card a title." if not title else "Write what it says."))
    if not note_kind and len(learn.split()) < 3:
        raise HTTPException(status_code=422, detail="Say what this card should cover, in at least one clear sentence.")
    if len(learn) > 1500:
        raise HTTPException(status_code=422, detail="Keep it under 1500 characters.")
    details = _card_fields.clean_details(kind, payload.details)
    item = (payload.agenda_item or "").strip() or None
    if item and item not in agendas:
        raise HTTPException(status_code=422, detail="Pick one of this class's agenda items.")
    level = (payload.level or "").strip().lower() or None
    if level and level not in _LEVELS_OK:
        raise HTTPException(status_code=422, detail="Level can be beginner or advanced.")
    lo, hi, _default = _card_fields.KINDS[kind]["minutes"]
    return _apply_derived({"kind": kind, "note_kind": note_kind, "after": int(payload.after_card_index) - (1 if where == "before" else 0), "title": title, "learn": learn,
                           "item": None if note_kind else item, "extra": False, "level": None if note_kind else level, "details": details,
                           "code": False, "image_kind": None, "image_note": "", "minutes": float(payload.minutes or _default), "cards": _cards_in_order(outline)})


def _plain_plan_note(req: dict) -> str:
    """The plan note made only from the SME's own words: the AI is not needed, and nothing is added that the SME did not say."""
    return _card_fields.plain_note(req["kind"], req["learn"], req["details"])


def _apply_derived(req: dict) -> dict:
    """What follows from the details: whether the card carries code, and the image to plan."""
    d = req["details"]
    req["code"] = d.get("code") == "yes"
    req["image_kind"] = d.get("image") if d.get("image") in ("diagram", "image", "animation") else None
    req["image_note"] = d.get("imagenote", "")
    return req


def _fallback_title(req: dict) -> str:
    first = re.sub(r"\s+", " ", req["learn"]).strip()
    return (first[:70].rstrip(" ,.;:") + ("..." if len(first) > 70 else "")).strip() or "New card"


def _compose_card(script, req: dict) -> tuple:
    """(title, plan note, what is missing or None, info, details, agenda item). One AI request turns the SME's instruction into the whole outline card: its title (unless the SME typed one), its plan note and the details a
    card of this kind needs (the sample input, the steps, the code language, the image and so on). It may use only the instruction, the class and the cards around the new one, leaves a detail empty when they do not
    support it, and never invents a date, a name or a fact. The SME's title, agenda item, level and minutes are never changed. A note kind is the SME's own text: no AI. With the AI off, the SME's words are the plan."""
    title = req["title"] or _fallback_title(req)
    plain = _plain_plan_note(req)
    if req["note_kind"]:
        return title, plain, None, [], {}, None
    if not (llm_configured() and os.getenv("EXECUTION_MODE", "hybrid") != "mock"):
        return title, plain, None, ["The AI is off, so the card was made from your words, as you wrote them."], {}, req["item"]
    cards, after = req["cards"], req["after"]
    before = cards[after - 1] if 1 <= after <= len(cards) else {}
    nxt = cards[after] if after < len(cards) else {}
    fields = _card_fields.suggest_fields(req["kind"])
    spec = "\n".join(f'- "{f["key"]}": {f["label"]}' + (" (one of: " + ", ".join(o[0] for o in f["options"]) + ")" if f["type"] == "select" else " (short text)") for f in fields)
    prompt = ("You write ONE new card of a live class outline from what the SME asked for. The SME has decided where it goes, what kind it is, its agenda item, its minutes and its level.\n"
              f"CLASS: {_script_scope(script)[0]}\nKIND OF CARD: {_card_fields.KINDS[req['kind']]['label']}, {req['minutes']:g} minutes, level {req['level'] or 'as the cards around it'}.\n" +
              (f"AGENDA ITEM: {req['item']}\n" if req["item"] else f"THE CLASS'S AGENDA ITEMS: {json.dumps([a for a in _script_scope(script)[1] if str(a).strip()], ensure_ascii=False)}\n") +
              f"THE CARD BEFORE IT: {before.get('title') or '(none)'}\nTHE CARD AFTER IT: {nxt.get('title') or '(none)'}\n"
              + (f"TITLE (the SME's own, keep it exactly): {req['title']}\n" if req["title"] else "") +
              f"WHAT THE SME WANTS THE CARD TO COVER: {req['learn']}\n" +
              (_script_settings.prompt_block(script) + "\n" if _script_settings.prompt_block(script) else "") + "\n"
              "Write: " + ("" if req["title"] else "a short plain title (at most 12 words); ") + ("" if req["item"] else "which agenda item the card serves (copy one exactly from the list, or null if none fits); ") + "a plan note of one to three short sentences in simple English saying what the card will teach or ask and how; and these details, briefly "
              f"and realistically:\n{spec}\n"
              "Rules: use ONLY what the SME asked for, the class and the neighbouring cards. Do not add a topic, an example, a number or a fact they did not give, and do not add a comparison, a second example, an "
              "extra step or a 'better way': if the SME's instruction is short, the plan note is short. Give an empty string for a detail their words do not "
              "support, and never invent a date, a name or a fact. For a choice, answer with one of the listed values. If what the SME gave is too thin to plan a real card, set plan_note to null and say in `missing` what "
              "the card should cover.\n"
              'Return ONLY JSON: {"title": string, "agenda_item": string or null, "plan_note": string or null, "missing": string or null, "details": {"<key>": "<value>"}}')
    try:
        got = call_llm_json(messages=[{"role": "user", "content": prompt}], max_tokens=1000, temperature=0.2, agent="outline_assist", script_id=script.id)
    except LLMUnavailable:
        raise
    except Exception as e:
        print(f"Card by the AI failed ({str(e)[:100]})")
        return title, plain, None, ["The AI did not answer, so the card was made from your words, as you wrote them."], {}, req["item"]
    if not isinstance(got, dict):
        return title, plain, None, ["The AI did not answer clearly, so the card was made from your words, as you wrote them."], {}, req["item"]
    note = re.sub(r"\s+", " ", str(got.get("plan_note") or "")).strip()
    if not note:
        return title, plain, (str(got.get("missing") or "").strip()[:300] or "Add a little more about what this card should cover."), [], {}, req["item"]
    picked = str(got.get("agenda_item") or "").strip()
    chosen = req["item"] or (picked if picked in _script_scope(script)[1] else None)             # the AI may pick only one of the class's own agenda items
    named = req["title"] or re.sub(r"\s+", " ", str(got.get("title") or "")).strip()[:140] or title
    return named, note[:500], None, [], _card_fields.clean_suggestions(req["kind"], got.get("details")), chosen


def _title_words(text: str) -> set:
    from agents.rule_checker import words
    return {w for w in words(text or "") if len(w) > 2}


def _find_overlaps(script, outline: dict, req: dict, plan_note: str) -> list:
    """What the new card would repeat, found BEFORE it is added, as [{"kind": "card"|"class", "card_index"|"number", "title", "reason"}]: (1) a card with almost the same title, (2) a later or an earlier class
    of the module that teaches this (the word check), and (3) one small AI request comparing the new card with the summary of every existing card and the agenda of the other classes, which catches the same ground
    in different words. Another card for the same agenda item is NOT a repeat by itself: an agenda item often has several cards (a concept, a walkthrough, a quiz), so it is only mentioned after the add.
    A note kind (announcement, note, custom) is not checked. Reads only."""
    import copy
    from sqlalchemy.orm import object_session
    from agents.outliner import _cards_in_order, add_card, card_is_protected
    if req["note_kind"]:
        return []
    cards = req["cards"]
    found, seen = [], set()

    def add_found(f):
        key = (f["kind"], f.get("card_index") or f.get("number"))
        if key not in seen and len(found) < 4:
            seen.add(key); found.append(f)
    mine = _title_words(req["title"])
    for n, c in enumerate(cards, 1):
        if card_is_protected(c, cards[:n - 1]) or c.get("card_type") in ("welcome", "agenda", "faq", "recap"):
            continue
        theirs = _title_words(c.get("title"))
        if len(mine & theirs) >= 2 and len(mine & theirs) / max(1, len(mine | theirs)) >= 0.6:
            add_found({"kind": "card", "card_index": n, "title": c.get("title"), "reason": "Its title is almost the same as the new card's."})
    try:
        temp = copy.deepcopy(outline)
        new = add_card(temp, req["after"], req["title"], req["kind"], req["minutes"], req["item"])
        new["teaching_shape_note"] = req["learn"]
        for f in _outline_overlaps(script, temp):
            if f.get("card_title") == req["title"] and f.get("kind") in ("upcoming", "past") and f.get("class_number"):
                add_found({"kind": "class", "number": f["class_number"], "title": f.get("class_title"), "reason": f["note"]})
    except ValueError:
        pass
    if llm_configured() and os.getenv("EXECUTION_MODE", "hybrid") != "mock":
        existing = [(n, c) for n, c in enumerate(cards, 1) if c.get("card_type") in ("concept", "problem", "walkthrough", "quiz")]
        lines = [f'{n}. [{c.get("card_type")}] {c.get("title")}: {(_card_description(outline, c) or c.get("teaching_shape_note") or "")[:220]}' for n, c in existing][:40]
        classes = _continuity_context(script, object_session(script))
        other = [f'Class {u["number"]} "{u["title"]}": {"; ".join(u["items"][:6])}' for u in classes.get("upcoming", []) if u.get("items")][:10]
        prompt = (f"A teacher is adding ONE new card to a lecture outline. Does it repeat something already planned?\nNEW CARD: [{req['kind']}] {req['title']}\nWHAT IT COVERS: {req['learn']}\nITS PLAN: {plan_note}\n\n"
                  "EXISTING CARDS (number. [type] title: what it covers):\n" + "\n".join(lines) + ("\n\nLATER CLASSES OF THE SAME MODULE (they teach these topics, so this class must not):\n" + "\n".join(other) if other else "") +
                  "\n\nFlag an existing card only when the new card would teach mostly the SAME points as it: set same_points to true only then. A related card that takes a different angle, goes deeper or covers more "
                  "is NOT overlap: set same_points to false for it, or leave it out. Flag a later class only when the new card teaches a topic listed for it. Give at most 3 flags, each with a reason of at most 20 words.\n"
                  'Return ONLY JSON: {"cards": [{"card_index": number, "same_points": true or false, "reason": string}], "classes": [{"number": number, "same_points": true or false, "reason": string}]}')
        try:
            got = _check_llm_json(messages=[{"role": "user", "content": prompt}], max_tokens=500, temperature=0.0, agent="outline_overlap_check", script_id=script.id)
        except Exception as e:                     # the check is extra: when it cannot run the card is added as before
            print(f"Overlap check skipped: {str(e)[:100]}")
            got = None
        if isinstance(got, dict):
            by_index = {n: c for n, c in existing}
            weak = re.compile(r"goes? deeper|different angle|different focus|differs? from|more in.?depth|takes? a different", re.I)       # a reason that admits a difference is not a repeat
            for f in got.get("cards") or []:
                n = f.get("card_index") if isinstance(f, dict) else None
                if isinstance(n, int) and n in by_index and f.get("same_points") is True and str(f.get("reason") or "").strip() and not weak.search(str(f["reason"])):
                    add_found({"kind": "card", "card_index": n, "title": by_index[n].get("title"), "reason": str(f["reason"]).strip()[:200]})
            numbers = {u["number"]: u for u in classes.get("upcoming", [])}
            for f in got.get("classes") or []:
                n = f.get("number") if isinstance(f, dict) else None
                if isinstance(n, int) and n in numbers and f.get("same_points") is True and str(f.get("reason") or "").strip() and not weak.search(str(f["reason"])):
                    add_found({"kind": "class", "number": n, "title": numbers[n].get("title"), "reason": str(f["reason"]).strip()[:200]})
    return found


@app.post("/api/scripts/{script_id}/outline/cards", response_model=OutlineResponse)
def add_outline_card(script_id: int, payload: OutlineCardAddRequest, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """The SME adds a card to the outline, before or after the card they pick, by saying what it should cover. The AI writes the whole outline card from that (its title, plan note and details) and it is
    added at once; the SME's agenda item, level and minutes are kept. The other cards are NOT trimmed: the class may now be over its length, and the time message says by how much. Changes after that are made
    on the card itself (Edit, Chat, Delete)."""
    bind_usage_script(script_id)
    script, outline = _outline_for_edit(script_id, db)
    from agents.outliner import add_card, refresh_plan, _cards_in_order
    from agents.image_gen import images_enabled
    req = _clean_add_request(script, outline, payload)
    if req["kind"] == "quiz" and not req["item"]:                 # a quiz checks the card it follows: it takes that card's agenda item, not one the AI matches by a word like "Quizzes"
        before_cards = req["cards"][:max(0, req["after"])]
        prev = next((c for c in reversed(before_cards) if c.get("card_type") in ("concept", "problem", "walkthrough") and (c.get("agenda_items") or [])), None)
        if prev:
            req["item"] = str(prev["agenda_items"][0])
    note = (payload.plan_note or "").strip()
    title, info = req["title"] or _fallback_title(req), []
    if not note:
        title, note, missing, info, drafted, chosen = _compose_card(script, req)
        if missing:
            raise HTTPException(status_code=422, detail=missing)
        req["item"] = chosen
        if not chosen and not req["note_kind"]:
            info = info + ["No agenda item fitted this card, so it is not tied to one. You can change that by editing the card."]
        for k, v in drafted.items():
            if not req["details"].get(k) or req["details"].get(k) in ("no", "none", "any"):
                req["details"][k] = v
        _apply_derived(req)
    req["title"] = title
    if payload.merge_into:                                         # the SME chose to put the new points on an existing card instead of adding one
        target = next((c for n, c in enumerate(req["cards"], 1) if n == int(payload.merge_into)), None)
        if target is None or target.get("card_type") not in ("concept", "problem", "walkthrough"):
            raise HTTPException(status_code=422, detail="The new points can only be added to a concept, problem or walkthrough card.")
        target["teaching_shape_note"] = ((target.get("teaching_shape_note") or "").rstrip(" .") + ". Also cover: " + re.sub(r"\s+", " ", note).strip())[:700]
        extra = list((target.get("sme_inputs") or {}).get("also_covers") or []) + [req["learn"]]
        target["sme_inputs"] = {**(target.get("sme_inputs") or {}), "also_covers": extra[-5:]}
        _write_card_summaries(script, outline)
        script.outline_json = json.dumps(outline)
        db.commit()
        resp = get_script_outline(script_id, _actor, db)
        resp.edit_notes = [f'Added the new points to Card {payload.merge_into} "{target.get("title")}". No new card was added, and its minutes are unchanged.']
        return resp
    if not payload.confirm_overlap:                                # look for a repeat BEFORE anything is added; the SME decides what to do with it
        found = _find_overlaps(script, outline, req, note)
        if found:
            raise HTTPException(status_code=409, detail={"overlaps": found, "draft": {"title": title, "plan_note": note, "details": {k: v for k, v in req["details"].items() if v}, "agenda_item": req["item"]}})
    try:
        card = add_card(outline, req["after"], title, req["kind"], req["minutes"], req["item"])
    except ValueError as err:
        raise HTTPException(status_code=422, detail=err.args[0] if err.args else "Could not add the card.")
    card["teaching_shape_note"] = (f"Added by the SME: {card['title']}. " + re.sub(r"\s+", " ", note))[:700]
    card["sme_inputs"] = {"kind": req["kind"], "covers": req["learn"], **{k: v for k, v in req["details"].items() if v}}          # the writer is given these when it writes the card
    if req["level"] and not req["note_kind"]:
        card["level"] = card["sme_level"] = req["level"]
    card["has_code"] = bool(req["code"])
    if req["image_kind"] and not req["note_kind"]:
        kind_ = "diagram" if (req["image_kind"] == "image" and not images_enabled()) else req["image_kind"]
        taken = {str(v.get("visual_id")) for v in (outline.get("visual_cards") or [])}
        n = 1
        while f"V{n:02d}" in taken:
            n += 1
        vid = f"V{n:02d}"
        prompt = req["image_note"] or f"Show the main idea of \"{card['title']}\"."
        outline.setdefault("visual_cards", []).append({"visual_id": vid, "parent_card_id": card["card_id"], "kind": kind_, "title": prompt[:70], "prompt": prompt[:400], "elements": [],
                                                       "serves_agenda_items": [req["item"]] if req["item"] else [], "serves_outcomes": [], "status": "planned"})
        card["visuals_planned"] = [vid]
    outline["total_duration_sec"] = sum(int(c.get("duration_sec") or 0) for c in _cards_in_order(outline))
    refresh_plan(outline)
    _write_card_summaries(script, outline)
    script.outline_json = json.dumps(outline)
    db.commit()
    others = [f'Card {n} "{c.get("title")}"' for n, c in enumerate(_cards_in_order(outline), 1)
              if c is not card and req["item"] and req["item"] in (c.get("agenda_items") or []) and c.get("card_type") in ("concept", "problem", "walkthrough")][:3]
    resp = get_script_outline(script_id, _actor, db)
    resp.edit_notes = info + [f'Added "{card["title"]}" ({round(int(card["duration_sec"]) / 60.0, 1)} min). The other cards were not changed.'] + \
        ([f'Other cards for the same agenda item: {", ".join(others)}.'] if others else [])
    return resp


@app.get("/api/scripts/{script_id}/outline/cards/{card_index}/delete-preview")
def outline_delete_preview(script_id: int, card_index: int, _actor: User = Depends(script_guard(False)), db: Session = Depends(get_db)):
    """What deleting this outline card would also take with it, and which agenda items would be left without a teaching card, so the screen can warn before anything is deleted."""
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script or not script.outline_json:
        raise HTTPException(status_code=404, detail="No outline found for this script")
    outline = json.loads(script.outline_json)
    from agents.outliner import _cards_in_order, card_is_protected, related_cards, uncovered_after
    cards = _cards_in_order(outline)
    if not 1 <= card_index <= len(cards):
        raise HTTPException(status_code=404, detail="That card is not in the outline.")
    card = cards[card_index - 1]
    related = related_cards(outline, card_index)
    agendas = [a for a in _script_scope(script)[1] if str(a).strip()]
    planned = [v for v in (outline.get("visual_cards") or []) if v.get("parent_card_id") == card.get("card_id")]
    return {"card_index": card_index, "title": card.get("title"), "protected": card_is_protected(card, cards[:card_index - 1]), "related": related,
            "images": [{"visual_id": v.get("visual_id"), "title": v.get("title")} for v in planned],
            "uncovered_agenda_items": uncovered_after(outline, [card_index] + [r["card_index"] for r in related], agendas)}


@app.delete("/api/scripts/{script_id}/outline/cards/{card_index}", response_model=OutlineResponse)
def delete_outline_card(script_id: int, card_index: int, with_related: bool = False, rebalance: bool = True, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """The SME deletes a card from the outline. With `with_related`, the quiz cards that test only this card go too. No AI call: the freed minutes go to the other cards, and the checks say if an
    agenda item or outcome is left without a card."""
    script, outline = _outline_for_edit(script_id, db)
    from agents.outliner import delete_card, related_cards
    gone = [{"card_index": card_index}]
    if with_related:
        gone += related_cards(outline, card_index)
    removed = []
    try:
        for r in sorted(gone, key=lambda x: -x["card_index"]):                 # the highest number first, so the numbers of the others do not move
            removed.append(delete_card(outline, r["card_index"]).get("title"))
    except ValueError as err:
        raise HTTPException(status_code=422, detail=str(err))
    if rebalance:
        _finish_card_edit(script, outline, [], db)
    else:                                                          # an Undo of an add: the other cards were never changed, so they are not changed now either
        from agents.outliner import refresh_plan, _cards_in_order
        outline["total_duration_sec"] = sum(int(c.get("duration_sec") or 0) for c in _cards_in_order(outline))
        refresh_plan(outline)
        script.outline_json = json.dumps(outline)
        db.commit()
    resp = get_script_outline(script_id, _actor, db)
    resp.edit_notes = ["Deleted: " + "; ".join(f'"{t}"' for t in reversed(removed)) + ". Their minutes went to the other cards."]
    return resp


@app.post("/api/scripts/{script_id}/cards")
def add_written_card(script_id: int, payload: ScriptCardAddRequest, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """The SME adds a section of their own to a written script: an announcement, a note for the instructor, or any other section. The SME writes its text; there is no AI call.
    It goes after the card they pick (never before the agenda card or after the recap), the other cards give up a little time so the class keeps its length, and the plan gets it too."""
    from agents.outliner import NOTE_LIKE_TYPES, add_card as _outline_add, refresh_plan
    from agents.shared_context import LIMITS, word_budget
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")
    kind = (payload.card_type or "").strip().lower()
    title = re.sub(r"\s+", " ", payload.title or "").strip()
    text = (payload.text or "").strip()
    if kind not in NOTE_LIKE_TYPES:
        raise HTTPException(status_code=422, detail="A section can be an announcement, an instructor note or a custom section.")
    if not title or len(title) > 140:
        raise HTTPException(status_code=422, detail="Give the section a title of up to 140 characters.")
    if not text or len(text) > 4000:
        raise HTTPException(status_code=422, detail="Write what the section says, in up to 4000 characters.")
    rows = db.query(ScriptCard).filter(ScriptCard.script_id == script_id).order_by(ScriptCard.card_index).all()
    phase_of = lambda r: str(r.pedagogical_phase or "").lower().replace(" ", "_")
    lo = 0
    for r in rows:
        if phase_of(r) in ("instructor_note", "welcome", "agenda", "faq"):
            lo += 1
        else:
            break
    hi = len(rows) - (1 if rows and phase_of(rows[-1]) == "recap" else 0)
    if not lo <= int(payload.after_card_index) <= hi:
        raise HTTPException(status_code=422, detail="A new section goes after the agenda card and before the recap.")
    after = int(payload.after_card_index)
    lo_m, hi_m = LIMITS["note_card_minutes"]
    mins = round(max(lo_m, min(hi_m, float(payload.minutes or lo_m))), 1)
    try:
        outline = json.loads(script.outline_json) if script.outline_json else None
    except ValueError:
        outline = None
    planned_before = [c for _sid, c in _outline_card_list(outline)] if isinstance(outline, dict) and outline.get("sections") else []
    in_step = len(planned_before) == len(rows)
    from agents.card_history import SKIP as _SKIP_HISTORY
    db.info[_SKIP_HISTORY] = True
    for r in sorted((r for r in rows if r.card_index > after), key=lambda r: -r.card_index):
        r.card_index += 1
    phase = {"announcement": "Announcement", "instructor_note": "Instructor_Note", "custom": "Custom"}[kind]
    new = ScriptCard(script_id=script_id, card_index=after + 1, title=title, duration_mins=mins, pedagogical_phase=phase, content_script=text,
                     target_words=word_budget(mins, _script_profile(script))[0], is_approved=False)
    db.add(new)
    db.flush()
    ordered = sorted(rows + [new], key=lambda r: r.card_index)
    if in_step:
        pc = _outline_add(outline, after, title, kind, mins)
        _rebalance_total(outline, int(script.duration_minutes), pinned=[pc])
        refresh_plan(outline)
        planned = [c for _sid, c in _outline_card_list(outline)]
        for r, plan_card in zip(ordered, planned):
            r.duration_mins = round(float(plan_card.get("duration_sec") or 0) / 60.0, 1)
            r.target_words = word_budget(r.duration_mins, _script_profile(script), r.pedagogical_phase)[0]
        outline["total_duration_sec"] = sum(int(c.get("duration_sec") or 0) for c in planned)
        script.outline_json = json.dumps(outline)
    db.flush()
    db.info.pop(_SKIP_HISTORY, None)
    _refresh_agenda_card(db, script)
    _reopen_if_approved(db, script_id, _actor)
    db.commit()
    return {"status": "ADDED", "card_index": after + 1, "cards": len(ordered), "plan_followed": in_step, "total_minutes": round(sum(float(r.duration_mins or 0) for r in ordered), 1)}


@app.delete("/api/scripts/{script_id}/cards/{card_index}")
def delete_written_card(script_id: int, card_index: int, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """The SME deletes a card that is already written. No AI call. The card, its pictures and its undo history go; the cards after it move up one number; the plan loses the card too;
    its minutes go to the other cards so the class keeps its length. The reply names any agenda item left without a card. The opening cards and the recap cannot be deleted."""
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")
    rows = db.query(ScriptCard).filter(ScriptCard.script_id == script_id).order_by(ScriptCard.card_index).all()
    card = next((r for r in rows if r.card_index == card_index), None)
    if card is None:
        raise HTTPException(status_code=404, detail="Card not found")
    from agents.outliner import card_is_protected, delete_card as _outline_delete, refresh_plan
    kind = str(card.pedagogical_phase or "").lower().replace(" ", "_")
    if card_is_protected({"card_type": kind, "title": card.title}, [{"card_type": str(r.pedagogical_phase or "").lower().replace(" ", "_")} for r in rows if r.card_index < card_index]):
        raise HTTPException(status_code=422, detail="The opening cards and the recap stay in every class. Edit this card instead.")
    if len(rows) <= 3:
        raise HTTPException(status_code=422, detail="A class needs more than three cards, so this card cannot be deleted.")
    gone_title, gone_id = card.title, card.id
    try:
        outline = json.loads(script.outline_json) if script.outline_json else None
    except ValueError:
        outline = None
    planned_before = [c for _sid, c in _outline_card_list(outline)] if isinstance(outline, dict) and outline.get("sections") else []
    in_step = len(planned_before) == len(rows)                       # the plan has one card for each written card, so it can follow
    served = [str(a) for a in (planned_before[card_index - 1].get("agenda_items") or [])] if in_step else []
    from agents.card_history import SKIP as _SKIP_HISTORY
    db.info[_SKIP_HISTORY] = True                                    # moving the cards up and giving them minutes is not a change to their words: no Undo entry for it
    db.query(CardHistory).filter(CardHistory.card_id == gone_id).delete(synchronize_session=False)
    db.delete(card)                                                  # its pictures go with it
    db.flush()
    rest = [r for r in rows if r.id != gone_id]
    for n, r in enumerate(rest, start=1):
        r.card_index = n
    uncovered = []
    if in_step:
        _outline_delete(outline, card_index)
        _rebalance_total(outline, int(script.duration_minutes), pinned=[])
        refresh_plan(outline)
        planned = [c for _sid, c in _outline_card_list(outline)]
        from agents.shared_context import word_budget
        profile = _script_profile(script)
        for r, pc in zip(rest, planned):
            r.duration_mins = round(float(pc.get("duration_sec") or 0) / 60.0, 1)
            r.target_words = word_budget(r.duration_mins, profile, r.pedagogical_phase)[0]
        outline["total_duration_sec"] = sum(int(pc.get("duration_sec") or 0) for pc in planned)
        script.outline_json = json.dumps(outline)
        still = " ".join(str(a) for pc in planned for a in (pc.get("agenda_items") or []))
        uncovered = [a for a in served if a and a not in still]
    db.flush()
    db.info.pop(_SKIP_HISTORY, None)
    _refresh_agenda_card(db, script)                                 # the written agenda card states the new times
    _reopen_if_approved(db, script_id, _actor)
    db.commit()
    return {"status": "DELETED", "deleted": gone_title, "cards": len(rest), "plan_followed": in_step, "uncovered_agenda_items": uncovered,
            "total_minutes": round(sum(float(r.duration_mins or 0) for r in rest), 1)}


@app.get("/api/scripts/{script_id}/outline", response_model=OutlineResponse)
def get_script_outline(script_id: int, _actor: User = Depends(script_guard(False)), db: Session = Depends(get_db)):
    """Retrieves the currently saved card outline for a script."""
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")
    if not script.outline_json:
        raise HTTPException(status_code=404, detail="No outline found for this script")

    outline_data = json.loads(script.outline_json)
    if isinstance(outline_data, dict):
        from agents.outliner import refresh_plan
        _snap_to_sme_agenda(script, outline_data)                       # the agenda lines show the SME's own agenda, whatever language the plan was worded in
        _planned_now = [c for _sid, c in _outline_card_list(outline_data)]
        for _r in db.query(ScriptCard).filter(ScriptCard.script_id == script.id).all():        # the plan the SME reads shows each written card as it is now, whenever it changed
            if 1 <= _r.card_index <= len(_planned_now) and (_r.content_script or "").strip():
                _apply_card_to_plan_entry(_planned_now[_r.card_index - 1], _r)
        refresh_plan(outline_data)                                      # what is shown is the plan of the cards as they are now
    sections = outline_data.get("sections", []) if isinstance(outline_data, dict) else []
    cls = script.class_entity
    effective_title = script.custom_class_title or (cls.title if cls else "Lecture Script")

    flat_cards = []
    card_idx = 1
    if sections:
        for sec in sections:
            for c in sec.get("cards", []):
                dur_mins = round(c.get("duration_sec", 300) / 60.0, 1)
                agendas_preview = ", ".join(c.get("agenda_items", [])) if c.get("agenda_items") else ""
                concept_val = agendas_preview or c.get("teaching_shape_note") or c.get("title", "")
                if concept_val == "Why -> What -> How -> Where -> What breaks":
                    concept_val = c.get("title", "")

                flat_cards.append({
                    "card_index": card_idx,
                    "title": c.get("title", f"Card {card_idx}"),
                    "duration_mins": dur_mins,
                    "pedagogical_phase": c.get("card_type", "Concept").title(),
                    "key_concept": concept_val,
                    "visual_type": "mermaid" if c.get("visuals_planned") else "none",
                "level": c.get("level"), "has_code": c.get("has_code"), "description": _card_description(outline_data, c)
                })
                card_idx += 1
    elif isinstance(outline_data, list):
        flat_cards = outline_data

    total_target = float(script.duration_minutes)
    total_shown, time_note = _outline_minutes(flat_cards, total_target)

    return OutlineResponse(
        script_id=script.id,
        class_title=effective_title,
        total_duration_mins=total_shown, time_check=time_note,
        total_cards=len(flat_cards),
        cards=flat_cards,
        sections=sections,
        visual_cards=outline_data.get('visual_cards') if isinstance(outline_data, dict) else None,
        checks=_outline_checks(script, outline_data),
        overlap_flags=_outline_overlaps(script, outline_data),
        plan_summary=outline_data.get("plan_summary") if isinstance(outline_data, dict) else None,
        agenda_items=[a for a in _script_scope(script)[1] if str(a).strip()],
        continuity=_continuity_summary(script, db),
        running_example=outline_data.get("running_example") if isinstance(outline_data, dict) else None,
        examples=outline_data.get("examples") if isinstance(outline_data, dict) else None, examples_unused=outline_data.get("examples_unused") if isinstance(outline_data, dict) else None,
        assumptions=outline_data.get("assumptions") if isinstance(outline_data, dict) else None,
        language_stale=_stale_language_parts(db, script, outline_data),
        overlap_analysis="Loaded active outline."
    )

def _save_flat_edits(script, modified_cards):
    """The outline screen sends its cards as a flat list. Fold the edits into the structured outline instead of replacing it, so the
    sections, running example, agenda mapping and visual cards (everything the Writer is prompted with) are kept. The minutes the SME set stay as set, and the other
    cards take up the difference so the class still adds up to its length."""
    from agents.outliner import apply_flat_edits
    import copy
    edits = [c.dict() for c in modified_cards]
    try:
        current = json.loads(script.outline_json) if script.outline_json else None
    except ValueError:
        current = None
    if isinstance(current, dict) and current.get("sections"):
        from agents.outliner import finalize_plan
        before = copy.deepcopy(current)
        from agents.outliner import quiz_placement
        with quiz_placement(_quiz_after_for(script)):
            edited = finalize_plan(apply_flat_edits(current, edits), script.content_mix_beginner, script.code_ratio, reorder=not script.cards, agendas=_script_scope(script)[1])
        _rebalance_total(edited, int(script.duration_minutes), pinned=_changed_minutes(before, edited))
        _write_card_summaries(script, edited)
        script.outline_json = json.dumps(edited)
    else:
        script.outline_json = json.dumps(edits)          # an older flat outline has no structure to keep


def _save_edited_sections(script, sections, normalise_visuals: bool = False):
    """Sections sent back whole by the SME's edit: kept as sent, then the minutes are brought back to the class length (the cards whose time changed keep it)."""
    import copy
    curr = json.loads(script.outline_json) if script.outline_json else {}
    before = copy.deepcopy(curr)
    curr["sections"] = sections
    if normalise_visuals:
        from agents.outliner import normalize_visual_cards
        curr = normalize_visual_cards(curr)
    _rebalance_total(curr, int(script.duration_minutes), pinned=_changed_minutes(before, curr))
    _write_card_summaries(script, curr)
    script.outline_json = json.dumps(curr)


_REDO_WORDS = re.compile(r"\b(reproduce|regenerate|re-?generate|redo|re-?create|remake|rewrite|redraft|re-?draft|refresh|redesign|re-?plan|again|differently|new version|fresh)\b", re.I)
_CARD_NUMBERS = re.compile(r"\bcards?\s*(?:no\.?\s*|number\s*|#\s*)?(\d{1,2}(?:\s*(?:,|and|&)\s*\d{1,2})*)", re.I)


def _redo_targets(feedback: str, old_cards: list) -> list:
    """The card numbers the SME names with a "make it again" word ("reproduce card 8"): these must come back different. Empty when no such word is used."""
    if not feedback or not _REDO_WORDS.search(feedback):
        return []
    nums = []
    for m in _CARD_NUMBERS.finditer(feedback):
        nums += [int(x) for x in re.findall(r"\d+", m.group(1))]
    return [n for n in dict.fromkeys(nums) if 1 <= n <= len(old_cards)]


def _redo_lines(nums: list, old_cards: list) -> list:
    return [f"- Card {n} (\"{old_cards[n - 1].get('title')}\") must come back DIFFERENT: a new title and a new plan note for the same agenda item(s), the same type and about the same minutes. "
            f"Do NOT return it as it is now." for n in nums]


def _norm_title(t) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(t or "").lower()).strip()


def _outline_misses(named: list, old_cards: list, new_outline) -> list:
    """What the SME asked that the new outline plainly did not do, judged by code: a card named with a "make it again" word that came back with the same title."""
    new_titles = {_norm_title(c.get("title")) for _sid, c in _outline_card_list(new_outline)} if isinstance(new_outline, dict) else set()
    return [f"Card {n} (\"{old_cards[n - 1].get('title')}\") came back unchanged." for n in named if _norm_title(old_cards[n - 1].get("title")) in new_titles]


def _ai_outline_check(script_id: int, instruction: str, old_outline, new_outline) -> list:
    """One small request: did the new outline do what the SME asked? Returns what is missing, or [] when it is done (or when the check could not run)."""
    from agents.outliner import outline_digest
    prompt = (f"An SME asked an outline planner to change a lecture outline.\nSME INSTRUCTION: {instruction}\n\nOUTLINE BEFORE:\n{outline_digest(old_outline)}\n\nOUTLINE AFTER:\n{outline_digest(new_outline)}\n\n"
              "This is only an OUTLINE: a plan that lists each card's type, title, topic and minutes. The spoken text of the cards is written later, after the outline is approved, so never count missing card text "
              "as something not done. When the SME asks to redo, reproduce or rewrite a card and its content, that is done when the card has a new title and plan. "
              'Did the AFTER outline do everything the instruction asked, as far as an outline can? Ignore changes that were not asked about. If you are not sure, answer done true. '
              'List in "missing" only things that are really not done and that an outline can show; never list something that was done. '
              'Reply with the JSON object and nothing else, no explanation before or after: {"done": true or false, "missing": ["what is still not done", ...]}')
    try:
        got = _check_llm_json(messages=[{"role": "user", "content": prompt}], max_tokens=300, temperature=0.0, agent="outline_instruction_check", script_id=script_id)
    except Exception as e:                    # the check is extra: when it cannot run the outline stands
        print(f"Outline instruction check skipped: {str(e)[:100]}")
        return []
    if isinstance(got, dict) and got.get("done") is False:
        return [str(x)[:260] for x in (got.get("missing") or [])][:4] or ["the instruction was not fully done"]
    return []


def _outline_that_follows(script_id: int, typed: str, ask: str, named: list, old_cards: list, old_outline, outline, plan) -> tuple:
    """Make sure the SME's instruction was done: judged by code (a card named with "reproduce" must have changed) and by one small AI request. When it was not, the planner is asked once
    more with the exact list of what is missing, and the outline with fewer misses is kept. Returns (outline, what is still not done), so the screen can say so. Best effort."""
    try:
        misses = _outline_misses(named, old_cards, outline) or _ai_outline_check(script_id, typed, old_outline, outline)
        if not misses:
            return outline, []
        retry = plan(ask + "\n\nYOUR LAST ATTEMPT DID NOT DO THIS:\n- " + "\n- ".join(misses) + "\nDo every one of them now, and still keep what the SME did not mention.")
        if isinstance(retry, dict) and retry.get("sections"):
            again = _outline_misses(named, old_cards, retry) or _ai_outline_check(script_id, typed, old_outline, retry)
            if len(again) <= len(misses):
                return retry, again
        return outline, misses
    except LLMUnavailable:
        raise
    except Exception as e:
        print(f"Outline instruction follow-up skipped: {str(e)[:120]}")
        return outline, []


@app.post("/api/scripts/{script_id}/outline/action")
def handle_outline_action(script_id: int, payload: OutlineApprovalRequest, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db), _flight=Depends(single_flight_action())):
    """Human Gate: SME selects [GTG], [Edit], or [ReThink]."""
    bind_usage_script(script_id)       # every model call in this request is recorded against this script
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")

    action = payload.action.upper()
    if action == "GTG":
        if script.regenerate_pending:                               # a revision: the version the Module Owner saw is replaced by the one now written from this outline
            card_ids = [c.id for c in script.cards]
            if card_ids:
                db.query(VisualAsset).filter(VisualAsset.card_id.in_(card_ids)).delete(synchronize_session=False)
            for c in list(script.cards):
                db.delete(c)
            script.regenerate_pending = False
            db.flush()
        script.outline_approved = True
        if payload.modified_sections:
            try:
                _save_edited_sections(script, payload.modified_sections, normalise_visuals=True)
            except Exception as e:
                print(f"Edited sections not saved ({str(e)[:100]})")
        elif payload.modified_cards:
            _save_flat_edits(script, payload.modified_cards)
        _refresh_saved_plan(script)
        db.commit()
        return {"status": "SUCCESS", "message": "Outline locked as GTG. Section-by-section generation unlocked."}

    elif action == "EDIT":
        if payload.modified_sections:
            try:
                _save_edited_sections(script, payload.modified_sections)
            except Exception as e:
                print(f"Edited sections not saved ({str(e)[:100]})")
        elif payload.modified_cards:
            _save_flat_edits(script, payload.modified_cards)
        _refresh_saved_plan(script)
        db.commit()
        return {"status": "SUCCESS", "message": "Outline modifications saved."}

    elif action == "RETHINK":
        script.outline_approved = False
        db.commit()
        # Regenerate with SME rethink feedback
        cls = script.class_entity
        effective_title = script.custom_class_title or (cls.title if cls else "Lecture Script")
        try:
            agendas = json.loads(script.custom_agendas) if script.custom_agendas else (json.loads(cls.agendas) if cls and cls.agendas else [])
        except:
            agendas = [cls.agendas] if cls else []
        from agents.outliner import agenda_from_instruction
        agenda_changed = agenda_from_instruction(payload.revision_feedback, agendas, script.id)       # "change the agenda into ...": the agenda is the class scope, so it is changed here, not left to the outliner
        if agenda_changed:
            script.custom_agendas = json.dumps(agenda_changed)
            db.commit()
            agendas = agenda_changed
        try:
            memory = json.loads(script.previous_script_context) if script.previous_script_context else {}
        except:
            memory = {}

        from agents.shared_context import build_block_a_context
        from agents.outliner import generate_outline as generate_sections_outline

        block_a = build_block_a_context(
            db=db,
            class_id=script.class_id,
            duration_minutes=script.duration_minutes,
            content_mix_beginner=script.content_mix_beginner,
            code_ratio=script.code_ratio,
            custom_title=effective_title,
            custom_agendas=agendas,
            learning_outcomes=_effective_outcomes(script),
            api_docs=script.api_docs,
            reference_urls=script.reference_urls,
            additional_resources=_resources_with_feedback(script),
            previous_script_context=script.previous_script_context
        )
        trk_name = cls.module.track.name if cls and cls.module and cls.module.track else "Core"

        try:
            _old_outline = json.loads(script.outline_json) if script.outline_json else None
        except ValueError:
            _old_outline = None
        def _plan(rethink_text):
            """One planning request and the tool's own rules on its answer."""
            planned = generate_sections_outline(
                class_title=effective_title,
                agendas=agendas,
                duration_minutes=script.duration_minutes,
                content_mix_beginner=script.content_mix_beginner,
                code_ratio=script.code_ratio,
                memory_context=memory,
                block_a_context=block_a,
                learning_outcomes=_effective_outcomes(script),
                additional_resources=_resources_with_feedback(script),
                api_docs=script.api_docs,
                reference_urls=script.reference_urls,
                rethink_feedback=rethink_text,
                rethink=True,
                current_outline=None if agenda_changed else _old_outline,
                earlier_feedback=(_old_outline or {}).get("sme_feedback") if isinstance(_old_outline, dict) else None,
                track=trk_name,
                script_id=script.id,
                profile=_script_profile(script)
            )
            if isinstance(planned, dict) and planned.get("sections"):
                from agents.outliner import shape_outline, min_animations_for
                _first, _prev_mod = _module_start(script, db)
                planned = shape_outline(planned, _script_scope(script)[1], int(script.duration_minutes), program_opening=_program_opening(script),
                                        drop_note=not _program_opening(script), first_of_module=_first, previous_module=_prev_mod, earlier_class=_earlier_title(script, db),
                                        beginner_pct=script.content_mix_beginner, code_ratio=script.code_ratio, kit_topics=_opening_kit_topics(script),
                                        min_animations=min_animations_for(trk_name), class_title=_script_scope(script)[0], outcomes=_script_scope(script)[2], profile=_script_profile(script), quiz_after=_quiz_after_for(script), running_example=_script_settings.of(script)["example"])
            return planned

        typed = (payload.revision_feedback or "").strip()
        old_cards = [c for _sid, c in _outline_card_list(_old_outline)] if isinstance(_old_outline, dict) else []
        named = [] if agenda_changed else _redo_targets(typed, old_cards)           # "reproduce card 8": the card must really come back different
        agenda_text = ("The SME changed the class agenda to exactly the agenda items in the context above. The old outline was planned for a different agenda, so plan the whole outline again "
                       "for these items and do not keep its cards or titles. Plan cards only for these agenda items.")
        ask = agenda_text if agenda_changed else (typed + ("\n" + "\n".join(_redo_lines(named, old_cards)) if named else "") if typed else payload.revision_feedback)
        outline_data = _plan(ask)
        instruction_notes: list = []
        if typed and not agenda_changed and isinstance(outline_data, dict) and outline_data.get("sections"):
            outline_data, instruction_notes = _outline_that_follows(script.id, typed, ask, named, old_cards, _old_outline, outline_data, _plan)
        if isinstance(outline_data, dict) and outline_data.get("sections") and typed:
            outline_data["sme_feedback"] = (((_old_outline or {}).get("sme_feedback") if isinstance(_old_outline, dict) else None) or [])[-4:] + [typed]       # remembered, so the next ReThink keeps honouring what was already asked
        _write_card_summaries(script, outline_data)
        _stamp_plan(script, outline_data)
        script.outline_json = json.dumps(outline_data)
        db.commit()

        flat_cards = []
        card_idx = 1
        sections = outline_data.get("sections", [])
        for sec in sections:
            for c in sec.get("cards", []):
                dur_mins = round(c.get("duration_sec", 300) / 60.0, 1)
                agendas_preview = ", ".join(c.get("agenda_items", [])) if c.get("agenda_items") else ""
                concept_val = agendas_preview or c.get("teaching_shape_note") or c.get("title", "")
                if concept_val == "Why -> What -> How -> Where -> What breaks":
                    concept_val = c.get("title", "")

                flat_cards.append({
                    "card_index": card_idx,
                    "title": c.get("title", f"Card {card_idx}"),
                    "duration_mins": dur_mins,
                    "pedagogical_phase": c.get("card_type", "Concept").title(),
                    "key_concept": concept_val,
                    "visual_type": "mermaid" if c.get("visuals_planned") else "none",
                "level": c.get("level"), "has_code": c.get("has_code"), "description": _card_description(outline_data, c)
                })
                card_idx += 1

        total_target = float(script.duration_minutes)
        total_shown, time_note = _outline_minutes(flat_cards, total_target)

        return OutlineResponse(
            script_id=script.id,
            class_title=effective_title,
            total_duration_mins=total_shown, time_check=time_note,
            total_cards=len(flat_cards),
            cards=flat_cards,
            sections=sections,
            visual_cards=outline_data.get('visual_cards') if isinstance(outline_data, dict) else None,
            checks=_outline_checks(script, outline_data),
        overlap_flags=_outline_overlaps(script, outline_data),
        plan_summary=outline_data.get("plan_summary") if isinstance(outline_data, dict) else None,
        continuity=_continuity_summary(script, db),
            running_example=outline_data.get("running_example"),
            examples=outline_data.get("examples") if isinstance(outline_data, dict) else None, examples_unused=outline_data.get("examples_unused") if isinstance(outline_data, dict) else None,
            assumptions=outline_data.get("assumptions"),
            instruction_notes=instruction_notes or None,
            overlap_analysis=f"ReThink applied with feedback: '{payload.revision_feedback or 'Divergent structure requested'}'"
        )

    raise HTTPException(status_code=400, detail="Invalid action. Must be GTG, Edit, or ReThink.")

@app.post("/api/scripts/{script_id}/outline/card-assist")
def outline_card_assist(
    script_id: int,
    payload: OutlineCardAssistRequest,
    _actor: User = Depends(script_guard(True)),
    db: Session = Depends(get_db)
):
    """
    SME Chat / Prompt Assist for a single outline card before locking GTG.
    Revises the targeted card in place according to SME instructions.
    """
    bind_usage_script(script_id)       # every model call in this request is recorded against this script
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script or not script.outline_json:
        raise HTTPException(status_code=404, detail="Script or outline not found")

    outline_data = json.loads(script.outline_json)
    sections = outline_data.get("sections", [])
    
    # Locate targeted card by card_id or card_index
    target_card = None
    target_sec = None
    curr_idx = 1
    for sec in sections:
        for c in sec.get("cards", []):
            if (payload.card_id and c.get("card_id") == payload.card_id) or (payload.card_index and curr_idx == payload.card_index):
                target_card = c
                target_sec = sec
                break
            curr_idx += 1
        if target_card:
            break

    if not target_card:
        # Fallback if outline is flat cards
        if isinstance(outline_data, list):
            for c in outline_data:
                if c.get("card_index") == payload.card_index:
                    target_card = c
                    break

    if not target_card:
        raise HTTPException(status_code=404, detail="Target outline card not found")

    # Apply inline assist with Claude
    execution_mode = os.getenv("EXECUTION_MODE", "hybrid")
    local_done = local_why = None
    title_before = target_card.get("title")

    if llm_configured() and execution_mode != "mock":
        try:
            import copy
            before_edit = copy.deepcopy(target_card)
            prompt = f"""You are the Outliner Agent assistant.
Revise this outline card based on the SME directive:

CARD TO REVISE:
{json.dumps(target_card, indent=2)}

SME DIRECTIVE:
{payload.user_prompt}
{(chr(10) + _script_settings.prompt_block(script) + chr(10)) if _script_settings.prompt_block(script) else ""}
RULES:
- Keep duration inside the range for the card type: {_assist_ranges()}.
- Use the class's running example as the only example; do not bring in a second, different everyday example. Any analogy is everyday and daily-life, never exotic.
- If the directive changes what the card is about or its title, change teaching_shape_note to match, so the title and the plan note always describe the same thing. Never leave the note about a different topic.
- Return ONLY valid JSON representing the updated card object.
"""
            raw = call_llm_chat(messages=[{"role": "user", "content": prompt}], max_tokens=2000, agent="outline_assist")

            if "```json" in raw:
                raw = raw.split("```json")[1].split("```")[0].strip()
            elif "```" in raw:
                raw = raw.split("```")[1].split("```")[0].strip()
            updated_card = json.loads(raw)
            target_card.update(updated_card)
            _keep_what_was_not_asked(before_edit, target_card, payload.user_prompt)
        except Exception as e:
            print(f"Outline chat: the AI did not answer ({str(e)[:100]}); the local editor was used.")
            local_done = _apply_local_card_directive(target_card, payload.user_prompt)
            local_why = "The AI did not answer"
    else:
        local_done = _apply_local_card_directive(target_card, payload.user_prompt)
        local_why = "The AI is not configured"

    asked_minutes = _minutes_in(payload.user_prompt)
    if asked_minutes is not None:
        target_card["duration_sec"] = int(round(asked_minutes * 60))                    # a time the SME names is set exactly, whatever the AI returned
    _rebalance_after_edit(outline_data, target_card, int(script.duration_minutes))      # the minutes still add up to the class length, and the card is inside its range
    _write_card_summaries(script, outline_data)                                         # the card changed, so its summary is written again
    script.outline_json = json.dumps(outline_data)
    db.commit()
    info = []
    if local_done == "note":
        info.append(f"{local_why}, so your instruction could not be applied to the card. It was saved as a note for the writer: the script will follow it when it is written. Use Regenerate outline, or try the Chat again, to have the card itself changed.")
    if asked_minutes is not None:
        got = round(int(target_card.get("duration_sec") or 0) / 60.0, 1)
        info.append(f"This card now takes {_fmt_minutes(got)}; the other cards took the difference, so the class is still {_fmt_minutes(script.duration_minutes)}." if abs(got - asked_minutes) < 0.05
                    else f"{_fmt_minutes(asked_minutes)} is outside what this kind of card can take, so it was set to {_fmt_minutes(got)}; the other cards took the difference.")
    if target_card.get("title") != title_before and str(target_card.get("card_type") or "").lower() in ("concept", "walkthrough", "problem", "faq"):
        from agents.card_guard import title_vs_plan
        mismatch = title_vs_plan(target_card.get("title") or "", target_card.get("teaching_shape_note") or "", target_card.get("agenda_items") or [])
        if mismatch:
            info.append(mismatch)
    return {"status": "SUCCESS", "message": "Card updated successfully", "updated_card": target_card, "info": info}


def _assist_ranges() -> str:
    from agents.shared_context import LIMITS
    t, q, n = LIMITS["teaching_card_minutes"], LIMITS["quiz_card_minutes"], LIMITS["note_card_minutes"]
    return f"{t[0]}-{t[1]} minutes for concept, problem, walkthrough, faq and recap cards, {q[0]}-{q[1]} for quiz cards, {n[0]}-{n[1]} for instructor note, welcome and agenda cards"


def _keep_what_was_not_asked(before: dict, card: dict, directive: str) -> None:
    """The Chat for a card is asked for one change, but the AI hands the whole card back. Whatever the author's words did not ask about stays as it was: the agenda items and
    outcomes (the author's own), the planned pictures, the duration and the card's id and type."""
    low = (directive or "").lower()
    card["card_id"] = before.get("card_id", card.get("card_id"))
    if not re.search(r"agenda|outcome|objective|learning goal", low):
        card["agenda_items"], card["outcomes"] = before.get("agenda_items", []), before.get("outcomes", [])
    if not re.search(r"diagram|visual|animation|picture|image|chart|figure", low):
        card["visuals_planned"] = before.get("visuals_planned", [])
    if not re.search(r"minute|\bmins?\b|duration|longer|shorter|\btime\b|seconds", low):
        card["duration_sec"] = before.get("duration_sec", card.get("duration_sec"))
    if not re.search(r"\btype\b|\b(turn|change|convert|switch|make)\b[^.]{0,30}\b(into|to|as)\s+an?\s+(quiz|concept|walkthrough|problem|faq|recap)\b|\bmake\s+(?:it|this|this card|the card)\s+an?\s+(quiz|concept|walkthrough|problem|faq|recap)\b", low):
        card["card_type"] = before.get("card_type", card.get("card_type"))


def _rebalance_after_edit(outline_data: dict, edited: dict, target_minutes: int) -> None:
    """After a chat edit of one card: see _rebalance_total."""
    _rebalance_total(outline_data, target_minutes, pinned=[edited])


def _rebalance_total(outline_data: dict, target_minutes: int, pinned: list = (), written: list = ()) -> None:
    """Keep the class adding up to exactly its length after the SME changed the outline. The cards the SME just changed (`pinned`) keep the time they were given, held inside the
    range for their type. The difference goes to the other teaching and quiz cards first, then to the welcome, agenda and note cards, in 6 second steps that keep each card inside its
    range. Only when nothing else has room do the pinned cards give or take the rest. If the class still cannot add up (every card is at its limit), nothing more is forced and
    the outline check says so."""
    from agents.shared_context import LIMITS, TEACHING_CARD_TYPES
    cards = [c for s in outline_data.get("sections", []) or [] for c in s.get("cards", []) or []]
    if not cards:
        return
    teaching_kinds = set(TEACHING_CARD_TYPES)

    from agents.shared_context import is_break_card

    def span(c):
        if is_break_card(c):
            return secs(c), secs(c)                                                      # a break keeps the minutes the agenda gave it
        k = str(c.get("card_type") or "")
        lo, hi = LIMITS["teaching_card_minutes"] if k in teaching_kinds else LIMITS["quiz_card_minutes"] if k == "quiz" else LIMITS["note_card_minutes"]
        return int(lo * 60), int(hi * 60)
    secs = lambda c: int(c.get("duration_sec") or 0)
    for c in pinned:
        lo, hi = span(c)
        c["duration_sec"] = max(lo, min(hi, secs(c) or lo))
    pinned_ids = {id(c) for c in pinned} | {id(c) for c in cards if c.get("added_by_sme")}      # a card the SME added keeps the minutes the SME gave it
    free = [c for c in cards if id(c) not in pinned_ids]
    written_ids = {id(c) for c in written}                                     # a card already written has the words for its minutes: the difference goes to cards not written yet first
    body = [c for c in free if str(c.get("card_type")) in teaching_kinds | {"quiz"}]
    tiers = [[c for c in body if id(c) not in written_ids], [c for c in body if id(c) in written_ids],
             [c for c in free if str(c.get("card_type")) in ("welcome", "agenda", "instructor_note")],
             [c for c in cards if id(c) in pinned_ids]]
    for tier in tiers:
        for _ in range(4000):
            gap = target_minutes * 60 - sum(secs(c) for c in cards)
            if abs(gap) < 3 or not tier:
                break
            up = gap > 0
            room = [(span(c)[1] - secs(c)) if up else (secs(c) - span(c)[0]) for c in tier]
            if max(room) < 6:
                break
            best = max(range(len(tier)), key=lambda k: room[k])
            tier[best]["duration_sec"] = secs(tier[best]) + (6 if up else -6)
    outline_data["total_duration_sec"] = sum(secs(c) for c in cards)
    from agents.outliner import refresh_plan
    refresh_plan(outline_data)                                                  # the plan line follows the minutes


def _changed_minutes(before_outline, after_outline) -> list:
    """The cards of `after_outline` whose planned time differs from the same card (by id) in `before_outline`: what the SME just set by hand."""
    old = {str(c.get("card_id")): int(c.get("duration_sec") or 0) for _sid, c in _outline_card_list(before_outline)} if isinstance(before_outline, dict) else {}
    return [c for _sid, c in _outline_card_list(after_outline) if str(c.get("card_id")) in old and int(c.get("duration_sec") or 0) != old[str(c.get("card_id"))]]


_RENAME_ASK = re.compile(r"(?:\bre-?title(?:\s+(?:this card|the card|this|it))?\s+(?:to|as)|\brename(?:\s+(?:this card|the card|this|it))?\s+(?:to|as)|\b(?:change|set|make)\s+(?:the\s+)?title\s+(?:to|as|into)|\btitle\s*[:=])\s*(.+)$", re.I)


def _apply_local_card_directive(target_card: dict, user_prompt: str) -> str:
    """The card edits that need no AI, used when the AI is off or did not answer: remove a phrase, rename the card, or a time (the time itself is set by the caller).
    Anything else is kept as the SME's own words in the card's plan note, which the writer follows. Returns what was done: "removed", "renamed", "time" or "note"."""
    prompt_lower = user_prompt.lower().strip()

    # 1. Removal directives (e.g. "remove pacing", "remove setup", "remove X")
    if prompt_lower.startswith("remove ") or prompt_lower.startswith("delete "):
        target_term = prompt_lower.replace("remove ", "").replace("delete ", "").strip()
        curr_note = target_card.get("teaching_shape_note", "")
        if target_term in curr_note.lower():
            cleaned = re.sub(re.escape(target_term), "", curr_note, flags=re.IGNORECASE)
            cleaned = cleaned.replace(" ,", ",").replace(",,", ",").strip(" ,.-")
            target_card["teaching_shape_note"] = cleaned
        new_agendas = []
        for ag in target_card.get("agenda_items", []):
            if target_term not in ag.lower():
                new_agendas.append(ag)
            else:
                cleaned_ag = re.sub(re.escape(target_term), "", ag, flags=re.IGNORECASE).strip(" ,.-")
                if cleaned_ag:
                    new_agendas.append(cleaned_ag)
        target_card["agenda_items"] = new_agendas
        return "removed"

    # 2. Title rename directives ("rename this card to X", "change the title to X", "title: X")
    m = _RENAME_ASK.search(user_prompt.strip())
    if m:
        new_title = m.group(1).strip().strip("\"'\u2018\u2019\u201c\u201d").strip()
        if new_title:
            target_card["title"] = new_title[:200]
            return "renamed"

    # 3. A time and nothing else ("make it 5 minutes"): the caller sets it, the instruction is not pasted into the note
    if _minutes_in(user_prompt) is not None:
        rest = re.sub(r"\b(make|set|it|this|card|quiz|to|take|takes|a|the|be|please|exactly|about|around|minutes?|mins?|min|seconds?|secs?|\d+(?:\.\d+)?)\b", " ", _MINUTES_ASK.sub(" ", prompt_lower))
        if len(re.findall(r"[a-z]{2,}", rest)) < 2:
            return "time"

    # 4. Anything else: the SME's own words become the card's plan note, so the writer follows them
    curr_concept = target_card.get("teaching_shape_note", "")
    target_card["teaching_shape_note"] = f"{curr_concept} | {user_prompt}" if curr_concept else user_prompt
    return "note"

# ==============================================================================
# 4. SECTION-BY-SECTION SCRIPT GENERATION & ATTRIBUTES ENRICHMENT
# ==============================================================================

def _card_flow(earlier, start_card: int, flat_outline, examples=None) -> dict:
    """Where this card sits in the class: the words the previous card ended with and the card that comes next, so it joins them
    instead of standing alone. `earlier` are the cards already written, `flat_outline` is [(section, card spec)] for the whole class."""
    from agents.rule_checker import spoken_tail
    previous = next((c for c in reversed(earlier) if c.card_index == start_card - 1), None)
    prev_spec = flat_outline[start_card - 2][1] if start_card >= 2 and start_card - 2 < len(flat_outline) else None
    next_spec = flat_outline[start_card][1] if start_card < len(flat_outline) else None
    if previous is not None:
        prev = {"title": previous.title, "type": previous.pedagogical_phase, "ended_with": spoken_tail(previous.content_script, 60)}
    elif prev_spec is not None:                      # the card before it is not written yet: say what it is about
        prev = {"title": prev_spec.get("title"), "type": prev_spec.get("card_type"), "ended_with": None}
    else:
        prev = None
    if prev is not None and str(prev.get("type") or "").lower().startswith("instructor"):
        prev = None                                      # the instructor note is a cue for the instructor, never spoken: the card after it opens the class
    here = flat_outline[start_card - 1][1] if 0 <= start_card - 1 < len(flat_outline) else {}
    prev_level = None                                      # the level of the nearest earlier card that has one
    for _sec, spec in reversed(flat_outline[:max(0, start_card - 1)]):
        if spec.get("level"):
            prev_level = spec["level"]
            break
    from agents import example_plan as _ep
    return {
        "position": f"{start_card} of {len(flat_outline)}", "level": here.get("level"), "previous_level": prev_level, "previous": prev,
        "next": ({"title": next_spec.get("title"), "type": next_spec.get("card_type"), "covers": "; ".join((next_spec.get("agenda_items") or [])[:2])}
                 if next_spec else None),
        "example": _ep.flow([c for _s, c in flat_outline], start_card - 1, examples or []),          # several examples: which one this card uses, and the bridge from the last
    }


@app.post("/api/scripts/{script_id}/generate-section")
def generate_section(
    script_id: int,
    start_card: int = Query(1, ge=1),
    end_card: int = Query(4, ge=1),
    section_id: Optional[str] = Query(None),
    user_prompt: Optional[str] = Query(None),        # kept so old callers still work; a change request goes through the card's Chat (chat-assist), not here
    _actor: User = Depends(script_guard(True)),
    db: Session = Depends(get_db)
):
    """
    Drafts cards in section batches using Claude Sonnet (Writer Agent).
    Automatically resolves [[VISUAL]] placeholders into live Mermaid diagrams
    and interactive HTML animations using Attributes Generator.
    """
    bind_usage_script(script_id)       # every model call in this request is recorded against this script
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")

    if not script.outline_json:
        raise HTTPException(status_code=400, detail="Must generate outline first.")

    outline_raw = json.loads(script.outline_json)
    if start_card != end_card and isinstance(outline_raw, dict) and outline_raw.get("sections"):
        from agents.writer import live_llm_available as _live
        if _live():
            # A range of cards is written as one card after another through the single-card flow, so every card gets its own blueprint block, the second try, the shortening,
            # the learner questions, the code run and the guards. (The older batch writer below is only the fallback when no live model is set.)
            planned = _outline_card_list(outline_raw)
            last = min(end_card, len(planned))
            parts = [generate_section(script_id=script_id, start_card=n, end_card=n, section_id=planned[n - 1][0], user_prompt=None, _actor=_actor, db=db)
                     for n in range(start_card, last + 1)]
            if parts:
                done = parts[-1]
                return {**done, "batch_range": f"{start_card}-{last}", "cards_drafted_count": sum(p_.get("cards_drafted_count", 0) for p_ in parts),
                        "quiz_notes": [n_ for p_ in parts for n_ in (p_.get("quiz_notes") or [])]}
    if _snap_to_sme_agenda(script, outline_raw):                         # a card is written from the SME's agenda items, not from a reworded copy of them
        script.outline_json = json.dumps(outline_raw)
        db.commit()
    if isinstance(outline_raw, dict) and outline_raw.get("sections") and any("has_code" not in c for _s, c in _outline_card_list(outline_raw)):
        from agents.outliner import finalize_plan          # an outline made before the plan existed gets its levels and code plan now
        from agents.outliner import quiz_placement
        with quiz_placement(_quiz_after_for(script)):
            outline_raw = finalize_plan(outline_raw, script.content_mix_beginner, script.code_ratio, reorder=not script.cards, agendas=_script_scope(script)[1], target_minutes=int(script.duration_minutes), kit_topics=_opening_kit_topics(script))
        script.outline_json = json.dumps(outline_raw)
        db.commit()
    try:
        memory = json.loads(script.previous_script_context) if script.previous_script_context else {}
    except:
        memory = {}

    from agents.shared_context import build_block_a_context
    cls = script.class_entity
    effective_title = script.custom_class_title or (cls.title if cls else "Lecture Script")
    try:
        agendas = json.loads(script.custom_agendas) if script.custom_agendas else (json.loads(cls.agendas) if cls and cls.agendas else [])
    except:
        agendas = [cls.agendas] if cls else []

    block_a = build_block_a_context(
        db=db,
        class_id=script.class_id,
        duration_minutes=script.duration_minutes,
        content_mix_beginner=script.content_mix_beginner,
        code_ratio=script.code_ratio,
        custom_title=effective_title,
        custom_agendas=agendas,
        learning_outcomes=_effective_outcomes(script),
        api_docs=script.api_docs,
        reference_urls=script.reference_urls,
        additional_resources=_resources_with_feedback(script, for_card=True),
        previous_script_context=script.previous_script_context
    )

    from agents.writer import write_section, write_card, draft_card_batch, live_llm_available
    from agents.attributes_generator import generate_visuals_batch

    # Determine running example
    running_example = (
        (outline_raw.get("running_example") if isinstance(outline_raw, dict) else None)
        or memory.get("anchor_analogy")
        or "Real-time Distributed Booking Engine"
    )
    if isinstance(outline_raw, dict) and outline_raw.get("running_example_soft") and outline_raw.get("running_example"):
        running_example = _soft_example(running_example)

    # The class's one example dataset: made once, then part of the running example, so every card, code block and diagram uses the same data
    from agents import class_data
    from agents import example_plan as _ep
    _examples = _ep.active(outline_raw)                                          # several running examples, one per part of the class (empty for one example)
    if _examples and isinstance(outline_raw, dict) and outline_raw.get("sections") and live_llm_available():
        _shared_data_by_example(script, outline_raw, effective_title, agendas, db)
    elif isinstance(outline_raw, dict) and outline_raw.get("sections") and live_llm_available():
        _cards_flat = [c for sec in outline_raw["sections"] for c in sec.get("cards", [])]
        _shared = _shared_data_for(script, outline_raw, _cards_flat, running_example, effective_title, agendas, db)
        if _shared:
            running_example = f"{running_example}\n\n{class_data.block(_shared)}"

    # If outline is structured as sections
    if isinstance(outline_raw, dict) and outline_raw.get("sections"):
        target_sec_id = section_id or f"sec_{max(1, (start_card - 1) // 4 + 1)}"
        flat_outline = [(sec, c) for sec in outline_raw["sections"] for c in sec.get("cards", [])]
        if start_card == end_card and live_llm_available() and 1 <= start_card <= len(flat_outline):
            # One card at a time, with what was already written and the terms already defined, so the card continues
            # the script and the prompt stays small.
            import re as _re
            sec, spec = flat_outline[start_card - 1]
            focus = " ".join([spec.get("title") or "", spec.get("teaching_shape_note") or ""] + list(spec.get("agenda_items") or []) + list(spec.get("outcomes") or []))
            block_a = build_block_a_context(
                db=db, class_id=script.class_id, duration_minutes=script.duration_minutes,
                content_mix_beginner=script.content_mix_beginner, code_ratio=script.code_ratio, custom_title=effective_title,
                custom_agendas=agendas, learning_outcomes=_effective_outcomes(script), api_docs=script.api_docs,
                reference_urls=script.reference_urls, additional_resources=_resources_with_feedback(script, for_card=True), kit_focus=focus,
                previous_script_context=script.previous_script_context)
            planned_visuals = [v for v in (outline_raw.get("visual_cards") or []) if v.get("parent_card_id") == spec.get("card_id")]
            spec, _language_note = _language_aligned_spec(script, spec, planned_visuals)          # the card follows the script's language, not the outline's old wording
            spec = {**spec, "visuals": [{k: v.get(k) for k in ("visual_id", "kind", "title", "prompt")} for v in planned_visuals]}
            style = _style_rules_for(script)
            if str(spec.get("card_type") or "").lower() == "welcome":
                _bp_rules = _welcome_blueprint_rules(script, db)
                if _bp_rules:                                                 # the DSA welcome blueprint replaces the older "different every class" welcome rule
                    style = [r for r in style if not r.startswith("The welcome is different every class")] + _bp_rules
                    _prev_w = _previous_class_for_welcome(script, db)
                    spec["previous_class_title"] = (_prev_w or {}).get("title") if (_prev_w or {}).get("known") else None
            if style:
                spec["style_rules"] = style
            if _script_profile(script):
                spec["profile"] = _script_profile(script)                     # a DSA class: short cards, an example only where the idea needs one
            if str(spec.get("card_type") or "").lower() == "welcome":
                spec["instructor_intro"] = bool(_program_opening(script))
            if spec.get("card_type") == "agenda":
                spec["agenda_timing"] = _agenda_timing_for(script, outline_raw, whole_class=True)        # the agenda card reads these items and minutes aloud
            earlier = db.query(ScriptCard).filter(ScriptCard.script_id == script_id, ScriptCard.card_index < start_card) \
                .order_by(ScriptCard.card_index).all()
            from agents.rule_checker import spoken_tail, spoken_text
            digest = [{"n": c.card_index, "title": c.title, "type": c.pedagogical_phase,
                       "gist": spoken_text(c.content_script)[:220], "ended_with": spoken_tail(c.content_script, 30)} for c in earlier[-8:]]
            for d_, c_ in zip(digest, earlier[-8:]):
                asked = _quiz_asked(c_)
                if asked:
                    d_["quiz_already_asked"] = asked                         # a new quiz asks about a different idea, so the writer sees every question already asked
            all_asked = [x for x in (_quiz_asked(c_) for c_ in earlier[:-8]) if x]
            if all_asked and digest:
                digest[0]["earlier_quizzes_asked"] = all_asked[-6:]
            flow = _card_flow(earlier, start_card, flat_outline, _examples)
            if _examples:                                                          # this card's own example and that example's own dataset, nothing from the others
                _mine = (flow.get("example") or {}).get("this")
                running_example = _ep.writer_text(_mine, _examples, spec.get("card_type"), class_data.block(class_data.for_example(outline_raw, _mine)) if _mine else "")
            if not flow.get("next"):                                             # the last card closes the class: it also says what the next class covers
                flow["next_class"] = _next_class_preview(script, db)
            terms = list(dict.fromkeys(t.strip() for c in earlier for t in _re.findall(r"\*\*([^*\n]{2,60})\*\*", c.content_script or "")))[:40]
            # Approved pages (the SME's links and the module's approved sources) are fetched now, and the passages that match
            # this card go to the Writer, so its claims come from the documentation and not from memory.
            from agents.source_fetcher import grounding_excerpts
            from agents.sources import provided_urls
            approved_urls = provided_urls(script.reference_urls, script.api_docs, script.additional_resources,
                                          cls.module.approved_sources if cls and cls.module else None)
            excerpts = grounding_excerpts(approved_urls, focus)

            def _write(block, fix=""):
                return write_card(
                    card_spec=spec, section_goal=sec.get("goal", ""),
                    outline_overview=[c.get("title") for _, c in flat_outline],
                    written_so_far=digest, term_register=terms, running_example=running_example, block_a_context=block,
                    reference_excerpts=excerpts, flow=flow, fix_note=fix)
            sec_out = _write(block_a)
            for written in sec_out.get("cards", []):
                written["card_id"] = spec.get("card_id")
            sec_out = _second_try_if_broken(sec_out, spec, _write, block_a)      # sources, sub-headings and the opening are checked now, and fixed with one more try
            if spec.get("profile") == "dsa" and str(spec.get("card_type") or "").lower() in ("concept", "problem", "walkthrough", "faq", "recap", "welcome", "agenda"):
                from agents.writer import shorten_card
                from agents.shared_context import word_budget as _dsa_budget
                from agents.shared_context import dsa_words as _dsa_words
                _most = _dsa_budget(float(spec.get("duration_sec") or 300) / 60.0, "dsa", spec.get("card_type"))[1]
                _cap = min((_dsa_words(spec.get("card_type")) or (0, 0, 0, 350))[3] or 350, int(_most * 1.25))          # never more than the blueprint's limit, and a short card is held to its own minutes
                for written in sec_out.get("cards", []):                      # the model overshoots the limit it is told: a DSA card well over it is shortened once
                    _k = "body_markdown" if written.get("body_markdown") else "content_script"
                    if written.get(_k):
                        written[_k] = shorten_card(written[_k], _cap, script.id)
            # The visual requests come from the approved outline, not from the writer: each visual card keeps its own
            # prompt, the agenda item or outcome it serves, and its place in the scope.
            sec_out["visual_requests"] = [_visual_request(v, spec.get("card_id"), extra_instruction=_language_note or None) for v in planned_visuals]
        else:
            sec_out = write_section(
                section_id=target_sec_id,
                approved_outline=outline_raw,
                approved_sections=[],
                term_register=[],
                block_a_context=block_a,
                class_title=effective_title,
                memory_context=memory,
                content_mix_beginner=script.content_mix_beginner,
                code_ratio=script.code_ratio,
                script_id=script.id
            )
        all_drafted_cards = sec_out.get("cards", [])
        visual_requests = sec_out.get("visual_requests", [])

        # Process and generate visual assets for placeholders
        visual_assets = generate_visuals_batch(
            visual_requests=visual_requests,
            cards=all_drafted_cards,
            running_example=running_example,
            block_a_context=block_a,
            script_id=script.id
        )
        vis_map = {v.get("id"): v for v in visual_assets}

        # If requesting a single card or specific range within a section
        if start_card == end_card:
            # Map start_card index to the corresponding card within this section
            sec_card_idx = (start_card - 1) % max(1, len(all_drafted_cards))
            if 0 <= sec_card_idx < len(all_drafted_cards):
                drafted_cards = [all_drafted_cards[sec_card_idx]]
            else:
                drafted_cards = all_drafted_cards[:1]
        else:
            drafted_cards = all_drafted_cards

        # Adapt cards to DB model format
        persisted_cards = []
        code_jobs = []
        for idx, c in enumerate(drafted_cards, start=start_card):
            from agents.rule_checker import normalise_typography
            from agents.rule_checker import clean_spoken
            body = clean_spoken(c.get("body_markdown") or c.get("content_script") or "")
            if str(c.get("card_type") or "").lower() != "instructor_note":
                from agents.plain_english import polish
                body = polish(body, _plain_english_ask(script.id) if (llm_configured() and os.getenv("EXECUTION_MODE", "hybrid") != "mock") else None)      # simple English, whatever the model wrote
            from agents.quiz_guard import looks_like_sample
            if os.getenv("EXECUTION_MODE", "hybrid") != "mock" and looks_like_sample(body, json.dumps(c.get("quiz_json") or c.get("quiz") or "")):
                raise HTTPException(status_code=502, detail="The writer returned built-in sample text instead of a real card, so this card was not saved. Try again.")
            if idx == 1 and str(c.get("card_type") or "").lower() == "instructor_note":
                from agents.shared_context import INTRO_NOTE_BODY, intro_note_cue, INTRO_NOTE_BODY_LATER, INTRO_NOTE_CUE_LATER
                if _program_opening(script):
                    body, c["instructor_note"], c["title"] = INTRO_NOTE_BODY, intro_note_cue(True), "Instructor Introduction"      # a track's first class: the instructor introduces themself
                else:
                    body, c["instructor_note"], c["title"] = INTRO_NOTE_BODY_LATER, INTRO_NOTE_CUE_LATER, "Instructor Note"            # later classes: no introduction
            elif idx <= 3 and str(c.get("card_type") or "").lower() == "welcome" and _program_opening(script):
                from agents.shared_context import ensure_opening_welcome
                body = ensure_opening_welcome(body, _opening_welcome(script))         # a track's first welcome card starts with that track's spoken welcome
            if str(c.get("card_type") or "").lower() == "agenda" and isinstance(outline_raw, dict):
                from agents.timeline import ensure_agenda_block
                body = ensure_agenda_block(body, _agenda_timing_for(script, outline_raw, whole_class=True))      # after the welcome: every agenda item, with its time
            c["title"] = normalise_typography(c.get("title") or "")
            # Link visual asset if present
            card_vis = None
            for req in visual_requests:
                if req.get("card_id") == c.get("card_id") and req.get("id") in vis_map:
                    card_vis = vis_map[req.get("id")]
                    break

            card_obj = db.query(ScriptCard).filter(
                ScriptCard.script_id == script_id,
                ScriptCard.card_index == idx
            ).first()

            dur = round(c.get("duration_sec", 300) / 60.0, 1) if c.get("duration_sec") else c.get("duration_mins", 5.0)
            from agents.rule_checker import strip_duplicate_code
            body = strip_duplicate_code(body, c.get("code_snippet"))         # the code has its own box: not twice
            from agents.learner_faqs import split_from_body as _split_faqs
            body, _faqs_in_body = _split_faqs(body)                           # an "If a learner asks" list the writer put in the text is kept apart: never read aloud or counted
            if _faqs_in_body and not c.get("learner_faqs"):
                c["learner_faqs"] = _faqs_in_body
            from agents.rule_checker import normalize_quiz_text
            body = normalize_quiz_text(body, c.get("quiz_json"))             # a quiz card points at its quiz; the question and options are not printed twice

            from agents.source_fetcher import resolve_sources
            sources_val = json.dumps(resolve_sources(c.get("sources"), [script.reference_urls, script.api_docs, script.additional_resources,
                                                                        cls.module.approved_sources if cls and cls.module else None]))
            if str(c.get("card_type") or "").lower() == "quiz":
                sources_val = "[]"                                       # a quiz cites no source: the claim a source was matched to is usually the card's own question
            stage_note = c.get("instructor_note") or c.get("stage_directions") or c.get("teaching_shape_note")
            from agents.quiz_format import clean_quiz
            quiz_val = json.dumps(clean_quiz(c.get("quiz_json"))) if isinstance(c.get("quiz_json"), dict) else (c.get("quiz_json") if isinstance(c.get("quiz_json"), str) else None)

            if card_obj:
                card_obj.title = c.get("title", f"Card {idx}")
                card_obj.duration_mins = dur
                card_obj.pedagogical_phase = c.get("card_type", "Concept").title()
                card_obj.stage_directions = stage_note
                card_obj.learner_faqs = _faqs_text(c)
                card_obj.content_script = body
                card_obj.code_snippet = c.get("code_snippet")
                card_obj.code_language = c.get("code_language")
                card_obj.quiz_json = quiz_val
                card_obj.visual_asset_json = json.dumps(card_vis) if card_vis else None
                card_obj.sources_json = sources_val
                card_obj.is_approved = False
            else:
                card_obj = ScriptCard(
                    script_id=script_id,
                    card_index=idx,
                    title=c.get("title", f"Card {idx}"),
                    duration_mins=dur,
                    target_words=__import__("agents.shared_context", fromlist=["word_budget"]).word_budget(dur, _script_profile(script), c.get("card_type"))[0],
                    pedagogical_phase=c.get("card_type", "Concept").title(),
                    stage_directions=stage_note,
                    learner_faqs=_faqs_text(c),
                    content_script=body,
                    code_snippet=c.get("code_snippet"),
                    code_language=c.get("code_language"),
                    quiz_json=quiz_val,
                    visual_asset_json=json.dumps(card_vis) if card_vis else None,
                    sources_json=sources_val,
                    is_approved=False
                )
                db.add(card_obj)
            persisted_cards.append(card_obj)
            if (c.get("code_snippet") or "").strip():
                code_jobs.append((card_obj, (c.get("code_expected_error") or None)))

    else:
        # Fallback to batch drafter if outline is flat
        flat_cards = outline_raw if isinstance(outline_raw, list) else outline_raw.get("cards", [])
        drafted_cards = draft_card_batch(
            class_title=effective_title,
            outline_cards=flat_cards,
            batch_start_idx=start_card,
            batch_end_idx=min(end_card, len(flat_cards)),
            memory_context=memory,
            code_ratio=script.code_ratio,
            content_mix_beginner=script.content_mix_beginner,
            block_a_context=block_a
        )
        persisted_cards = []
        for c in drafted_cards:
            card_obj = db.query(ScriptCard).filter(
                ScriptCard.script_id == script_id,
                ScriptCard.card_index == c.get("card_index")
            ).first()
            if card_obj:
                card_obj.title = c.get("title")
                card_obj.duration_mins = c.get("duration_mins")
                card_obj.content_script = c.get("content_script")
                card_obj.code_snippet = c.get("code_snippet")
                card_obj.is_approved = False
            else:
                card_obj = ScriptCard(
                    script_id=script_id,
                    card_index=c.get("card_index"),
                    title=c.get("title"),
                    duration_mins=c.get("duration_mins"),
                    target_words=__import__("agents.shared_context", fromlist=["word_budget"]).word_budget(c.get("duration_mins") or 5.0, _script_profile(script), c.get("pedagogical_phase"))[0],
                    pedagogical_phase=c.get("pedagogical_phase", "Concept"),
                    content_script=c.get("content_script"),
                    code_snippet=c.get("code_snippet"),
                    is_approved=False
                )
                db.add(card_obj)
            persisted_cards.append(card_obj)

    db.commit()

    # The code on each new card is run, and a failure gets one repair attempt, so a card never ships code that does not work.
    for card_obj, expected in (code_jobs if "code_jobs" in locals() else []):
        _fix_and_run_card_code(card_obj, expected)
    db.commit()
    for card_obj in persisted_cards:                       # the outline shows each written card as it came out: its title, type, code and language
        try:
            _sync_plan_with_card(db, script, card_obj)
        except Exception as e:
            print(f"Outline not synced with card {card_obj.card_index}: {str(e)[:100]}")
    db.commit()

    # Is the whole script written? The outline says how many cards there are; the database says how many have text.
    total_cards = 0
    if isinstance(outline_raw, dict) and outline_raw.get("sections"):
        total_cards = sum(len(sec.get("cards", [])) for sec in outline_raw["sections"])
    elif isinstance(outline_raw, list):
        total_cards = len(outline_raw)
    if llm_configured() and os.getenv("EXECUTION_MODE", "hybrid") != "mock":
        try:
            quiz_notes = _quiz_guard(script, db, [c_.card_index for c_ in persisted_cards], outline_raw)
            quiz_notes += _welcome_guard(script, db, [c_.card_index for c_ in persisted_cards])
            db.commit()
        except Exception as e:
            quiz_notes = []
            print(f"Quiz guard skipped: {str(e)[:120]}")
    written_cards = db.query(ScriptCard).filter(ScriptCard.script_id == script_id, ScriptCard.content_script != "").count()
    if total_cards and written_cards >= total_cards:
        _make_total_exact(script_id, db)               # the whole script is written: its cards fill the class time exactly
    _publish_visuals_soon(script_id)
    return {
        "script_id": script_id,
        "batch_range": f"{start_card}-{end_card}",
        "cards_drafted_count": len(persisted_cards),
        "total_cards": total_cards,
        "cards_written": written_cards,
        "script_complete": bool(total_cards) and written_cards >= total_cards,
        "quiz_notes": locals().get("quiz_notes") or [],
        "agenda_notice": _agenda_language_clash(script),
        "status": "DRAFTED_AND_ATTACHED"
    }



def _make_total_exact(script_id: int, db: Session) -> bool:
    """Card minutes are saved to a tenth, so they can end up a few tenths away from the class length (119.5 of 120). When the gap is small, hand it out in
    0.1 minute steps to the cards with the most room, so a 120 minute class is covered completely. Returns True when something changed."""
    from agents.moderator import rebalance_durations
    script = db.query(Script).filter(Script.id == script_id).first()
    rows = db.query(ScriptCard).filter(ScriptCard.script_id == script_id).order_by(ScriptCard.card_index).all()
    if not script or not rows:
        return False
    gap = round(float(script.duration_minutes) - sum(float(r.duration_mins or 0) for r in rows), 1)
    if abs(gap) < 0.05 or abs(gap) > 3:
        return False
    work = [{"pedagogical_phase": r.pedagogical_phase, "duration_mins": float(r.duration_mins or 0)} for r in rows]
    step = 0.1 if gap > 0 else -0.1
    from agents.moderator import _kind
    from agents.shared_context import LIMITS, TEACHING_CARD_TYPES

    def room(c, up):
        k = _kind(c)
        lo, hi = (LIMITS["teaching_card_minutes"] if k in TEACHING_CARD_TYPES else LIMITS["quiz_card_minutes"] if k == "quiz" else LIMITS["note_card_minutes"])
        return (hi - c["duration_mins"]) if up else (c["duration_mins"] - lo)
    for _ in range(100):
        left = round(float(script.duration_minutes) - sum(c["duration_mins"] for c in work), 1)
        if abs(left) < 0.05:
            break
        best = max(range(len(work)), key=lambda i: room(work[i], left > 0))
        if room(work[best], left > 0) < 0.1 - 1e-9:
            break
        work[best]["duration_mins"] = round(work[best]["duration_mins"] + (0.1 if left > 0 else -0.1), 1)
    changed = False
    for r, w in zip(rows, work):
        if abs(float(r.duration_mins or 0) - w["duration_mins"]) > 1e-9:
            r.duration_mins, changed = w["duration_mins"], True
    if changed:
        db.commit()
    return changed


# ---- running the code a card shows (rule A3) ----------------------------------------------------------------------

def _run_card_code(card: ScriptCard, expected_error: Optional[str] = None) -> dict:
    """Run the card's code and save the result with the card. A snippet that is meant to fail keeps its expected error."""
    from agents.code_runner import run_code
    if expected_error is None and card.code_run_json:
        try:
            expected_error = (json.loads(card.code_run_json) or {}).get("expected_error")
        except ValueError:
            pass
    result = run_code(card.code_snippet, card.code_language, expected_error)
    try:
        before = json.loads(card.code_run_json) if card.code_run_json else {}
        for key in ("public_url", "published_hash"):       # a new run must not forget where the walkthrough is already online
            if isinstance(before, dict) and before.get(key):
                result[key] = before[key]
    except ValueError:
        pass
    card.code_run_json = json.dumps(result)
    return result


def _meant_to_fail(card: ScriptCard) -> bool:
    """Is this card's code broken on purpose? A card that asks the class to spot the mistake, find the bug or say why the code does not work."""
    text = f"{getattr(card, 'title', '') or ''}\n{getattr(card, 'content_script', '') or ''}"
    return bool(re.search(r"spot the (mistake|bug|error)|has a mistake|find the (mistake|bug|error)|what.s wrong|won.t (work|compile|run)|which line (has|is)", text, re.I))


def _prior_expected_error(card: ScriptCard) -> Optional[str]:
    try:
        return (json.loads(card.code_run_json) or {}).get("expected_error") if getattr(card, "code_run_json", None) else None
    except ValueError:
        return None


def _fix_and_run_card_code(card: ScriptCard, expected_error: Optional[str] = None, allow_repair: bool = True) -> dict:
    """Run the code; when it fails, ask Claude once for a fix and run that. A fix that works replaces the code (and the
    same code inside the card text); one that does not is thrown away and the original failure is what gets reported."""
    if expected_error is None and _meant_to_fail(card) and not _prior_expected_error(card):
        expected_error, allow_repair = "error", False        # a card that asks "which line has the mistake?" shows broken code on purpose: it is never "fixed"
    result = _run_card_code(card, expected_error)
    if not (allow_repair and result["status"] == "failed" and llm_configured() and os.getenv("EXECUTION_MODE", "hybrid") != "mock"):
        return result
    from agents.writer import repair_code
    old_code, old_body, old_run = card.code_snippet, card.content_script, card.code_run_json
    try:
        fixed = repair_code(card.code_language, old_code, result.get("stderr") or result.get("reason") or "", old_body or "", result.get("expected_error"))
    except LLMUnavailable:
        return result
    if not fixed or fixed.strip() == (old_code or "").strip():
        return result
    card.code_snippet = fixed
    if old_code and old_code in (old_body or ""):
        card.content_script = old_body.replace(old_code, fixed)
    second = _run_card_code(card, result.get("expected_error"))
    if second["status"] in ("passed", "skipped"):
        second["repaired"] = True
        card.code_run_json = json.dumps(second)
        return second
    card.code_snippet, card.content_script, card.code_run_json = old_code, old_body, old_run      # the fix did not work either
    return result


MAX_TRY_CODE_CHARS = 20000


@app.post("/api/scripts/{script_id}/cards/{card_index}/run-code")
def run_card_code_now(script_id: int, card_index: int, repair: bool = False, payload: CodeTryRequest = Body(default=CodeTryRequest()),
                      _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Run this card's code. With `code` in the body, that text (what is in the editor, not saved yet) is run and nothing is changed: the
    answer is what happened. Without it, the saved code is run again, and repair=true also asks Claude to fix a failure."""
    bind_usage_script(script_id)       # every model call in this request is recorded against this script
    card = db.query(ScriptCard).filter(ScriptCard.script_id == script_id, ScriptCard.card_index == card_index).first()
    if not card:
        raise HTTPException(status_code=404, detail="Card not found")
    if payload.code is not None:
        from agents.code_runner import run_code
        if len(payload.code) > MAX_TRY_CODE_CHARS:
            raise HTTPException(status_code=400, detail=f"That is too much code to run here (the limit is {MAX_TRY_CODE_CHARS} characters).")
        if not payload.code.strip():
            raise HTTPException(status_code=400, detail="There is no code to run.")
        expected = None
        try:
            expected = (json.loads(card.code_run_json) or {}).get("expected_error") if card.code_run_json else None
        except ValueError:
            pass
        return {"card_index": card_index, "code_snippet": payload.code, "code_run": run_code(payload.code, payload.language or card.code_language, expected), "saved": False}
    if not (card.code_snippet or "").strip():
        raise HTTPException(status_code=400, detail="This card has no code.")
    result = _fix_and_run_card_code(card, allow_repair=repair)
    db.commit()
    _publish_visuals_soon(script_id)                       # a walkthrough that now passes (or changed) goes online
    return {"card_index": card_index, "code_snippet": card.code_snippet, "code_run": result, "saved": True}

# ==============================================================================
# VISUAL CARDS: edit, regenerate and approve one visual at a time
# ==============================================================================

VISUAL_KINDS = ("diagram", "animation", "image")


def _visual_request(v: dict, card_id: Optional[str] = None, extra_instruction: Optional[str] = None, skip_web: bool = False) -> dict:
    """A visual card from the outline, as the request the generators take."""
    from agents.outliner import VISUAL_KIND_TO_TYPE
    intent = v.get("prompt") or v.get("title")
    return {
        "id": v["visual_id"], "type": VISUAL_KIND_TO_TYPE.get(v.get("kind"), "mermaid"), "intent": intent,
        "extra": (extra_instruction or "").strip() or None,         # an extra instruction for this one making: in the prompt, never in the caption
        "nodes": v.get("elements") or [], "card_id": card_id or v.get("parent_card_id"), "title": v.get("title"),
        "serves": "; ".join((v.get("serves_agenda_items") or []) + (v.get("serves_outcomes") or [])),
        "rejected_images": v.get("rejected_images") or [], "skip_web": skip_web,
    }


def _visual_lookup(script: Script, db: Session, visual_id: str):
    """(outline, spec, card_index, card row or None) for one visual card, or a 404."""
    try:
        outline = json.loads(script.outline_json) if script.outline_json else {}
    except ValueError:
        outline = {}
    spec = next((v for v in (outline.get("visual_cards") or []) if v.get("visual_id") == visual_id), None) if isinstance(outline, dict) else None
    if spec is None:
        raise HTTPException(status_code=404, detail=f"Visual card {visual_id} not found in this outline.")
    index = 0
    card_index = None
    for sec in outline.get("sections", []):
        for c in sec.get("cards", []):
            index += 1
            if c.get("card_id") == spec.get("parent_card_id"):
                card_index = index
    row = db.query(ScriptCard).filter(ScriptCard.script_id == script.id, ScriptCard.card_index == card_index).first() if card_index else None
    return outline, spec, card_index, row


def _visual_summary(spec: dict, card_index: Optional[int], row: Optional[ScriptCard]) -> dict:
    asset = None
    if row is not None and row.visual_asset_json:
        try:
            asset = json.loads(row.visual_asset_json)
        except ValueError:
            asset = None
    mine = bool(asset) and asset.get("id") == spec.get("visual_id")
    return {
        **{k: spec.get(k) for k in ("visual_id", "parent_card_id", "kind", "title", "prompt", "elements", "serves_agenda_items", "serves_outcomes")},
        "card_index": card_index,
        "status": ("approved" if mine and asset.get("approved") else ("stale" if mine and asset.get("stale") else ("generated" if mine else "planned"))),
        "source": asset.get("source") if mine else None, "generated": asset.get("generated") if mine else None,
        "note": asset.get("note") if mine else None,
    }


@app.get("/api/scripts/{script_id}/visuals")
def list_visuals(script_id: int, _actor: User = Depends(script_guard(False)), db: Session = Depends(get_db)):
    script = db.query(Script).filter(Script.id == script_id).first()
    try:
        outline = json.loads(script.outline_json) if script.outline_json else {}
    except ValueError:
        outline = {}
    out = []
    for v in (outline.get("visual_cards") or []) if isinstance(outline, dict) else []:
        _, spec, card_index, row = _visual_lookup(script, db, v["visual_id"])
        out.append(_visual_summary(spec, card_index, row))
    return out


class VisualEditRequest(BaseModel):
    title: Optional[str] = None
    kind: Optional[str] = None
    prompt: Optional[str] = None
    elements: Optional[List[str]] = None
    serves_agenda_items: Optional[List[str]] = None


class VisualRegenerateRequest(BaseModel):
    instruction: Optional[str] = None      # an extra instruction for this one regeneration, for example "show it left to right"
    skip_web: bool = False                 # an image visual: do not look on the web, go straight to Gemini or the placeholder


@app.put("/api/scripts/{script_id}/visuals/{visual_id}")
def edit_visual(script_id: int, visual_id: str, payload: VisualEditRequest, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Change a visual card's prompt, kind, title or elements. A picture already made from the old prompt is marked stale."""
    script = db.query(Script).filter(Script.id == script_id).first()
    outline, spec, card_index, row = _visual_lookup(script, db, visual_id)
    if payload.kind is not None:
        from agents.image_gen import images_enabled
        allowed = VISUAL_KINDS if images_enabled() else tuple(k for k in VISUAL_KINDS if k != "image")
        if payload.kind not in allowed:
            raise HTTPException(status_code=400, detail=f"kind must be one of: {', '.join(allowed)}."
                                + ("" if images_enabled() else " Pictures are switched off (IMAGES_ENABLED=0)."))
        spec["kind"] = payload.kind
    if payload.title is not None:
        spec["title"] = payload.title.strip()[:200]
    if payload.prompt is not None:
        if not payload.prompt.strip():
            raise HTTPException(status_code=400, detail="The prompt cannot be empty.")
        from agents.relevance import off_topic
        if row is not None and off_topic(payload.prompt, _visual_topic(outline, spec, row)):
            raise HTTPException(status_code=422, detail=_off_topic_message("That description", row.title, spec.get("serves_agenda_items")))
        spec["prompt"] = payload.prompt.strip()[:1200]
    if payload.elements is not None:
        spec["elements"] = [e.strip()[:60] for e in payload.elements if e.strip()][:7]       # rule R5: at most 7 elements
    if payload.serves_agenda_items is not None:
        spec["serves_agenda_items"] = payload.serves_agenda_items
    script.outline_json = json.dumps(outline)
    if row is not None and row.visual_asset_json:
        asset = json.loads(row.visual_asset_json)
        if asset.get("id") == visual_id:
            asset["stale"], asset["approved"] = True, False
            row.visual_asset_json = json.dumps(asset)
    _reopen_if_approved(db, script_id, _actor)
    db.commit()
    return _visual_summary(spec, card_index, row)


def _visual_topic(outline, spec: dict, card) -> set:
    """What the card a visual sits on is about (agents/relevance.py): its title, the agenda items and plan note of the outline card, and the terms its text puts in bold."""
    from agents.relevance import topic_stems
    parent = next((c for _sid, c in _outline_card_list(outline) if str(c.get("card_id")) == str(spec.get("parent_card_id"))), {}) if isinstance(outline, dict) else {}
    items = list(spec.get("serves_agenda_items") or []) or list(parent.get("agenda_items") or [])
    return topic_stems(getattr(card, "title", "") or parent.get("title") or "", items, parent.get("teaching_shape_note") or "", getattr(card, "content_script", "") or "")


def _off_topic_message(what: str, title: str, items) -> str:
    from agents.relevance import what_it_teaches
    return (f"{what} is not about what this card teaches, which is {what_it_teaches(title, items)}. Describe what the card teaches, for example \"show how X works\" with X from the card, "
            "or leave the description empty and the card's own idea is drawn.")


def _regenerate_visual_asset(script, db: Session, visual_id: str, instruction: Optional[str] = None, skip_web: bool = False):
    """Make one visual again from its prompt and the text of its card, and save it (not approved). Returns (asset, outline_spec, card_index, row).
    Used by the Regenerate button and by the review loop when a visual does not fit its card."""
    from agents.attributes_generator import generate_visual
    outline, spec, card_index, row = _visual_lookup(script, db, visual_id)
    if row is None:
        raise HTTPException(status_code=409, detail="Write the card this visual sits on first; the visual is made from its text.")
    running_example = (outline.get("running_example") if isinstance(outline, dict) else None) or ""
    from agents import class_data as _class_data
    from agents.code_runner import normalise_language as _norm
    made_for = ((outline.get("shared_data_for") or {}).get("language") if isinstance(outline, dict) else None) or ""
    card_lang = _norm(row.code_language, row.code_snippet or "") if (row.code_snippet or row.code_language) else ""
    moved_on = bool(card_lang and made_for and _norm(made_for) != card_lang)          # the class's example data was remade for another language after this card was written
    if moved_on:
        running_example = ""                                                          # this card keeps its own example: its text is what the picture is drawn from
    elif isinstance(outline, dict) and _class_data_active(outline):
        from agents import example_plan as _epv                                                       # several examples: the card's own example and that example's own dataset
        _specs = [c for sec in outline.get("sections") or [] for c in sec.get("cards", [])]
        _mine = _epv.resolve(_specs, card_index - 1, _epv.active(outline))
        running_example = _epv.writer_text(_mine, _epv.active(outline), (_specs[card_index - 1].get("card_type") if 0 < card_index <= len(_specs) else ""),
                                           _class_data.block(_class_data.for_example(outline, _mine)) if _mine else "")
    elif _class_data.of_outline(outline):
        running_example = f"{running_example}\n\n{_class_data.block(_class_data.of_outline(outline))}"      # a redrawn diagram uses the class's data too
    # Asking again means the SME did not like the last web picture: remember it so the search never offers it again
    try:
        previous = json.loads(row.visual_asset_json) if row.visual_asset_json else {}
    except ValueError:
        previous = {}
    if previous.get("id") == visual_id and previous.get("source") == "web_search" and previous.get("source_url"):
        spec["rejected_images"] = ((spec.get("rejected_images") or []) + [previous["source_url"]])[-20:]
        script.outline_json = json.dumps(outline)
    from agents.relevance import off_topic, visual_words, what_it_teaches
    topic = _visual_topic(outline, spec, row)
    about = f"It must show only what this card teaches: {what_it_teaches(row.title, spec.get('serves_agenda_items'))}. Nothing unrelated to it."
    note = ((instruction or "").strip() + " " + about).strip()
    own = _card_own_note(row)
    if own:                                                                    # the saved prompt and elements may be written for another language: the card's own text and language win
        note += (" " + own + " The prompt and elements may name another language's calls (for example Scanner or nextInt): show the card's own code instead and use none of the other language's calls in the labels or steps.")
    asset = generate_visual(_visual_request(spec, extra_instruction=note, skip_web=skip_web), row.content_script or "", running_example, script_id=script.id)
    if asset.get("source") != "placeholder" and off_topic(visual_words(asset), topic):                  # about something else: asked once more, told what the card teaches
        asset = generate_visual(_visual_request(spec, extra_instruction=note + " YOUR LAST ONE WAS ABOUT SOMETHING ELSE. Draw what the card teaches.", skip_web=skip_web),
                                row.content_script or "", running_example, script_id=script.id)
        if asset.get("source") != "placeholder" and off_topic(visual_words(asset), topic):
            asset["off_topic"] = True
    asset["id"], asset["approved"], asset["stale"] = visual_id, False, False
    row.visual_asset_json = json.dumps(asset)
    row.is_approved = False
    return asset, spec, card_index, row


def _publish_visuals_soon(script_id: int) -> None:
    """Put the script's animations and pictures online (agents/visual_publisher.py) in the background. Does nothing until publishing is set up, and never affects the request."""
    try:
        from agents import visual_publisher
        visual_publisher.publish_in_background(script_id, SyncSessionLocal)
    except Exception as exc:
        print(f"Could not start publishing the visuals ({type(exc).__name__}).")


@app.post("/api/scripts/{script_id}/visuals/{visual_id}/regenerate")
def regenerate_visual(script_id: int, visual_id: str, payload: VisualRegenerateRequest = Body(default=VisualRegenerateRequest()),
                      _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Make this visual again from its current prompt: a flow by Gemini, a picture by Gemini, an animation by Claude."""
    bind_usage_script(script_id)       # every model call in this request is recorded against this script
    script = db.query(Script).filter(Script.id == script_id).first()
    try:
        asset, spec, card_index, row = _regenerate_visual_asset(script, db, visual_id, payload.instruction, payload.skip_web)
    except (HTTPException, LLMUnavailable):
        raise
    except Exception as e:
        db.rollback()
        print(f"Visual regeneration failed ({e}).")
        raise HTTPException(status_code=502, detail="The visual could not be made this time. The old one is unchanged; try again.")
    _reopen_if_approved(db, script_id, _actor)
    db.commit()
    _publish_visuals_soon(script_id)
    summary = _visual_summary(spec, card_index, row)
    if asset.get("source") == "placeholder":
        summary["warning"] = asset.get("note") or "A placeholder was used because the generator could not answer."
    elif asset.get("off_topic"):
        summary["warning"] = "This visual still does not seem to be about what the card teaches. Change its description (Edit prompt) or delete it."
    return summary


@app.post("/api/scripts/{script_id}/visuals/{visual_id}/approve")
def approve_visual(script_id: int, visual_id: str, approved: bool = True, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Mark a generated visual as approved (or take the approval back with approved=false)."""
    script = db.query(Script).filter(Script.id == script_id).first()
    outline, spec, card_index, row = _visual_lookup(script, db, visual_id)
    asset = json.loads(row.visual_asset_json) if row is not None and row.visual_asset_json else None
    if not asset or asset.get("id") != visual_id:
        raise HTTPException(status_code=409, detail="This visual has not been generated yet.")
    if approved and asset.get("stale"):
        raise HTTPException(status_code=409, detail="The prompt changed after this picture was made. Regenerate it before approving.")
    if approved and asset.get("type") == "animation":
        from agents.safe_html import animation_is_complete
        if not animation_is_complete(asset.get("content")):
            raise HTTPException(status_code=409, detail="This animation was cut off and cannot play. Regenerate it before approving.")
    if approved and asset.get("source") == "placeholder":
        raise HTTPException(status_code=409, detail="This is a placeholder, not a real visual. Regenerate it once the model is available.")
    asset["approved"] = bool(approved)
    row.visual_asset_json = json.dumps(asset)
    db.commit()
    if approved:
        _publish_visuals_soon(script_id)                  # an approved visual is final: put it online
    return _visual_summary(spec, card_index, row)

# ==============================================================================
# 5. MULTI-AGENT REVIEW AUDIT & MODERATOR REPAIR (PRD FR-17)
# ==============================================================================

def _shared_data_for(script, outline_raw, cards: list, running_example: str, title: str, agendas: list, db: Session) -> str:
    """The class's one example dataset (see agents/class_data.py). It is made once, before the first card of a class with code is written, and kept with the outline.
    An empty string when the class has no code or the model could not make it."""
    from agents import class_data
    if not isinstance(outline_raw, dict):
        return ""
    have = class_data.of_outline(outline_raw)
    from agents import script_settings as _ss
    items = []                                                                 # the agenda items as the outline has them now (the SME may have edited them), else the class's
    for _sid, c_ in (_outline_card_list(outline_raw) if outline_raw.get("sections") else []):
        items += [str(a) for a in (c_.get("agenda_items") or [])]
    agendas = list(dict.fromkeys(items)) or [str(a) for a in agendas or []]
    now = {"language": _ss.of(script)["language"], "example": _ss.of(script)["example"], "agendas": agendas}
    if have and outline_raw.get("shared_data_for") not in (None, now):        # made for other settings or other agenda items than today's: make it again from today's
        outline_raw.pop("shared_data", None)
        have = ""
    if have or not class_data.needs_shared_data(cards):
        return have
    from agents.reviewer import track_level
    made = class_data.make_shared_data(title, agendas, running_example, cards, level=track_level(_track_of(script), _program_of(script)), script_id=script.id,
                                         settings=_script_settings.prompt_block(script))
    if made:
        outline_raw["shared_data"], outline_raw["shared_data_for"] = made, now
        script.outline_json = json.dumps(outline_raw)
        db.commit()
    return made or ""


def _class_data_active(outline) -> list:
    from agents import example_plan as _ep
    return _ep.active(outline)


def _shared_data_by_example(script, outline_raw, title: str, agendas: list, db: Session) -> None:
    """One small example dataset for EACH of the class's several examples (see agents/example_plan.py), made from the cards that use that example and only for examples that have a card with
    code. Stored with the outline, keyed by example; the first one is also kept in the old place so anything that reads the single dataset still works. Made again when the language, an
    example or the agenda items of that example's cards change."""
    from agents import class_data, example_plan as ep
    from agents import script_settings as _ss
    from agents.reviewer import track_level
    examples = ep.active(outline_raw)
    cards = [c for sec in outline_raw.get("sections") or [] for c in sec.get("cards", [])]
    by = dict(outline_raw.get("shared_data_by") or {})
    made_for = dict(outline_raw.get("shared_data_for_by") or {})
    changed = False
    for e in examples:
        mine = [c for i, c in enumerate(cards) if ep.resolve(cards, i, examples) == e]
        coded = [c for c in mine if c.get("has_code")]
        if not coded:
            if by.pop(e, None) is not None:
                made_for.pop(e, None); changed = True
            continue
        items = list(dict.fromkeys(str(a) for c in mine for a in (c.get("agenda_items") or []))) or [str(a) for a in agendas or []]
        now = {"language": _ss.of(script)["language"], "example": e, "agendas": items}
        if by.get(e) and made_for.get(e) not in (None, now):                     # made for other settings or other agenda items than today's: make it again
            by.pop(e, None); changed = True
        if by.get(e):
            continue
        text = class_data.make_shared_data(title, items, e, coded, level=track_level(_track_of(script), _program_of(script)), script_id=script.id,
                                           settings=_script_settings.prompt_block(script, with_example=False))      # this call names its own example: the class-wide list would only confuse it
        if text:
            by[e], made_for[e] = text, now
            changed = True
    for e in [k for k in by if k not in examples]:
        by.pop(e, None); made_for.pop(e, None); changed = True
    if changed:
        outline_raw["shared_data_by"], outline_raw["shared_data_for_by"] = by, made_for
        first = next((by[e] for e in examples if by.get(e)), None)
        if first:
            outline_raw["shared_data"] = first
        else:
            outline_raw.pop("shared_data", None)
        script.outline_json = json.dumps(outline_raw)
        db.commit()


def _scope_digest(script) -> str:
    """The short scope text reviewers and the Moderator need: what the script must cover, what it may use and what it must not teach."""
    title, agendas, outcomes = _script_scope(script)
    cls = script.class_entity
    from agents.reviewer import TRACK_LEVEL_NOTE, track_level
    level = track_level(_track_of(script), _program_of(script))
    lines = [f"SCOPE. The script must stay inside this.", f"Program: {_program_of(script) or 'unknown'}", f"Track: {_track_of(script) or 'unknown'}"
             + (f" (level: {level})" if level else ""),
             TRACK_LEVEL_NOTE[level] if level else "TRACK LEVEL: not stated in the track's name; judge the class by its content mix below.",
             f"Module: {cls.module.name if cls is not None and cls.module is not None else 'unknown'}",
             f"Class: {title} ({script.duration_minutes} minutes)",
             f"Content mix: {script.content_mix_beginner}% beginner, {100 - int(script.content_mix_beginner or 0)}% advanced, climbing from beginner to advanced. "
             f"About {script.code_ratio}% of the cards carry code."] + _script_settings.lines(script)
    lines.append("Agenda: " + ("; ".join(agendas) if agendas else "none provided; derive it from the class title and say what you assumed"))
    lines.append("Learning outcomes: " + (outcomes.strip() or "none provided; derive them from the title"))
    if script.additional_resources:
        lines.append("SME additional resources (use them; do not contradict them): " + script.additional_resources.strip()[:700])
    try:
        from agents import class_data, example_plan as _epl
        _ol = json.loads(script.outline_json) if script.outline_json else None
        shared = class_data.review_block(_ol)
        lines.extend(_epl.review_lines(_ol))                                       # several examples: a change of example between parts is intended
    except ValueError:
        shared = ""
    if shared:
        lines.append("SHARED DATA the whole script must use, unchanged:\n" + shared)
    try:
        from agents.class_memory import earlier_version_of, render_earlier_version
        _db = object_session(script)
        _ev = earlier_version_of(_db, cls) if (_db is not None and cls is not None) else None
        if _ev:
            lines.append(render_earlier_version(_ev) + " Do not report the recap of it, or a deeper treatment of it, as repetition or as too advanced.")
    except Exception:
        pass
    try:
        _first, _prev_module = _module_start(script, _db) if _db is not None else (False, None)
        if _first and _prev_module:
            lines.append(f'PREVIOUS MODULE (from the program, not an error): the learners come from the module "{_prev_module}". The welcome card may link to it in one or two sentences; '
                         "that link is expected. Report it only if it claims something about that module the module's name does not support.")
    except Exception:
        pass
    if cls is not None and cls.module is not None:
        later = sorted((c for c in cls.module.classes if (cls.sequence_number or 0) < (c.sequence_number or 0) < 1000),
                       key=lambda c: c.sequence_number)[:3]
        if later:
            lines.append("Upcoming classes (do not teach these): " + "; ".join(c.title for c in later))
    return "\n".join(lines)


def _review_cards_dicts(db: Session, script_id: int):
    """The stored cards as plain dicts, with quiz, sources and visual, for the checks and the reviewers. Each carries its planned level and
    whether it was planned to carry code, from the outline."""
    out = []
    plan = {}
    script_row = db.query(Script).filter(Script.id == script_id).first()
    try:
        outline = json.loads(script_row.outline_json) if script_row is not None and script_row.outline_json else None
    except ValueError:
        outline = None
    if isinstance(outline, dict):
        plan = {n: spec for n, (_sec, spec) in enumerate(_outline_card_list(outline), start=1)}
    for c in db.query(ScriptCard).filter(ScriptCard.script_id == script_id).order_by(ScriptCard.card_index).all():
        vis = json.loads(c.visual_asset_json) if c.visual_asset_json else None
        quiz = json.loads(c.quiz_json) if c.quiz_json else None
        out.append({
            "card_index": c.card_index, "title": c.title, "duration_mins": c.duration_mins,
            "pedagogical_phase": c.pedagogical_phase, "content_script": c.content_script,
            "code_snippet": c.code_snippet, "code_language": c.code_language,
            "code_run": json.loads(c.code_run_json) if c.code_run_json else None,
            "quiz": quiz if isinstance(quiz, dict) else None,
            "sources": json.loads(c.sources_json) if c.sources_json else [],
            "visual_type": vis.get("type") if isinstance(vis, dict) else None,
            "visual_content": vis.get("content") if isinstance(vis, dict) else None,
            "visual_caption": " ".join(dict.fromkeys(str(vis.get(k) or "").strip() for k in ("caption", "alt_text") if str(vis.get(k) or "").strip())) if isinstance(vis, dict) else None,
            "stage_directions": c.stage_directions,
            "level": plan.get(c.card_index, {}).get("level"), "planned_code": plan.get(c.card_index, {}).get("has_code"),
            "covers": plan.get(c.card_index, {}).get("agenda_items") or [],
        })
    return out


MAX_REPAIR_PASSES = 2      # PRD FR-17: the AI fixes and re-checks at most 2 times; the loop stops sooner when no blockers are left or it stops improving


@app.get("/api/scripts/{script_id}/review/progress")
def review_progress(script_id: int, _actor: User = Depends(script_guard(False))):
    """What the running review is doing right now (the UI polls this while it waits)."""
    from agents.progress import current
    return current(script_id)


VISUAL_FIT_RULES = ("V3", "V4", "V5", "V6", "R5")      # a visual that is cut off, not about its card, says the wrong thing, or has too many nodes: fixed by making it again
MAX_VISUAL_REPAIRS = 8                      # per repair pass, so one pass stays cheap; the rest are left for the next pass or the SME


def _repair_visuals_and_quizzes(script, db: Session, reviews: list, notes: list, all_severities: bool = False) -> set:
    """What the Moderator cannot fix by editing text. A visual flagged as cut off, off-topic or wrong is made again from its card's text; a quiz on screen that is
    not the question the card reads out is rewritten to match it. Returns the card numbers changed, so the next round reads them again."""
    from agents.fit_checker import align_quiz
    from agents.progress import report
    findings = [f for r in reviews for f in (r.get("findings") or []) if f.get("severity") in (("blocker", "major", "minor") if all_severities else ("blocker", "major"))]

    def cards_with(rules):
        return sorted({int(f["card_id"]) for f in findings if f.get("rule") in rules and str(f.get("card_id")).isdigit()})
    visual_cards, quiz_cards = cards_with(VISUAL_FIT_RULES), cards_with(("Q1",))
    if not visual_cards and not quiz_cards:
        return set()
    rows = {r.card_index: r for r in db.query(ScriptCard).filter(ScriptCard.script_id == script.id, ScriptCard.card_index.in_(visual_cards + quiz_cards)).all()}
    changed: set = set()
    for n, idx in enumerate(visual_cards[:MAX_VISUAL_REPAIRS]):
        row = rows.get(idx)
        try:
            visual_id = (json.loads(row.visual_asset_json) or {}).get("id") if row is not None and row.visual_asset_json else None
            if not visual_id:
                continue
            report(script.id, f"Making the visual on card {idx} again so it fits the card ({n + 1} of {min(len(visual_cards), MAX_VISUAL_REPAIRS)})")
            asset, _spec, _idx, _row = _regenerate_visual_asset(
                script, db, visual_id, "Show only what this card teaches, with the card's own names and steps in the same order. Nothing from outside the script."
                + (" Use at most 7 nodes: merge or drop the least important ones." if any(f.get("rule") == "R5" and str(f.get("card_id")) == str(idx) for f in findings) else ""), skip_web=True)
            db.commit()
            changed.add(idx)
            from agents.progress import mark_card
            mark_card(script.id, idx, "applied")
            notes.append(f"Card {idx}: made the {asset.get('type')} again so it fits the card" + (" (a simple step player was used because the AI's animation was cut off)" if asset.get("source") == "placeholder" else "") + ".")
        except Exception as e:
            db.rollback()
            notes.append(f"Card {idx}: the visual could not be made again ({str(e)[:90]}). It is left for the SME.")
    for idx in quiz_cards:
        row = rows.get(idx)
        if row is None or not row.quiz_json:
            continue
        report(script.id, f"Making the quiz on card {idx} the same as the question the card reads out")
        quiz = align_quiz({"content_script": row.content_script, "quiz": _quiz_of(row)}, script_id=script.id)
        if quiz:
            _save_quiz(row, quiz)
            db.commit()
            changed.add(idx)
            from agents.progress import mark_card
            mark_card(script.id, idx, "applied")
            notes.append(f"Card {idx}: the quiz on screen now matches the question the card reads out.")
        else:
            notes.append(f"Card {idx}: the quiz could not be matched to the card's question. It is left for the SME.")
    return changed


def _cards_hash(db: Session, script_id: int) -> str:
    """A fingerprint of what the review read (card text, code, quiz, visual), so fixes are only applied to the script the findings were about."""
    import hashlib
    h = hashlib.sha1()
    for c in db.query(ScriptCard).filter(ScriptCard.script_id == script_id).order_by(ScriptCard.card_index).all():
        try:
            q = json.loads(c.quiz_json) if c.quiz_json else {}
            q = {k: q.get(k) for k in ("question", "options", "correct_option_index")} if isinstance(q, dict) else {}
        except ValueError:
            q = {}
        try:
            v = json.loads(c.visual_asset_json) if c.visual_asset_json else {}
            v = {k: v.get(k) for k in ("type", "content")} if isinstance(v, dict) else {}
        except ValueError:
            v = {}
        h.update(json.dumps([c.card_index, c.title, c.content_script, c.code_snippet, q, v], sort_keys=True, default=str).encode())
    return h.hexdigest()


class ReviewApplyBody(BaseModel):
    cards: Optional[List[int]] = None       # apply the fixes for these cards only; None means every fix the review proposed


@app.post("/api/scripts/{script_id}/review", response_model=MultiAgentReviewResponse)
def execute_multi_agent_review(script_id: int, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Step 1 of the review: FIND. The rule checks (code), the reviewer lenses and the meaning check read the whole script and list what needs fixing.
    Nothing in the script is changed. The author reads the findings and then chooses to apply the fixes (see apply_review_fixes)."""
    return _run_review(script_id, _actor, db, "find")


@app.post("/api/scripts/{script_id}/review/apply", response_model=MultiAgentReviewResponse)
def apply_review_fixes(script_id: int, payload: ReviewApplyBody = Body(default=ReviewApplyBody()),
                       _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Step 2: APPLY, only when the author asks. The AI fixes what the last review found (all of it, or the cards chosen), then re-reads only the
    cards it changed, up to MAX_REPAIR_PASSES times. The review is stored again with what was done."""
    return _run_review(script_id, _actor, db, "apply", set(payload.cards) if payload.cards else None)


def _compare_findings(before: list, after: list) -> dict:
    """What happened to the problems an earlier review listed: how many are gone, how many are still there (same card and same rule or mostly the same words) and how
    many are new. Only blockers and majors count."""
    words = lambda t: set(re.findall(r"[a-z]{5,}", (t or "").lower()))
    keep = lambda fs: [f for f in fs if f.get("severity") in ("blocker", "major")]
    before, after = keep(before), keep(after)
    still = 0
    for f in after:
        if any(str(f.get("card_id")) == str(g.get("card_id")) and (f.get("rule") == g.get("rule") or len(words(f.get("problem")) & words(g.get("problem"))) >= 5) for g in before):
            still += 1
    matched = sum(1 for g in before if any(str(f.get("card_id")) == str(g.get("card_id")) and (f.get("rule") == g.get("rule") or len(words(f.get("problem")) & words(g.get("problem"))) >= 5) for f in after))
    return {"before": len(before), "fixed": len(before) - matched, "still_open": matched, "new": max(0, len(after) - still), "now": len(after)}


def _build_checklist(before: list, after: list, notes: list) -> list:
    """The fix checklist: every blocker and major from the earlier review marked Fixed or Still open, then the new ones, each with what was done to its card
    (read from the review's own notes). Fixed and still open are told apart by the same card and rule, or mostly the same words."""
    words = lambda t: set(re.findall(r"[a-z]{5,}", (t or "").lower()))
    keep = lambda fs: [f for f in fs if f.get("severity") in ("blocker", "major", "minor")]
    same = lambda f, g: str(f.get("card_id")) == str(g.get("card_id")) and (f.get("rule") == g.get("rule") or len(words(f.get("problem")) & words(g.get("problem"))) >= 5)
    before, after = keep(before), keep(after)
    actions: dict = {}
    for n in notes:
        for card, what in re.findall(r"Card (\d+): ([^.;]+)", n or ""):
            actions.setdefault(card, []).append(what.strip())
    out, seen = [], set()
    for g in before:
        key = (str(g.get("card_id")), g.get("rule"), (g.get("problem") or "")[:60])
        if key in seen:
            continue
        seen.add(key)
        out.append({"card_id": g.get("card_id"), "rule": g.get("rule"), "severity": g.get("severity"), "problem": (g.get("problem") or "")[:170],
                    "fix": (g.get("suggested_fix") or "")[:170], "status": "open" if any(same(f, g) for f in after) else "fixed",
                    "action": "; ".join(dict.fromkeys(actions.get(str(g.get("card_id")), [])))[:140] or None})
    for f in after:
        if not any(same(f, g) for g in before):
            out.append({"card_id": f.get("card_id"), "rule": f.get("rule"), "severity": f.get("severity"), "problem": (f.get("problem") or "")[:170],
                        "fix": (f.get("suggested_fix") or "")[:170], "status": "new", "action": None})
    return out


def _planned_card_count(script) -> int:
    """How many cards the outline plans (0 when there is no outline)."""
    try:
        return len(_outline_card_list(json.loads(script.outline_json))) if script.outline_json else 0
    except ValueError:
        return 0


def _same_problem_key(problem: str):
    """Reviewers of different lenses word the same problem differently. These are the problems that are known to be reported more than once, so they are merged by what they are about."""
    low = (problem or "").lower()
    if "[[code]]" in low or re.search(r"code (is|was) placed|code above|code that has not appeared", low):
        return "code-placed-after-text"
    if re.search(r"big-?o|o\(n\)", low):
        return "big-o"
    return None


def _checklist_from_findings(findings: list) -> list:
    """Every problem a review found, blocker then major then minor, each once, as a to-do list the AI works through when the author asks for the fixes.
    A problem about the whole script has no card to rewrite, so it is marked as needing the author."""
    words = lambda t: set(re.findall(r"[a-z]{5,}", (t or "").lower()))
    rank = {"blocker": 0, "major": 1, "minor": 2}
    out: list = []
    for f in sorted((f for f in findings if f.get("severity") in rank), key=lambda f: (rank[f["severity"]], str(f.get("card_id")))):
        card = f.get("card_id")
        key = _same_problem_key(f.get("problem"))
        if any(str(g["card_id"]) == str(card) and (len(words(f.get("problem")) & words(g["problem"])) >= 5 or (f.get("rule") == g["rule"] and (f.get("problem") or "")[:50] == g["problem"][:50])
                                                     or (key and key == _same_problem_key(g["problem"]))) for g in out):
            continue
        out.append({"card_id": card, "rule": f.get("rule"), "severity": f["severity"], "problem": (f.get("problem") or "")[:170], "fix": (f.get("suggested_fix") or "")[:170],
                    "status": "todo" if str(card).isdigit() else "manual", "action": None})
    return out


def _run_review(script_id: int, _actor, db: Session, mode: str = "find", only_cards=None):
    """mode "find": round 1 only, nothing changed. mode "apply": start from the stored review and repair (all cards, or only_cards), then re-read what changed.
    mode "full": both in one go (find, then repair loop), used by tests. The loop stops as soon as no blockers are left, when two rounds in a row make
    no progress, or at MAX_REPAIR_PASSES. Whatever is still open is left for the SME."""
    bind_usage_script(script_id)       # every model call in this request is recorded against this script
    from agents.rule_checker import check_script, as_review, kit_required_items
    from agents.moderator import moderate_and_repair
    from agents.reviewer import merge_lens_reviews

    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")
    if not db.query(ScriptCard).filter(ScriptCard.script_id == script_id).first():
        raise HTTPException(status_code=400, detail="No cards drafted yet to review.")
    from agents.progress import set_checklist, mark_card
    set_checklist(script_id, None)
    fix_all = mode == "apply"              # when the author asks for the fixes, every problem is fixed: blockers, majors and minors
    stored_lens, stored_fit = [], []
    if mode == "apply":
        try:
            stored = json.loads(script.review_json) if script.review_json else None
        except ValueError:
            stored = None
        if not stored or not stored.get("reviews"):
            raise HTTPException(status_code=409, detail="Run the AI review first. There is nothing to apply yet.")
        if stored.get("incomplete"):
            raise HTTPException(status_code=409, detail="The last review did not finish (a reviewer could not run). Run the review again before applying fixes.")
        if stored.get("cards_hash") != _cards_hash(db, script_id):
            raise HTTPException(status_code=409, detail="The script changed after the review, so its findings may be out of date. Run the review again, then apply the fixes.")
        if not any(f.get("severity") in ("blocker", "major", "minor") and str(f.get("card_id")).isdigit() for r in stored["reviews"] for f in (r.get("findings") or [])):
            raise HTTPException(status_code=409, detail="The review found nothing to fix.")
        queue = stored.get("checklist") or _checklist_from_findings([f for r in stored["reviews"] for f in (r.get("findings") or [])])
        set_checklist(script_id, [{**i, "status": "todo" if i.get("status") in ("open", "new", "applied") else i.get("status")} for i in queue])
        stored_lens = [r for r in stored["reviews"] if r.get("lens_name") != "Rule Check (automatic)"]
        stored_fit = [f for r in stored["reviews"] if r.get("lens_name") == "Rule Check (automatic)" for f in (r.get("findings") or []) if f.get("rule") in ("V5", "Q4", "C1")]
    do_prep = mode in ("apply", "full") and only_cards is None       # the free fixes and the setup checklist are changes: only on apply

    from agents.progress import report
    title, agendas, outcomes = _script_scope(script)
    scope = _scope_digest(script)
    kit = _opening_kit(script)
    required_content = kit_required_items(kit)[0] if kit else {}
    opening = _program_opening(script)
    continuity = _continuity_context(script, db)
    try:
        agenda_timing_now = _agenda_timing_for(script, json.loads(script.outline_json) if script.outline_json else None)
    except ValueError:
        agenda_timing_now = []
    previous_findings: list = []
    try:
        previous_findings = [f for r in (json.loads(script.review_json).get("reviews") or []) for f in (r.get("findings") or [])] if script.review_json else []
    except ValueError:
        previous_findings = []
    earlier_findings: list = []            # what the last review of this script reported, so a fixed script is not marked again for the same things
    try:
        for r in (json.loads(script.review_json).get("reviews") or []) if script.review_json else []:
            if not str(r.get("lens_name") or "").startswith("Rule Check"):
                earlier_findings += [f"Card {f.get('card_id')}: {f.get('problem')}" for f in (r.get("findings") or []) if f.get("severity") in ("blocker", "major") and f.get("problem")]
    except ValueError:
        pass
    notes: list = []
    reviews: list = []
    lens_reviews: list = []
    all_passed = False
    passes_done = 0
    not_run: list = []
    try:
        _dismissed = list((json.loads(script.outline_json) or {}).get("dismissed_findings") or []) if script.outline_json else []
    except (ValueError, AttributeError):
        _dismissed = []
    _newly_dismissed: list = []     # findings the final check dropped in this run; remembered so the same false alarm is not shown again
    changed_since = None            # None: nothing reviewed yet, so read every card
    previous_blockers, stalled = None, 0
    fit_findings: list = []         # the model's meaning check of visuals and quizzes, kept for cards not read again

    def read_cards(cards):
        """The three lenses over these cards; one more try, after a pause, when a lens could not run (usually a rate limit)."""
        got = run_multi_lens_reviews(class_title=title, cards=cards, target_duration_mins=script.duration_minutes,
                                     content_mix_beginner=script.content_mix_beginner, scope_digest=scope, script_id=script_id, lens_keys=_script_lenses(script), program=_program_of(script),
                                     already_reported=earlier_findings, context_cards=_review_cards_dicts(db, script_id),
                                     dismissed=_dismissed + _newly_dismissed, dropped_out=_newly_dismissed)
        if any(r.get("ran") is False and not r.get("passed", False) for r in got):
            import time as _time
            report(script_id, "The model's per-minute limit was reached; trying the reviewers again in 30 seconds")
            _time.sleep(30)
            got = run_multi_lens_reviews(class_title=title, cards=cards, target_duration_mins=script.duration_minutes,
                                         content_mix_beginner=script.content_mix_beginner, scope_digest=scope, script_id=script_id, lens_keys=_script_lenses(script), program=_program_of(script),
                                         already_reported=earlier_findings, context_cards=_review_cards_dicts(db, script_id),
                                     dismissed=_dismissed + _newly_dismissed, dropped_out=_newly_dismissed)
        return got

    if do_prep and _setup_wanted(script) and _load_setup(script) is None:  # a programming class gets its before-the-class checklist made along the way (best effort)
        from agents.class_setup import is_programming
        if is_programming(_review_cards_dicts(db, script_id)):
            try:
                report(script_id, "Making the before-the-class setup checklist")
                _make_setup(script, db)
                db.commit()
                notes.append("Made the before-the-class setup checklist.")
            except Exception as e:
                print(f"Setup checklist skipped: {e}")

    try:                             # a free code fix: the agenda card lists every agenda item with its time
        if not do_prep:
            raise ValueError("review only")
        from agents.timeline import ensure_agenda_block
        outline_now = json.loads(script.outline_json) if script.outline_json else None
        timing_now = _agenda_timing_for(script, outline_now)
        for agenda_card in db.query(ScriptCard).filter(ScriptCard.script_id == script_id, ScriptCard.pedagogical_phase.ilike("agenda")).all():
            fixed_body = ensure_agenda_block(agenda_card.content_script or "", timing_now)
            if fixed_body != agenda_card.content_script:
                agenda_card.content_script = fixed_body
                db.commit()
                notes.append("Added the agenda, with the time for each item, to the agenda card.")
    except ValueError:
        pass

    if opening and do_prep:          # a free code fix: the first card of a program's first class carries the approved welcome
        from agents.shared_context import ensure_opening_welcome, has_opening_welcome
        first_card = db.query(ScriptCard).filter(ScriptCard.script_id == script_id, ~ScriptCard.pedagogical_phase.ilike("instructor%")).order_by(ScriptCard.card_index).first()
        if first_card is not None and not has_opening_welcome(first_card.content_script):
            first_card.content_script = ensure_opening_welcome(first_card.content_script, _opening_welcome(script))
            db.commit()
            notes.append(f"Added the approved spoken welcome to the start of card {first_card.card_index}.")

    for attempt in range(MAX_REPAIR_PASSES + 1):
        cards_dicts = _review_cards_dicts(db, script_id)
        reuse = mode == "apply" and attempt == 0            # fixing what the last review found: its findings are used, not read again
        if reuse:
            lens_reviews, fit_findings = list(stored_lens), list(stored_fit)
        elif changed_since is None:
            report(script_id, "Review round 1: checking the rules and reading every card")
            lens_reviews = read_cards(cards_dicts)
        else:
            report(script_id, f"Review round {attempt + 1}: re-reading the {len(changed_since)} repaired cards")
            fresh = read_cards([c for c in cards_dicts if c["card_index"] in changed_since])
            lens_reviews = merge_lens_reviews(lens_reviews, fresh, changed_since)
        from agents.fit_checker import judge_fit
        if reuse:
            fresh_fit, fit_problem = [], None
        else:
            report(script_id, "Checking that the diagrams, animations and quizzes say the right thing")
            fresh_fit, fit_problem = judge_fit(cards_dicts, scope, script_id, only=changed_since)
            from agents.consistency import judge_consistency
            report(script_id, "Checking that the cards agree with each other")
            try:
                _shared_now = __import__("agents.class_data", fromlist=["review_block"]).review_block(json.loads(script.outline_json)) if script.outline_json else ""
            except ValueError:
                _shared_now = ""
            fresh_cons, cons_problem = judge_consistency(cards_dicts, scope, _shared_now, script_id)      # the whole script, every round: a repaired card can now disagree with another
            from agents.reviewer import verify_finding_list
            fresh_fit = verify_finding_list(fresh_fit, cards_dicts, "Meaning check", script_id, _newly_dismissed, _dismissed)       # each finding is checked against the cards it names before anything is repaired
            fresh_cons = verify_finding_list(fresh_cons, cards_dicts, "Consistency", script_id, _newly_dismissed, _dismissed)
            fit_findings = [f for f in fit_findings if f.get("rule") != "C1" and changed_since is not None and f["card_id"] not in changed_since] + fresh_fit + fresh_cons
            if cons_problem and not any("agree with each other" in n for n in notes):
                notes.append(f"The check that the cards agree with each other could not run ({cons_problem}).")
        if fit_problem and not any("meaning check" in n for n in notes):
            notes.append(f"The meaning check of diagrams and quizzes could not run ({fit_problem}); only the word check was done.")
        rule_review = as_review(check_script(cards_dicts, int(script.duration_minutes), agendas, outcomes, script.code_ratio,
                                             required_content=required_content, program_opening=opening, class_title=title,
                                             upcoming=continuity["upcoming"], known_terms=continuity["known_terms"], agenda_timing=agenda_timing_now,
                                             language_agnostic=_untimed_agenda(script), planned_cards=_planned_card_count(script), profile=_script_profile(script), previous_class=continuity["previous"] if (continuity["previous"] or {}).get("has_record") else None,
                                             running_example=_example_for_review(script)) + fit_findings)
        from agents.progress import add_partial
        add_partial(script_id, rule_review)
        reviews = [rule_review] + lens_reviews
        not_run = [r for r in lens_reviews if r.get("ran") is False and not r.get("passed", False)]
        if not_run:
            why = sorted({(r.get("summary", "").split("(", 1)[-1].rstrip(").")) for r in not_run})
            notes.append(f"{len(not_run)} of {len(lens_reviews)} reviewers could not run: {'; '.join(why)[:200]}. Run the review again.")
        # a script only passes when every lens actually ran and passed
        all_passed = not not_run and all(r.get("passed", False) for r in reviews)
        blockers = sum(int(r.get("blockers", 0)) for r in reviews)
        majors = sum(int(r.get("majors", 0)) for r in reviews)
        open_cards = [f for r in reviews for f in (r.get("findings") or []) if f.get("severity") in ("blocker", "major", "minor") and str(f.get("card_id")).isdigit()]
        if all_passed and not (fix_all and open_cards):
            notes.append("All review lenses and automatic rule checks passed." if attempt == 0 else f"Passed after {attempt} repair pass(es).")
            break
        if not_run:
            break                                   # repairing on a partial review would be guessing
        if mode == "find":
            notes.append(f"Nothing in the script was changed. The review found {blockers} blockers and {majors} major problems. Read them and fix what you agree with.")
            break
        if not fix_all and blockers == 0 and (attempt >= 1 or majors == 0):
            notes.append(f"No blockers left after {attempt} repair pass(es); the {majors} remaining major findings are for the SME.")
            break
        if attempt >= MAX_REPAIR_PASSES:
            notes.append(f"Stopped after {MAX_REPAIR_PASSES} repair passes with {blockers} blockers left; they are for the SME.")
            break
        stalled = stalled + 1 if (previous_blockers is not None and blockers >= previous_blockers) else 0
        if stalled >= 2:
            notes.append(f"Stopped: two repair passes in a row did not reduce the {blockers} blockers; they are for the SME.")
            break
        previous_blockers = blockers

        chosen = [{**r, "findings": [f for f in (r.get("findings") or []) if only_cards is None or str(f.get("card_id")) in {str(c) for c in only_cards}]} for r in reviews]
        fit_changed = _repair_visuals_and_quizzes(script, db, chosen, notes, all_severities=fix_all)     # visuals and quizzes are made again; the Moderator edits text
        for_moderator = [{**r, "findings": [f for f in (r.get("findings") or []) if f.get("rule") not in VISUAL_FIT_RULES + ("Q1",)]} for r in chosen]
        cards_dicts = _review_cards_dicts(db, script_id)
        repaired, _gtg, info = moderate_and_repair(
            cards=cards_dicts, reviews=for_moderator, target_duration_mins=int(script.duration_minutes),
            iteration=attempt + 1, scope_digest=scope, script_id=script_id, max_passes=MAX_REPAIR_PASSES,
            **({"severities": ("blocker", "major", "minor"), "max_cards": 40, "on_card": lambda idx, ok: mark_card(script_id, idx, "applied" if ok else "open")} if fix_all else {}))
        notes.append(info["summary"] + (" " + "; ".join(info["fixed"]) if info.get("fixed") else ""))
        passes_done = attempt + 1
        if not info["changed"] and not fit_changed:
            notes.append("The Moderator could not change anything more; the remaining findings are for the SME.")
            break                               # nothing changed, so another review would repeat itself
        by_index = {c["card_index"]: c for c in repaired}
        for row in db.query(ScriptCard).filter(ScriptCard.script_id == script_id, ScriptCard.card_index.in_(info["changed"])).all():
            new = by_index[row.card_index]
            row.title = new.get("title") or row.title
            row.duration_mins = new.get("duration_mins") or row.duration_mins
            row.content_script = new.get("content_script") or row.content_script
            if row.quiz_json or new.get("quiz"):                              # a repaired quiz card keeps the one quiz format
                from agents.rule_checker import normalize_quiz_text
                row.content_script = normalize_quiz_text(row.content_script, new.get("quiz") or _quiz_of(row))
            row.stage_directions = new.get("stage_directions") or row.stage_directions
            code_before = row.code_snippet
            row.code_snippet = new.get("code_snippet")
            row.code_language = new.get("code_language") or row.code_language
            if (row.code_snippet or "").strip() and row.code_snippet != code_before:
                _run_card_code(row)
            if new.get("quiz"):
                row.quiz_json = json.dumps(new["quiz"])
            if new.get("sources") is not None:
                from agents.source_fetcher import resolve_sources
                row.sources_json = json.dumps(resolve_sources(new["sources"], [script.reference_urls, script.api_docs, script.additional_resources]))
        db.commit()
        if opening:                      # a rewrite must never drop the approved welcome of a track's first class: it is put back by code
            from agents.shared_context import ensure_opening_welcome, has_opening_welcome
            first_spoken = db.query(ScriptCard).filter(ScriptCard.script_id == script_id, ~ScriptCard.pedagogical_phase.ilike("instructor%")).order_by(ScriptCard.card_index).first()
            if first_spoken is not None and not has_opening_welcome(first_spoken.content_script):
                first_spoken.content_script = ensure_opening_welcome(first_spoken.content_script, _opening_welcome(script))
                db.commit()
                notes.append(f"Card {first_spoken.card_index}: the approved welcome was put back after the rewrite.")
        changed_since = set(info["changed"]) | fit_changed

    if _newly_dismissed:
        from agents.reviewer import card_fingerprint
        _fps = {c["card_index"]: card_fingerprint(c) for c in _review_cards_dicts(db, script_id)}
        try:
            _outline = json.loads(script.outline_json) if script.outline_json else {}
            if isinstance(_outline, dict):
                _outline["dismissed_findings"] = (_dismissed + [{**d, "fp": _fps.get(d.get("card"))} for d in _newly_dismissed if d.get("card") in _fps])[-80:]
                script.outline_json = json.dumps(_outline)
        except ValueError:
            pass
    for r in reviews:
        db.add(ReviewAudit(
            script_id=script_id, lens_name=r.get("lens_name"), reviewer_persona=r.get("reviewer_persona"),
            findings_json=json.dumps(r.get("detailed_findings", [])), score=r.get("score", 9.0),
            passed=r.get("passed", True), retry_iteration=passes_done))

    ran_reviews = [r for r in reviews if r.get("ran") is not False]                 # a reviewer that did not run has no score: it must not drag the average to zero
    overall = round(sum(r.get("score", 9.0) for r in ran_reviews) / len(ran_reviews), 1) if ran_reviews else 0.0
    missing_lenses = [r.get("lens_name") for r in reviews if r.get("ran") is False]
    moderator_notes = " ".join(notes)
    finished = not not_run                                   # every lens actually ran: the script now goes to the SME, with whatever is still open
    script.review_passed, script.review_score, script.review_at = all_passed, overall, datetime.datetime.utcnow()
    script.review_json = json.dumps({"passed": all_passed, "score": overall, "incomplete": missing_lenses, "repairs": passes_done, "notes": moderator_notes,
                                     "at": script.review_at.isoformat(), "lenses": _script_lenses(script), "reviews": reviews,
                                     "mode": mode, "cards_hash": _cards_hash(db, script_id),
                                     "since_last": _compare_findings(previous_findings, [f for r in reviews for f in (r.get("findings") or [])]) if previous_findings else None,
                                     "checklist": (_build_checklist(previous_findings, [f for r in reviews for f in (r.get("findings") or [])], notes) if (previous_findings and mode != "find")
                                                   else _checklist_from_findings([f for r in reviews for f in (r.get("findings") or [])]))}, default=str)
    if finished and script.status in ("Script WIP", "SME Review", "Not Started"):
        script.status = "SME Review"
    log_activity(db, user_name=getattr(_actor, "name", None) or "The AI", user_role=getattr(_actor, "role", None), action_type="AI Fixes Applied" if mode == "apply" else "AI Review Run",
                 description=(f"AI fixes applied to script #{script_id} for '{title}': " if mode == "apply" else f"AI review of script #{script_id} for '{title}': ") + f"{'passed' if all_passed else 'findings left for the SME'} ({overall}/10, {passes_done} repair pass{'es' if passes_done != 1 else ''})")
    db.commit()
    report(script_id, "Review finished", done=True)

    return MultiAgentReviewResponse(
        script_id=script_id, overall_score=overall, is_gtg=all_passed, retry_count=passes_done, reviews=reviews, moderator_notes=moderator_notes)


@app.get("/api/scripts/{script_id}/review/latest")
def latest_review(script_id: int, _actor: User = Depends(script_guard(False)), db: Session = Depends(get_db)):
    """The last AI review of this script, for the author and the Module Owner: every lens's findings, the score and what the Moderator fixed."""
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")
    if not script.review_json:
        return {"ran": False, "lenses": _script_lenses(script)}
    try:
        data = json.loads(script.review_json)
    except ValueError:
        return {"ran": False, "lenses": _script_lenses(script)}
    # a review of an earlier version of the script (the cards changed since, or it was made before reviews were fingerprinted) is marked stale
    return {"ran": True, **data, "stale": data.get("cards_hash") != _cards_hash(db, script_id)}

# ==============================================================================
# 5.1 THE OLD ONE-SHOT PIPELINE (RETIRED)
# ==============================================================================

@app.post("/api/scripts/{script_id}/run-graph")
def retired_run_graph(script_id: int):
    """The earlier all-in-one pipeline wrote scripts with an older writer, skipped the opening kit, the rule checker and the usage
    log, and nothing in the page calls it. Use the steps that do: outline, generate-section (or draft-all), review."""
    raise HTTPException(status_code=410, detail="run-graph has been retired. Use /outline, /draft-all and /review.")

# ==============================================================================
# 6. OFFICIAL MO GTG SIGN-OFF & SNAPSHOT PERSISTENCE
# ==============================================================================

@app.get("/api/scripts/{script_id}/inputs")
def get_script_inputs(script_id: int, _actor: User = Depends(script_guard(False)), db: Session = Depends(get_db)):
    """What the author entered when the script was made, so a revision starts from the same inputs."""
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")
    cls = script.class_entity
    mod = cls.module if cls else None
    trk = mod.track if mod else None
    try:
        agendas = json.loads(script.custom_agendas) if script.custom_agendas else (json.loads(cls.agendas) if cls and cls.agendas else [])
    except ValueError:
        agendas = []
    return {
        "script_id": script.id, "status": script.status, "class_id": cls.id if cls else None, "module_id": mod.id if mod else None,
        "track_id": trk.id if trk else None, "program_id": trk.program_id if trk else None, "class_title": _effective_title(script),
        "track_title": trk.name if trk else None, "module_title": mod.name if mod else None, "agendas": agendas, "has_previous_script": bool((script.previous_script_context or "").strip()), "settings_labels": _settings_labels(script), "learning_outcomes": (script.learning_outcomes or "").strip() or None, "duration_minutes": script.duration_minutes,
        "content_mix_beginner": script.content_mix_beginner, "code_ratio": script.code_ratio, "settings": _script_settings.of(script), "agenda_notice": _agenda_language_clash(script),
        "reference_urls": script.reference_urls or script.additional_resources or "", "api_docs": script.api_docs or "",
        "revision_note": script.revision_note, "revision_by": script.revision_by,
        "revision_at": script.revision_at.isoformat() if script.revision_at else None,
        "cards_count": len(script.cards or []),
    }


@app.post("/api/scripts/{script_id}/revise")
def revise_script(script_id: int, payload: ScriptCreateRequest, user_id: Optional[int] = None, db: Session = Depends(get_db)):
    """The author starts again on a script the Module Owner did not approve: the inputs are updated and the outline is made again. The same script is kept
    (its history, its note); the written cards are replaced only when the new outline is approved."""
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")
    actor = _require_script_access(db, user_id, script, write=True)
    if script.status != "Script WIP" or not script.revision_note:
        raise HTTPException(status_code=409, detail="Only a script the Module Owner sent back for changes can be revised this way.")
    if script.user_id and script.user_id != actor.id:
        raise HTTPException(status_code=403, detail="Only the author of this script can revise it.")
    if payload.class_id != script.class_id:
        raise HTTPException(status_code=400, detail="A revision keeps the same class.")
    script.duration_minutes = payload.duration_minutes
    script.content_mix_beginner = payload.content_mix_beginner
    script.content_mix_advanced = payload.content_mix_advanced
    script.code_ratio = payload.code_ratio
    script.additional_resources = payload.additional_resources
    script.api_docs = payload.api_docs
    script.reference_urls = payload.reference_urls
    script.learning_outcomes = (payload.learning_outcomes or "").strip() or None
    script.custom_agendas = json.dumps(payload.custom_agendas) if payload.custom_agendas else None
    script.custom_class_title = payload.custom_class_title
    _save_settings(script, _settings_from_payload(payload))
    script.outline_json = None
    script.outline_approved = False
    script.regenerate_pending = True
    cls = script.class_entity
    log_activity(db, user_name=actor.name, user_role=actor.role, action_type="Script Revision Started",
                 description=f"Started a revision of script #{script.id} for '{_effective_title(script)}' to address the Module Owner's changes")
    db.add(ScriptEvent(script_id=script.id, user_id=actor.id, user_name=actor.name, user_role=actor.role, event_type="Revision Started"))
    db.commit()
    return {"script_id": script.id, "shareable_uuid": script.shareable_uuid, "status": script.status}


@app.post("/api/scripts/{script_id}/request-changes")
def request_script_changes(script_id: int, body: RequestChangesBody, user_id: Optional[int] = None, db: Session = Depends(get_db)):
    """The Module Owner does not approve a script: it goes back to its author as a draft, with the reason and what to change."""
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")
    user = _require_actor(db, user_id)
    if user.role == "pm":
        raise HTTPException(status_code=403, detail="Program Managers have read-only access and cannot review scripts.")
    if user.role != "mo":
        raise HTTPException(status_code=403, detail="Only the Module Owner of this program can send a script back for changes.")
    prog_id = _script_program_id(script)
    if prog_id and prog_id not in [p.id for p in user.programs]:
        raise HTTPException(status_code=403, detail="Module Owner is not assigned to the program of this script.")
    if script.status != "MO Approval":
        raise HTTPException(status_code=409, detail="This script is not waiting for your review.")
    reason = (body.reason or "").strip()
    if len(reason) < 10:
        raise HTTPException(status_code=400, detail="Please write what needs to change (at least a short sentence) so the author knows what to fix.")
    if len(reason) > 4000:
        raise HTTPException(status_code=400, detail="The note is too long. Keep it under 4000 characters.")

    script.status = "Script WIP"
    script.revision_note = reason
    script.revision_by = user.name
    script.revision_at = datetime.datetime.utcnow()
    db.add(ScriptEvent(script_id=script.id, user_id=user.id, user_name=user.name, user_role="mo", event_type="Changes Requested"))
    cls = script.class_entity
    log_activity(db, user_name=user.name, user_role="mo", action_type="Changes Requested",
                 description=f"Did not approve script #{script.id} for '{cls.title if cls else 'Script'}' and sent it back to the author. Reason: {reason[:300]}")
    db.commit()
    _tell_author(script, "changes", user.name, reason)
    return {"status": script.status, "script_id": script.id, "revision_note": script.revision_note}


@app.post("/api/scripts/{script_id}/approve-gtg")
def approve_script_gtg(script_id: int, user_id: Optional[int] = None, db: Session = Depends(get_db)):
    """Module Owner (MO) applies the official GTG badge and saves memory for Class N+1."""
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")

    user = _require_actor(db, user_id)
    if user.role == "pm":
        raise HTTPException(status_code=403, detail="Program Managers have read-only access and cannot approve scripts.")
    if user.role == "sme":
        raise HTTPException(status_code=403, detail="SMEs/Authors cannot apply official MO GTG marks.")
    if user.role != "mo":
        raise HTTPException(status_code=403, detail="Only the Module Owner of this program can approve a script and add the GTG mark.")
    prog_id = _script_program_id(script)
    if prog_id and prog_id not in [p.id for p in user.programs]:
        raise HTTPException(status_code=403, detail="Module Owner is not assigned to the program of this script.")

    if script.status == "GTG":
        raise HTTPException(status_code=409, detail="This script is already approved.")
    if script.status != "MO Approval":                     # the author sends a script to the Module Owner first; a draft is not theirs to approve yet
        raise HTTPException(status_code=409, detail="This script has not been sent to the Module Owner yet. The author must submit it for review first.")
    if not script.cards:
        raise HTTPException(status_code=400, detail="This script has no cards, so there is nothing to approve.")

    script.status = "GTG" # Good To Go

    script.approved_at = datetime.datetime.utcnow()
    if user_id:
        mo_user = db.query(User).filter(User.id == user_id).first()
        if mo_user:
            script.approved_by_name = mo_user.name
    if not script.approved_by_name:
        script.approved_by_name = "Rohan Gupta (MO)"
    db.commit()

    cls = script.class_entity
    cls_title = cls.title if cls else "Script"
    log_activity(
        db,
        user_name=script.approved_by_name,
        user_role="mo",
        action_type="Official GTG Sign-Off",
        description=f"Approved script #{script.id} for '{cls_title}' with official GTG sign-off and archived memory ledger snapshot"
    )
    _tell_author(script, "approved", script.approved_by_name or "")

    # The record the next class reads: built from this approved script itself (its cards, its outline), never from a stand-in
    from agents.class_memory import build_class_memory
    cls = script.class_entity
    cards_for_memory = _review_cards_dicts(db, script_id)
    try:
        outline_for_memory = json.loads(script.outline_json) if script.outline_json else None
    except ValueError:
        outline_for_memory = None
    next_cls = db.query(Class).filter(
        Class.module_id == cls.module_id,
        Class.sequence_number > cls.sequence_number,
        Class.sequence_number < 1000
    ).order_by(Class.sequence_number.asc()).first()
    memory = build_class_memory(_effective_title(script), cards_for_memory, outline_for_memory, next_cls.title if next_cls else None)
    pointer = memory.get("next_pointer") or (f"Next class: {next_cls.title}." if next_cls else "")
    save_memory_ledger(
        db=db,
        class_id=cls.id,
        module_id=cls.module_id,
        terms=memory["terms"],
        abstractions=[a["name"] for a in memory["artefacts"]],
        analogy=memory["running_example"],          # None when the class had none: the next class chooses its own
        cliffhanger=pointer or None,
        summary=memory
    )

    if not script.share_revoked_at:                        # a link an owner switched off stays off
        from models import default_share_expiry
        script.share_expires_at = default_share_expiry()
        db.commit()
    return {
        "status": "OFFICIALLY_APPROVED",
        "script_id": script.id,
        "gtg_badge": True,
        "shareable_url": f"/script/{script.shareable_uuid}",
        "message": "Script approved with official GTG mark. Memory ledger snapshot archived for next class."
    }

# ==============================================================================
# 7. SCRIPT DETAILS & SHAREABLE PERMALINK
# ==============================================================================

@app.get("/api/scripts/{script_id}", response_model=ScriptDetailResponse)
def get_script_detail(script_id: int, _actor: User = Depends(script_guard(False)), db: Session = Depends(get_db)):
    """Full script cards, visual diagrams, and metadata."""
    return _build_script_detail(script_id, db)

def _approved_urls(script) -> list:
    """Every link the SME supplied: reference URLs, API docs, additional resources, and the links in the program kit."""
    from agents.sources import provided_urls
    texts = [script.reference_urls, script.api_docs, script.additional_resources]
    try:
        kit = _opening_kit(script)
        texts += [str(v) for v in (kit or {}).get("facts", {}).values()]
    except Exception:
        pass
    return provided_urls(*texts)


OUTSIDE_KINDS = ("fetched", "search", "link")        # found by the AI outside the module's approved list: the SME checks these before they are relied on (FR-14)


def _card_sources(script, card) -> list:
    """The references a card shows: what is stored plus a line for each link in its text."""
    from agents.sources import body_links, norm_url
    stored = json.loads(card.sources_json) if card.sources_json else None
    in_text = {norm_url(u) for _l, u in body_links(card.content_script)}
    shown = _with_link_sources(card.content_script, stored, _approved_urls(script)) or []
    return [x for x in shown if not (x.get("rejected") and norm_url(x.get("url") or "") not in in_text)]      # a rejected link the author has since taken out of the text is gone


def _references_to_check(script) -> list:
    """[(card_index, source)] for every outside reference the SME has not accepted yet, and every one they rejected that is still in the card's text."""
    out = []
    for card in sorted(script.cards or [], key=lambda c: c.card_index):
        for src in _card_sources(script, card):
            if src.get("url_kind") in OUTSIDE_KINDS and not src.get("validated"):
                out.append((card.card_index, src))
    return out


@app.post("/api/scripts/{script_id}/cards/{card_index}/sources/review")
def review_card_source(script_id: int, card_index: int, payload: SourceReviewRequest, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """The SME checks one reference the AI found: accept it (it is then marked as checked by them), or remove it. A link that is also written in the card's
    text cannot disappear from the list on its own, so it is marked rejected and the SME edits the card to take it out."""
    from agents.sources import norm_url
    script = db.query(Script).filter(Script.id == script_id).first()
    card = db.query(ScriptCard).filter(ScriptCard.script_id == script_id, ScriptCard.card_index == card_index).first()
    if not script or not card:
        raise HTTPException(status_code=404, detail="Card not found")
    if payload.decision not in ("accept", "remove"):
        raise HTTPException(status_code=400, detail="The decision must be accept or remove.")
    key = norm_url(payload.url)
    shown = _card_sources(script, card)
    target = next((x for x in shown if norm_url(x.get("url") or "") == key), None)
    if target is None:
        raise HTTPException(status_code=404, detail="That reference is not on this card.")
    stored = [x for x in (json.loads(card.sources_json) if card.sources_json else []) if norm_url(x.get("url") or "") != key]
    in_text = any(norm_url(u) == key for _l, u in __import__("agents.sources", fromlist=["body_links"]).body_links(card.content_script))
    now = datetime.datetime.utcnow().isoformat()
    if payload.decision == "accept":
        stored.append({**target, "validated": True, "rejected": False, "validated_by": _actor.name, "validated_at": now})
    elif in_text:
        stored.append({**target, "validated": False, "rejected": True, "validated_by": _actor.name, "validated_at": now})
    card.sources_json = json.dumps(stored)
    _reopen_if_approved(db, script_id, _actor)
    log_activity(db, user_name=_actor.name, user_role=_actor.role, action_type="Reference Checked",
                 description=f"{'Accepted' if payload.decision == 'accept' else 'Removed'} a reference on card {card_index} of script #{script_id}: {(target.get('source') or target.get('url') or '')[:80]}")
    db.commit()
    return {"status": "OK", "decision": payload.decision, "still_in_text": in_text and payload.decision == "remove",
            "left_to_check": len(_references_to_check(db.query(Script).filter(Script.id == script_id).first()))}


from agents.card_markers import POINTS_AT_VISUAL as _POINTS_AT_VISUAL


def _visual_missing(card, visual_data) -> bool:
    """True when a teaching card's words point at a diagram or picture ("here is the same sketch as a diagram", "notice the arrow") and the card has none."""
    if visual_data or str(card.pedagogical_phase or "").lower().replace(" ", "_") not in ("concept", "problem", "walkthrough", "faq", "recap"):
        return False
    return bool(_POINTS_AT_VISUAL.search(card.content_script or ""))


def _with_link_sources(body, sources, approved_urls):
    """The card's sources plus an entry for each link its text gives, so every link shows its source."""
    from agents.sources import add_link_sources
    return add_link_sources(body, sources, approved_urls)


def _put_agenda_in_welcome(script, db: Session) -> None:
    """The welcome card carries the class agenda with each item's time, right after the welcome, and the card's talk continues after it. Free and
    repeatable: it changes the card only when the agenda or a time is missing."""
    from agents.timeline import ensure_agenda_block
    try:
        outline = json.loads(script.outline_json) if script.outline_json else None
    except ValueError:
        return
    timing = _agenda_timing_for(script, outline)
    card = next((c for c in sorted(script.cards, key=lambda c: c.card_index) if (c.pedagogical_phase or "").lower() == "agenda" and (c.content_script or "").strip()), None)
    if not timing or card is None:
        return
    body = ensure_agenda_block(card.content_script, timing)
    if body != card.content_script:
        _set_card_text_quietly(card, body)
        db.commit()


def _build_script_detail(script_id: int, db: Session):
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")
    _put_agenda_in_welcome(script, db)
    approved_urls = _approved_urls(script)

    cls = script.class_entity
    mod = cls.module
    prog = mod.track.program

    from agents.timeline import build_timeline
    from agents.rule_checker import spoken_words as _spoken_words
    from agents.shared_context import word_budget as _word_budget, word_ceiling as _word_ceiling
    from agents.card_history import counts as _history_counts
    history_counts = _history_counts(db, [c.id for c in script.cards])
    _profile = _script_profile(script)
    clock_by_card = {t["card_index"]: t for t in build_timeline([{"card_index": c.card_index, "duration_mins": c.duration_mins} for c in script.cards])}
    cards_out = []
    for c in sorted(script.cards, key=lambda card: card.card_index):
        visual_data = json.loads(c.visual_asset_json) if c.visual_asset_json else None
        if isinstance(visual_data, str):
            try:
                visual_data = json.loads(visual_data)
            except Exception:
                pass

        quiz_data = json.loads(c.quiz_json) if c.quiz_json else None
        if isinstance(quiz_data, str):
            try:
                quiz_data = json.loads(quiz_data)
            except Exception:
                pass

        cards_out.append(ScriptCardOut(
            id=c.id,
            card_index=c.card_index,
            title=c.title,
            duration_mins=c.duration_mins,
            target_words=c.target_words,
            pedagogical_phase=c.pedagogical_phase,
            stage_directions=c.stage_directions,
            learner_faqs=_faq_list(c.learner_faqs),
            content_script=__import__("agents.rule_checker", fromlist=["strip_card_headers"]).strip_card_headers(c.content_script),
            code_snippet=c.code_snippet,
            code_language=c.code_language,
            quiz=quiz_data,
            visual_type=visual_data.get("type") if visual_data else None,
            visual_content=visual_data.get("content") if visual_data else None,
            visual_caption=visual_data.get("caption") if visual_data else None,
            visual_id=visual_data.get("id") if visual_data else None,
            quiz_public_url=(quiz_data.get("public_url") if isinstance(quiz_data, dict) else None),
            code_public_url=((json.loads(c.code_run_json) or {}).get("public_url") if getattr(c, "code_run_json", None) else None),
            visual_public_url=(visual_data.get("public_url") if visual_data and visual_data.get("type") in ("animation", "image") else None),
            visual_srcdoc=(__import__("agents.safe_html", fromlist=["animation_document"]).animation_document(visual_data.get("content"))
                           if visual_data and visual_data.get("type") == "animation"
                           and __import__("agents.safe_html", fromlist=["animation_is_complete"]).animation_is_complete(visual_data.get("content")) else None),
            visual_approved=bool(visual_data.get("approved")) if visual_data else False,
            visual_stale=bool(visual_data.get("stale")) if visual_data else False,
            code_run=json.loads(c.code_run_json) if getattr(c, "code_run_json", None) else None,
            visual_source=visual_data.get("source") if visual_data else None,
            visual_note=(visual_data.get("note") or
                         ("This animation was cut off while it was being written, so it cannot play. Press Regenerate."
                          if visual_data and visual_data.get("type") == "animation"
                          and not __import__("agents.safe_html", fromlist=["animation_is_complete"]).animation_is_complete(visual_data.get("content")) else None))
                        if visual_data else None,
            sources=_with_link_sources(c.content_script, json.loads(c.sources_json) if c.sources_json else None, approved_urls),
            is_approved=c.is_approved,
            visual_missing=_visual_missing(c, visual_data),
            undo_count=history_counts.get(c.id, {}).get("undo", 0), redo_count=history_counts.get(c.id, {}).get("redo", 0),
            starts_at_sec=clock_by_card[c.card_index]["start_sec"], ends_at_sec=clock_by_card[c.card_index]["end_sec"],
            spoken_words=(_spoken_words(c.content_script) if (c.pedagogical_phase or "").lower() not in ("instructor_note", "instructor note") else None),
            word_budget=_word_budget(c.duration_mins, _profile, c.pedagogical_phase)[0], words_max=_word_ceiling(c.duration_mins, _profile, c.pedagogical_phase),
            pace_wpm=__import__("agents.shared_context", fromlist=["x"]).pace_for(_profile, c.pedagogical_phase)
        ))

    from agents.time_check import check as _time_check, spoken as _time_spoken
    from agents.shared_context import DSA_LIMITS as _DSA, LIMITS as _LIM
    wpm = float(_DSA["words_per_minute"] if _profile == "dsa" else _LIM["words_per_minute"])
    planned_n = _planned_cards(script)
    spoken_total = sum(c_.spoken_words or 0 for c_ in cards_out)
    spoken_minutes = sum((c_.spoken_words or 0) / float(c_.pace_wpm or wpm) for c_ in cards_out)        # each card at its own pace: a DSA welcome, agenda and quiz are said at the usual pace
    time_info = {"planned": _time_check(sum(float(c_.duration_mins or 0) for c_ in cards_out), float(script.duration_minutes), "script") if cards_out else None,
                 "spoken": _time_spoken(spoken_total, wpm, float(script.duration_minutes), len(cards_out), planned_n, minutes=spoken_minutes, slack=0.25 if _profile == "dsa" else 0.0) if cards_out else None}
    if time_info["planned"] and planned_n is not None and len(cards_out) < planned_n:
        time_info["planned"] = None                                  # only some cards are written: the whole class cannot be judged yet
    return ScriptDetailResponse(
        time_check=time_info, words_per_minute=wpm,
        planned_cards=planned_n,
        id=script.id,
        class_id=cls.id,
        class_title=_effective_title(script),
        module_name=mod.name,
        track_name=mod.track.name if (mod and mod.track) else "Standard",
        program_id=prog.id,
        program_name=prog.name,
        status=script.status,
        shareable_uuid=script.shareable_uuid,
        duration_minutes=script.duration_minutes,
        cards_count=len(cards_out),
        created_at=script.created_at,
        cards=cards_out,
        agenda=[{"item": t["item"], "minutes": t["minutes"]} for t in _agenda_timing_for(script, json.loads(script.outline_json) if script.outline_json else None)],
        setup=_load_setup(script),
        revision_note=script.revision_note if script.status != "GTG" else None,
        revision_by=script.revision_by if (script.revision_note and script.status != "GTG") else None,
        revision_at=script.revision_at if (script.revision_note and script.status != "GTG") else None,        author_name=re.sub(r"\s*\((?:SME|MO|PM|Admin)\)\s*$", "", script.sme_name or (script.user.name if script.user else ""), flags=re.I).strip() or None,
        review_passed=script.review_passed, review_score=script.review_score, review_at=script.review_at,
        approved_by_name=(re.sub(r"\s*\((?:SME|MO|PM|Admin)\)\s*$", "", script.approved_by_name or "", flags=re.I).strip() or None) if script.status == "GTG" else None,
        approved_at=script.approved_at if script.status == "GTG" else None,
    )


# ---- share links: they expire and can be revoked ------------------------------------------------------------------

def _share_state(script: Script) -> dict:
    """Is the script's public link working, and until when?"""
    now = datetime.datetime.utcnow()
    if script.share_revoked_at:
        status = "revoked"
    elif script.share_expires_at and script.share_expires_at <= now:
        status = "expired"
    else:
        status = "active"
    days_left = None
    if script.share_expires_at and status == "active":
        days_left = max(0, (script.share_expires_at - now).days)
    return {
        "url": f"/script/{script.shareable_uuid}", "status": status, "active": status == "active",
        "expires_at": script.share_expires_at.isoformat() if script.share_expires_at else None,
        "days_left": days_left, "never_expires": script.share_expires_at is None,
        "revoked_at": script.share_revoked_at.isoformat() if script.share_revoked_at else None,
    }


def _closed_link_message(state: dict) -> str:
    return ("This link has been switched off by the script owner." if state["status"] == "revoked"
            else "This link has expired. Ask the script owner for a new one.")


@app.get("/api/scripts/{script_id}/share")
def get_share_state(script_id: int, _actor: User = Depends(script_guard(False)), db: Session = Depends(get_db)):
    script = db.query(Script).filter(Script.id == script_id).first()
    return _share_state(script)


@app.post("/api/scripts/{script_id}/share/revoke")
def revoke_share_link(script_id: int, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Switch the public link off now. Anyone holding it sees a 'switched off' page."""
    script = db.query(Script).filter(Script.id == script_id).first()
    script.share_revoked_at = datetime.datetime.utcnow()
    db.commit()
    return _share_state(script)


@app.post("/api/scripts/{script_id}/share/renew")
def renew_share_link(script_id: int, days: Optional[int] = None, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Make a NEW link (the old address stops working for good) valid for `days` (default SHARE_LINK_DAYS; 0 = never)."""
    import uuid as _uuid
    from models import default_share_expiry
    if days is not None and (days < 0 or days > 365):
        raise HTTPException(status_code=400, detail="days must be between 0 (never expires) and 365.")
    script = db.query(Script).filter(Script.id == script_id).first()
    script.shareable_uuid = str(_uuid.uuid4())
    script.share_revoked_at = None
    script.share_expires_at = default_share_expiry() if days is None else (
        datetime.datetime.utcnow() + datetime.timedelta(days=days) if days > 0 else None)
    db.commit()
    return _share_state(script)

@app.get("/api/scripts/share/{shareable_uuid}")
def get_shared_script(shareable_uuid: str, db: Session = Depends(get_db)):
    """Public read-only permalink for live instructors and MOs."""
    script = db.query(Script).filter(Script.shareable_uuid == shareable_uuid).first()
    if not script:
        raise HTTPException(status_code=404, detail="Shared script not found")
    state = _share_state(script)
    if not state["active"]:
        raise HTTPException(status_code=410, detail=_closed_link_message(state))
    return _build_script_detail(script.id, db)

@app.delete("/api/scripts/{script_id}")
def delete_script(
    script_id: int,
    user_id: Optional[int] = None,
    db: Session = Depends(get_db)
):
    """Deletes a generated script and all of its associated cards, visual assets, and audits."""
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")

    user = _require_script_access(db, user_id, script, write=True, allow_admin_write=True)
    if user.role == "sme" and script.user_id and script.user_id != user.id:
        raise HTTPException(status_code=403, detail="SMEs can only delete scripts they authored.")
    if user.role in ("sme", "mo") and script.status in ("GTG", "MO Approval"):
        raise HTTPException(status_code=409, detail="A script that was approved, or is waiting for the Module Owner, cannot be deleted. Ask an administrator.")

    class_title = script.class_entity.title if script.class_entity else f"Script #{script_id}"
    class_id = script.class_id
    db.delete(script)
    db.commit()
    if not db.query(Script).filter(Script.class_id == class_id, Script.status == "GTG").first():          # no approved script is left for the class, so its saved record no longer describes anything
        db.query(MemoryLedger).filter(MemoryLedger.class_id == class_id).delete(synchronize_session=False)
        db.commit()
    return {"success": True, "message": f"Script #{script_id} ('{class_title}') deleted successfully."}


# ==============================================================================
# 8. INLINE CARD EDITING & CHAT-BASED CO-PILOT (PRD FR-11 & FR-21)
# ==============================================================================

@app.put("/api/scripts/{script_id}/cards/{card_id}")
def update_script_card(script_id: int, card_id: int, payload: CardUpdateRequest, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Allows SME to manually edit any card in the deck (PRD FR-11)."""
    card = db.query(ScriptCard).filter(ScriptCard.id == card_id, ScriptCard.script_id == script_id).first()
    if not card:
        raise HTTPException(status_code=404, detail="Card not found")

    if payload.title is not None:
        card.title = payload.title
    if payload.pedagogical_phase is not None:
        card.pedagogical_phase = payload.pedagogical_phase
    if payload.duration_mins is not None and abs(float(payload.duration_mins) - float(card.duration_mins or 0)) > 0.05:
        minutes_done = _apply_card_minutes(db, db.query(Script).filter(Script.id == script_id).first(), card, float(payload.duration_mins), rebalance=False)          # only this card changes; the page says how far the class is now from its length
    if payload.stage_directions is not None:
        card.stage_directions = payload.stage_directions
    if payload.learner_faqs is not None:
        card.learner_faqs = _faqs_dump(payload.learner_faqs)
    if payload.content_script is not None:
        from agents.rule_checker import strip_card_headers
        _words_before = len(_spoken_words(card.content_script or ""))
        card.content_script = strip_card_headers(payload.content_script)
    code_changed = (payload.code_snippet is not None and payload.code_snippet != card.code_snippet) or \
                   (payload.code_language is not None and payload.code_language != card.code_language)
    if payload.code_snippet is not None:
        card.code_snippet = payload.code_snippet
    if payload.code_language is not None:
        card.code_language = payload.code_language
    if payload.content_script is not None:
        _agenda_choice_after_change(db, script_id, card)           # the agenda card's own list: minutes off, items removed or added
    if payload.is_approved is not None:
        card.is_approved = payload.is_approved
    elif any(v is not None for v in (payload.title, payload.content_script, payload.stage_directions, payload.learner_faqs, payload.code_snippet, payload.code_language)):
        card.is_approved = False                          # the words or code changed, so the card's own approval is taken back, as every other change to a card does
    if code_changed and (card.code_snippet or "").strip():
        _run_card_code(card)

    if any(v is not None for v in (payload.title, payload.duration_mins, payload.pedagogical_phase, payload.stage_directions, payload.learner_faqs, payload.content_script, payload.code_snippet, payload.code_language)):
        _reopen_if_approved(db, script_id, _actor)          # approving a card is not a change to the script; editing it is
    db.commit()
    db.refresh(card)
    continuity_note = None
    if payload.is_approved:                                  # two cards approved side by side are read together: does this one pick up where the one before stopped?
        before = db.query(ScriptCard).filter(ScriptCard.script_id == script_id, ScriptCard.card_index == card.card_index - 1).first()
        if before is not None and before.is_approved and (card.pedagogical_phase or "").lower() not in ("instructor_note", "quiz"):
            from agents.rule_checker import continuity_problem
            spoken_before = db.query(ScriptCard).filter(ScriptCard.script_id == script_id, ScriptCard.card_index < card.card_index,
                                                        ~ScriptCard.pedagogical_phase.ilike("instructor%")).count() > 0
            continuity_note = continuity_problem(card.content_script or "", {"title": before.title, "content_script": before.content_script}, spoken_before)
    extras = {}
    if any(v is not None for v in (payload.title, payload.pedagogical_phase, payload.code_snippet, payload.code_language)):
        _sync_plan_with_card(db, db.query(Script).filter(Script.id == script_id).first(), card)          # the outline shows the card as it is now
        db.commit()
    if payload.content_script is not None or payload.title is not None or payload.duration_mins is not None:
        script_ = db.query(Script).filter(Script.id == script_id).first()
        extras = _after_text_change(db, script_, card, minutes_were_asked=payload.duration_mins is not None, words_before=locals().get('_words_before'))
        db.commit()
    fit = {}
    if locals().get("minutes_done"):                          # the time was changed: say whether the words still fit it, and how far the class is from its length
        fit = {"minutes_result": {"minutes": minutes_done["minutes"], "words": minutes_done["words"], "words_wanted": minutes_done["words_wanted"], "fits": minutes_done["fits"],
                                  "class_message": _class_gap_message(db.query(Script).filter(Script.id == script_id).first(), minutes_done["total"])}}
    return {"status": "UPDATED", "card_id": card.id, "is_approved": card.is_approved, "continuity_note": continuity_note, "message": "Card changes saved successfully.", **extras, **fit}

_CODE_WORDS = re.compile(r"\b(code|query|snippet|program|script|function|variable|loop|run|runs|output|print|error|bug|fix|select|sql|python|java|javascript|syntax|line)\b", re.I)


# ==============================================================================
# THE SETUP CHECKLIST of a programming class: what must work before the class starts
# ==============================================================================

def _load_setup(script):
    """The saved setup checklist, with where each tool is really used in the class's cards (tools no card uses are left out)."""
    from sqlalchemy.orm import object_session
    from agents.class_setup import annotate_usage
    data = _load_setup_raw(script)
    db = object_session(script)
    return annotate_usage(data, _review_cards_dicts(db, script.id)) if (data and db is not None) else data


def _setup_wanted(script) -> bool:
    """A DSA class is taught with pseudocode, so it gets no before-the-class setup unless the SME's additional or reference materials say something is mandatory."""
    if not _style_rules_for(script):
        return True
    notes = " ".join(filter(None, [script.additional_resources, script.api_docs, script.reference_urls]))
    return bool(re.search(r"mandatory|prerequisite|must (?:install|have|be installed|set ?up)|before the class|set ?up|install", notes, re.I))


def _load_setup_raw(script):
    if not _setup_wanted(script):
        return None
    try:
        data = json.loads(script.setup_json) if getattr(script, "setup_json", None) else None
    except ValueError:
        data = None
    return data if isinstance(data, dict) and data.get("items") else None


def _make_setup(script, db: Session) -> dict:
    """Build, check and save the setup checklist from the class's own code. Raises LLMUnavailable or ValueError."""
    from agents.class_setup import build_setup
    cls = script.class_entity
    cards = _review_cards_dicts(db, script.id)
    ctx = {"title": script.custom_class_title or (cls.title if cls else "Programming class"), "minutes": script.duration_minutes,
           "program": cls.module.track.program.name if cls and cls.module and cls.module.track and cls.module.track.program else "",
           "track": _track_name(script),
           "notes": " ".join(filter(None, [script.additional_resources, script.api_docs, script.reference_urls])),
           "only_from_notes": bool(_style_rules_for(script))}
    kit = _opening_kit(script)
    if kit:
        env = {k: v for k, v in (kit.get("facts") or {}).items() if re.search(r"environment|ide|colab|setup|tools?", str(k), re.I)}
        ctx["notes"] += " " + " ".join(f"{k}: {v}" for k, v in env.items())
    setup = build_setup(ctx, cards, lambda prompt: call_llm_json(messages=[{"role": "user", "content": prompt}], max_tokens=2800, temperature=0.2,
                                                                  agent="class_setup", script_id=script.id))
    script.setup_json = json.dumps(setup)
    return setup


@app.get("/api/scripts/{script_id}/setup")
def get_setup(script_id: int, _actor: User = Depends(script_guard(False)), db: Session = Depends(get_db)):
    """The setup checklist (if made) and whether this class needs one (it has code)."""
    from agents.class_setup import is_programming, setup_html, setup_markdown
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")
    setup = _load_setup(script)
    return {"is_programming": _setup_wanted(script) and is_programming(_review_cards_dicts(db, script_id)), "setup": setup, "html": setup_html(setup), "markdown": setup_markdown(setup) or ""}


@app.post("/api/scripts/{script_id}/setup/generate")
def generate_setup(script_id: int, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Make (or remake) the setup checklist: tools, versions, how to check each works, and a checked source link for each."""
    bind_usage_script(script_id)
    from agents.class_setup import is_programming, setup_html
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")
    if not _setup_wanted(script):
        raise HTTPException(status_code=409, detail="This class is taught with pseudocode, so it has no setup checklist. If something is mandatory, put it in the additional or reference materials.")
    if not is_programming(_review_cards_dicts(db, script_id)):
        raise HTTPException(status_code=409, detail="This class has no code yet, so there is nothing to set up. Write the code cards first.")
    if not (llm_configured() and os.getenv("EXECUTION_MODE", "hybrid") != "mock"):
        raise HTTPException(status_code=503, detail="The AI is not configured, so it cannot make the checklist. Add the AI key in backend/.env and restart.")
    try:
        setup = _make_setup(script, db)
    except LLMUnavailable:
        raise
    except Exception as e:
        print(f"Setup checklist failed ({e}).")
        raise HTTPException(status_code=502, detail="The AI could not make the checklist. Nothing was changed; try again.")
    db.commit()
    setup = _load_setup(script)
    return {"is_programming": True, "setup": setup, "html": setup_html(setup)}


# ==============================================================================
# QUIZZES: edit, regenerate and approve one quiz at a time
# ==============================================================================

def _quiz_card(db: Session, script_id: int, card_index: int) -> ScriptCard:
    card = db.query(ScriptCard).filter(ScriptCard.script_id == script_id, ScriptCard.card_index == card_index).first()
    if card is None:
        raise HTTPException(status_code=404, detail="Card not found")
    return card


def _load_quiz(raw):
    """A card's quiz as a dict. Some older cards keep it as JSON inside a JSON string, so a string is decoded once more."""
    try:
        quiz = json.loads(raw) if raw else None
        if isinstance(quiz, str):
            quiz = json.loads(quiz)
    except ValueError:
        quiz = None
    return quiz if isinstance(quiz, dict) else None


def _quiz_of(card: ScriptCard):
    return _load_quiz(card.quiz_json)


def _save_quiz(card: ScriptCard, quiz: dict, approved: bool = False) -> dict:
    quiz = {k: v for k, v in quiz.items() if k != "approved"}
    if approved:
        quiz["approved"] = True
    card.quiz_json = json.dumps(quiz)
    card.is_approved = False                          # the card changed, so the card's own approval is taken back
    return quiz


@app.put("/api/scripts/{script_id}/cards/{card_index}/quiz")
def edit_quiz(script_id: int, card_index: int, payload: QuizEditRequest, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Save the SME's own edit of a quiz: question, options, the right answer, the explanation and why each wrong option is wrong.
    An edited quiz is no longer approved."""
    from agents.quiz_format import quiz_from_edit, quiz_problems
    card = _quiz_card(db, script_id, card_index)
    quiz = quiz_from_edit(payload.question, payload.options, payload.correct_option_index, payload.explanation, payload.reasons)
    # an edit may be unfinished (a reason still to write), so it is saved; the problems are returned and approval will insist on them
    if not str(quiz.get("question") or "").strip() or len([o for o in quiz.get("options", []) if str(o).strip()]) < 2:
        raise HTTPException(status_code=400, detail="A quiz needs a question and at least two options.")
    if not 0 <= payload.correct_option_index < len(quiz["options"]):
        raise HTTPException(status_code=400, detail="Choose which option is the right answer.")
    saved = _save_quiz(card, quiz)
    _reopen_if_approved(db, script_id, _actor)
    db.commit()
    return {"card_index": card_index, "quiz": saved, "problems": quiz_problems(saved)}


@app.post("/api/scripts/{script_id}/cards/{card_index}/quiz/regenerate")
def regenerate_quiz(script_id: int, card_index: int, payload: QuizRegenerateRequest = Body(default=QuizRegenerateRequest()),
                    _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Make this card's quiz again. The AI is shown what the nearby cards taught, so the quiz tests only that, and the right answer is moved
    to a different place so it is not always the same letter."""
    return _regenerate_quiz_core(script_id, card_index, payload.instruction, _actor, db)


def _regenerate_quiz_core(script_id: int, card_index: int, instruction: Optional[str], _actor: Optional[User], db: Session, adding: bool = False):
    """The work of regenerate_quiz, also used by the quiz guard while a script is being written (then there is no signed-in actor)."""
    bind_usage_script(script_id)
    from agents.quiz_format import clean_quiz, move_correct_option, quiz_problems
    from agents.rule_checker import clean_spoken, spoken_text
    card = _quiz_card(db, script_id, card_index)
    script = db.query(Script).filter(Script.id == script_id).first()
    if not (llm_configured() and os.getenv("EXECUTION_MODE", "hybrid") != "mock"):
        raise HTTPException(status_code=503, detail="The AI is not configured, so it cannot make a new quiz. Add the AI key in backend/.env and restart.")
    taught = db.query(ScriptCard).filter(ScriptCard.script_id == script_id, (ScriptCard.card_index <= card_index) if adding else (ScriptCard.card_index < card_index)) \
        .order_by(ScriptCard.card_index.desc()).limit(3).all()
    taught_text = "\n\n".join(f'Card {c.card_index}, "{c.title}": {spoken_text(c.content_script)[:900]}' + (f"\nIts code:\n{c.code_snippet[:500]}" if c.code_snippet else "")
                                for c in reversed(taught)) or "(nothing before this card)"
    old = _quiz_of(card)
    _own = _card_own_note(*sorted(list(taught) + [card], key=lambda c_: -c_.card_index))
    from agents.relevance import topic_stems, what_it_teaches
    try:
        _ol = json.loads(script.outline_json) if script.outline_json else None
    except ValueError:
        _ol = None
    _pl = [c_ for _sid, c_ in _outline_card_list(_ol)] if isinstance(_ol, dict) and _ol.get("sections") else []
    _pc = _pl[card_index - 1] if 1 <= card_index <= len(_pl) else {}
    from agents.relevance import stems as _stems
    qtopic = _stems(" ".join(c_.content_script or "" for c_ in taught)) | topic_stems(card.title, _pc.get("agenda_items"), _pc.get("teaching_shape_note") or "", " ".join(c_.content_script or "" for c_ in taught) + " " + (card.content_script or ""))
    qabout = what_it_teaches(card.title, _pc.get("agenda_items"))
    from agents import script_settings as _qs
    allowed_keys = _qs.of(script)["quiz_types"]
    allowed_pairs = [(k, v) for k, v in _qs.QUIZ_TYPES if k in allowed_keys]
    prompt = (
        f"You write ONE quiz question for a live class.\n{_scope_digest(script)}\n\n"
        f"WHAT THE CLASS JUST TAUGHT (test only this, using only terms taught here or earlier):\n{taught_text}\n\n"
        + (f'THE QUIZ GOES INSIDE THIS CARD, right after its text, and tests what this card teaches: "{card.title}".\n' if adding else f'THIS QUIZ CARD: "{card.title}". {spoken_text(card.content_script)[:300]}\n')
        + (f"THE CURRENT QUIZ (write a different one): {json.dumps({k: old.get(k) for k in ('question', 'options')})}\n" if old else "")
        + ("OTHER QUIZZES IN THIS SCRIPT (ask about a different idea, never the same question or answer): " + " | ".join(x for x in (_quiz_asked(c_) for c_ in db.query(ScriptCard).filter(ScriptCard.script_id == script_id, ScriptCard.card_index != card_index).order_by(ScriptCard.card_index).all()) if x)[:900] + "\n"
           if any(_quiz_asked(c_) for c_ in db.query(ScriptCard).filter(ScriptCard.script_id == script_id, ScriptCard.card_index != card_index).all()) else "")
        + (f"THE SME ASKS: {instruction.strip()[:400]}\n" if (instruction or "").strip() else "")
        + (_own + "\n" if _own else "")
        + (f"THIS CARD'S OWN CODE. The quiz must ask about exactly this code, quoted in the question, and must not use other code:\n{card.code_snippet.strip()[:600]}\n" if (card.code_snippet or "").strip() else "")
        + "\nRules:\n"
          "- question: one or two short sentences. If it uses code, put the code in a fenced block, and the code must run as written (no input(), no network, no files).\n"
          "- options: exactly 4, each one short line of at most 12 words, with NO letter in front. The wrong options are the mistakes learners really make, tempting but clearly wrong once explained. No 'all of the above', no 'none of the above'.\n"
          "- correct_option_index: 0 to 3.\n"
          "- explanation: one or two sentences on why the right option is right. Do not name a letter.\n"
          "- distractor_explanations: for EACH wrong option, keyed by its letter A to D, one short sentence (at most 20 words) on why it is wrong.\n"
          "- No em dashes. Do not use the letters A to D inside the explanations.\n"
          'Return ONLY JSON: {"question": string, "options": [string], "correct_option_index": number, "explanation": string, "distractor_explanations": {"A": string}'
          + (', "quiz_type": one of ' + json.dumps(allowed_keys) + "}\n- quiz_type: which kind of question this is. It must be one of: " + ", ".join(f"{k} ({v})" for k, v in allowed_pairs) + "." if allowed_keys else "}")
    )
    out = None
    for attempt in (1, 2):                      # a quiz of a kind the SME did not choose gets one more try, then is refused
        try:
            out = call_llm_json(messages=[{"role": "user", "content": prompt}], max_tokens=1500, temperature=0.6, agent="quiz_regenerate", script_id=script_id)
        except LLMUnavailable:
            raise
        except Exception as e:
            print(f"Quiz regeneration failed ({e}).")
            raise HTTPException(status_code=502, detail="The AI could not make a new quiz. The old quiz is unchanged; try again.")
        got = str((out or {}).get("quiz_type", "")).strip().lower() if isinstance(out, dict) else ""
        kind_ok = not allowed_keys or got in allowed_keys
        on_topic = not isinstance(out, dict) or not _quiz_off_topic(out, qtopic)
        if kind_ok and on_topic:
            break
        if attempt == 1:
            if not kind_ok:
                prompt += (f"\n\nYOUR LAST QUIZ WAS THE WRONG KIND ({got or 'no kind given'}). The SME allows only: " + ", ".join(allowed_keys) + ". Write a quiz of one of those kinds and set quiz_type to it.")
            if not on_topic:
                prompt += f"\n\nYOUR LAST QUIZ WAS NOT ABOUT WHAT THE CLASS JUST TAUGHT. Ask about {qabout}, using only the cards above."
        elif not kind_ok:
            raise HTTPException(status_code=502, detail="The AI did not make a quiz of the kinds you chose (" + ", ".join(v for _k, v in allowed_pairs) + "), so it was not used. The old quiz is unchanged; try again.")
        else:
            raise HTTPException(status_code=502, detail=f"The AI's quiz was not about what the class just taught ({qabout}), so it was not used. The old quiz is unchanged; try again.")
    quiz = clean_quiz(out) if isinstance(out, dict) else None
    problems = quiz_problems(quiz)
    if problems:
        raise HTTPException(status_code=502, detail="The AI's quiz was not complete (" + " ".join(problems) + ") so it was not used. The old quiz is unchanged; try again.")
    n = len(quiz["options"])
    shift = 1 + (card_index + int((old or {}).get("correct_option_index", 0) or 0)) % max(1, n - 1)      # 1 to n-1: always a different place
    quiz = move_correct_option(quiz, (int(quiz["correct_option_index"]) + shift) % n)
    saved = _save_quiz(card, quiz)
    from agents.card_markers import ensure_quiz_marker, sync_reveal
    card.content_script = sync_reveal(ensure_quiz_marker(card.content_script or ""), saved)  # the text says where the quiz is shown, with its lead-in, and its spoken reveal gives this quiz's answer
    _reopen_if_approved(db, script_id, _actor)
    db.commit()
    return {"card_index": card_index, "quiz": saved, "problems": []}


QUIZ_ADDABLE = ("concept", "problem", "walkthrough", "faq", "recap", "quiz")


@app.post("/api/scripts/{script_id}/cards/{card_index}/quiz")
def add_quiz(script_id: int, card_index: int, payload: QuizRegenerateRequest = Body(default=QuizRegenerateRequest()),
             _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Add a quiz to ONE card that has none: four options, one right, made from that card's own text and what came just before. The card's words and its picture are not touched."""
    card = _quiz_card(db, script_id, card_index)
    kind = str(card.pedagogical_phase or "").lower().replace(" ", "_")
    if kind not in QUIZ_ADDABLE:
        raise HTTPException(status_code=422, detail="A quiz can be added to a teaching card, an FAQ or a recap, not to the welcome, agenda or a note.")
    if _quiz_of(card) is not None:
        raise HTTPException(status_code=409, detail="This card already has a quiz. Edit it, make it again, or delete it first.")
    return _regenerate_quiz_core(script_id, card_index, payload.instruction, _actor, db, adding=True)


@app.delete("/api/scripts/{script_id}/cards/{card_index}/quiz")
def delete_quiz(script_id: int, card_index: int, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Take the quiz off ONE card. Its words and its picture stay. The card is no longer approved, because it changed."""
    card = _quiz_card(db, script_id, card_index)
    if _quiz_of(card) is None:
        raise HTTPException(status_code=404, detail="This card has no quiz.")
    card.quiz_json = None
    from agents.card_markers import drop_quiz_marker
    card.content_script = drop_quiz_marker(card.content_script or "")                         # no quiz, so no marker and no lead-in
    card.is_approved = False
    _reopen_if_approved(db, script_id, _actor)
    db.commit()
    return {"card_index": card_index, "quiz": None, "message": "The quiz was deleted. The card's text and picture are unchanged."}


class CardVisualAddRequest(BaseModel):
    kind: Optional[str] = "diagram"        # diagram | image | animation
    prompt: Optional[str] = None           # what it should show; empty means the card's main idea


def _card_visual_id(card: ScriptCard) -> Optional[str]:
    try:
        asset = json.loads(card.visual_asset_json) if card.visual_asset_json else None
    except ValueError:
        asset = None
    return asset.get("id") if isinstance(asset, dict) else None


@app.delete("/api/scripts/{script_id}/cards/{card_index}/visual")
def delete_card_visual(script_id: int, card_index: int, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Take the picture, diagram or animation off ONE card, and out of the plan so it is not made again. The card's words and quiz stay."""
    card = _quiz_card(db, script_id, card_index)
    script = db.query(Script).filter(Script.id == script_id).first()
    vid = _card_visual_id(card)
    if not card.visual_asset_json:
        raise HTTPException(status_code=404, detail="This card has no picture or diagram.")
    card.visual_asset_json = None
    from agents.card_markers import drop_visual_marker
    card.content_script = drop_visual_marker(card.content_script or "", vid or "")               # no picture, so no marker for it
    card.is_approved = False
    db.query(VisualAsset).filter(VisualAsset.card_id == card.id).delete(synchronize_session=False)
    try:
        outline = json.loads(script.outline_json) if script.outline_json else None
    except ValueError:
        outline = None
    if isinstance(outline, dict) and outline.get("sections"):
        outline["visual_cards"] = [v for v in (outline.get("visual_cards") or []) if v.get("visual_id") != vid]
        for _sid, c in _outline_card_list(outline):
            if vid in (c.get("visuals_planned") or []):
                c["visuals_planned"] = [x for x in c["visuals_planned"] if x != vid]
        script.outline_json = json.dumps(outline)
    _reopen_if_approved(db, script_id, _actor)
    db.commit()
    return {"card_index": card_index, "visual": None, "message": "The picture was deleted. The card's text and quiz are unchanged."}


@app.post("/api/scripts/{script_id}/cards/{card_index}/visual")
def add_card_visual(script_id: int, card_index: int, payload: CardVisualAddRequest = Body(default=CardVisualAddRequest()),
                    _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Add a diagram, picture or animation to ONE card that has none. It is planned (so the outline knows it) and made from the card's own text. The card's words and quiz are not touched."""
    bind_usage_script(script_id)
    card = _quiz_card(db, script_id, card_index)
    script = db.query(Script).filter(Script.id == script_id).first()
    kind = str(card.pedagogical_phase or "").lower().replace(" ", "_")
    if kind not in ("concept", "problem", "walkthrough", "faq", "recap", "quiz"):
        raise HTTPException(status_code=422, detail="A picture can be added to a teaching card, an FAQ, a quiz or a recap, not to the welcome, agenda or a note.")
    if card.visual_asset_json:
        raise HTTPException(status_code=409, detail="This card already has a picture or diagram. Make it again, or delete it first.")
    try:
        outline = json.loads(script.outline_json) if script.outline_json else None
    except ValueError:
        outline = None
    planned = [c for _sid, c in _outline_card_list(outline)] if isinstance(outline, dict) and outline.get("sections") else []
    total = db.query(ScriptCard).filter(ScriptCard.script_id == script_id).count()
    written = db.query(ScriptCard).filter(ScriptCard.script_id == script_id, ScriptCard.card_index <= len(planned)).count() if planned else 0
    in_step = bool(planned) and 1 <= card_index <= len(planned) and total <= len(planned) and written == total and \
        str(planned[card_index - 1].get("title") or "").strip().lower() == str(card.title or "").strip().lower()      # still being written: this card must be the one the plan has at its place
    if not in_step and (not planned or len(planned) != total or not 1 <= card_index <= len(planned)):
        raise HTTPException(status_code=409, detail="The plan no longer lines up with the written cards, so a picture cannot be planned for this card. Fix the outline first.")
    want = str(payload.kind or "diagram").strip().lower()
    want = want if want in ("diagram", "image", "animation") else "diagram"
    pc = planned[card_index - 1]
    if (payload.prompt or "").strip():
        from agents.relevance import off_topic, topic_stems
        if off_topic(payload.prompt, topic_stems(card.title, pc.get("agenda_items"), pc.get("teaching_shape_note") or "", card.content_script or "")):
            raise HTTPException(status_code=422, detail=_off_topic_message("That description", card.title, pc.get("agenda_items")))
    taken = {str(v.get("visual_id")) for v in (outline.get("visual_cards") or [])}
    n = 1
    while f"V{n:02d}" in taken:
        n += 1
    vid = f"V{n:02d}"
    from agents.card_markers import visual_passage
    passage = visual_passage(card.content_script)
    prompt = (payload.prompt or "").strip()[:400] or (
        f"Draw the {'diagram' if want == 'diagram' else want} that this part of the card introduces, with exactly the names, values and arrows it gives (no other boxes): {passage}" if passage
        else f"Show the main idea of \"{card.title}\" as a simple {'diagram' if want == 'diagram' else want}.")
    if not (payload.prompt or "").strip() and (card.code_snippet or "").strip():
        prompt += f"\nThe card's own code is below. Every box, name and value in the picture must be one that this code defines; do not add any that it does not.\n{card.code_snippet.strip()[:700]}"
    spec = {"visual_id": vid, "parent_card_id": pc.get("card_id"), "kind": want, "title": ((payload.prompt or "").strip()[:70] or f"{str(card.title).split(':')[0].strip()}: the picture"), "prompt": prompt[:1200], "elements": [],
            "serves_agenda_items": list(pc.get("agenda_items") or []), "serves_outcomes": list(pc.get("outcomes") or []), "status": "planned"}
    outline.setdefault("visual_cards", []).append(spec)
    pc["visuals_planned"] = list(pc.get("visuals_planned") or []) + [vid]
    script.outline_json = json.dumps(outline)
    db.commit()                      # the plan is saved before the AI draws, so no transaction is held open during the model call (its usage record is written on another connection)

    def undo_plan():
        """The picture could not be made: take the planned visual out again so nothing is left behind."""
        db.rollback()
        fresh = json.loads(script.outline_json) if script.outline_json else {}
        fresh["visual_cards"] = [v for v in (fresh.get("visual_cards") or []) if v.get("visual_id") != vid]
        for _sid, c in _outline_card_list(fresh):
            if vid in (c.get("visuals_planned") or []):
                c["visuals_planned"] = [x for x in c["visuals_planned"] if x != vid]
        script.outline_json = json.dumps(fresh)
        db.commit()
    try:
        asset, spec_, ci, row = _regenerate_visual_asset(script, db, vid, None)
    except (HTTPException, LLMUnavailable):
        undo_plan()
        raise
    except Exception as e:
        undo_plan()
        print(f"Adding a visual failed ({e}).")
        raise HTTPException(status_code=502, detail="The picture could not be made this time. The card is unchanged; try again.")
    _reopen_if_approved(db, script_id, _actor)
    db.commit()
    from agents.card_markers import ensure_visual_marker
    row.content_script = ensure_visual_marker(row.content_script or "", vid)                  # the text says where the picture is shown
    db.commit()
    _publish_visuals_soon(script_id)
    summary = _visual_summary(spec_, ci, row)
    if asset.get("source") == "placeholder":
        summary["warning"] = asset.get("note") or "A placeholder was used because the generator could not answer."
    elif asset.get("off_topic"):
        summary["warning"] = "This visual still does not seem to be about what the card teaches. Change its description (Edit prompt) or delete it."
    return summary


@app.post("/api/scripts/{script_id}/cards/{card_index}/quiz/approve")
def approve_quiz(script_id: int, card_index: int, approved: bool = True, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Mark a quiz as checked and good to teach (or take that back with approved=false). A quiz can only be approved when it is complete."""
    from agents.quiz_format import quiz_problems
    card = _quiz_card(db, script_id, card_index)
    quiz = _quiz_of(card)
    if quiz is None:
        raise HTTPException(status_code=409, detail="This card has no quiz.")
    if approved:
        problems = quiz_problems(quiz)
        if problems:
            raise HTTPException(status_code=409, detail="This quiz cannot be approved yet. " + " ".join(problems))
    quiz.pop("approved", None)
    if approved:
        quiz["approved"] = True
    card.quiz_json = json.dumps(quiz)
    db.commit()
    if approved:
        _publish_visuals_soon(script_id)                   # an approved quiz is final: put it online
    return {"card_index": card_index, "quiz": quiz, "approved": bool(approved)}


def _chat_context(db: Session, script: Script, card: ScriptCard) -> str:
    """What the AI co-pilot needs to know to change one card sensibly: the class, what it must cover, where the card sits, what the cards around it say, and
    anything the Module Owner asked to change. Without this it only sees one card and tends to repeat or contradict its neighbours."""
    from agents.rule_checker import spoken_text
    cls = script.class_entity
    mod = cls.module if cls else None
    prog = mod.track.program if mod and mod.track else None
    try:
        agendas = json.loads(script.custom_agendas) if script.custom_agendas else (json.loads(cls.agendas) if cls and cls.agendas else [])
    except ValueError:
        agendas = []
    cards = db.query(ScriptCard).filter(ScriptCard.script_id == script.id).order_by(ScriptCard.card_index).all()
    def gist(c, first=True, words=28):
        sentences = re.split(r"(?<=[.!?])\s+", spoken_text(c.content_script or "").strip())
        pick = (sentences[0] if first else " ".join(sentences[-2:])) if sentences else ""
        w = pick.split()
        return " ".join(w[:words]) + ("..." if len(w) > words else "")
    order = "; ".join(f"{c.card_index}. {c.title} ({c.pedagogical_phase})" + (" <- THIS CARD" if c.id == card.id else "") for c in cards)
    prev = next((c for c in reversed(cards) if c.card_index < card.card_index), None)
    nxt = next((c for c in cards if c.card_index > card.card_index), None)
    lines = [f"<script_context>",
             f"Class: {_effective_title(script)}" + (f" (program: {prog.name}; module: {mod.name})" if prog and mod else ""),
             f"Length: {script.duration_minutes} minutes; this card is {card.duration_mins} minutes, so its spoken text should fit that time.",
             f"Beginner to advanced mix: {script.content_mix_beginner}% beginner, climbing from beginner to advanced; about {script.code_ratio}% of cards carry code."]
    if agendas:
        lines.append("The class must cover: " + "; ".join(str(a) for a in agendas[:12]))
    outcomes = _effective_outcomes(script)
    if outcomes:
        lines.append("Learning outcomes: " + outcomes.replace("\n", " ")[:600])
    lines.append("Card order: " + order)
    if prev:
        lines.append(f"The card before this one ends with: \"{gist(prev, first=False)}\"")
    if nxt:
        lines.append(f"The card after this one begins with: \"{gist(nxt)}\" (so do not teach what it teaches)")
    if script.revision_note and script.revision_by != "Approval withdrawn":
        lines.append(f"The Module Owner asked for these changes to the script; respect them: {script.revision_note.strip()[:800]}")
    lines.append("Stay consistent with the other cards: keep the same running example, use the same terms, and do not repeat what the previous card already said.")
    _own_ex = None
    try:
        from agents import example_plan as _epc
        _olc = json.loads(script.outline_json) if script.outline_json else None
        _exs = _epc.active(_olc)
        if _exs:                                                                                           # several examples: this card keeps its own, whatever the class-wide list says
            _specs_c = [c_ for sec_ in (_olc.get("sections") or []) for c_ in sec_.get("cards", [])]
            _own_ex = _epc.resolve(_specs_c, card.card_index - 1, _exs)
    except ValueError:
        _exs = []
    lines += [f"The SME's script setting: {x}" for x in _script_settings.lines(script, with_example=not _exs)]                  # the language, quiz types, example and style the SME chose
    if _exs:
        lines.append(f'The SME named several running examples and each part of the class uses one. This card uses "{_own_ex}"; keep it, with its own names and data, and do not switch to another example.'
                     if _own_ex else "The SME named several running examples, one per part of the class. This card needs none: do not add one.")
    if _card_own_note(card):
        lines.append(_card_own_note(card))
    try:
        planned = [c for _sid, c in _outline_card_list(json.loads(script.outline_json))] if script.outline_json else []
        plan = planned[card.card_index - 1] if 1 <= card.card_index <= len(planned) else None
    except ValueError:
        plan = None
    if plan and (plan.get("teaching_shape_note") or "").strip():
        lines.append(f"This card's plan, which the rewrite must keep following: {str(plan['teaching_shape_note']).strip()[:600]}")
    kind = (card.pedagogical_phase or "").lower()
    if kind == "welcome":
        lines.append("A welcome card only welcomes: no agenda, no preview of the topics or outcomes (the agenda card does that), no teaching. " +
                     ("It is the track's first class: use the approved opening." if _program_opening(script) else "The learners are already in the program: open with a welcome back, never a first-session welcome."))
    lines.append("</script_context>")
    return "\n".join(lines)


_MINUTES_ASK = re.compile(r"(\d+(?:\.\d+)?)\s*(?:min(?:ute)?s?|mins?)\b|(\d+)\s*(?:sec(?:ond)?s?)\b", re.I)
_REWRITE_WORDS = re.compile(r"\b(rewrite|shorten|shorter|longer|expand|trim|cut|words?|sentences?|simplif\w*|rephrase|reword|add|remove|explain|example)\b", re.I)


def _minutes_in(instruction: str) -> Optional[float]:
    """The time the SME asked a card to take ("make it 2 minutes", "set to 90 seconds"), in minutes, or None when the instruction is not about time."""
    m = _MINUTES_ASK.search(instruction or "")
    if not m:
        return None
    return round(float(m.group(1)), 1) if m.group(1) else round(int(m.group(2)) / 60.0, 1)


def _fmt_minutes(x: float) -> str:
    """1.0 -> "1 minute", 2.5 -> "2.5 minutes"."""
    x = round(float(x), 1)
    text = f"{int(x)}" if x == int(x) else f"{x}"
    return f"{text} minute" + ("" if x == 1 else "s")


def _set_card_text_quietly(card, text: str) -> None:
    """The card's words rewritten by the app itself (the agenda list rebuilt from the plan), not by the SME: the rewrite is not a step of the card's Undo history, so Undo and Redo keep
    meaning what the SME did. When the SME's own change to the same card is waiting to be saved, that change keeps its place in the history and this rewrite joins it."""
    pending = card.__dict__.get("_card_old") or {}
    had_pending = "content_script" in pending
    card.content_script = text
    if not had_pending:
        (card.__dict__.get("_card_old") or {}).pop("content_script", None)


def _refresh_agenda_card(db: Session, script) -> bool:
    """The agenda card reads the class's times aloud. When a card's time changes, the written agenda card's list is rebuilt from the plan so it never states old minutes.
    Returns True when the card's text changed."""
    try:
        outline = json.loads(script.outline_json) if script.outline_json else None
        card = db.query(ScriptCard).filter(ScriptCard.script_id == script.id, ScriptCard.pedagogical_phase.ilike("agenda")).first()
        if not isinstance(outline, dict) or card is None or not (card.content_script or "").strip():
            return False
        from agents.timeline import ensure_agenda_block
        new = ensure_agenda_block(card.content_script, _agenda_timing_for(script, outline, whole_class=True), force=True)
        if _agenda_without_times(script):
            new = _without_minutes(new)
        if new != card.content_script:
            _set_card_text_quietly(card, new)
            return True
    except Exception as e:
        print(f"Agenda card not refreshed: {str(e)[:100]}")
    return False


def _script_time_check(db: Session, script) -> dict:
    """Do the class's minutes add up to the length the author chose? Counted from the plan when there is one (it has every card, written or not), else from the written cards."""
    from agents.time_check import check
    rows = db.query(ScriptCard).filter(ScriptCard.script_id == script.id).all()
    try:
        outline = json.loads(script.outline_json) if script.outline_json else None
    except ValueError:
        outline = None
    planned = [c for _sid, c in _outline_card_list(outline)] if isinstance(outline, dict) and outline.get("sections") else []
    minutes = sum(int(c.get("duration_sec") or 0) for c in planned) / 60.0 if planned and len(planned) >= len(rows) else sum(float(r.duration_mins or 0) for r in rows)
    return check(minutes, float(script.duration_minutes), "script")


def _spoken_words(text: str) -> list:
    from agents.rule_checker import spoken_text
    return spoken_text(text or "").split()


def _follow_text_with_time(db: Session, script, card, words_before: Optional[int] = None) -> Optional[dict]:
    """A card's minutes follow its words. When the text no longer fits the card's time (much shorter or much longer than that time holds), the card takes the time its words need,
    held inside the range for its type. Small edits change nothing. The other cards are NOT touched: the class may now be over or under its length, and the time check says by how much."""
    from agents.shared_context import DSA_LIMITS, LIMITS, TEACHING_CARD_TYPES, min_words, word_budget, word_ceiling
    kind = str(card.pedagogical_phase or "").lower().replace(" ", "_")
    if kind not in set(TEACHING_CARD_TYPES):
        return None
    profile = _script_profile(script)
    from agents.rule_checker import spoken_text as _spoken_text
    words = len(_spoken_text(card.content_script or "").split())
    cur = float(card.duration_mins or 0)
    if not words or not cur or min_words(cur, profile, kind) <= words <= word_ceiling(cur, profile, kind):
        return None
    if words_before and abs(words - words_before) / words_before < 0.10:       # a small edit never moves the card's time, even when the card already sat outside its range
        return None
    wpm = float(DSA_LIMITS["words_per_minute"] if profile == "dsa" else LIMITS["words_per_minute"])
    lo, hi = LIMITS["teaching_card_minutes"]
    new = round(max(lo, min(hi, words / wpm)), 1)
    if abs(new - cur) < 0.1:
        return None
    from agents.card_history import note_minutes
    note_minutes(db, card, cur)
    card.duration_mins, card.target_words = new, word_budget(new, profile, kind)[0]
    try:
        outline = json.loads(script.outline_json) if script.outline_json else None
    except ValueError:
        outline = None
    planned = [c for _sid, c in _outline_card_list(outline)] if isinstance(outline, dict) and outline.get("sections") else []
    if planned and 1 <= card.card_index <= len(planned):
        planned[card.card_index - 1]["duration_sec"] = int(round(new * 60))
        outline["total_duration_sec"] = sum(int(c.get("duration_sec") or 0) for c in planned)
        script.outline_json = json.dumps(outline)
    db.flush()
    _refresh_agenda_card(db, script)                                  # the written agenda card states the new times
    return {"card_index": card.card_index, "from": cur, "to": new, "words": words, "direction": "longer" if new > cur else "shorter"}


PLAN_LANGUAGE_TASK = """\
A card of a lecture script is written in {language}. Its outline entry still names another programming language. Rewrite ONLY the outline text below so it fits {language}, the way the card's code does.

THE CARD'S CODE ({language}):
{code}

OUTLINE TEXT TO REWRITE
Plan note: {note}
Visuals (each has an id, a title, a prompt of what to draw or animate, and elements):
{visuals}

Rules
- Keep the meaning, the example, the names and the length. Change only what belongs to the old language: its name, its calls (for example System.out.println, nextInt, Scanner), its types and its terms, into the {language} equivalents the card's code uses.
- Do not add or remove ideas. If a part already fits {language}, return it unchanged. ASCII only, no em dashes.
- Elements are short labels (at most 7 per visual).

Return ONLY JSON: {{"plan_note": "...", "visuals": [{{"visual_id": "V01", "title": "...", "prompt": "...", "elements": ["..."]}}]}}
"""


@app.post("/api/scripts/{script_id}/cards/{card_index}/update-plan-language")
def update_plan_for_card_language(script_id: int, card_index: int, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Rewrite one card's outline entry (its plan note and its picture prompts) for the language the card's code is written in. One model call, made only when the SME presses the
    button. The card itself and its code are not touched. A picture already made from an old prompt is marked out of date, so it is made again from the new one."""
    from agents.code_runner import normalise_language
    from agents import script_settings as _ss
    from agents.llm import call_llm_json, llm_configured
    bind_usage_script(script_id)
    script = db.query(Script).filter(Script.id == script_id).first()
    card = db.query(ScriptCard).filter(ScriptCard.script_id == script_id, ScriptCard.card_index == card_index).first()
    if not script or not card:
        raise HTTPException(status_code=404, detail="Card not found")
    try:
        outline = json.loads(script.outline_json) if script.outline_json else None
    except ValueError:
        outline = None
    planned = [c for _sid, c in _outline_card_list(outline)] if isinstance(outline, dict) and outline.get("sections") else []
    if not 1 <= card_index <= len(planned):
        raise HTTPException(status_code=409, detail="The outline has no entry for this card.")
    lang = normalise_language(card.code_language, card.code_snippet or "")
    if not (card.code_snippet or "").strip() or not lang:
        raise HTTPException(status_code=422, detail="This card has no code, so there is no language to update the outline for.")
    stale = _stale_language_parts(db, script, outline).get(str(card_index))
    if not stale:
        return {"status": "UNCHANGED", "message": "The outline for this card already matches its language."}
    if not llm_configured():
        raise HTTPException(status_code=503, detail="The AI is not set up, so the outline text could not be rewritten.")
    name = dict(_ss.LANGUAGES).get(lang, lang)
    pc = planned[card_index - 1]
    vis = _visuals_of(outline, pc)
    listing = "\n".join(f"- {v.get('visual_id')}: title={v.get('title')!r}; prompt={v.get('prompt')!r}; elements={v.get('elements') or []}" for v in vis) or "(none)"
    prompt = PLAN_LANGUAGE_TASK.format(language=name, code=(card.code_snippet or "")[:1500], note=pc.get("teaching_shape_note") or "(none)", visuals=listing)
    try:
        got = call_llm_json(messages=[{"role": "user", "content": prompt}], max_tokens=1500, temperature=0.2, agent="plan_language", script_id=script_id)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"The outline text could not be rewritten ({e}). Nothing was changed.")
    if not isinstance(got, dict):
        raise HTTPException(status_code=502, detail="The AI gave no usable answer. Nothing was changed.")
    note = str(got.get("plan_note") or "").strip()
    if note and pc.get("teaching_shape_note"):
        pc["teaching_shape_note"] = note[:600]
    by_id = {str(v.get("visual_id")): v for v in (got.get("visuals") or []) if isinstance(v, dict)}
    changed = []
    for v in vis:
        new = by_id.get(str(v.get("visual_id")))
        if not new:
            continue
        before = (v.get("title"), v.get("prompt"), tuple(v.get("elements") or []))
        if str(new.get("title") or "").strip():
            v["title"] = str(new["title"]).strip()[:200]
        if str(new.get("prompt") or "").strip():
            v["prompt"] = str(new["prompt"]).strip()[:1200]
        if isinstance(new.get("elements"), list):
            v["elements"] = [str(e).strip()[:60] for e in new["elements"] if str(e).strip()][:7]
        if before != (v.get("title"), v.get("prompt"), tuple(v.get("elements") or [])):
            changed.append(str(v.get("visual_id")))
    script.outline_json = json.dumps(outline)
    if card.visual_asset_json and changed:
        try:
            asset = json.loads(card.visual_asset_json)
            if asset.get("id") in changed:
                asset["stale"], asset["approved"] = True, False
                card.visual_asset_json = json.dumps(asset)
        except ValueError:
            pass
    _reopen_if_approved(db, script_id, _actor)
    db.commit()
    left = _stale_language_parts(db, script, outline).get(str(card_index))
    return {"status": "UPDATED", "language": name, "visuals_changed": changed,
            "message": f"The outline for card {card_index} now fits {name}." + (f" Made again from the new prompt: {', '.join(changed)}." if changed else "")
                       + (" Some wording may still name the old language; edit the prompt to finish." if left else "")}


def _swap_language_name(text: str, mine: str) -> str:
    """The names of other programming languages in a plan text, replaced by the language the card is written in ("First Python program" becomes "First C++ program")."""
    import re
    from agents import script_settings as _ss
    for key, name in _ss.LANGUAGES:
        if len(name) > 2 and name.lower() != mine.lower() and key not in ("none", "pseudocode", "html_css", "bash"):
            text = re.sub(rf"(?<![\w+#]){re.escape(name)}(?![\w+#])", mine, text, flags=re.I)
    return text


def _language_aligned_spec(script, spec: dict, visuals: list):
    """A card that is about to be written follows the script's language, not the outline's old wording. The plan note may still name another language (the SME changed the language
    after the outline was made), and so may the picture prompts. The note gets the language name swapped; the writer and the picture makers are also told plainly which language the
    card is in. Returns (spec, note for the picture makers). Nothing changes when no language is set or the plan names no other language."""
    from agents import script_settings as _ss
    lang = _ss.of(script)["language"]
    if not lang or lang in ("none", "pseudocode"):
        return spec, ""
    name = dict(_ss.LANGUAGES).get(lang, lang)
    texts = [str(spec.get("teaching_shape_note") or "")] + [" ".join([str(v.get("title") or ""), str(v.get("prompt") or "")] + [str(e) for e in (v.get("elements") or [])]) for v in visuals]
    if not any(_naming_other_language(t, lang) for t in texts):
        return spec, ""
    note = (f"LANGUAGE FOR THIS CARD: {name}. The outline text for this card was written before the language was set to {name}, so it may name another programming language or its calls "
            f"(for example System.out.println, Scanner, print() or cout). Write every line of code, every name and every call in {name}, and ignore the other language wherever the outline text names it.")
    spec = dict(spec)
    if spec.get("teaching_shape_note"):
        spec["teaching_shape_note"] = _swap_language_name(str(spec["teaching_shape_note"]), name)
    spec["language_note"] = note
    return spec, note


_PHASE_TO_PLAN_TYPE = {"welcome": "welcome", "agenda": "agenda", "concept": "concept", "problem": "problem", "walkthrough": "walkthrough", "faq": "faq", "recap": "recap",
                       "quiz": "quiz", "instructor_note": "instructor_note", "announcement": "announcement", "custom": "custom"}


def _apply_card_to_plan_entry(pc: dict, card) -> None:
    """Copy what a written card is now into its outline entry: title, type, whether it carries code, and the language named in its plan note."""
    from agents import script_settings as _ss
    if (card.title or "").strip():
        pc["title"] = card.title.strip()
    kind = _PHASE_TO_PLAN_TYPE.get(str(card.pedagogical_phase or "").lower().replace(" ", "_"))
    if kind:
        pc["card_type"] = kind
    has_code = bool((card.code_snippet or "").strip())
    pc["has_code"] = has_code
    if has_code and card.code_language:
        mine = dict(_ss.LANGUAGES).get(str(card.code_language).lower().strip())
        note = pc.get("teaching_shape_note")
        if mine and isinstance(note, str) and note:
            pc["teaching_shape_note"] = _swap_language_name(note, mine)


def _sync_plan_with_card(db: Session, script, card) -> None:
    """The outline is the plan of the cards on screen. When a written card's title, type, code or code language changes (Edit, Chat, Undo, Redo), the outline's entry for that card
    follows: its title, its type, whether it carries code, and the programming language named in its plan note. No model call. Only when the plan has an entry for each written card."""
    import re
    from agents import script_settings as _ss
    from agents.outliner import refresh_plan
    try:
        outline = json.loads(script.outline_json) if script.outline_json else None
    except ValueError:
        return
    if not isinstance(outline, dict) or not outline.get("sections"):
        return
    planned = [c for _sid, c in _outline_card_list(outline)]
    total = db.query(ScriptCard).filter(ScriptCard.script_id == script.id).count()
    if len(planned) < total or not 1 <= card.card_index <= len(planned):          # cards still to write are in the plan too, so the plan may be longer than the written cards
        return
    _apply_card_to_plan_entry(planned[card.card_index - 1], card)
    refresh_plan(outline)
    script.outline_json = json.dumps(outline)


def _after_text_change(db: Session, script, card, minutes_were_asked: bool = False, words_before: Optional[int] = None) -> dict:
    """What the SME must be told after a card's words changed: its new time (when the words need a different one), and whether the class is now over or under its length."""
    out = {}
    change = None if minutes_were_asked else _follow_text_with_time(db, script, card, words_before)
    if change:
        out["time_change"] = change
    out["time_check"] = _script_time_check(db, script)
    return out


def _class_gap_message(script, total_minutes: float) -> str:
    """After one card's time changed and the others were left alone: how far the class is from its length, and what to do about it."""
    want = float(script.duration_minutes or 0)
    gap = round(want - float(total_minutes or 0), 1)
    if abs(gap) < 0.1:
        return f"The class still adds up to {_fmt_minutes(want)}."
    if gap > 0:
        return (f"The class is now {_fmt_minutes(total_minutes)} of {_fmt_minutes(want)}: {_fmt_minutes(gap)} free. Use Edit or Chat on another card to give it the time, "
                "for example Chat: \"make this card N minutes\", and its text is rewritten to fit.")
    return (f"The class is now {_fmt_minutes(total_minutes)} of {_fmt_minutes(want)}: {_fmt_minutes(-gap)} over. Use Edit or Chat on another card to take the time off, "
            "for example Chat: \"make this card N minutes\", and its text is shortened to fit.")


def _apply_card_minutes(db: Session, script, card, minutes: float, rebalance: bool = True) -> dict:
    """Give a written card the time the SME chose: held inside the range for its type, the other cards take up the difference (teaching and quiz cards first, then the opening
    cards) so the class still adds up to its length, and the outline's planned times follow. Returns what happened: the minutes the card got, whether the request had to be limited,
    and the words that now fit its time."""
    from agents.shared_context import LIMITS, TEACHING_CARD_TYPES, min_words, word_budget, word_ceiling
    profile = _script_profile(script)
    rows = db.query(ScriptCard).filter(ScriptCard.script_id == script.id).order_by(ScriptCard.card_index).all()
    try:                                                              # with a plan, the plan is rebalanced (it has every card, written or not) and the written cards follow it
        outline = json.loads(script.outline_json) if script.outline_json else None
    except ValueError:
        outline = None
    planned = [c for _sid, c in _outline_card_list(outline)] if isinstance(outline, dict) else []
    if planned and len(planned) >= len(rows) and 1 <= card.card_index <= len(planned):
        pinned = planned[card.card_index - 1]
        was = [int(c.get("duration_sec") or 0) for c in planned]
        pinned["duration_sec"] = int(round(minutes * 60))
        if rebalance:
            _rebalance_total(outline, int(script.duration_minutes), pinned=[pinned], written=[planned[r.card_index - 1] for r in rows if 1 <= r.card_index <= len(planned) and r.card_index != card.card_index and (r.content_script or '').strip()])
        else:                                                         # only this card changes: the other cards keep their time and the class may now be over or under its length
            k0 = str(pinned.get("card_type") or "")
            lo0, hi0 = LIMITS["teaching_card_minutes"] if k0 in set(TEACHING_CARD_TYPES) else LIMITS["quiz_card_minutes"] if k0 == "quiz" else LIMITS["note_card_minutes"]
            pinned["duration_sec"] = int(round(max(lo0, min(hi0, pinned["duration_sec"] / 60.0)) * 60))
            outline["total_duration_sec"] = sum(int(c.get("duration_sec") or 0) for c in planned)
        shifted = [(n + 1, round((c["duration_sec"] - w) / 60.0, 1)) for n, (c, w) in enumerate(zip(planned, was)) if n + 1 != card.card_index and abs(c["duration_sec"] - w) >= 6]
        for r in rows:
            if 1 <= r.card_index <= len(planned):
                r.duration_mins = round(planned[r.card_index - 1]["duration_sec"] / 60.0, 1)
        script.outline_json = json.dumps(outline)
        _refresh_agenda_card(db, script)                              # the written agenda card states the new times
        got = round(pinned["duration_sec"] / 60.0, 1)
        from agents.rule_checker import spoken_text as _spoken
        words = len(_spoken(card.content_script or "").split())
        k_ = str(card.pedagogical_phase or "").lower().replace(" ", "_")
        lo_, hi_ = (LIMITS["teaching_card_minutes"] if k_ in set(TEACHING_CARD_TYPES) else LIMITS["quiz_card_minutes"] if k_ == "quiz" else LIMITS["note_card_minutes"])
        return {"minutes": got, "limited": abs(got - minutes) > 0.05, "range": (lo_, hi_), "words": words, "fits": min_words(got, profile, card.pedagogical_phase) <= words <= word_ceiling(got, profile, card.pedagogical_phase),
                "words_wanted": word_budget(got, profile, card.pedagogical_phase)[0], "total": round(sum(c["duration_sec"] for c in planned) / 60.0, 1), "shifted": shifted}

    def kind(r):
        k = str(r.pedagogical_phase or "").lower().replace(" ", "_")
        return "faq" if k == "faq" else k

    def span(r):
        k = kind(r)
        return (LIMITS["teaching_card_minutes"] if k in set(TEACHING_CARD_TYPES) else LIMITS["quiz_card_minutes"] if k == "quiz" else LIMITS["note_card_minutes"])
    lo, hi = span(card)
    got = round(max(lo, min(hi, minutes)), 1)
    card.duration_mins = got
    free = [r for r in rows if r.id != card.id] if rebalance else []
    tiers = [[r for r in free if kind(r) in set(TEACHING_CARD_TYPES) | {"quiz"}], [r for r in free if kind(r) in ("welcome", "agenda", "instructor_note")]]
    total = float(script.duration_minutes)
    for tier in tiers:
        for _ in range(3000):
            gap = round(total - sum(float(r.duration_mins or 0) for r in rows), 1)
            if abs(gap) < 0.05 or not tier:
                break
            up = gap > 0
            room = [(span(r)[1] - float(r.duration_mins or 0)) if up else (float(r.duration_mins or 0) - span(r)[0]) for r in tier]
            if max(room) < 0.1 - 1e-9:
                break
            best = max(range(len(tier)), key=lambda k: room[k])
            tier[best].duration_mins = round(float(tier[best].duration_mins or 0) + (0.1 if up else -0.1), 1)
    try:                                                              # the plan follows the written cards' times
        outline = json.loads(script.outline_json) if script.outline_json else None
        planned = [c for _sid, c in _outline_card_list(outline)] if isinstance(outline, dict) else []
        if len(planned) == len(rows):
            for pc, r in zip(planned, rows):
                pc["duration_sec"] = int(round(float(r.duration_mins or 0) * 60))
            outline["total_duration_sec"] = sum(pc["duration_sec"] for pc in planned)
            script.outline_json = json.dumps(outline)
    except ValueError:
        pass
    _refresh_agenda_card(db, script)
    from agents.rule_checker import spoken_text
    words = len(spoken_text(card.content_script or "").split())
    return {"minutes": got, "limited": abs(got - minutes) > 0.05, "range": (lo, hi), "words": words, "fits": min_words(got, profile, card.pedagogical_phase) <= words <= word_ceiling(got, profile, card.pedagogical_phase),
            "words_wanted": word_budget(got, profile, card.pedagogical_phase)[0], "total": round(sum(float(r.duration_mins or 0) for r in rows), 1)}


@app.post("/api/scripts/{script_id}/chat-assist")
def chat_assist_card(script_id: int, payload: ChatAssistRequest, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Inline AI Chat Co-Pilot to revise a card (PRD FR-11 & FR-21). On a card with code, or when the instruction is about code, the AI
    sees the code and how it last ran, may change both the words and the code, and a changed snippet is run again straight away."""
    bind_usage_script(script_id)       # every model call in this request is recorded against this script
    card = db.query(ScriptCard).filter(ScriptCard.script_id == script_id, ScriptCard.card_index == payload.card_index).first()
    if not card:
        raise HTTPException(status_code=404, detail="Card not found")
    if str(card.pedagogical_phase or "").lower().startswith("instructor"):
        # A note card is not spoken, so Chat edits it as a NOTE: it keeps to what the SME asked, invents no details, and never turns it into a speech.
        if not (llm_configured() and os.getenv("EXECUTION_MODE", "hybrid") != "mock"):
            raise HTTPException(status_code=503, detail="The AI is not configured, so it cannot revise the card. Add the AI key in backend/.env and restart.")
        note_prompt = (
            "You are editing an INSTRUCTOR NOTE card of a lecture script. It is a short note for the instructor. It is NOT spoken to the class.\n\n"
            f'<note title="{card.title}">\n{card.content_script or ""}\n</note>\n\n'
            f"SME INSTRUCTION: {payload.user_prompt}\n\n"
            "Rules:\n"
            "- Apply the instruction and keep the result a note to the instructor, not a speech: no greetings to learners, no 'I' and 'we' talking to the class.\n"
            "- Keep it short, in the same form as the note now (a line or a short list).\n"
            "- Add no name, date, link, number or fact the SME did not give. Where a detail is needed and missing, leave a bracketed placeholder such as [add the date].\n"
            "- Simple English, short sentences. No em dashes.\n"
            "- Return ONLY the revised note text, no title, no labels, no markdown wrapper."
        )
        try:
            revised = call_llm_chat(messages=[{"role": "user", "content": note_prompt}], max_tokens=700, temperature=0.3, agent="chat_assist", script_id=script_id)
        except LLMUnavailable:
            raise
        except Exception as e:
            print(f"AI note chat failed ({e}).")
            raise HTTPException(status_code=502, detail="The AI could not revise this note. Your note is unchanged; try again.")
        revised = re.sub(r"^```[a-z]*\n|\n```$", "", (revised or "").strip()).strip()
        if not revised:
            raise HTTPException(status_code=502, detail="The AI gave an empty note. Your note is unchanged; try again.")
        card.content_script = revised
        _reopen_if_approved(db, script_id, _actor)
        db.commit()
        db.refresh(card)
        return {"status": "REVISED", "card_index": card.card_index, "new_content_script": card.content_script, "code_changed": False, "code_snippet": card.code_snippet,
                "code_language": card.code_language, "code_run": None, "stage_directions": card.stage_directions, "notes": [], "info": [], "duration_mins": card.duration_mins,
                "message": f"Note {card.card_index} revised based on prompt: '{payload.user_prompt}'"}

    asked_minutes = _minutes_in(payload.user_prompt)
    chat_notes_time: list = []
    if asked_minutes is not None:
        script_ = db.query(Script).filter(Script.id == script_id).first()
        done = _apply_card_minutes(db, script_, card, asked_minutes, rebalance=False)
        _reopen_if_approved(db, script_id, _actor)
        db.commit()
        chat_notes_time.append(f"Card {card.card_index} now takes {_fmt_minutes(done['minutes'])}. " + _class_gap_message(script_, done["total"]))
        if done["limited"]:
            lo_, hi_ = done["range"]
            chat_notes_time.append(f"{_fmt_minutes(asked_minutes)} is outside what this kind of card can take ({lo_:g} to {hi_:g}), so it was set to {_fmt_minutes(done['minutes'])}.")
        wants_text = bool(_REWRITE_WORDS.search(re.sub(_MINUTES_ASK, " ", payload.user_prompt or "")))
        if done["fits"] and not wants_text:
            db.refresh(card)
            return {"status": "REVISED", "card_index": card.card_index, "new_content_script": card.content_script, "code_changed": False, "code_snippet": card.code_snippet,
                    "code_language": card.code_language, "code_run": None, "stage_directions": card.stage_directions, "duration_mins": card.duration_mins,
                    "notes": [], "info": chat_notes_time, "message": f"Card {card.card_index} set to {_fmt_minutes(done['minutes'])}."}
        # the text no longer fits the time (or the SME also asked for a rewrite): the AI rewrites it to about the words that fit
        payload = ChatAssistRequest(card_index=payload.card_index,
                                    user_prompt=f"{payload.user_prompt}. The card now takes {done['minutes']} minutes to say, so rewrite the text to about {done['words_wanted']} words, keeping the meaning.")
        chat_notes_time.append(f"The text had {done['words']} words, but {_fmt_minutes(done['minutes'])} holds about {done['words_wanted']}, so it was rewritten to fit.")

    execution_mode = os.getenv("EXECUTION_MODE", "hybrid")
    if not (llm_configured() and execution_mode != "mock"):
        raise HTTPException(status_code=503, detail="The AI is not configured, so it cannot revise the card. Add the AI key in backend/.env and restart.")

    from agents.rule_checker import clean_spoken
    chat_context = _chat_context(db, db.query(Script).filter(Script.id == script_id).first(), card)
    has_code = bool((card.code_snippet or "").strip())
    new_code = new_lang = None
    code_changed = False
    code_run = None
    rules = (f"- Keep the same card structure and pedagogical phase\n"
             f"- Write only what the instructor says aloud: 'I' and 'we' speaking to 'you', never a direction to the instructor\n"
             f"- No em dashes, keep paragraphs 2-4 sentences\n"
             f"- Simple English: short sentences (about 15 words, none over 25), everyday words, one idea per sentence, no idioms or slang\n")
    try:
        if has_code or _CODE_WORDS.search(payload.user_prompt or ""):
            run = json.loads(card.code_run_json) if card.code_run_json else None
            last_run = (f"status {run.get('status')}; output: {(run.get('stdout') or '').strip()[:600] or '(none)'}; error: {(run.get('stderr') or run.get('reason') or '').strip()[:400] or '(none)'}"
                        if run else "not run yet")
            prompt_body = (
                f"You are an inline AI co-pilot for Scaler lecture scripts.\n"
                f"The SME has asked you to revise one card. The card's text is the exact words the instructor says aloud.\n\n"
                f"{chat_context}\n\n"
                f'<card title="{card.title}" phase="{card.pedagogical_phase}">\n{card.content_script}\n</card>\n\n'
                f'<code language="{card.code_language or ""}">\n{card.code_snippet or "(this card has no code yet)"}\n</code>\n'
                f"Last run of the code: {last_run}\n\n"
                f"SME INSTRUCTION: {payload.user_prompt}\n\n"
                f"Rules:\n{rules}"
                f"- The code is RUN by the system and must work as written: no input(), no network, no files, no installs. SQL must create and fill its own small tables first (CREATE TABLE, INSERT), then query them.\n"
                f"- If the instruction does not need a code change, return code_snippet as null. If it does, return the WHOLE revised code, and make the spoken text match it (names, numbers, output).\n"
                f"- Do not repeat the title or the phase. Add no labels or markdown wrapper.\n\n"
                f'Return ONLY JSON: {{"content_script": string, "code_snippet": string or null, "code_language": string or null}}'
            )
            out = call_llm_json(messages=[{"role": "user", "content": prompt_body}], max_tokens=3500, temperature=0.3, agent="chat_assist", script_id=script_id)
            if not isinstance(out, dict) or not str(out.get("content_script") or "").strip():
                raise ValueError("the reply had no card text")
            refined_script = clean_spoken(str(out["content_script"]))
            if isinstance(out.get("code_snippet"), str) and out["code_snippet"].strip() and out["code_snippet"].strip() != (card.code_snippet or "").strip():
                new_code, new_lang, code_changed = out["code_snippet"].strip("\n"), (out.get("code_language") or card.code_language or None), True
        else:
            prompt_body = (
                f"You are an inline AI co-pilot for Scaler lecture scripts.\n"
                f"The SME has asked you to revise one card. The card's text is the exact words the instructor says aloud.\n\n"
                f"{chat_context}\n\n"
                f'<card title="{card.title}" phase="{card.pedagogical_phase}">\n{card.content_script}\n</card>\n\n'
                f"SME INSTRUCTION: {payload.user_prompt}\n\n"
                f"Rules:\n{rules}"
                f"- Return ONLY the revised spoken text of the card. Do not repeat the title or the phase, add no labels, no JSON, no markdown wrapper"
            )
            refined_script = clean_spoken(call_llm_chat(messages=[{"role": "user", "content": prompt_body}], max_tokens=1500, temperature=0.3,
                                                         agent="chat_assist", script_id=script_id))
    except LLMUnavailable:
        raise      # the SME must see that the AI did not answer, not get their own instruction pasted into the card
    except Exception as e:
        print(f"AI chat-assist failed ({e}).")
        raise HTTPException(status_code=502, detail="The AI could not revise this card. Your card is unchanged; try again.")

    if not (refined_script or "").strip():
        raise HTTPException(status_code=502, detail="The AI gave an empty answer. Your card is unchanged; try again.")      # an empty reply must never blank the card
    refined_script, chat_notes = _chat_answer_without_problems(script_id, db, card, refined_script, payload.user_prompt, before=card.content_script or "")
    if not (refined_script or "").strip():
        raise HTTPException(status_code=502, detail="The AI gave an empty answer. Your card is unchanged; try again.")
    from agents.card_markers import keep_markers
    refined_script = keep_markers(card.content_script or "", refined_script)                  # an edit of the words cannot lose the quiz, picture or code marker the card had
    if str(card.pedagogical_phase or "").lower() == "agenda":
        _script_row = db.query(Script).filter(Script.id == script_id).first()
        if _asks_for_no_times(payload.user_prompt) or _agenda_without_times(_script_row):       # the AI may leave minutes in; the words the SME asked to lose are taken out here, by code
            refined_script = _without_minutes(refined_script)
            if _asks_for_no_times(payload.user_prompt):
                try:
                    _o = json.loads(_script_row.outline_json) if _script_row.outline_json else None
                    if isinstance(_o, dict) and not _o.get("agenda_untimed"):
                        _o["agenda_untimed"] = True
                        _script_row.outline_json = json.dumps(_o)
                except ValueError:
                    pass
    _words_before = len(_spoken_words(card.content_script or ""))
    card.content_script = refined_script
    _agenda_choice_after_change(db, script_id, card)
    card.is_approved = False                              # Chat changed the card, so the card's own approval is taken back
    if code_changed:
        card.code_snippet, card.code_language = new_code, new_lang
        code_run = _fix_and_run_card_code(card)          # run it now, and let the AI fix it once if it does not run
    _reopen_if_approved(db, script_id, _actor)
    extras = _after_text_change(db, db.query(Script).filter(Script.id == script_id).first(), card, minutes_were_asked=asked_minutes is not None, words_before=_words_before)
    _sync_plan_with_card(db, db.query(Script).filter(Script.id == script_id).first(), card)          # the outline shows the card as it is now
    db.commit()
    db.refresh(card)

    return {
        **extras,
        "status": "REVISED",
        "card_index": card.card_index,
        "new_content_script": card.content_script,
        "code_changed": code_changed,
        "code_snippet": card.code_snippet,
        "code_language": card.code_language,
        "code_run": code_run,
        "stage_directions": card.stage_directions,
        "notes": chat_notes,
        "info": chat_notes_time,
        "duration_mins": card.duration_mins,
        "message": f"Card {card.card_index} revised based on prompt: '{payload.user_prompt}'"
    }

def _chat_problems(script, card, text: str) -> list:
    """What the free checks still find in a card's rewritten text: long sentences, idioms and fancy words, a welcome that previews the class or does not welcome back."""
    from agents import rule_checker as rc
    probe = {"card_index": card.card_index, "card_type": (card.pedagogical_phase or "").lower().replace(" ", "_"), "pedagogical_phase": card.pedagogical_phase,
             "title": card.title, "duration_mins": card.duration_mins or 5, "content_script": text}
    found = [f for f in rc.check_script_craft([probe]) if f.get("rule") in ("R14", "K5", "R1")]
    if (card.pedagogical_phase or "").lower() == "welcome" and not _program_opening(script) and not re.search(r"(?i)welcome back", text or "") and _script_profile(script) != "dsa":      # a DSA welcome follows the blueprint (a bridge from the last class or a fresh start), not "welcome back"
        found.append({"problem": "The learners are already in the program, but the welcome does not welcome them back."})
    if (card.pedagogical_phase or "").lower() == "welcome" and not _program_opening(script) and _script_profile(script) == "dsa":
        from agents import blueprint as _bp
        found += [{"problem": p} for p in _bp.wording_problems(text)]               # the DSA welcome's wording rules: no length on a pause, an analogy says where it stops
    return [f["problem"] + (f' ("{f["quote"][:80]}")' if f.get("quote") else "") for f in found][:6]


_SWAP_TAIL = re.compile(r"\s*(?:,\s*)?(?:everywhere|throughout|in\s+(?:this|the)\s+(?:card|text|script)|in\s+all\b.*|please|thanks)\s*[.!]?\s*$", re.I)
_SWAP_PLAIN = re.compile(r"^(?:please\s+)?(?:replace|swap|substitute)\s+(?:every\s+|all\s+)?(?:the\s+)?(?:word|term|phrase|name)?\s*[\"'\u2018\u201c]?(\w[\w\- ]{0,38}?)[\"'\u2019\u201d]?\s+(?:with|by|for)\s+(?:the\s+)?(?:word|term|phrase|name)?\s*[\"'\u2018\u201c]?(\w[\w\- ]{0,38}?)[\"'\u2019\u201d]?\s*[.!]?$", re.I)
_SWAP_QUOTED = re.compile(r"^(?:please\s+)?change\s+[\"'\u2018\u201c]([^\"'\u2019\u201d]{1,40})[\"'\u2019\u201d]\s+(?:to|into|with)\s+[\"'\u2018\u201c]([^\"'\u2019\u201d]{1,40})[\"'\u2019\u201d]\s*[.!]?$", re.I)
_WORD_CEILING = re.compile(r"\b(?:under|below|less than|fewer than|at most|no more than|up to|within|max(?:imum)?(?: of)?)\s+(\d{2,4})\s*words?\b", re.I)


def _replace_ask(instruction: str):
    """(old, new) when the SME's whole instruction is "replace this word with that word": a plain swap that code can check, so the AI check is not needed (and cannot misjudge it).
    "change the title to Foo" is not a swap of words in the text, so only a quoted "change 'a' to 'b'" counts besides replace/swap/substitute."""
    text = (instruction or "").strip()
    while True:                                                        # "... everywhere in this card, please": strip the endings one by one
        stripped = _SWAP_TAIL.sub("", text)
        if stripped == text:
            break
        text = stripped
    m = _SWAP_PLAIN.match(text) or _SWAP_QUOTED.match(text)
    return (m.group(1).strip().lower(), m.group(2).strip().lower()) if m else None


def _word_ceiling(instruction: str):
    """N when the SME asked for fewer than N words ("under 150 words"), else None."""
    m = _WORD_CEILING.search(instruction or "")
    return int(m.group(1)) if m else None


def _instruction_misses(instruction: str, before: str, after: str) -> list:
    """What the SME's instruction asked for that the rewrite did not do, judged by code for the asks that can be measured: a length, shorter or longer, a word to remove or add,
    an example, a welcome back. The AI check (_ai_instruction_check) covers the rest."""
    from agents.rule_checker import _sentences, spoken_text
    low, a_low = (instruction or "").lower(), (after or "").lower()
    wb, wa = len(spoken_text(before).split()), len(spoken_text(after).split())
    miss = []
    m = re.search(r"\b(?:(under|below|less than|fewer than|at most|no more than|up to|within|max(?:imum)?(?: of)?|over|above|more than|at least|min(?:imum)?(?: of)?)\s+)?(\d{2,4})\s*words?\b", low)
    if m:
        n, qualifier = int(m.group(2)), (m.group(1) or "")
        if re.match(r"under|below|less|fewer|at most|no more|up to|within|max", qualifier):          # a ceiling: "under 150 words" means 149 at most, not about 150
            if wa > n:
                miss.append(f"it must have at most {n} words (you asked for under {n}), but it has {wa}: cut some words")
        elif re.match(r"over|above|more|at least|min", qualifier):                                    # a floor
            if wa < n:
                miss.append(f"it must have at least {n} words, but it has {wa}: add a little more detail")
        elif abs(wa - n) > 0.2 * n:
            miss.append(f"it must have between {int(n * 0.85)} and {int(n * 1.15)} words (you asked for {n}), but it has {wa}: " + ("add a little more detail" if wa < n else "cut some words"))
    m = re.search(r"\b(\d{1,2})\s*(?:short\s+)?sentences?\b", low)
    if m and abs(len(_sentences(spoken_text(after))) - int(m.group(1))) > 1:
        miss.append(f"it should be {m.group(1)} sentences, but it has {len(_sentences(spoken_text(after)))}")
    if re.search(r"\b(shorter|shorten|trim|cut (?:it )?down|reduce|condense|more concise|brief)\b", low) and wb and wa >= 0.95 * wb:
        miss.append(f"it should be shorter, but it has {wa} words against {wb} before")
    if re.search(r"\b(longer|expand|more detail|elaborate|add more)\b", low) and wb and wa <= 1.05 * wb:
        miss.append(f"it should be longer, but it has {wa} words against {wb} before")
    for quoted in re.findall(r"[\"'\u2018\u201c]([^\"'\u2019\u201d]{3,60})[\"'\u2019\u201d]", instruction or ""):
        before_has, after_has = quoted.lower() in (before or "").lower(), quoted.lower() in a_low
        if re.search(r"\b(remove|delete|drop|without|cut out|no longer|do not (?:mention|say|use)|don't (?:mention|say|use))\b[^.]*" + re.escape(quoted.lower()), low) and after_has:
            miss.append(f'"{quoted}" is still in the text')
        elif re.search(r"\b(add|include|mention|say|use)\b[^.]*" + re.escape(quoted.lower()), low) and not after_has and not before_has:
            miss.append(f'"{quoted}" is not in the text')
    swap = _replace_ask(instruction)
    if swap:
        old_w, new_w = swap
        if re.search(r"\b" + re.escape(old_w) + r"\b", a_low):
            miss.append(f'"{old_w}" is still in the text')
        if re.search(r"\b" + re.escape(old_w) + r"\b", (before or "").lower()) and not re.search(r"\b" + re.escape(new_w) + r"\b", a_low):
            miss.append(f'"{new_w}" is not in the text')
    if re.search(r"\bwelcome back\b", low) and "welcome back" not in a_low:
        miss.append('it should say "welcome back"')
    if re.search(r"\b(add|give|include|use)\s+(?:an?|one|another)\s+(?:simple\s+|everyday\s+|real[- ]life\s+)?example\b", low) and not re.search(r"(?i)\bfor (?:example|instance)\b|\bimagine\b|\bsuppose\b|\bsay you\b|\blet's say\b", after or ""):
        miss.append("it should give an example")
    return miss


def _ai_instruction_check(script_id: int, instruction: str, before: str, after: str) -> list:
    """One small request: did the rewrite do what the SME asked? Returns what is missing, or [] when it is done (or when the check itself could not run)."""
    def seen(t: str, limit: int = 7000) -> str:
        """All of a card, or its beginning and its end when it is very long: a change at the end or in the middle must not be out of the checker's sight."""
        t = t or ""
        return t if len(t) <= limit else t[: limit // 2] + "\n[... the middle is left out here ...]\n" + t[-(limit // 2):]
    prompt = (f"An SME asked an editor to change a card of spoken lecture text.\nSME INSTRUCTION: {instruction}\n\nBEFORE:\n{seen(before)}\n\nAFTER:\n{seen(after)}\n\n"
              'Did the AFTER text do everything the instruction asked? Ignore style that was not asked about. Return ONLY JSON: {"done": true or false, "missing": ["what is still not done", ...]}')
    try:
        got = _check_llm_json(messages=[{"role": "user", "content": prompt}], max_tokens=300, temperature=0.0, agent="chat_assist_check", script_id=script_id)
    except Exception as e:                     # the check is extra: when it cannot run (AI down, over budget) the rewrite stands
        print(f"Instruction check skipped: {str(e)[:100]}")
        return []
    if isinstance(got, dict) and got.get("done") is False:
        return [str(x)[:160] for x in (got.get("missing") or [])][:4] or ["the instruction was not fully done"]
    return []


def _chat_answer_without_problems(script_id: int, db: Session, card, text: str, instruction: str, before: str = "") -> tuple:
    """Checks the AI's rewrite twice over, then asks again if it fell short: (1) by code, the general rules (idioms, long sentences, a welcome that previews the class or does not welcome
    back) and the measurable parts of the SME's own instruction; (2) by one small AI request, whether the instruction was done. It may ask up to twice, with the exact list, and the
    answer with the fewest problems is kept. Returns (text, notes), where notes list anything still not done, so the screen can say so. Best effort: a failure keeps the answer as it was."""
    notes: list = []
    try:
        script = db.query(Script).filter(Script.id == script_id).first()
        from agents.rule_checker import clean_spoken

        def judge(candidate: str) -> list:
            return _chat_problems(script, card, candidate) + _instruction_misses(instruction, before, candidate)

        plain_swap = _replace_ask(instruction) is not None            # code judges a plain swap exactly; the AI check is left out
        best, best_problems = text, judge(text)
        if not best_problems and not plain_swap:
            best_problems = [f"not done: {m}" for m in _ai_instruction_check(script_id, instruction, before, best)]
        for _ in range(2):
            if not best_problems:
                break
            retry = (f"You rewrote a card for the instructor to say aloud. The SME asked: {instruction}\n\nYOUR REWRITE:\n{best}\n\nIt still has these problems:\n- " + "\n- ".join(best_problems) +
                     "\n\nFix every one of them and still do exactly what the SME asked. Use simple English: short sentences of about 15 words, everyday words, no idioms. Keep the meaning, the numbers and any code. "
                     "Return ONLY the corrected spoken text, no labels, no JSON, no markdown wrapper.")
            second = clean_spoken(call_llm_chat(messages=[{"role": "user", "content": retry}], max_tokens=1500, temperature=0.2, agent="chat_assist", script_id=script_id))
            if not second.strip():
                break
            problems = judge(second)
            if not problems and not plain_swap:
                problems = [f"not done: {m}" for m in _ai_instruction_check(script_id, instruction, before, second)]
            if len(problems) < len(best_problems):
                best, best_problems = second, problems
        cap = _word_ceiling(instruction)
        if cap and any("at most" in p_ for p_ in best_problems):          # still over the limit the SME gave: dedicated shortening passes, each aimed lower, until it is under
            from agents.writer import shorten_card
            from agents.rule_checker import spoken_text as _spoken_text
            cur = best
            for factor in (0.85, 0.7, 0.55):
                if len(_spoken_text(cur).split()) <= cap:
                    break
                nxt = shorten_card(cur, int(cap * factor), script_id)
                if nxt == cur:
                    break
                cur = nxt
            if cur != best:
                best, best_problems = cur, judge(cur)
        notes = [p_[len("not done: "):] for p_ in best_problems if p_.startswith("not done: ")] + _instruction_misses(instruction, before, best)      # the screen lists only what the SME asked for and did not get; a leftover style note is not shown
        return best, notes
    except Exception as e:                     # the rewrite is already made: a failed check or retry (AI down, over budget) leaves it as it was
        print(f"Chat answer check skipped: {str(e)[:100]}")
        return text, notes


def _outline_card_list(outline_raw):
    """[(section_id, card)] in order, from either outline shape (sections, or the older flat list)."""
    if isinstance(outline_raw, dict):
        return [(sec.get("section_id") or f"sec_{n + 1}", c) for n, sec in enumerate(outline_raw.get("sections", [])) for c in sec.get("cards", [])]
    if isinstance(outline_raw, list):
        return [(f"sec_{max(1, i // 4 + 1)}", c) for i, c in enumerate(outline_raw)]
    return []


@app.get("/api/scripts/{script_id}/draft-plan")
def draft_plan(script_id: int, _actor: User = Depends(script_guard(False)), db: Session = Depends(get_db)):
    """The cards still to write, so the page can write them one at a time and show progress and errors."""
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")
    if not script.outline_json:
        raise HTTPException(status_code=400, detail="Must generate outline first.")
    planned = _outline_card_list(json.loads(script.outline_json))
    written = {c.card_index for c in script.cards if (c.content_script or "").strip()}
    return {"total": len(planned), "written": len(written),
            "remaining": [{"card_index": n, "section_id": sid, "title": c.get("title")} for n, (sid, c) in enumerate(planned, start=1) if n not in written]}


@app.post("/api/scripts/{script_id}/draft-all")
def draft_all_remaining_sections(script_id: int, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Writes every card that is not written yet, one card at a time. A card that fails is reported and the rest carry on,
    except when the budget is used up, which stops the run."""
    bind_usage_script(script_id)
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")
    if not script.outline_json:
        raise HTTPException(status_code=400, detail="Must generate outline first.")
    planned = _outline_card_list(json.loads(script.outline_json))
    written = {c.card_index for c in script.cards if (c.content_script or "").strip()}
    todo = [(n, sid) for n, (sid, _c) in enumerate(planned, start=1) if n not in written]
    failed, stopped, drafted = [], None, 0
    for n, sid in todo:
        try:
            generate_section(script_id=script_id, start_card=n, end_card=n, section_id=sid, user_prompt=None, _actor=_actor, db=db)
            drafted += 1
        except Exception as e:
            detail = getattr(e, "detail", None) or str(e)
            failed.append({"card_index": n, "error": str(detail)[:300]})
            if "budget" in str(detail).lower():
                stopped = "The AI budget is used up, so drafting stopped."
                break
    return {"total": len(planned), "already_written": len(written), "drafted": drafted, "failed": failed, "stopped": stopped}


# ==============================================================================
# THINGS ONLY THE SME CAN SUPPLY: [[FROM_SME: ...]] placeholders and program facts the kit lacks
# ==============================================================================

@app.get("/api/scripts/{script_id}/sme-items")
def sme_items(script_id: int, _actor: User = Depends(script_guard(False)), db: Session = Depends(get_db)):
    """Everything the SME still has to supply, on one screen: each [[FROM_SME]] placeholder in the cards, and the opening-class facts
    the program kit does not hold (PSP, attendance, contests, FAQs, dashboard video, support contact)."""
    from agents.rule_checker import collect_sme_items, kit_required_items
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")
    kit = _opening_kit(script)
    items = collect_sme_items(_review_cards_dicts(db, script_id))
    if any(_INTRO_FACTS in i["need"].lower() for i in items):                    # the instructor's introduction is asked for once: in Card 1, and the welcome takes the same words
        items = [i for i in items if i["placeholder"] != _WELCOME_INTRO_MARKER]
    for i in items:
        if i["placeholder"] == _WELCOME_INTRO_MARKER:
            i["need"] = "your introduction: your name, current role, years of experience, and one line on why you teach this"
    return {"items": items,
            "kit_gaps": kit_required_items(kit)[1] if kit else []}


_INTRO_FACTS = "instructor name"                                               # the need written on Card 1, the instructor's own facts
_WELCOME_INTRO_MARKER = "[[FROM_SME: instructor introduction]]"                # where the approved welcome has the instructor say their introduction


class SmeFillRequest(BaseModel):
    card_index: int
    placeholder: str
    value: str


@app.post("/api/scripts/{script_id}/sme-items/fill")
def fill_sme_item(script_id: int, payload: SmeFillRequest, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Replace one [[FROM_SME: ...]] placeholder with what the SME typed."""
    import re as _re
    from agents.rule_checker import collect_sme_items
    value = payload.value.strip()
    if not value or len(value) > 500:
        raise HTTPException(status_code=400, detail="Give a value of 1 to 500 characters.")
    if not _re.fullmatch(r"\[\[FROM_SME:?[^\]]*\]\]", payload.placeholder):
        raise HTTPException(status_code=400, detail="That is not a [[FROM_SME: ...]] placeholder.")
    card = db.query(ScriptCard).filter(ScriptCard.script_id == script_id, ScriptCard.card_index == payload.card_index).first()
    if card is None or payload.placeholder not in (card.content_script or ""):
        raise HTTPException(status_code=404, detail="That placeholder is not on that card (it may already be filled).")
    clean = value.replace("[[", "").replace("]]", "")
    card.content_script = card.content_script.replace(payload.placeholder, clean)
    card.is_approved = False
    if _INTRO_FACTS in payload.placeholder.lower():                                # the same introduction goes into the welcome, so the SME writes it once
        for other in db.query(ScriptCard).filter(ScriptCard.script_id == script_id, ScriptCard.card_index != payload.card_index).all():
            if _WELCOME_INTRO_MARKER in (other.content_script or ""):
                other.content_script = other.content_script.replace(_WELCOME_INTRO_MARKER, clean)
                other.is_approved = False
    db.commit()
    return {"remaining": len(collect_sme_items(_review_cards_dicts(db, script_id)))}


# ==============================================================================
# UNDO AND REDO FOR A CARD (agents/card_history.py)
# ==============================================================================

def _card_for_history(script_id: int, card_id: int, db: Session):
    card = db.query(ScriptCard).filter(ScriptCard.script_id == script_id, ScriptCard.id == card_id).first()
    if card is None:
        raise HTTPException(status_code=404, detail="Card not found")
    return card


def _history_answer(db: Session, card: ScriptCard) -> dict:
    from agents.card_history import counts
    c = counts(db, [card.id]).get(card.id, {"undo": 0, "redo": 0})
    return {"status": "OK", "card_id": card.id, "undo_count": c["undo"], "redo_count": c["redo"]}


def _plan_minutes_follow_card(script, card: ScriptCard) -> None:
    """After Undo or Redo gave the card its earlier minutes back, the outline's planned time for that card says the same."""
    try:
        outline = json.loads(script.outline_json) if script.outline_json else None
    except ValueError:
        return
    planned = [c for _sid, c in _outline_card_list(outline)] if isinstance(outline, dict) and outline.get("sections") else []
    if planned and 1 <= card.card_index <= len(planned):
        planned[card.card_index - 1]["duration_sec"] = int(round(float(card.duration_mins or 0) * 60))
        outline["total_duration_sec"] = sum(int(c.get("duration_sec") or 0) for c in planned)
        script.outline_json = json.dumps(outline)


def _rerun_code_after_history(card: ScriptCard) -> None:
    """Undo and Redo put back the card's code and words, but the saved run (its output and its step-by-step animation) belongs to the code the card had when it ran. Run the restored code again, so the
    output and the animation match it. No AI call; a card without code is left alone."""
    if (card.code_snippet or "").strip():
        try:
            _run_card_code(card, _meant_to_fail(card) and "error" or None)
        except Exception as e:
            print(f"The code was not run again after undo ({e}).")


@app.post("/api/scripts/{script_id}/cards/{card_id}/undo")
def undo_card_change(script_id: int, card_id: int, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Put back what the card said before its last change. No AI call. The card is a draft again."""
    from agents.card_history import undo
    card = _card_for_history(script_id, card_id, db)
    if not undo(db, card):
        raise HTTPException(status_code=409, detail="There is nothing to undo on this card.")
    _rerun_code_after_history(card)
    _plan_minutes_follow_card(db.query(Script).filter(Script.id == script_id).first(), card)      # the minutes the edit moved come back with the words
    _sync_plan_with_card(db, db.query(Script).filter(Script.id == script_id).first(), card)
    _agenda_choice_after_change(db, script_id, card, rewrite=False)          # the remembered agenda choice follows the restored text; the text stays exactly as restored
    db.commit()
    return _history_answer(db, card)


@app.post("/api/scripts/{script_id}/cards/{card_id}/redo")
def redo_card_change(script_id: int, card_id: int, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Put back the change that Undo took away. No AI call. The card is a draft again."""
    from agents.card_history import redo
    card = _card_for_history(script_id, card_id, db)
    if not redo(db, card):
        raise HTTPException(status_code=409, detail="There is nothing to redo on this card.")
    _rerun_code_after_history(card)
    _plan_minutes_follow_card(db.query(Script).filter(Script.id == script_id).first(), card)      # the minutes the edit moved come back with the words
    _sync_plan_with_card(db, db.query(Script).filter(Script.id == script_id).first(), card)
    _agenda_choice_after_change(db, script_id, card, rewrite=False)
    db.commit()
    return _history_answer(db, card)


# ==============================================================================
# 9. EXPORTS & ASSIGNMENTS GENERATION (PRD FR-23)
# ==============================================================================

def _markdown_with_blocks(spoken: str, visual_md: str, code_md: str, quiz_md: str = "") -> str:
    """A card's text with its diagram, its code and its quiz placed where the text puts their markers; with no marker they follow the text. Leftover markers are removed."""
    vis_marker, code_marker = re.compile(r"\[\[\s*VISUAL\s*:\s*[^\]]*\]\]"), re.compile(r"\[\[\s*CODE\s*\]\]", re.I)
    quiz_marker = re.compile(r"\[\[\s*QUIZ\s*\]\]", re.I)
    spoken, after = spoken or "", []
    for block, marker in ((visual_md, vis_marker), (code_md, code_marker), (quiz_md, quiz_marker)):
        if not block:
            continue
        if marker.search(spoken):
            spoken = marker.sub(lambda m: "\n" + block + "\n", spoken, count=1)
        else:
            after.append(block)
    spoken = quiz_marker.sub("", code_marker.sub("", vis_marker.sub("", spoken)))
    return "\n".join([spoken] + after)


def _without_code_marker(body: Optional[str]) -> str:
    """[[CODE]] only says where the page shows the code box; a downloaded file lists the code after the text."""
    return re.sub(r"\[\[CODE\]\]\s*", "", body or "")


@app.get("/api/scripts/{script_id}/export/markdown")
def export_script_markdown(script_id: int, _actor: User = Depends(script_guard(False)), db: Session = Depends(get_db)):
    """Generates clean, canonical Markdown export of the entire lecture script."""
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")

    cls = script.class_entity
    mod = cls.module
    prog = mod.track.program

    md_lines = [
        f"# {_effective_title(script)}",
        f"**Program:** {prog.name} | **Module:** {mod.name} | **Duration:** {script.duration_minutes} Mins",
        f"**Status:** {script.status} | **Shareable UUID:** `{script.shareable_uuid}`",
        "\n---\n"
    ]
    from agents.class_setup import setup_markdown
    setup_md = setup_markdown(_load_setup(script))
    if setup_md:
        md_lines.append(setup_md + "\n---\n")

    cards = db.query(ScriptCard).filter(ScriptCard.script_id == script_id).order_by(ScriptCard.card_index).all()
    from agents.timeline import build_timeline, clock
    clock_of = {t["card_index"]: (t["start_sec"], t["end_sec"]) for t in build_timeline([{"card_index": k.card_index, "duration_mins": k.duration_mins} for k in cards])}
    for c in cards:
        md_lines.append(f"## Card {c.card_index}: {c.title}")
        md_lines.append(f"*{clock(clock_of[c.card_index][0])} - {clock(clock_of[c.card_index][1])} on the class clock ({c.duration_mins} min)*\n")
        md_lines.append(f"**Duration:** {c.duration_mins} mins | **Phase:** {c.pedagogical_phase}\n")
        
        if c.stage_directions:
            md_lines.append(f"> **Stage Direction:** {c.stage_directions}\n")
        
        visual_md = ""
        if c.visual_asset_json:
            try:
                vis = json.loads(c.visual_asset_json)
                if vis.get("type") == "mermaid":
                    visual_md = f"```mermaid\n{vis.get('content')}\n```\n*{vis.get('caption')}*\n"
                elif vis.get("type") == "image":
                    visual_md = f"![{vis.get('caption')}]({vis.get('content')})\n*{vis.get('caption')}*\n"
                elif vis.get("type") == "animation":
                    where = f"Play it here: [{vis['public_url']}]({vis['public_url']})" if vis.get("public_url") else "No public link yet: approve the animation in the tool to get one. It plays in the Web page download."
                    visual_md = f"*Interactive animation: {vis.get('caption') or 'see the script page'}. {where}*\n"
            except Exception:
                pass

        code_md = ""
        if c.code_snippet:
            code_md = f"```{c.code_language or 'text'}\n{c.code_snippet}\n```\n"
            if c.code_run_json:
                try:
                    run = json.loads(c.code_run_json)
                    shown = (run.get("stdout") or "").strip() or (run.get("stderr") or "").strip()
                    label = {"passed": "Output", "failed": "Error when run", "timeout": "Stopped after the time limit", "skipped": "Not run"}.get(run.get("status"), "Result")
                    if shown:
                        code_md += f"**{label}:**\n```text\n{shown[:2000]}\n```\n"
                    elif run.get("reason"):
                        code_md += f"*{label}: {run['reason']}*\n"
                    if run.get("public_url"):
                        code_md += f"*Code walkthrough, step by step: [{run['public_url']}]({run['public_url']})*\n"
                except ValueError:
                    pass

        # the diagram, the animation note and the code sit where the text puts their markers; with no marker they follow the text
        quiz_md = ""
        if c.quiz_json:
            try:
                from agents.quiz_format import quiz_markdown
                _q = json.loads(c.quiz_json)
                quiz_md = quiz_markdown(_q)
                if isinstance(_q, dict) and _q.get("public_url"):
                    quiz_md += f"\n*Quiz page, learners can try it: [{_q['public_url']}]({_q['public_url']})*\n"
            except Exception:
                pass
        md_lines.append(f"### Spoken Script:\n{_markdown_with_blocks(c.content_script, visual_md, code_md, quiz_md)}\n")
        if c.learner_faqs:
            from agents.learner_faqs import markdown as _faq_md
            md_lines.append(_faq_md(c.learner_faqs))

        md_lines.append("\n---\n")

    full_markdown = "\n".join(md_lines)
    return {"script_id": script.id, "filename": re.sub(r"[^A-Za-z0-9_-]+", "_", _effective_title(script))[:60].strip("_") + ".md", "markdown": full_markdown, "setup_markdown": setup_md or ""}


@app.get("/api/scripts/{script_id}/export/html")
def export_script_html(script_id: int, print: bool = False, _actor: User = Depends(script_guard(False)), db: Session = Depends(get_db)):
    """The whole script as one web page you can keep: every card, the diagrams, the animations (they play), the code with what it printed, the quizzes and
    the setup checklist. `print=true` gives a light page without the navigation bar, for printing to PDF."""
    detail = _build_script_detail(script_id, db)
    page = _render_shared_script_html(detail)
    trace_js = ""
    try:
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend", "code_trace.js"), encoding="utf-8") as fh:
            trace_js = fh.read()
    except OSError:
        pass
    if trace_js:                                                   # a saved copy has no server beside it, so the code-trace script travels inside the page
        page = page.replace('<script src="/code_trace.js?v=2.0"></script>', "<script>" + trace_js.replace("</script", "<\\/script") + "</script>", 1)
    try:                                                           # and so does the script that opens a diagram, an animation or a walkthrough in a new tab
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend", "visual_tools.js"), encoding="utf-8") as fh:
            page = page.replace('<script src="/visual_tools.js?v=1.1"></script>', "<script>" + fh.read().replace("</script", "<\\/script") + "</script>", 1)
    except OSError:
        pass
    if print:
        light = ("<style>:root{--bg-main:#ffffff;--bg-card:#ffffff;--bg-card-subtle:#f8fafc;--border:#e2e8f0;--text-primary:#0f172a;--text-secondary:#475569;--text-muted:#64748b}"
                 ".top-navbar,.nav-actions,.copy-btn,.fs-banner{display:none !important}body{padding-bottom:0}"
                 ".card-section{page-break-inside:auto;box-shadow:none}.visual-wrap,.code-box,.quiz2{page-break-inside:avoid}"
                 ".card-body,.card-body *,.dialogue-p,.card-para,.card-heading,.card-title,.doc-title,.stage-cue-box p{color:#0f172a !important}"
                 ".faq-box,.faq-box li{color:#0f172a !important;background:#fff !important}.stage-cue-box{background:#fff !important;border:1px solid #bbb !important}.cue-label{color:#444 !important}.stage-cue{color:#444}"
                 "pre,pre code{background:#f1f5f9 !important;color:#0f172a !important;white-space:pre-wrap}.code-trace,.quiz-linked .quiz2{display:none !important}.card-link,.setup2-link,.quiz2-label,.breadcrumb{color:#111 !important}.card-link{text-decoration:underline}"
                 ".card-callout,.callout-mistake,.callout-remember,.callout-realworld,.callout-predict{border-left:3px solid #888 !important;background:#fff !important}.callout-label{color:#111 !important}"
                 ".quiz2,.setup2-item,.visual-wrap,.code-box{background:#fff !important}.quiz2:not(.hide-answers) .quiz2-opt.right{background:#fff !important;border-color:#444 !important}"
                 ".quiz2-expl{border-left-color:#888 !important;background:#fff !important}.quiz2-letter,.quiz2-tag,.setup2-chip,.setup2-chip.ok,.setup2-chip.ver{background:#e5e5e5 !important;color:#111 !important}"
                 ".visual-wrap{background:#f8fafc;border-color:#e2e8f0}.visual-caption{color:#475569}"
                 ".code-box{background:#f8fafc;border-color:#cbd5e1}.code-box-header{background:#e2e8f0;color:#0f172a}.code-box pre,.code-box code{color:#0f172a}"
                 ".setup2 code{background:#e2e8f0;color:#0f172a}.setup2-lead,.setup2-foot,.quiz2-why{color:#475569}</style>")
        page = page.replace("</head>", light + "</head>", 1).replace("theme: 'dark'", "theme: 'default'")
    safe = re.sub(r"[^A-Za-z0-9_-]+", "_", _effective_title(script := db.query(Script).filter(Script.id == script_id).first()))[:60].strip("_") or "Lecture_Script"
    return {"script_id": script_id, "filename": f"{safe}_Script.html", "html": page}

@app.post("/api/scripts/{script_id}/share-hackmd")
def share_script_to_hackmd(script_id: int, payload_body: dict = Body(default={}), _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Publishes the current script directly to HackMD.io as a clean, shareable document."""
    import urllib.request
    import urllib.error
    
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")

    token = os.getenv("HACKMD_API_TOKEN", "").strip()
    if not token:
        raise HTTPException(status_code=400, detail="HACKMD_API_TOKEN is not configured in backend/.env")

    cls = script.class_entity
    custom_content = (payload_body.get("markdown_content") or "").strip()

    if custom_content:
        content_str = custom_content
    else:
        cards = db.query(ScriptCard).filter(ScriptCard.script_id == script_id).order_by(ScriptCard.card_index).all()
        if not cards:
            raise HTTPException(status_code=400, detail="No script sections have been drafted yet.")

        # Build clean HackMD formatted document
        md_lines = [
            f"# {_effective_title(script)}",
            f"> **Duration:** {script.duration_minutes} Mins | **Sections:** {len(cards)}",
            "\n---\n"
        ]
        from agents.class_setup import setup_markdown
        setup_md = setup_markdown(_load_setup(script))
        if setup_md:
            md_lines.append(setup_md + "\n---\n")

        from agents.timeline import build_timeline, clock
        clock_of = {t["card_index"]: (t["start_sec"], t["end_sec"]) for t in build_timeline([{"card_index": k.card_index, "duration_mins": k.duration_mins} for k in cards])}
        for c in cards:
            md_lines.append(f"## {c.card_index}. {c.title}  ({clock(clock_of[c.card_index][0])} - {clock(clock_of[c.card_index][1])}, {c.duration_mins} min)")
            if c.stage_directions:
                md_lines.append(f"> **Instructor Note:** {c.stage_directions}\n")
            
            visual_md = ""
            if c.visual_asset_json:
                try:
                    vis = json.loads(c.visual_asset_json)
                    if vis.get("type") == "mermaid":
                        visual_md = f"```mermaid\n{vis.get('content')}\n```\n*{vis.get('caption', '')}*\n"
                    elif vis.get("type") == "image":
                        visual_md = f"![{vis.get('caption', '')}]({vis.get('content')})\n"
                except Exception:
                    pass
            code_md = f"```{c.code_language or 'python'}\n{c.code_snippet}\n```\n" if c.code_snippet else ""
            quiz_md = ""
            if c.quiz_json:
                try:
                    from agents.quiz_format import quiz_markdown
                    quiz_md = quiz_markdown(json.loads(c.quiz_json))
                except Exception:
                    pass
            md_lines.append(_markdown_with_blocks(c.content_script, visual_md, code_md, quiz_md) + "\n")
            if c.learner_faqs:
                from agents.learner_faqs import markdown as _faq_md
                md_lines.append(_faq_md(c.learner_faqs))

            md_lines.append("\n---\n")

        content_str = "\n".join(md_lines)

    payload = {
        "title": _effective_title(script),
        "content": content_str,
        "readPermission": "guest",
        "writePermission": "owner",
        "commentPermission": "everyone"
    }

    req_data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        "https://api.hackmd.io/v1/notes",
        data=req_data,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "ScriptGenerator/1.0"
        },
        method="POST"
    )

    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            note_id = data.get("id")
            publish_link = data.get("publishLink")
            note_url = publish_link or f"https://hackmd.io/{note_id}"
            return {
                "success": True,
                "note_id": note_id,
                "url": note_url,
                "title": cls.title
            }
    except urllib.error.HTTPError as e:
        err_msg = e.read().decode("utf-8", errors="replace")
        raise HTTPException(status_code=500, detail=f"HackMD API Error: {err_msg}")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to publish note to HackMD: {str(e)}")

@app.post("/api/scripts/{script_id}/generate-assignments", response_model=AssignmentResponse)
def generate_assignments_and_interviews(script_id: int, _actor: User = Depends(script_guard(True)), db: Session = Depends(get_db)):
    """Creates assignments documentation and mock interview questions (PRD FR-23)."""
    bind_usage_script(script_id)       # its model calls are recorded against this script
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")

    cls = script.class_entity

    homework = [
        {
            "problem_id": 1,
            "title": f"Production Implementation: Resilient {cls.title} Handler",
            "difficulty": "Medium",
            "time_limit_mins": 45,
            "description": f"Design and implement a thread-safe worker pipeline that executes the architectural concepts taught in {cls.title}. Handle connection dropouts and buffer overflows.",
            "rubric": "40% Correctness, 30% Concurrency/Thread-safety, 30% Error boundary handling"
        },
        {
            "problem_id": 2,
            "title": f"Edge-Case Simulation: Deadlock & Backpressure Test",
            "difficulty": "Hard",
            "time_limit_mins": 60,
            "description": "Simulate a scenario where the downstream datastore slows to 5000ms latency. Implement exponential backoff retry and circuit breaker logic.",
            "rubric": "50% Zero message loss, 50% Clean failover & alerting"
        }
    ]

    interviews = [
        {
            "question_id": 1,
            "company": "Amazon / Google",
            "question": f"How would you design a high-throughput event processing system applying the principles of {cls.title}?",
            "expected_depth": "Candidate should walk through trade-offs between sync vs async, partition hashing, and consumer rebalancing."
        },
        {
            "question_id": 2,
            "company": "Uber / Swiggy",
            "question": "What happens when your event stream experiences message ordering anomalies across partitions?",
            "expected_depth": "Explain partition key assignment, idempotency keys, and deduplication tables."
        }
    ]

    return AssignmentResponse(
        script_id=script.id,
        class_title=cls.title,
        homework_problems=homework,
        interview_questions=interviews,
        industry_context="Calibrated against 2026 Tier-1 tech company hiring expectations."
    )

# ==============================================================================
# SUBMIT TO MODULE OWNER & SHAREABLE PERMALINK ROUTES
# ==============================================================================

@app.post("/api/scripts/{script_id}/submit-mo")
def submit_script_to_mo(
    script_id: int,
    user_id: Optional[int] = None,
    db: Session = Depends(get_db)
):
    """
    SME submits a drafted script to the Module Owner (MO) for formal review and sign-off.
    Transitions script status to 'MO Approval'.
    """
    script = db.query(Script).filter(Script.id == script_id).first()
    if not script:
        raise HTTPException(status_code=404, detail="Script not found")

    actor = _require_script_access(db, user_id, script, write=True)       # Program Managers (read-only), Administrators and people outside the program cannot submit
    if not script.cards or len(script.cards) == 0:
        raise HTTPException(status_code=400, detail="Cannot submit an empty script. Please draft cards first.")
    planned, written = _planned_cards(script), sum(1 for c in script.cards if (c.content_script or "").strip())
    if planned and written < planned and script.status != "MO Approval":
        raise HTTPException(status_code=409, detail=f"Only {written} of the {planned} planned cards are written. Write the rest of the cards before you submit the script.")
    left = _references_to_check(script)
    if left and script.status != "MO Approval":
        raise HTTPException(status_code=409, detail=f"{len(left)} reference{'s' if len(left) != 1 else ''} the AI found outside the approved list still need{'s' if len(left) == 1 else ''} your check. "
                                                    "Open each card's References, then accept the ones you have checked and remove the rest.")
    # PRD flow: Script WIP, then the AI review, then SME Review, then MO Approval. A script the owner sent back, or one edited after approval, was already reviewed.
    if script.status not in ("SME Review", "MO Approval") and not (script.status == "Script WIP" and script.revision_note):
        raise HTTPException(status_code=409, detail="Run the AI review first. A script goes to the Module Owner after the AI review has checked it and you have read what it found.")

    script.status = "MO Approval"
    for card_ in script.cards:                      # a card is approved when the author moves on from it; the last one is approved by submitting the script
        card_.is_approved = True
    actor_name = actor.name

    cls = script.class_entity
    cls_title = cls.title if cls else f"Script #{script.id}"

    log_activity(
        db,
        user_name=actor_name,
        user_role=actor.role,
        action_type="Submitted to MO Review",
        description=f"Submitted script #{script.id} for '{cls_title}' ({len(script.cards)} cards) to Module Owner for official GTG approval"
    )

    # Record script event
    event = ScriptEvent(
        script_id=script.id,
        user_id=user_id,
        user_name=actor_name,
        user_role="sme",
        event_type="Submitted for MO Review"
    )
    db.add(event)
    db.commit()
    db.refresh(script)

    return {
        "status": script.status,
        "message": f"Script #{script.id} successfully submitted to Module Owner for review.",
        "script_id": script.id,
        "cards_count": len(script.cards)
    }


def _render_shared_script_html(detail: ScriptDetailResponse) -> str:
    from agents.safe_html import esc, format_card_text, format_spoken, safe_url, visual_html
    from agents.class_setup import setup_html
    from agents.timeline import clock
    setup_block = setup_html(detail.setup)
    timeline_block = ""                                  # the agenda lives inside the welcome card
    cards_html = []
    for c in detail.cards:
        # Dialogue paragraphs (escaped; only bold, italics and inline code are allowed back in)
        # the diagram, the animation and the code box sit where the text puts their markers, as on the script page
        marked = re.sub(r"\[\[\s*QUIZ\s*\]\]", "\n\n@@QUIZ@@\n\n", re.sub(r"\[\[\s*CODE\s*\]\]", "\n\n@@CODE@@\n\n", re.sub(r"\[\[\s*VISUAL\s*:\s*[^\]]*\]\]", "\n\n@@VISUAL@@\n\n", c.content_script or ""), flags=re.I), flags=re.I)
        paras_html = format_card_text(marked, c.sources)

        # Stage directions cue
        stage_cue_html = ""
        if c.stage_directions:
            stage_cue_html = f'''
            <div class="stage-cue-box">
                <span class="cue-label">INSTRUCTOR STAGE CUE</span>
                <p>{format_spoken(c.stage_directions)}</p>
            </div>
            '''

        # The instructor-only "If a learner asks" list: shown beside the card, never part of the spoken text
        faq_html = ""
        if getattr(c, "learner_faqs", None):
            faq_html = ('<div class="faq-box"><span class="cue-label">IF A LEARNER ASKS (instructor only, not read aloud)</span><ul>'
                        + "".join(f'<li><strong>{esc(f.get("question"))}</strong> {esc(f.get("answer"))}</li>' for f in c.learner_faqs) + '</ul></div>')

        # Code snippet, and what happened when it was run
        code_html = ""
        if c.code_snippet:
            lang = c.code_language or "python"
            run = c.code_run if isinstance(c.code_run, dict) else None
            run_html = ""
            if run:
                status = run.get("status", "skipped")
                label = {"passed": "Ran successfully", "failed": "Failed to run", "timeout": "Took too long", "skipped": "Not run"}.get(status, status)
                output = (run.get("stdout") or "").strip() or (run.get("stderr") or "").strip() or run.get("reason") or ""
                run_html = (f'<div class="run-result run-{esc(status)}"><span class="run-label">{esc(label)}</span>'
                            + (f'<pre class="run-output">{esc(output[:4000])}</pre>' if output else "") + '</div>')
            trace_html = ""
            if run and isinstance(run.get("trace"), dict):
                payload = {**run["trace"], "stdout": run.get("stdout") or "", "status": run.get("status"), "error": run.get("stderr") or ""}
                trace_html = f'<div class="code-trace" data-trace="{esc(json.dumps(payload))}"></div>'
            code_html = f'''
            <div class="code-box">
                <div class="code-box-header">
                    <span>Live Implementation ({esc(lang)})</span>
                    <button class="copy-btn" onclick="copySnippet(this)">Copy Code</button>
                </div>
                <pre><code>{esc(c.code_snippet)}</code></pre>
                {run_html}
                {trace_html}
            </div>
            '''

        # Visuals: diagrams are escaped text, animations run only inside a sandboxed frame, pictures are plain <img>
        vis_html = visual_html(c.visual_type, c.visual_content, c.visual_caption or "Conceptual Diagram", frame_id=str(c.card_index), public_url=getattr(c, "visual_public_url", None))
        _pub = getattr(c, "visual_public_url", None)
        if vis_html and _pub and str(_pub).startswith("https://"):
            vis_html += f'<div class="visual-caption screen-only"><a class="card-link" href="{esc(_pub)}" target="_blank" rel="noopener noreferrer">Open the published {"animation" if c.visual_type == "animation" else "picture"} in a new tab</a></div>'

        placed_vis = placed_code = False
        if vis_html and "@@VISUAL@@" in paras_html:
            paras_html, placed_vis = re.sub(r"<p[^>]*>\s*@@VISUAL@@\s*</p>", lambda m: vis_html, paras_html, count=1), True
        if code_html and getattr(c, "code_public_url", None) and str(c.code_public_url).startswith("https://"):
            code_html += (f'<div class="visual-caption"><a class="card-link" href="{esc(c.code_public_url)}" target="_blank" rel="noopener noreferrer">'
                          f'Open the code walkthrough as its own page: {esc(c.code_public_url)}</a></div>')
        if code_html and "@@CODE@@" in paras_html:
            paras_html, placed_code = re.sub(r"<p[^>]*>\s*@@CODE@@\s*</p>", lambda m: code_html, paras_html, count=1), True
        # Quiz: the same view as the script page (options A to D, the right one marked, why each wrong one is wrong)
        from agents.quiz_format import quiz_html
        quiz_html_out = quiz_html(c.quiz) if c.quiz and isinstance(c.quiz, dict) else ""

        def _page_link(url, label):
            return (f'<div class="visual-caption"><a class="card-link" href="{esc(url)}" target="_blank" rel="noopener noreferrer">{esc(label)}</a></div>'
                    if url and str(url).startswith("https://") else "")
        _qurl = c.quiz.get("public_url") if isinstance(c.quiz, dict) else None
        if _qurl and str(_qurl).startswith("https://") and quiz_html_out:
            quiz_html_out = f'<div class="quiz-linked">{quiz_html_out}{_page_link(_qurl, f"Open the quiz as its own page: {_qurl}")}</div>'
        else:
            quiz_html_out += _page_link(_qurl, f"Open the quiz as its own page: {_qurl}")
        placed_quiz = False
        if quiz_html_out and "@@QUIZ@@" in paras_html:
            paras_html, placed_quiz = re.sub(r"<p[^>]*>\s*@@QUIZ@@\s*</p>", lambda m: quiz_html_out, paras_html, count=1), True
        paras_html = re.sub(r"<p[^>]*>\s*@@(?:VISUAL|CODE|QUIZ)@@\s*</p>", "", paras_html)      # a marker with nothing to show

        # Sources
        sources_html = ""
        if c.sources and isinstance(c.sources, list):
            src_items = []
            for src in c.sources:
                if isinstance(src, dict):
                    name = src.get("source") or "Documentation"
                    claim = src.get("claim", "")
                    url = safe_url(src.get("url"))
                    claim_text = f": {esc(claim)}" if claim else ""
                    label = "official page, checked" if src.get("verified") else ("search for this source, not checked" if src.get("url_kind") == "search" else ("link provided by the SME" if src.get("url_kind") == "provided" else ("link in the card, not checked" if src.get("url_kind") == "link" else "page found, claim not confirmed")))
                    link_html = f'<a href="{esc(url)}" target="_blank" rel="noopener noreferrer">[{label}]</a>' if url != "#" else ""
                    evidence = f'<div class="src-evidence">The page says: &ldquo;{esc(src.get("evidence"))}&rdquo;</div>' if src.get("verified") and src.get("evidence") else ""
                    src_items.append(f'<li><span class="src-name">{"&#10003; " if src.get("verified") else ""}{esc(name)}</span>{claim_text} {link_html}{evidence}</li>')
            if src_items:
                sources_html = f'''
                <div class="sources-box">
                    <span class="sources-label">Official Sources & References</span>
                    <ul>{"".join(src_items)}</ul>
                </div>
                '''

        cards_html.append(f'''
        <article class="card-section" id="card-{int(c.card_index)}">
            <div class="card-section-header">
                <div class="card-title-group">
                    <span class="card-num-badge">#{int(c.card_index)}</span>
                    <h2 class="card-title">{esc(c.title)}</h2>
                </div>
                <div class="card-meta-badges">
                    <span class="badge duration-badge" title="Where this card sits on the class clock">{clock(c.starts_at_sec or 0)} &ndash; {clock(c.ends_at_sec or 0)}</span>
                    <span class="badge duration-badge">{esc(c.duration_mins)} mins</span>
                    <span class="badge phase-badge">{esc(c.pedagogical_phase)}</span>
                </div>
            </div>
            {stage_cue_html}
            <div class="card-body">
                {paras_html}
            </div>
            {"" if placed_vis else vis_html}
            {"" if placed_code else code_html}
            {"" if placed_quiz else quiz_html_out}
            {faq_html}
            {sources_html}
        </article>
        ''')

    status_cls = "gtg" if detail.status == "GTG" else ("mo-approval" if detail.status == "MO Approval" else "wip")
    status_label = "Official GTG Approved Deck" if detail.status == "GTG" else ("Pending MO Review" if detail.status == "MO Approval" else (detail.status or "Draft WIP"))

    return f'''<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{esc(detail.class_title)} - Scaler Masterclass Lecture Script</title>
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;500;600&display=swap" rel="stylesheet">
    <script src="https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js"></script>
    <style>
        :root {{
            --bg-main: #0a0e17;
            --bg-card: #111827;
            --bg-card-subtle: #1a2234;
            --border: #1f293d;
            --border-hover: #334155;
            --text-primary: #f8fafc;
            --text-secondary: #94a3b8;
            --text-muted: #64748b;
            --primary: #0284c7;
            --primary-glow: #38bdf8;
            --success: #10b981;
            --warning: #f59e0b;
            --purple: #a855f7;
            --purple-light: #c084fc;
        }}
        * {{ box-sizing: border-box; margin: 0; padding: 0; }}
        body {{
            background: var(--bg-main);
            color: var(--text-primary);
            font-family: 'Plus Jakarta Sans', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
            line-height: 1.65;
            padding-bottom: 80px;
        }}
        .top-navbar {{
            position: sticky;
            top: 0;
            z-index: 100;
            background: rgba(10, 14, 23, 0.85);
            backdrop-filter: blur(14px);
            border-bottom: 1px solid var(--border);
            padding: 14px 28px;
            display: flex;
            align-items: center;
            justify-content: space-between;
        }}
        .brand-logo {{
            font-size: 0.95rem;
            font-weight: 800;
            letter-spacing: 0.5px;
            display: flex;
            align-items: center;
            gap: 10px;
            color: var(--text-primary);
        }}
        .brand-badge {{
            background: linear-gradient(135deg, #0284c7, #2563eb);
            color: white;
            font-size: 0.72rem;
            font-weight: 700;
            padding: 2px 8px;
            border-radius: 4px;
            text-transform: uppercase;
        }}
        .nav-actions {{
            display: flex;
            align-items: center;
            gap: 10px;
        }}
        .btn {{
            font-family: inherit;
            font-size: 0.84rem;
            font-weight: 600;
            padding: 7px 16px;
            border-radius: 6px;
            cursor: pointer;
            transition: all 0.2s ease;
            border: 1px solid transparent;
            display: inline-flex;
            align-items: center;
            gap: 6px;
        }}
        .btn-copy {{
            background: var(--bg-card-subtle);
            color: var(--text-primary);
            border-color: var(--border);
        }}
        .btn-copy:hover {{ background: #243048; border-color: var(--primary-glow); }}
        .btn-print {{
            background: transparent;
            color: var(--text-secondary);
            border-color: var(--border);
        }}
        .btn-print:hover {{ color: var(--text-primary); border-color: var(--text-secondary); }}
        .copied-toast {{
            position: fixed;
            bottom: 24px;
            right: 24px;
            background: #10b981;
            color: white;
            font-weight: 600;
            padding: 10px 20px;
            border-radius: 8px;
            box-shadow: 0 10px 25px rgba(0,0,0,0.4);
            opacity: 0;
            transform: translateY(10px);
            transition: all 0.25s ease;
            pointer-events: none;
            z-index: 1000;
        }}
        .copied-toast.show {{ opacity: 1; transform: translateY(0); }}

        .container {{
            max-width: min(1200px, 96vw);
            margin: 0 auto;
            padding: 32px 20px 0 20px;
        }}
        html:fullscreen .container, html:-webkit-full-screen .container {{ max-width: none; padding-left: 5vw; padding-right: 5vw; }}
        html:fullscreen .card-body, html:fullscreen .card-para, html:fullscreen .card-list, html:-webkit-full-screen .card-body {{ font-size: 1.15rem; line-height: 1.85; }}
        .fs-banner {{ display: none; align-items: center; gap: 12px; margin: 0 auto; padding: 10px 20px; background: rgba(56, 189, 248, 0.12); border-bottom: 1px solid rgba(56, 189, 248, 0.4); font-size: 0.92rem; justify-content: center; flex-wrap: wrap; }}
        .fs-banner button {{ cursor: pointer; border-radius: 6px; padding: 5px 14px; font-weight: 700; border: 1px solid #38bdf8; background: #38bdf8; color: #06090e; }}
        .fs-banner .fs-close {{ background: transparent; color: inherit; border-color: transparent; font-size: 1.1rem; padding: 0 6px; }}

        .doc-header {{
            margin-bottom: 36px;
            padding-bottom: 24px;
            border-bottom: 1px solid var(--border);
        }}
        .breadcrumb {{
            font-size: 0.82rem;
            color: var(--primary-glow);
            font-weight: 600;
            margin-bottom: 10px;
            display: flex;
            align-items: center;
            gap: 6px;
            flex-wrap: wrap;
        }}
        .doc-title {{
            font-size: 2.2rem;
            font-weight: 800;
            letter-spacing: -0.5px;
            color: #ffffff;
            margin-bottom: 14px;
            line-height: 1.25;
        }}
        .doc-meta-row {{
            display: flex;
            align-items: center;
            justify-content: space-between;
            flex-wrap: wrap;
            gap: 12px;
        }}
        .meta-pills {{
            display: flex;
            align-items: center;
            gap: 10px;
            flex-wrap: wrap;
        }}
        .meta-pill {{
            font-size: 0.8rem;
            color: var(--text-secondary);
            background: var(--bg-card);
            border: 1px solid var(--border);
            padding: 4px 12px;
            border-radius: 20px;
        }}
        .status-badge {{
            font-size: 0.82rem;
            font-weight: 700;
            padding: 5px 14px;
            border-radius: 20px;
            display: inline-flex;
            align-items: center;
            gap: 6px;
        }}
        .status-badge.gtg {{
            background: rgba(16, 185, 129, 0.15);
            color: var(--success);
            border: 1px solid rgba(16, 185, 129, 0.35);
        }}
        .status-badge.mo-approval {{
            background: rgba(168, 85, 247, 0.15);
            color: var(--purple-light);
            border: 1px solid rgba(168, 85, 247, 0.35);
        }}
        .status-badge.wip {{
            background: rgba(245, 158, 11, 0.15);
            color: var(--warning);
            border: 1px solid rgba(245, 158, 11, 0.35);
        }}

        .card-section {{
            background: var(--bg-card);
            border: 1px solid var(--border);
            border-radius: 12px;
            padding: 26px 30px;
            margin-bottom: 24px;
            box-shadow: 0 4px 16px rgba(0, 0, 0, 0.25);
            transition: border-color 0.2s ease;
        }}
        .card-section:hover {{ border-color: var(--border-hover); }}
        .card-section-header {{
            display: flex;
            align-items: center;
            justify-content: space-between;
            margin-bottom: 18px;
            padding-bottom: 14px;
            border-bottom: 1px solid rgba(255, 255, 255, 0.05);
            flex-wrap: wrap;
            gap: 10px;
        }}
        .card-title-group {{
            display: flex;
            align-items: center;
            gap: 12px;
        }}
        .card-num-badge {{
            font-family: 'JetBrains Mono', monospace;
            background: rgba(2, 132, 199, 0.18);
            color: var(--primary-glow);
            border: 1px solid rgba(2, 132, 199, 0.35);
            font-size: 0.8rem;
            font-weight: 700;
            padding: 3px 8px;
            border-radius: 6px;
        }}
        .card-title {{
            font-size: 1.25rem;
            font-weight: 700;
            color: #ffffff;
        }}
        .card-meta-badges {{
            display: flex;
            align-items: center;
            gap: 8px;
        }}
        .badge {{
            font-size: 0.75rem;
            font-weight: 600;
            padding: 3px 10px;
            border-radius: 6px;
        }}
        .duration-badge {{
            background: rgba(148, 163, 184, 0.1);
            color: var(--text-secondary);
            border: 1px solid var(--border);
        }}
        .phase-badge {{
            background: rgba(56, 189, 248, 0.1);
            color: var(--primary-glow);
            border: 1px solid rgba(56, 189, 248, 0.25);
        }}

        .stage-cue-box {{
            background: rgba(168, 85, 247, 0.08);
            border-left: 3px solid var(--purple);
            border-radius: 0 8px 8px 0;
            padding: 12px 16px;
            margin-bottom: 18px;
        }}
        .faq-box {{
            background: rgba(168, 85, 247, 0.06);
            border: 1px dashed var(--purple);
            border-radius: 8px;
            padding: 12px 16px;
            margin: 18px 0;
        }}
        .faq-box ul {{ margin: 6px 0 0 18px; padding: 0; font-size: 0.9rem; color: #e2e8f0; }}
        .faq-box li {{ margin: 5px 0; }}
        .cue-label {{
            font-size: 0.72rem;
            font-weight: 700;
            color: var(--purple-light);
            text-transform: uppercase;
            letter-spacing: 0.6px;
            display: block;
            margin-bottom: 4px;
        }}
        .stage-cue-box p {{
            font-size: 0.88rem;
            color: #e2e8f0;
            font-style: italic;
        }}

        .card-body {{
            font-size: 0.98rem;
            line-height: 1.75;
            color: #cbd5e1;
        }}
        .dialogue-p {{
            margin-bottom: 16px;
        }}
        .dialogue-p:last-child {{ margin-bottom: 0; }}
        .card-para {{ margin: 0 0 14px; }}
        .card-heading {{ margin: 22px 0 8px; font-size: 1.05rem; font-weight: 700; color: #f1f5f9; }}
        .card-list {{ margin: 0 0 14px; padding-left: 22px; }}
        .card-list li {{ margin: 4px 0; }}
        .stage-cue {{ margin: 0 0 14px; color: #94a3b8; font-style: italic; font-size: 0.9rem; }}
        .reveal {{ font-weight: 600; }}
        .card-callout {{ margin: 0 0 14px; padding: 10px 14px; border-left: 4px solid #38bdf8; border-radius: 0 8px 8px 0; background: rgba(56, 189, 248, 0.08); }}
        .callout-label {{ font-weight: 700; margin-right: 6px; text-transform: uppercase; font-size: 0.74rem; letter-spacing: 0.5px; }}
        .callout-mistake {{ border-color: #ef4444; background: rgba(239, 68, 68, 0.08); }}
        .callout-remember {{ border-color: #a78bfa; background: rgba(167, 139, 250, 0.08); }}
        .callout-realworld {{ border-color: #34d399; background: rgba(52, 211, 153, 0.08); }}
        .callout-predict {{ border-color: #fbbf24; background: rgba(251, 191, 36, 0.08); }}
        .card-link {{ color: #38bdf8; text-decoration: underline; word-break: break-word; }}
        .link-source {{ display: inline-block; margin-left: 4px; padding: 0 6px; border-radius: 4px; background: rgba(148, 163, 184, 0.16); color: #94a3b8; font-size: 0.78em; }}
        .sme-gap {{ background: #fde68a; color: #78350f; padding: 0 5px; border-radius: 4px; font-size: 0.85em; }}

        .code-box {{
            margin: 20px 0;
            border-radius: 8px;
            overflow: hidden;
            background: #06090e;
            border: 1px solid var(--border);
        }}
        .code-box-header {{
            background: #0d121d;
            padding: 8px 14px;
            display: flex;
            justify-content: space-between;
            align-items: center;
            font-size: 0.78rem;
            color: var(--text-muted);
            border-bottom: 1px solid var(--border);
        }}
        .copy-btn {{
            background: transparent;
            border: 1px solid var(--border);
            color: var(--text-secondary);
            border-radius: 4px;
            padding: 2px 8px;
            font-size: 0.72rem;
            cursor: pointer;
        }}
        .copy-btn:hover {{ color: white; border-color: var(--text-muted); }}
        .code-box pre {{
            padding: 16px;
            overflow-x: auto;
            font-family: 'JetBrains Mono', monospace;
            font-size: 0.88rem;
            color: #e2e8f0;
            line-height: 1.55;
        }}

        .visual-wrap {{
            margin: 22px 0;
            padding: 18px;
            background: #0a0e17;
            border: 1px solid var(--border);
            border-radius: 8px;
            text-align: center;
        }}
        .visual-caption {{
            font-size: 0.8rem;
            color: var(--text-muted);
            margin-top: 10px;
        }}
        .visual-wrap .mermaid svg {{ width: 100% !important; max-width: none !important; height: auto !important; min-height: 320px; max-height: 720px; }}
        .visual-wrap iframe.animation-frame {{ width: 100%; min-height: 460px; }}

        .quiz2 {{ margin: 18px 0; padding: 16px; border: 1px solid var(--border); border-radius: 12px; background: rgba(148, 163, 184, 0.06); }}
        .quiz2-head {{ display: flex; align-items: center; justify-content: space-between; margin-bottom: 10px; }}
        .clock-summary {{ margin: 0 0 22px; padding: 12px 16px; border: 1px solid var(--border); border-radius: 12px; background: rgba(148, 163, 184, 0.07); font-size: 0.92rem; line-height: 1.6; }}
        .setup2 {{ margin: 0 0 28px; padding: 18px; border: 1px solid #f59e0b; border-radius: 14px; background: rgba(245, 158, 11, 0.07); }}
        .setup2-head {{ font-size: 1.15rem; font-weight: 800; margin-bottom: 4px; }}
        .setup2-lead, .setup2-foot {{ font-size: 0.86rem; color: #94a3b8; margin-bottom: 12px; }}
        .setup2-item {{ margin: 10px 0; padding: 12px 14px; border: 1px solid var(--border); border-radius: 10px; background: rgba(148, 163, 184, 0.06); }}
        .setup2-top {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 4px; }}
        .setup2-tool {{ font-weight: 700; font-size: 1rem; }}
        .setup2-chip {{ padding: 1px 8px; border-radius: 10px; font-size: 0.74rem; background: rgba(148, 163, 184, 0.2); }}
        .setup2-chip.ok {{ background: #16a34a; color: #fff; }}
        .setup2-chip.ver {{ background: #2563eb; color: #fff; }}
        .setup2-row {{ margin: 4px 0; font-size: 0.9rem; line-height: 1.5; }}
        .setup2-steps {{ margin: 4px 0 4px 20px; padding: 0; font-size: 0.9rem; line-height: 1.55; }}
        .setup2-link {{ color: #38bdf8; text-decoration: underline; }}
        .setup2 code {{ background: #06090e; color: #e2e8f0; padding: 1px 6px; border-radius: 4px; }}
        .quiz2-actions {{ display: flex; gap: 6px; }}
        .quiz2-label {{ font-size: 0.72rem; font-weight: 800; letter-spacing: 1px; text-transform: uppercase; color: #38bdf8; }}
        .quiz2-toggle {{ border: 1px solid var(--border); background: transparent; color: inherit; border-radius: 6px; padding: 3px 10px; font-size: 0.78rem; cursor: pointer; }}
        .quiz2-q {{ font-size: 1.05rem; font-weight: 600; line-height: 1.55; margin-bottom: 12px; }}
        .quiz2-q .card-para {{ margin: 0 0 8px; }}
        .quiz2-opts {{ display: flex; flex-direction: column; gap: 8px; }}
        .quiz2-opt {{ display: flex; gap: 12px; align-items: flex-start; padding: 10px 12px; border: 1px solid var(--border); border-radius: 10px; }}
        .quiz2-letter {{ flex: none; width: 28px; height: 28px; border-radius: 50%; display: flex; align-items: center; justify-content: center; font-weight: 700; font-size: 0.85rem; background: rgba(148, 163, 184, 0.2); }}
        .quiz2-text {{ line-height: 1.5; }}
        .quiz2-body {{ min-width: 0; }}
        .quiz2-ans {{ margin-top: 6px; font-size: 0.86rem; line-height: 1.5; }}
        .quiz2-why {{ color: #94a3b8; }}
        .quiz2-tag {{ display: inline-block; padding: 1px 8px; border-radius: 10px; font-weight: 700; font-size: 0.78rem; background: #16a34a; color: #fff; }}
        .quiz2:not(.hide-answers) .quiz2-opt.right {{ border-color: #16a34a; background: rgba(22, 163, 74, 0.1); }}
        .quiz2:not(.hide-answers) .quiz2-opt.right .quiz2-letter {{ background: #16a34a; color: #fff; }}
        .quiz2-expl {{ margin-top: 12px; padding: 10px 12px; border-left: 4px solid #16a34a; border-radius: 0 8px 8px 0; background: rgba(22, 163, 74, 0.08); }}
        .quiz2.hide-answers .quiz2-ans {{ display: none; }}
        .card-code {{ margin: 8px 0 12px; padding: 10px 12px; border-radius: 8px; background: #06090e; color: #e2e8f0; font: 13px/1.55 ui-monospace, Menlo, Consolas, monospace; overflow: auto; white-space: pre; }}

        .distractor-note {{
            font-size: 0.82rem;
            color: var(--text-muted);
        }}
        .quiz-exp {{
            font-size: 0.85rem;
            color: #cbd5e1;
            padding-top: 10px;
            border-top: 1px dashed rgba(16, 185, 129, 0.25);
        }}

        .sources-box {{
            margin-top: 18px;
            padding: 10px 14px;
            background: rgba(255, 255, 255, 0.02);
            border-left: 3px solid var(--text-muted);
            border-radius: 0 6px 6px 0;
            font-size: 0.82rem;
            color: var(--text-secondary);
        }}
        .sources-label {{
            font-weight: 700;
            color: var(--text-primary);
            display: block;
            margin-bottom: 4px;
        }}
        .sources-box ul {{
            padding-left: 18px;
        }}
        .sources-box a {{
            color: var(--primary-glow);
            text-decoration: none;
            margin-left: 4px;
        }}
        .sources-box a:hover {{ text-decoration: underline; }}

        .anim-print {{ display: none; }}
        @media print {{
            .animation-frame, .vt-open, .screen-only, .code-trace, .quiz-linked .quiz2 {{ display: none !important; }}
            pre, pre code {{ background: #f1f5f9 !important; color: #0f172a !important; white-space: pre-wrap; }}
            .anim-print {{ display: block !important; padding: 10px 12px; border: 1px solid #94a3b8; border-radius: 8px; color: #111; background: #fff; word-break: break-all; }}
            body {{ background: white; color: black; }}
            .top-navbar, .nav-actions, .copy-btn {{ display: none !important; }}
            .card-section {{ background: white; color: black; border: 1px solid #ccc; box-shadow: none; page-break-inside: avoid; }}
            .card-body, .dialogue-p {{ color: #222; }}
            .doc-title {{ color: black; }}
        }}
    </style>
</head>
<body>
    <header class="top-navbar">
        <div class="brand-logo">
            <span>SCALER</span>
            <span class="brand-badge">Lecture Studio</span>
        </div>
        <div class="nav-actions">
            <button class="btn btn-copy" id="fsBtn" onclick="toggleFullScreen()" title="Read this script full screen (or press F)" style="display:none;">
                <span id="fsBtnLabel">Full screen</span>
            </button>
            <button class="btn btn-copy" onclick="copyPermalink()">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"></path><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"></path></svg>
                <span>Copy Link</span>
            </button>
            <button class="btn btn-print" onclick="window.print()">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="6 9 6 2 18 2 18 9"></polyline><path d="M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2"></path><rect x="6" y="14" width="12" height="8"></rect></svg>
                <span>Print / PDF</span>
            </button>
        </div>
    </header>

    <div class="copied-toast" id="copiedToast">Permalink copied to clipboard!</div>

    <div class="fs-banner" id="fsBanner">
        <span>Read this script full screen.</span>
        <button type="button" onclick="toggleFullScreen()">Go full screen</button>
        <span style="opacity:.7;">or press F at any time</span>
        <button type="button" class="fs-close" aria-label="Close this message" onclick="document.getElementById('fsBanner').remove()">&times;</button>
    </div>
    <main class="container">
        <section class="doc-header">
            <div class="breadcrumb">
                <span>{esc(detail.program_name)}</span> &gt;
                <span>{esc(detail.track_name)}</span> &gt;
                <span>{esc(detail.module_name)}</span>
            </div>
            <h1 class="doc-title">{esc(detail.class_title)}</h1>
            <div class="doc-meta-row">
                <div class="meta-pills">
                    <span class="meta-pill">Duration: {detail.duration_minutes} Mins</span>
                    <span class="meta-pill">{detail.cards_count} Spoken Cards</span>
                </div>
                <span class="status-badge {status_cls}">{esc(status_label)}</span>
            </div>
        </section>

        {timeline_block}
        {setup_block}
        <section class="cards-flow">
            {"".join(cards_html)}
        </section>
    </main>

    <script src="/code_trace.js?v=2.0"></script>
    <script src="/visual_tools.js?v=1.1"></script>
    <script>
        if (window.initCodeTrace) initCodeTrace(document);
        if (window.initVisualTools) initVisualTools(document);
        // Each animation runs in its own sandboxed frame and reports its height, so it is shown whole.
        window.addEventListener('message', function(ev) {{
            if (!ev.data || ev.data.type !== 'scaler-animation-height') return;
            document.querySelectorAll('iframe.animation-frame').forEach(function(f) {{
                if (f.contentWindow === ev.source) f.style.height = Math.min(Math.max(ev.data.height + 8, 120), 1400) + 'px';
            }});
        }});
        // The diagram library comes from a CDN; the page still works (without diagrams) if it does not load.
        if (window.mermaid) {{ mermaid.initialize({{ startOnLoad: true, theme: 'dark', securityLevel: 'strict', themeVariables: {{ fontSize: '18px', fontFamily: "'Plus Jakarta Sans', sans-serif" }}, flowchart: {{ useMaxWidth: true, nodeSpacing: 50, rankSpacing: 60, padding: 16 }} }}); }}
        // Full screen. A browser only allows it after a click or a key press, so the page offers a button, a banner and the F key.
        (function () {{
            var root = document.documentElement;
            var supported = !!(root.requestFullscreen || root.webkitRequestFullscreen);
            var active = function () {{ return !!(document.fullscreenElement || document.webkitFullscreenElement); }};
            window.toggleFullScreen = function () {{
                try {{
                    var r = active() ? (document.exitFullscreen || document.webkitExitFullscreen).call(document) : (root.requestFullscreen || root.webkitRequestFullscreen).call(root);
                    if (r && r.catch) r.catch(function () {{}});
                }} catch (e) {{}}
            }};
            var seenBanner = function () {{ try {{ return !!sessionStorage.getItem('fsBannerSeen'); }} catch (e) {{ return false; }} }};
            var markBanner = function () {{ try {{ sessionStorage.setItem('fsBannerSeen', '1'); }} catch (e) {{}} }};
            var sync = function () {{
                var label = document.getElementById('fsBtnLabel'), banner = document.getElementById('fsBanner');
                if (label) label.textContent = active() ? 'Exit full screen' : 'Full screen';
                if (banner) banner.style.display = (!active() && supported && !seenBanner()) ? 'flex' : 'none';
            }};
            if (supported) {{
                document.getElementById('fsBtn').style.display = '';
                document.addEventListener('fullscreenchange', function () {{ markBanner(); sync(); }});
                document.addEventListener('webkitfullscreenchange', function () {{ markBanner(); sync(); }});
                document.addEventListener('keydown', function (ev) {{
                    var t = ev.target;
                    if ((ev.key === 'f' || ev.key === 'F') && !ev.metaKey && !ev.ctrlKey && !ev.altKey && !(t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName)))) {{ ev.preventDefault(); window.toggleFullScreen(); }}
                }});
            }}
            sync();
        }})();
        function toggleQuizAnswers(btn) {{
            var box = btn.closest('.quiz2');
            var hidden = box.classList.toggle('hide-answers');
            btn.textContent = hidden ? 'Show answers' : 'Hide answers';
        }}
        function copyPermalink() {{
            navigator.clipboard.writeText(window.location.href).then(function() {{
                const toast = document.getElementById('copiedToast');
                toast.classList.add('show');
                setTimeout(() => toast.classList.remove('show'), 2200);
            }});
        }}
        function copySnippet(btn) {{
            const code = btn.closest('.code-box').querySelector('code').innerText;
            navigator.clipboard.writeText(code).then(function() {{
                const orig = btn.innerText;
                btn.innerText = 'Copied!';
                setTimeout(() => btn.innerText = orig, 1800);
            }});
        }}
    </script>
</body>
</html>'''


def _render_not_found_html(shareable_uuid: str, message: Optional[str] = None) -> str:
    from agents.safe_html import esc
    return f'''<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <title>Link unavailable - Scaler Lecture Studio</title>
    <link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;600&display=swap" rel="stylesheet">
    <style>
        body {{ background: #0a0e17; color: #f8fafc; font-family: 'Plus Jakarta Sans', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; text-align: center; }}
        .card {{ background: #111827; border: 1px solid #1f293d; padding: 40px; border-radius: 12px; max-width: 480px; box-shadow: 0 10px 25px rgba(0,0,0,0.5); }}
        h1 {{ font-size: 1.6rem; color: #38bdf8; margin-bottom: 12px; }}
        p {{ color: #94a3b8; font-size: 0.95rem; margin-bottom: 24px; line-height: 1.5; }}
        a {{ background: #0284c7; color: white; padding: 10px 20px; border-radius: 6px; text-decoration: none; font-weight: 600; display: inline-block; }}
        a:hover {{ background: #0369a1; }}
    </style>
</head>
<body>
    <div class="card">
        <h1>{"Link Unavailable" if message else "Script Not Found"}</h1>
        <p>{esc(message) if message else "The requested lecture script link could not be found or may have been deleted."}</p>
        <a href="/">Return to Studio Home</a>
    </div>
</body>
</html>'''


@app.get("/script/{shareable_uuid}", response_class=HTMLResponse)
def view_public_script(shareable_uuid: str, db: Session = Depends(get_db)):
    """
    Public read-only masterclass script viewer.
    Renders a responsive, dark-mode permalink document with interactive Mermaid diagrams,
    animations, and quizzes without requiring login.
    """
    script = db.query(Script).filter(Script.shareable_uuid == shareable_uuid).first()
    if not script:
        return HTMLResponse(content=_render_not_found_html(shareable_uuid), status_code=404)
    state = _share_state(script)
    if not state["active"]:
        return HTMLResponse(content=_render_not_found_html(shareable_uuid, _closed_link_message(state)), status_code=410)

    detail = _build_script_detail(script.id, db)
    return HTMLResponse(content=_render_shared_script_html(detail))


# Sign-in with Google and access requests (see auth.py). The gate is added last so it runs first, before the activity tracker reads who is asking.
import auth as _auth
from starlette.middleware.base import BaseHTTPMiddleware
app.include_router(_auth.router)
app.add_middleware(BaseHTTPMiddleware, dispatch=_auth.auth_gate)

# Mount Frontend UI at root (Must be after all API routes)
FRONTEND_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend")
if os.path.exists(FRONTEND_DIR):
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="127.0.0.1", port=8002, reload=True)

