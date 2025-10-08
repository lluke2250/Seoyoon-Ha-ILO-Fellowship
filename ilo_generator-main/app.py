import json
import os
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for, flash
from dotenv import load_dotenv
from openai import OpenAI
import sqlite3
from flask import session
from werkzeug.security import generate_password_hash, check_password_hash

# Load environment
load_dotenv()
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
if not OPENAI_API_KEY:
    raise RuntimeError("Set OPENAI_API_KEY in .env")

client = OpenAI(api_key=OPENAI_API_KEY)
DB_PATH = "auth.db"
app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY", "dev-secret")

# ----- Chapter to File ID Mapping -----
CHAPTER_FILES = {
    1: "file-M8u9w4iRTqEx5uyobahovD",  # ch1
    2: "file-Hb8YEyWv749Dy3DDMNKnfW",  # ch2
    3: "file-QqQW4ocMd2dETskKGf3dM6",  # ch3
    4: "file-XDmv2iyoAwrLTNNziKngiz",  # ch4
    5: "file-3KvwVntho92b4oPHAnuUDQ",  # ch5
    6: "file-DVZdR3NqMEc4JwAypwviME",  # ch6
    7: "file-RZpbSDz82f4YHMDZ6q8m7x",  # ch7
    8: "file-9bRZUtMrHNEJgR42g33anp",  # ch8
    9: "file-J5xDTaA5TU6fR2i3op1pwa",  # ch9
    10: "file-9r3seVmTJPofhVg1RgNrk7", # ch10
    11: "file-UvHFUNYmSSkt1NWuWEe6qb", # ch11
    12: "file-13kJZwMhsM9ewTNURUAgmu", # ch12
    13: "file-1xghQtdf5upB2drZk65pfb", # ch13
    14: "file-4SDHvQJVEr7v84ymjU4teK", # ch14
    15: "file-KoJ7AxJtqwyuvAz11eBd7z", # ch15
    16: "file-MjoVjqEHcV6nJRBipyFy62", # ch16
    17: "file-14oBfYATQFQab3t2CyNsdZ", # ch17
}

ROUND_CHAPTERS = {
    "1": list(range(1, 6)),     # 1–5
    "2": list(range(6, 11)),    # 6–10
    "3": list(range(11, 16)),   # 11–15
}

# ----- JSON Schema -----
QUIZ_SCHEMA = {
    "name": "QuizScheme",
    "schema": {
        "type": "object",
        "properties": {
            "topic": {"type": "string"},
            "difficulty": {"type": "string", "enum": ["easy", "medium", "hard"]},
            "questions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["id", "question", "type", "options", "answer", "explanation", "sources"],
                    "properties": {
                        "id": {"type": "string"},
                        "question": {"type": "string"},
                        "type": {"type": "string", "enum": ["mcq", "true_false"]},
                        "options": {"type": "array", "items": {"type": "string"}},
                        "answer": {"type": "string"},
                        "explanation": {"type": "string"},
                        "sources": {"type": "array", "items": {"type": "string"}},
                    }
                },
                "minItems": 8,
                "maxItems": 20
            }
        },
        "required": ["topic", "difficulty", "questions"]
    },
    "strict": True
}

# ----- System Prompt -----
SYSTEM_PROMPT = """You are a careful quiz generator for logic (propositional logic and first-order logic with relations/functions).
Use ONLY the provided PDFs (via file attachments).
If a fact is not present in the files, do not invent it.
Always cite sources with file names and (if available) page ranges present in retrieved chunks.
Output must strictly follow the provided JSON schema.
"""

USER_INSTRUCTIONS_TEMPLATE = """\
Generate {n} {difficulty} difficulty Olympiad-style training questions in {mode_desc} from the attached course PDFs.
- Match the style and topics of the PDFs (Chapters: {chapters}).
- For each question:
  - Use `{q_types}` only.
  - Provide concise, unambiguous statements.
  - Include an **answer** and a **short explanation** grounded in the PDFs.
  - Include **sources** (file names + page numbers if present in the chunks).
- Output strictly as JSON that matches this schema:
{schema}
"""



def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn
def init_db():
    """Initialize the database with users + quizzes + attempts tables if not exist."""
    conn = get_db()
    c = conn.cursor()

    # users
    c.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)

    # quizzes
    c.execute("""
    CREATE TABLE IF NOT EXISTS quizzes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        topic TEXT,
        difficulty TEXT,
        num_questions INTEGER,
        round_choice TEXT,
        mode TEXT,
        raw_output TEXT NOT NULL,
        parsed_json TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id)
    )
    """)

    # attempts (each submission by a user for a quiz)
    c.execute("""
    CREATE TABLE IF NOT EXISTS attempts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        quiz_id INTEGER NOT NULL,
        answers_json TEXT NOT NULL,   -- {"q_id":"userAnswer", ...}
        score INTEGER NOT NULL,
        total INTEGER NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id),
        FOREIGN KEY (quiz_id) REFERENCES quizzes(id)
    )
    """)

    conn.commit()
    conn.close()


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form["username"].strip()
        password = request.form["password"].strip()
        if not username or not password:
            flash("All fields required", "danger")
            return redirect(url_for("register"))

        hashed_pw = generate_password_hash(password)
        try:
            db = get_db()
            db.execute("INSERT INTO users (username, password) VALUES (?, ?)", (username, hashed_pw))
            db.commit()
            flash("Registration successful! Please log in.", "success")
            return redirect(url_for("login"))
        except sqlite3.IntegrityError:
            flash("Username already exists", "danger")
            return redirect(url_for("register"))
    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form["username"].strip()
        password = request.form["password"].strip()

        db = get_db()
        user = db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        if user and check_password_hash(user["password"], password):
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            flash("Logged in successfully!", "success")
            return redirect(url_for("index"))
        else:
            flash("Invalid credentials", "danger")
            return redirect(url_for("login"))
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("login"))
# ----- Helpers -----
def _mode_desc_and_qtypes(mode: str):
    if mode == "tf":
        return "True/False (T/F)", "true_false"
    elif mode == "vcu":
        return "Validity Classification (Valid / Contingent / Unsatisfiable)", "mcq"
    else:
        return "a mix of T/F and Validity Classification (V/C/U)", "true_false or mcq"

def build_messages(topic, difficulty, n, chapters, mode):
    mode_desc, q_types = _mode_desc_and_qtypes(mode)
    schema_str = json.dumps(QUIZ_SCHEMA, indent=2)

    user_msg = USER_INSTRUCTIONS_TEMPLATE.format(
        n=n, difficulty=difficulty, mode_desc=mode_desc,
        chapters=chapters, q_types=q_types, schema=schema_str
    )

    vcu_note = ""
    if mode in ("vcu", "both"):
        vcu_note = (
            "\nAdditional rule for V/C/U:\n"
            "- If generating V/C/U items, set `type=\"mcq\"` with options exactly: "
            "[\"Valid\",\"Contingent\",\"Unsatisfiable\"] and the `answer` must be one of these.\n"
        )

    tf_note = ""
    if mode in ("tf", "both"):
        tf_note = (
            "\nAdditional rule for T/F:\n"
            "- If generating T/F items, set `type=\"true_false\"`. Options may be [\"True\",\"False\"]. "
            "The `answer` must be either \"True\" or \"False\".\n"
        )

    topic_line = f"Topic focus: {topic}" if topic else "Topic focus: Logic exercises."
    final_user = topic_line + "\n" + vcu_note + tf_note + "\n" + user_msg

    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": [{"type": "input_text", "text": final_user}]}
    ]

def call_model(messages, file_ids):
    content_block = messages[-1]["content"]
    for fid in file_ids:
        content_block.append({"type": "input_file", "file_id": fid})

    return client.responses.create(
        model="gpt-5",
        input=messages,
    )

def extract_output_text(resp):
    try:
        return resp.output_text
    except Exception:
        return json.dumps(resp.model_dump(), indent=2)
def save_quiz(user_id, topic, difficulty, n, round_choice, mode, raw_output, parsed_obj):
    """Insert a quiz row and return its new id."""
    conn = get_db()
    c = conn.cursor()
    parsed_json = json.dumps(parsed_obj, ensure_ascii=False, indent=2) if parsed_obj else None
    c.execute("""
        INSERT INTO quizzes (user_id, topic, difficulty, num_questions, round_choice, mode, raw_output, parsed_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (user_id, topic, difficulty, n, round_choice, mode, raw_output, parsed_json))
    conn.commit()
    quiz_id = c.lastrowid
    conn.close()
    return quiz_id

# ----- Routes -----
@app.route("/", methods=["GET", "POST"])
def index():
    if "user_id" not in session:
        flash("Please login first", "warning")
        return redirect(url_for("login"))
    defaults = {
        "topic": "Propositional & First-Order Logic",
        "difficulty": "medium",
        "num_questions": 10,
        "round": "1",
        "mode": "both",
    }

    if request.method == "POST":
        topic = request.form.get("topic", "").strip()
        difficulty = request.form.get("difficulty", "medium").strip()
        n = int(request.form.get("num_questions", "10"))
        round_choice = request.form.get("round", "1")
        mode = request.form.get("mode", "both")

        # Map round → chapters → file_ids
        selected_chapters = ROUND_CHAPTERS[round_choice]
        file_ids = [CHAPTER_FILES[ch] for ch in selected_chapters if ch in CHAPTER_FILES]

        messages = build_messages(topic, difficulty, n, f"Chapters {selected_chapters}", mode)

        try:
            resp = call_model(messages, file_ids)
            output_text = extract_output_text(resp)
            print("A",resp  )
            print("B",output_text )
            parsed = None
            error = None
            try:
                parsed = json.loads(output_text)
                print("C",parsed )
            except Exception as e:
                error = f"Model output was not valid JSON. {e}"
            quiz_id = save_quiz(
                user_id=session["user_id"],
                topic=topic,
                difficulty=difficulty,
                n=n,
                round_choice=round_choice,
                mode=mode,
                raw_output=output_text,
                parsed_obj=parsed
            )

            return redirect(url_for("solve_quiz", quiz_id=quiz_id))


        except Exception as e:
            flash(f"Generation failed: {e}", "danger")
            return redirect(url_for("index"))

    return render_template("index.html", defaults=defaults)
from flask import abort, send_file
from io import BytesIO
from flask import abort
import html

def _load_quiz_or_404(quiz_id, user_id):
    conn = get_db()
    row = conn.execute("""
        SELECT * FROM quizzes WHERE id=? AND user_id=?
    """, (quiz_id, user_id)).fetchone()
    conn.close()
    if not row:
        abort(404)

    parsed = None
    if row["parsed_json"]:
        try:
            parsed = json.loads(row["parsed_json"])
        except Exception:
            parsed = None

    # parsed must be a dict with "questions"
    if not parsed or not isinstance(parsed, dict) or "questions" not in parsed:
        # Try to fail gracefully – we only allow solving if parsed exists
        abort(400, "Quiz data not available in structured JSON. Please regenerate.")

    # Normalize each question to have 'id', 'question', 'type', 'options', 'answer', 'explanation'
    questions = parsed.get("questions", [])
    norm = []
    for i, q in enumerate(questions, start=1):
        qid = q.get("id") or str(i)
        qtext = q.get("question") or ""
        qtype = q.get("type") or "mcq"
        opts = q.get("options") or (["True", "False"] if qtype == "true_false" else [])
        ans = q.get("answer") or ""
        expl = q.get("explanation") or ""
        norm.append({
            "id": str(qid),
            "question": qtext,
            "type": qtype,
            "options": opts,
            "answer": ans,
            "explanation": expl
        })
    return row, norm, parsed

def _grade_answers(questions, submitted):
    """Return (score, total, per_item_results) where per_item_results has correctness and includes explanations."""
    results = []
    score = 0
    total = len(questions)
    for q in questions:
        qid = q["id"]
        correct = str(q["answer"]).strip()
        user_ans = str(submitted.get(qid, "")).strip()
        is_correct = (user_ans == correct)
        if is_correct:
            score += 1
        results.append({
            "id": qid,
            "question": q["question"],
            "type": q["type"],
            "options": q["options"],
            "answer": correct,
            "user_answer": user_ans,
            "correct": is_correct,
            "explanation": q.get("explanation", "")
        })
    return score, total, results

def _save_attempt(user_id, quiz_id, answers_dict, score, total):
    conn = get_db()
    c = conn.cursor()
    c.execute("""
        INSERT INTO attempts (user_id, quiz_id, answers_json, score, total)
        VALUES (?, ?, ?, ?, ?)
    """, (user_id, quiz_id, json.dumps(answers_dict, ensure_ascii=False), score, total))
    conn.commit()
    attempt_id = c.lastrowid
    conn.close()
    return attempt_id

@app.route("/quiz/<int:quiz_id>/solve", methods=["GET", "POST"])
def solve_quiz(quiz_id):
    if "user_id" not in session:
        flash("Please login first", "warning")
        return redirect(url_for("login"))

    quiz_row, questions, parsed = _load_quiz_or_404(quiz_id, session["user_id"])

    if request.method == "POST":
        # Collect answers from form
        submitted = {}
        for q in questions:
            field = f"q_{q['id']}"
            submitted[q["id"]] = request.form.get(field, "")

        score, total, results = _grade_answers(questions, submitted)
        attempt_id = _save_attempt(session["user_id"], quiz_id, submitted, score, total)

        # Show feedback page
        return render_template(
            "grade.html",
            quiz_id=quiz_id,
            topic=quiz_row["topic"],
            difficulty=quiz_row["difficulty"],
            n=quiz_row["num_questions"],
            round_choice=quiz_row["round_choice"],
            mode=quiz_row["mode"],
            ts=quiz_row["created_at"],
            score=score,
            total=total,
            results=results
        )

    # GET: show the quiz form
    return render_template(
        "solve.html",
        quiz_id=quiz_id,
        topic=quiz_row["topic"],
        difficulty=quiz_row["difficulty"],
        n=quiz_row["num_questions"],
        round_choice=quiz_row["round_choice"],
        mode=quiz_row["mode"],
        ts=quiz_row["created_at"],
        questions=questions
    )
@app.route("/history")
def history():
    if "user_id" not in session:
        flash("Please login first", "warning")
        return redirect(url_for("login"))

    uid = session["user_id"]
    conn = get_db()
    rows = conn.execute("""
        SELECT
            q.id,
            q.topic,
            q.difficulty,
            q.num_questions,
            q.round_choice,
            q.mode,
            q.created_at,
            COUNT(a.id) AS attempts_count,
            MAX(a.score) AS best_score,
            (
              SELECT a2.score
              FROM attempts a2
              WHERE a2.quiz_id = q.id AND a2.user_id = ?
              ORDER BY a2.created_at DESC
              LIMIT 1
            ) AS last_score,
            (
              SELECT a3.created_at
              FROM attempts a3
              WHERE a3.quiz_id = q.id AND a3.user_id = ?
              ORDER BY a3.created_at DESC
              LIMIT 1
            ) AS last_taken
        FROM quizzes q
        LEFT JOIN attempts a ON a.quiz_id = q.id AND a.user_id = ?
        WHERE q.user_id = ?
        GROUP BY q.id
        ORDER BY q.created_at DESC
        LIMIT 200
    """, (uid, uid, uid, uid)).fetchall()
    conn.close()

    return render_template("history.html", quizzes=rows)

@app.route("/quiz/<int:quiz_id>/attempts")
def quiz_attempts(quiz_id):
    if "user_id" not in session:
        flash("Please login first", "warning")
        return redirect(url_for("login"))

    # Ensure quiz exists and belongs to user
    conn = get_db()
    quiz = conn.execute("""
        SELECT id, topic, difficulty, num_questions, round_choice, mode, created_at
        FROM quizzes WHERE id=? AND user_id=?
    """, (quiz_id, session["user_id"])).fetchone()
    if not quiz:
        conn.close()
        abort(404)

    attempts = conn.execute("""
        SELECT id, score, total, created_at
        FROM attempts
        WHERE user_id=? AND quiz_id=?
        ORDER BY id DESC
    """, (session["user_id"], quiz_id)).fetchall()
    conn.close()

    return render_template("attempts.html", quiz=quiz, attempts=attempts)

@app.route("/attempt/<int:attempt_id>")
def view_attempt(attempt_id):
    if "user_id" not in session:
        flash("Please login first", "warning")
        return redirect(url_for("login"))

    conn = get_db()
    row = conn.execute("""
        SELECT a.id, a.quiz_id, a.answers_json, a.score, a.total, a.created_at,
               q.topic, q.difficulty, q.num_questions, q.round_choice, q.mode, q.parsed_json
        FROM attempts a
        JOIN quizzes q ON q.id = a.quiz_id
        WHERE a.id=? AND a.user_id=?
    """, (attempt_id, session["user_id"])).fetchone()
    conn.close()
    if not row:
        abort(404)

    # Load quiz content
    parsed = None
    if row["parsed_json"]:
        try:
            parsed = json.loads(row["parsed_json"])
        except Exception:
            parsed = None
    if not parsed or "questions" not in parsed:
        abort(400, "Quiz data not available.")

    # Normalize
    questions = []
    for i, q in enumerate(parsed["questions"], start=1):
        questions.append({
            "id": str(q.get("id") or i),
            "question": q.get("question", ""),
            "type": q.get("type", "mcq"),
            "options": q.get("options") or (["True","False"] if q.get("type") == "true_false" else []),
            "answer": q.get("answer", ""),
            "explanation": q.get("explanation", "")
        })

    # User answers
    try:
        user_answers = json.loads(row["answers_json"])
    except Exception:
        user_answers = {}

    # Build result items
    results = []
    for q in questions:
        ua = str(user_answers.get(q["id"], ""))
        correct = str(q["answer"])
        results.append({
            "id": q["id"],
            "question": q["question"],
            "user_answer": ua,
            "answer": correct,
            "correct": (ua == correct),
            "explanation": q["explanation"]
        })

    return render_template(
        "attempt.html",
        attempt=row,
        results=results
    )

@app.route("/quiz/<int:quiz_id>")
def view_quiz(quiz_id):
    if "user_id" not in session:
        flash("Please login first", "warning")
        return redirect(url_for("login"))

    conn = get_db()
    row = conn.execute("""
        SELECT * FROM quizzes WHERE id=? AND user_id=?
    """, (quiz_id, session["user_id"])).fetchone()
    conn.close()
    if not row:
        abort(404)

    parsed = None
    if row["parsed_json"]:
        try:
            parsed = json.loads(row["parsed_json"])
        except Exception:
            parsed = None

    return render_template(
        "result.html",
        raw=row["raw_output"],
        parsed=parsed,
        topic=row["topic"],
        difficulty=row["difficulty"],
        n=row["num_questions"],
        round_choice=row["round_choice"],
        mode=row["mode"],
        ts=row["created_at"],
        used_files=None,
        error=None,
        quiz_id=row["id"],
    )

@app.route("/quiz/<int:quiz_id>/download.json")
def download_quiz_json(quiz_id):
    if "user_id" not in session:
        flash("Please login first", "warning")
        return redirect(url_for("login"))

    conn = get_db()
    row = conn.execute("""
        SELECT parsed_json, raw_output
        FROM quizzes WHERE id=? AND user_id=?
    """, (quiz_id, session["user_id"])).fetchone()
    conn.close()
    if not row:
        abort(404)

    # Prefer parsed JSON, fall back to raw output
    payload = row["parsed_json"] if row["parsed_json"] else row["raw_output"]
    if not payload:
        payload = "{}"

    return send_file(
        BytesIO(payload.encode("utf-8")),
        mimetype="application/json",
        as_attachment=True,
        download_name=f"quiz_{quiz_id}.json"
    )

# ----- Main -----
if __name__ == "__main__":
    init_db()
    app.run(debug=True, port=5000)
