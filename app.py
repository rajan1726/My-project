from datetime import datetime
from functools import wraps
from flask import Flask, render_template, redirect, url_for, jsonify, request, session, flash
from werkzeug.security import generate_password_hash, check_password_hash
import sqlite3
import json
import random
import os
import time
import requests
import html

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "quickquiz-dev-key")

DB_PATH = "quiz.db"
CACHE_DIR = "cache"
CACHE_EXPIRY = 3600
DIFFICULTIES = {"easy", "medium", "hard"}

if not os.path.exists(CACHE_DIR):
    os.makedirs(CACHE_DIR)

CATEGORIES = {
    "general": {"api_id": 9, "name": "General Knowledge", "desc": "Test your general knowledge!"},
    "science": {"api_id": 17, "name": "Science & Nature", "desc": "Explore the wonders of science."},
    "computers": {"api_id": 18, "name": "Computers", "desc": "Everything from hardware to software."},
    "geography": {"api_id": 22, "name": "Geography", "desc": "Questions about the world."},
    "history": {"api_id": 23, "name": "History", "desc": "Test your historical knowledge."},
}


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    cur = conn.cursor()

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL
        )
        """
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS scores (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            category TEXT NOT NULL,
            score INTEGER NOT NULL,
            total_questions INTEGER NOT NULL DEFAULT 10,
            difficulty TEXT NOT NULL DEFAULT 'easy',
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
        """
    )

    # Lightweight migration for existing databases.
    cur.execute("PRAGMA table_info(scores)")
    existing_columns = {row[1] for row in cur.fetchall()}

    if "difficulty" not in existing_columns:
        cur.execute("ALTER TABLE scores ADD COLUMN difficulty TEXT NOT NULL DEFAULT 'easy'")
    if "created_at" not in existing_columns:
        cur.execute("ALTER TABLE scores ADD COLUMN created_at TEXT")
        cur.execute("UPDATE scores SET created_at = ? WHERE created_at IS NULL", (datetime.utcnow().isoformat(),))
    if "total_questions" not in existing_columns:
        cur.execute("ALTER TABLE scores ADD COLUMN total_questions INTEGER NOT NULL DEFAULT 10")

    conn.commit()
    conn.close()


def login_required(route_fn):
    @wraps(route_fn)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            flash("Please login first.")
            return redirect(url_for("login"))
        return route_fn(*args, **kwargs)

    return wrapper


def admin_required(route_fn):
    @wraps(route_fn)
    def wrapper(*args, **kwargs):
        if session.get("username") != "admin":
            flash("Admin access only.")
            return redirect(url_for("home"))
        return route_fn(*args, **kwargs)

    return wrapper


@app.context_processor
def inject_user_context():
    username = session.get("username")
    return {"current_user": username, "is_admin": username == "admin"}


def clean_html(text):
    return html.unescape(text)


def fetch_from_api(category_slug, difficulty):
    cat_data = CATEGORIES.get(category_slug)
    if not cat_data:
        return []

    api_id = cat_data["api_id"]
    url = f"https://opentdb.com/api.php?amount=10&category={api_id}&difficulty={difficulty}&type=multiple"

    try:
        response = requests.get(url, timeout=8)
        data = response.json()

        if data.get("response_code") != 0:
            return []

        questions = []
        for item in data["results"]:
            q_text = clean_html(item["question"])
            correct_ans = clean_html(item["correct_answer"])
            options = [clean_html(opt) for opt in item["incorrect_answers"]]
            options.append(correct_ans)
            random.shuffle(options)

            questions.append({"question": q_text, "options": options, "answer": correct_ans})

        cache_data = {"timestamp": time.time(), "questions": questions}
        cache_file = os.path.join(CACHE_DIR, f"{category_slug}_{difficulty}.json")
        with open(cache_file, "w", encoding="utf-8") as file:
            json.dump(cache_data, file)

        return questions
    except Exception as exc:
        print(f"Error fetching API: {exc}")
        return []


def get_quiz_data(category_slug, difficulty):
    cache_file = os.path.join(CACHE_DIR, f"{category_slug}_{difficulty}.json")

    if os.path.exists(cache_file):
        try:
            with open(cache_file, "r", encoding="utf-8") as file:
                cache_data = json.load(file)

            if time.time() - cache_data.get("timestamp", 0) < CACHE_EXPIRY:
                return cache_data.get("questions", [])
        except Exception:
            pass

    return fetch_from_api(category_slug, difficulty)


@app.route("/")
def home():
    return render_template("home.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        if not username or not password:
            flash("Username and password are required.")
            return redirect(url_for("register"))

        conn = get_db()
        try:
            conn.execute(
                "INSERT INTO users (username, password) VALUES (?, ?)",
                (username, generate_password_hash(password)),
            )
            conn.commit()
            flash("Registration successful. Please login.")
            return redirect(url_for("login"))
        except sqlite3.IntegrityError:
            flash("Username already exists.")
            return redirect(url_for("register"))
        finally:
            conn.close()

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        conn = get_db()
        user = conn.execute("SELECT id, username, password FROM users WHERE username = ?", (username,)).fetchone()
        conn.close()

        if user and check_password_hash(user["password"], password):
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            flash("Welcome back.")
            return redirect(url_for("categories"))

        flash("Invalid username or password.")
        return redirect(url_for("login"))

    return render_template("login.html")


@app.route("/logout")
@login_required
def logout():
    session.clear()
    flash("You have been logged out.")
    return redirect(url_for("home"))


@app.route("/categories")
@login_required
def categories():
    difficulty = request.args.get("difficulty", "easy").lower()
    if difficulty not in DIFFICULTIES:
        difficulty = "easy"

    cats = []
    for slug, info in CATEGORIES.items():
        cats.append({"id": slug, "name": info["name"], "description": info["desc"], "count": 10})

    return render_template("categories.html", categories=cats, difficulty=difficulty)


@app.route("/quiz/<category>")
@login_required
def quiz(category):
    if category not in CATEGORIES:
        return redirect(url_for("categories"))

    difficulty = request.args.get("difficulty", "easy").lower()
    if difficulty not in DIFFICULTIES:
        difficulty = "easy"

    category_name = CATEGORIES[category]["name"]
    return render_template(
        "quiz.html",
        category_id=category,
        category_name=category_name,
        difficulty=difficulty,
    )


@app.route("/api/quiz/<category>")
@login_required
def api_quiz(category):
    if category not in CATEGORIES:
        return jsonify({"success": False, "message": "Category not found."}), 404

    difficulty = request.args.get("difficulty", "easy").lower()
    if difficulty not in DIFFICULTIES:
        difficulty = "easy"

    questions = get_quiz_data(category, difficulty)
    if questions:
        questions_copy = [dict(item) for item in questions]
        random.shuffle(questions_copy)
        for question in questions_copy:
            random.shuffle(question["options"])
        return jsonify({"success": True, "questions": questions_copy})

    return jsonify({"success": False, "message": "Failed to fetch quiz data."}), 500


@app.route("/api/score", methods=["POST"])
@login_required
def save_score():
    payload = request.get_json(silent=True) or {}
    category = payload.get("category", "")
    difficulty = str(payload.get("difficulty", "easy")).lower()

    try:
        score = int(payload.get("score", 0))
        total = int(payload.get("total", 10))
    except (ValueError, TypeError):
        return jsonify({"success": False, "message": "Invalid score payload."}), 400

    if category not in CATEGORIES:
        return jsonify({"success": False, "message": "Invalid category."}), 400
    if difficulty not in DIFFICULTIES:
        difficulty = "easy"

    score = max(0, min(score, total))
    created_at = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")

    conn = get_db()
    conn.execute(
        """
        INSERT INTO scores (user_id, category, score, total_questions, difficulty, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (session["user_id"], category, score, total, difficulty, created_at),
    )
    conn.commit()
    conn.close()

    return jsonify({"success": True})


@app.route("/leaderboard")
@login_required
def leaderboard():
    conn = get_db()
    users_summary = conn.execute(
        """
        SELECT
            u.username,
            COUNT(s.id) AS attempts,
            ROUND(AVG(COALESCE(s.score, 0)), 2) AS avg_score,
            MAX(COALESCE(s.score, 0)) AS best_score
        FROM users u
        LEFT JOIN scores s ON u.id = s.user_id
        GROUP BY u.id
        ORDER BY best_score DESC, avg_score DESC, attempts DESC, u.username ASC
        """
    ).fetchall()

    recent_scores = conn.execute(
        """
        SELECT
            u.username,
            s.category,
            s.score,
            s.total_questions,
            s.difficulty,
            s.created_at
        FROM scores s
        JOIN users u ON u.id = s.user_id
        ORDER BY s.id DESC
        LIMIT 50
        """
    ).fetchall()
    conn.close()

    return render_template("leaderboard.html", users_summary=users_summary, recent_scores=recent_scores)


@app.route("/profile")
@login_required
def profile():
    conn = get_db()

    stats = conn.execute(
        """
        SELECT
            COUNT(*) AS total_attempts,
            ROUND(AVG(score), 2) AS avg_score,
            MAX(score) AS best_score
        FROM scores
        WHERE user_id = ?
        """,
        (session["user_id"],),
    ).fetchone()

    attempts = conn.execute(
        """
        SELECT category, score, total_questions, difficulty, created_at
        FROM scores
        WHERE user_id = ?
        ORDER BY id DESC
        LIMIT 30
        """,
        (session["user_id"],),
    ).fetchall()

    conn.close()

    return render_template("profile.html", stats=stats, attempts=attempts)


@app.route("/admin")
@login_required
@admin_required
def admin_panel():
    conn = get_db()
    users = conn.execute("SELECT id, username FROM users ORDER BY id ASC").fetchall()
    scores = conn.execute(
        """
        SELECT
            u.username,
            s.category,
            s.score,
            s.total_questions,
            s.difficulty,
            s.created_at
        FROM scores s
        JOIN users u ON u.id = s.user_id
        ORDER BY s.id DESC
        """
    ).fetchall()
    conn.close()

    return render_template("admin.html", users=users, scores=scores)


@app.route("/random")
@login_required
def random_quiz():
    category = random.choice(list(CATEGORIES.keys()))
    difficulty = random.choice(list(DIFFICULTIES))
    return redirect(url_for("quiz", category=category, difficulty=difficulty))


init_db()


if __name__ == "__main__":
    app.run(debug=True, port=5000)
