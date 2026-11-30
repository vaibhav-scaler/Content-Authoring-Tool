import os
import re
import json
from database import sync_engine, Base, SyncSessionLocal
from models import Program, Track, Module, Class, User

CATALOG_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Scaler_Official_Curriculum_And_Course_Catalog.txt")

def seed_default_users(session):
    """Ensure standard demo and admin users exist for login."""
    if os.getenv("AUTH_MODE", "").strip().lower() == "google":
        return                                       # real sign-in: no made-up accounts; ADMIN_EMAILS makes the first administrator, everyone else asks for a role
    users_data = [
        {"name": "Ankit Sharma", "email": "ankit.sme@scaler.com", "role": "sme", "program_slugs": ["scaler-academy", "scaler-dsml", "scaler-ai-fde"]},
        {"name": "Ruchira Mukherjee", "email": "ruchira.sme@scaler.com", "role": "sme", "program_slugs": ["scaler-devops-cloud", "scaler-ai-fde", "scaler-aiml-agentic-ai"]},
        {"name": "Rohan Gupta", "email": "rohan.mo@scaler.com", "role": "mo", "program_slugs": ["scaler-academy", "scaler-dsml"]},
        {"name": "Suresh Patil", "email": "suresh.mo@scaler.com", "role": "mo", "program_slugs": ["scaler-devops-cloud", "scaler-dsml", "scaler-aiml-agentic-ai", "scaler-academy", "scaler-ai-fde"]},
        {"name": "Priya Sharma", "email": "priya.pm@scaler.com", "role": "pm", "program_slugs": ["scaler-academy", "scaler-dsml", "scaler-devops-cloud", "scaler-ai-fde", "scaler-aiml-agentic-ai"]},
        {"name": "System Administrator", "email": "admin@scaler.com", "role": "admin", "program_slugs": ["scaler-academy", "scaler-dsml", "scaler-devops-cloud", "scaler-ai-fde", "scaler-aiml-agentic-ai"]}
    ]
    programs_by_slug = {p.slug: p for p in session.query(Program).all()}
    for u_info in users_data:
        user = session.query(User).filter_by(email=u_info["email"]).first()
        if not user:
            user = User(name=u_info["name"], email=u_info["email"], role=u_info["role"])
            session.add(user)
            session.flush()
        # Ensure user programs
        current_progs = {p.slug for p in user.programs}
        for slug in u_info["program_slugs"]:
            if slug in programs_by_slug and slug not in current_progs:
                user.programs.append(programs_by_slug[slug])
    session.commit()
    print("Default users seeded successfully.")

CYBER_PROGRAM = {"name": "Cyber Security", "slug": "scaler-cyber-security",
                 "description": "Cybersecurity, offensive and defensive security, cloud and AI security, SOC operations, CISO leadership"}
CYBER_TRACK = "Beginner Track"
CYBER_MAPPING = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "cybersecurity_beginner_mapping.txt")


def ensure_cybersecurity_program(session=None) -> dict:
    """Adds the Cyber Security program with its Beginner Track (modules and classes from data/cybersecurity_beginner_mapping.txt) when it is not in the database yet.
    Safe on every start: a program that exists is left alone, so edits made in the app are never overwritten. Returns what was added."""
    from sync_academy_mapping import parse_mapping
    own = session is None
    session = session or SyncSessionLocal()
    try:
        program = session.query(Program).filter_by(slug=CYBER_PROGRAM["slug"]).first()
        if program is not None or not os.path.exists(CYBER_MAPPING):
            return {}
        program = Program(**CYBER_PROGRAM)
        session.add(program)
        session.flush()
        track = Track(program_id=program.id, name=CYBER_TRACK, slug=slugify(CYBER_TRACK), mapped=True)   # mapped: the app lists the track's modules from the database, in this order
        session.add(track)
        session.flush()
        n_modules = n_classes = 0
        for pos, spec in enumerate(parse_mapping(CYBER_MAPPING), start=1):
            module = Module(track_id=track.id, name=spec["name"], slug=slugify(spec["name"]), sequence_order=pos, is_locked=True, module_type="Core",
                            segment=spec["segment"], duration_months=spec["months"])
            session.add(module)
            session.flush()
            n_modules += 1
            for idx, cs in enumerate(spec["classes"], start=1):
                session.add(Class(
                    module_id=module.id, sequence_number=idx, title=cs["title"], duration_minutes=90, class_type=cs["class_type"], module_type="Core",
                    junction_number=cs["junction"],
                    agendas=json.dumps([f"Conceptual Foundations of {cs['title']}", "Real-World Attack and Defence Scenarios",
                                        "Hands-On Lab and Live Walkthrough", "Key Misconceptions, FAQs & Recap"]),
                    learning_outcomes=f"Understand the core concepts and safe, authorised practice for {cs['title']}."))
                n_classes += 1
        session.commit()
        for user_slugs in (("admin@scaler.com",), ("priya.pm@scaler.com",), ("suresh.mo@scaler.com",)):    # the default accounts that see every program
            user = session.query(User).filter_by(email=user_slugs[0]).first()
            if user is not None and program not in user.programs:
                user.programs.append(program)
        session.commit()
        print(f"Cyber Security program added: {n_modules} modules, {n_classes} classes")
        return {"modules": n_modules, "classes": n_classes}
    except Exception:
        session.rollback()
        raise
    finally:
        if own:
            session.close()


def slugify(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r'[^\w\s-]', '', text)
    text = re.sub(r'[\s_-]+', '-', text)
    return text.strip('-')[:100]

SNAPSHOT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "curriculum_snapshot.json.gz")


def load_snapshot(session) -> bool:
    """Fill an empty database from data/curriculum_snapshot.json.gz (written by export_curriculum.py), so a new deployment has the same programs, tracks,
    modules and classes as the app they were edited in. Returns False when there is no snapshot, and the raw catalog file is used instead."""
    import datetime
    import gzip
    import json
    from sqlalchemy import text as _text
    if not os.path.exists(SNAPSHOT_PATH):
        return False
    with gzip.open(SNAPSHOT_PATH, "rt", encoding="utf-8") as fh:
        data = json.load(fh)
    for name, model in (("programs", Program), ("tracks", Track), ("modules", Module), ("classes", Class)):
        datetime_cols = {c.name for c in model.__table__.columns if str(c.type).upper().startswith("DATETIME")}
        rows = []
        for row in data.get(name, []):
            row = dict(row)
            for col in datetime_cols:
                if isinstance(row.get(col), str):
                    row[col] = datetime.datetime.fromisoformat(row[col])
            rows.append(row)
        if rows:
            session.bulk_insert_mappings(model, rows)
        session.flush()
    session.commit()
    if session.bind.dialect.name == "postgresql":              # rows were given their ids, so the id counters are moved past them
        for table in ("programs", "tracks", "modules", "classes"):
            session.execute(_text(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), (SELECT COALESCE(MAX(id), 1) FROM {table}))"))
        session.commit()
    print("Curriculum loaded from the snapshot: " + ", ".join(f"{len(data.get(n, []))} {n}" for n in ("programs", "tracks", "modules", "classes")))
    return True


def seed_database():
    print(f"Creating all database tables...")
    Base.metadata.create_all(bind=sync_engine)

    session = SyncSessionLocal()
    try:
        existing_programs = session.query(Program).count()
        if existing_programs >= 5:
            print(f"Database already seeded with {existing_programs} programs.")
            seed_default_users(session)
            class_count = session.query(Class).count()
            print(f"Total Classes in DB: {class_count}")
            return

        if existing_programs == 0 and load_snapshot(session):
            seed_default_users(session)
            return

        if not os.path.exists(CATALOG_PATH):
            print(f"ERROR: Catalog file not found at {CATALOG_PATH}")
            return

        print(f"Reading curriculum catalog from {CATALOG_PATH}...")
        with open(CATALOG_PATH, "r", encoding="utf-8") as f:
            lines = f.readlines()

        current_program = None
        current_track_name = None
        current_module = None
        in_classes_block = False
        class_sequence = 1

        programs_map = {
            "Program 1: Scaler Academy (Software Development)": {
                "name": "Scaler Academy",
                "slug": "scaler-academy",
                "desc": "Software Development (DSA, System Design, Backend, Full Stack)"
            },
            "Program 2: Scaler DSML (Data Science & Machine Learning)": {
                "name": "Scaler DSML",
                "slug": "scaler-dsml",
                "desc": "Data Science & Machine Learning (Business Analytics, Deep Learning, MLOps)"
            },
            "Program 3: Scaler DevOps & Cloud Engineering": {
                "name": "Scaler DevOps & Cloud",
                "slug": "scaler-devops-cloud",
                "desc": "DevOps, SRE, Kubernetes, CI/CD, Infrastructure as Code"
            },
            "Program 4: Scaler AI Forward Deployed Engineer (FDE)": {
                "name": "Scaler AI FDE",
                "slug": "scaler-ai-fde",
                "desc": "Forward Deployed AI Engineering, LLMOps, Enterprise Agentic AI"
            },
            "Program 5: Scaler AI / ML & Agentic AI": {
                "name": "Scaler AI/ML & Agentic AI",
                "slug": "scaler-aiml-agentic-ai",
                "desc": "Advanced AI/ML, Autonomous Agents, Multi-Agent Systems"
            }
        }

        db_programs = {}
        for p_key, p_val in programs_map.items():
            prog = session.query(Program).filter_by(slug=p_val["slug"]).first()
            if not prog:
                prog = Program(name=p_val["name"], slug=p_val["slug"], description=p_val["desc"])
                session.add(prog)
                session.commit()
                session.refresh(prog)
            db_programs[p_key] = prog

        tracks_cache = {}
        def get_or_create_track(prog_id, track_name):
            key = (prog_id, track_name)
            if key in tracks_cache:
                return tracks_cache[key]
            track = session.query(Track).filter_by(program_id=prog_id, name=track_name).first()
            if not track:
                track = Track(program_id=prog_id, name=track_name, slug=slugify(track_name))
                session.add(track)
                session.commit()
                session.refresh(track)
            tracks_cache[key] = track
            return track

        for line_raw in lines:
            line = line_raw.strip()

            for p_key, p_obj in db_programs.items():
                if p_key in line:
                    current_program = p_obj
                    current_track_name = "Core Track"
                    current_module = None
                    in_classes_block = False
                    class_sequence = 1
                    break

            if not current_program:
                continue

            track_match = re.match(r'^\[(.*?)\]$', line)
            if track_match:
                current_track_name = track_match.group(1).strip()
                in_classes_block = False
                continue

            if line.startswith("Module:"):
                mod_name = line.replace("Module:", "").strip()
                track_obj = get_or_create_track(current_program.id, current_track_name or "General Track")
                
                current_module = session.query(Module).filter_by(track_id=track_obj.id, name=mod_name).first()
                if not current_module:
                    current_module = Module(
                        track_id=track_obj.id,
                        name=mod_name,
                        slug=slugify(mod_name),
                        is_locked=True,
                        module_type="Core"
                    )
                    session.add(current_module)
                    session.commit()
                    session.refresh(current_module)
                
                in_classes_block = False
                class_sequence = 1
                continue

            if current_module and line.startswith("Type:"):
                if "Specialisation" in line:
                    current_module.module_type = "Specialisation"
                elif "Elective" in line:
                    current_module.module_type = "Elective"
                else:
                    current_module.module_type = "Core"
                session.commit()
                continue

            if "Classes Covered:" in line or "Topics Covered:" in line:
                in_classes_block = True
                continue

            if in_classes_block and current_module and line.startswith("-"):
                class_title = line.lstrip("-").strip()
                if class_title and not class_title.startswith("*"):
                    existing_class = session.query(Class).filter_by(
                        module_id=current_module.id,
                        sequence_number=class_sequence
                    ).first()

                    if not existing_class:
                        default_agendas = json.dumps([
                            f"Conceptual Foundations of {class_title}",
                            f"Real-World Production Architecture & Failure Modes",
                            f"Hands-On Implementation & Live Problem Walkthrough",
                            f"Key Misconceptions, FAQs & 90-Minute Mental Model Recap"
                        ])

                        new_class = Class(
                            module_id=current_module.id,
                            sequence_number=class_sequence,
                            title=class_title,
                            duration_minutes=90,
                            agendas=default_agendas,
                            learning_outcomes=f"Master foundational concepts and industry best practices for {class_title}.",
                            class_type="Live",
                            module_type=current_module.module_type
                        )
                        session.add(new_class)
                        session.commit()
                    class_sequence += 1
                continue

            if not line:
                in_classes_block = False

        seed_default_users(session)

        total_progs = session.query(Program).count()
        total_tracks = session.query(Track).count()
        total_modules = session.query(Module).count()
        total_classes = session.query(Class).count()

        print(f"\nSeeding Complete!")
        print(f"Total Programs: {total_progs}")
        print(f"Total Tracks: {total_tracks}")
        print(f"Total Modules: {total_modules}")
        print(f"Total Classes: {total_classes}")

    except Exception as e:
        session.rollback()
        print(f"Error during seeding: {e}")
        raise
    finally:
        session.close()

if __name__ == "__main__":
    seed_database()
