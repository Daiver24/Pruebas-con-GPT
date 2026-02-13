import csv
import io
import os
import sqlite3
from datetime import datetime
from functools import wraps

from flask import (
    Flask,
    flash,
    g,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE = os.path.join(BASE_DIR, "database.db")

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-change-me")


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DATABASE)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_error):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    schema = """
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('admin', 'student'))
    );

    CREATE TABLE IF NOT EXISTS exams (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        description TEXT,
        duration_minutes INTEGER NOT NULL,
        published INTEGER NOT NULL DEFAULT 0,
        created_by INTEGER NOT NULL,
        created_at TEXT NOT NULL,
        FOREIGN KEY(created_by) REFERENCES users(id)
    );

    CREATE TABLE IF NOT EXISTS questions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        exam_id INTEGER NOT NULL,
        text TEXT NOT NULL,
        option_a TEXT NOT NULL,
        option_b TEXT NOT NULL,
        option_c TEXT NOT NULL,
        option_d TEXT NOT NULL,
        correct_option TEXT NOT NULL CHECK(correct_option IN ('A', 'B', 'C', 'D')),
        image_url TEXT,
        points INTEGER NOT NULL DEFAULT 1,
        FOREIGN KEY(exam_id) REFERENCES exams(id)
    );

    CREATE TABLE IF NOT EXISTS submissions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        exam_id INTEGER NOT NULL,
        student_id INTEGER NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('in_progress', 'submitted', 'cancelled')),
        score REAL DEFAULT 0,
        max_score REAL DEFAULT 0,
        started_at TEXT NOT NULL,
        submitted_at TEXT,
        cancel_reason TEXT,
        FOREIGN KEY(exam_id) REFERENCES exams(id),
        FOREIGN KEY(student_id) REFERENCES users(id)
    );

    CREATE TABLE IF NOT EXISTS answers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        submission_id INTEGER NOT NULL,
        question_id INTEGER NOT NULL,
        selected_option TEXT CHECK(selected_option IN ('A', 'B', 'C', 'D')),
        is_correct INTEGER NOT NULL,
        FOREIGN KEY(submission_id) REFERENCES submissions(id),
        FOREIGN KEY(question_id) REFERENCES questions(id)
    );
    """

    db = get_db()
    db.executescript(schema)
    db.commit()


@app.before_request
def ensure_db():
    init_db()


def login_required(role=None):
    def decorator(f):
        @wraps(f)
        def wrapped(*args, **kwargs):
            if "user_id" not in session:
                flash("Debes iniciar sesión.", "error")
                return redirect(url_for("login"))
            if role and session.get("role") != role:
                flash("No tienes permisos para acceder a esta sección.", "error")
                return redirect(url_for("index"))
            return f(*args, **kwargs)

        return wrapped

    return decorator


def generate_ai_questions(topic, count):
    generated = []
    for i in range(1, count + 1):
        generated.append(
            {
                "text": f"[{topic}] Pregunta generada por IA #{i}",
                "option_a": "Opción A",
                "option_b": "Opción B",
                "option_c": "Opción C",
                "option_d": "Opción D",
                "correct_option": "A",
                "image_url": "",
                "points": 1,
            }
        )
    return generated


@app.route("/")
def index():
    if "user_id" in session:
        if session.get("role") == "admin":
            return redirect(url_for("admin_dashboard"))
        return redirect(url_for("student_dashboard"))
    return redirect(url_for("login"))


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form["name"].strip()
        email = request.form["email"].strip().lower()
        password = request.form["password"]
        role = request.form["role"]

        if role not in {"admin", "student"}:
            flash("Rol inválido.", "error")
            return redirect(url_for("register"))

        db = get_db()
        try:
            db.execute(
                "INSERT INTO users(name, email, password_hash, role) VALUES(?, ?, ?, ?)",
                (name, email, generate_password_hash(password), role),
            )
            db.commit()
            flash("Registro exitoso. Ya puedes iniciar sesión.", "success")
            return redirect(url_for("login"))
        except sqlite3.IntegrityError:
            flash("Este correo ya está registrado.", "error")

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form["email"].strip().lower()
        password = request.form["password"]

        db = get_db()
        user = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()

        if user and check_password_hash(user["password_hash"], password):
            session.clear()
            session["user_id"] = user["id"]
            session["role"] = user["role"]
            session["name"] = user["name"]
            flash("Bienvenido.", "success")
            return redirect(url_for("index"))

        flash("Credenciales inválidas.", "error")

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("Sesión cerrada.", "success")
    return redirect(url_for("login"))


@app.route("/admin")
@login_required(role="admin")
def admin_dashboard():
    db = get_db()
    exams = db.execute(
        """
        SELECT e.*, COUNT(q.id) AS question_count
        FROM exams e
        LEFT JOIN questions q ON q.exam_id = e.id
        GROUP BY e.id
        ORDER BY e.created_at DESC
        """
    ).fetchall()
    submissions = db.execute(
        """
        SELECT s.*, e.title, u.name AS student_name
        FROM submissions s
        JOIN exams e ON e.id = s.exam_id
        JOIN users u ON u.id = s.student_id
        ORDER BY s.started_at DESC
        """
    ).fetchall()
    return render_template("admin_dashboard.html", exams=exams, submissions=submissions)


@app.route("/admin/exams/new", methods=["GET", "POST"])
@login_required(role="admin")
def create_exam():
    if request.method == "POST":
        title = request.form["title"].strip()
        description = request.form.get("description", "").strip()
        duration = int(request.form.get("duration_minutes", 30))
        builder_mode = request.form.get("builder_mode", "manual")

        db = get_db()
        cursor = db.execute(
            "INSERT INTO exams(title, description, duration_minutes, created_by, created_at) VALUES(?, ?, ?, ?, ?)",
            (title, description, duration, session["user_id"], datetime.utcnow().isoformat()),
        )
        exam_id = cursor.lastrowid

        questions = []
        if builder_mode == "ai":
            topic = request.form.get("ai_topic", "General")
            count = int(request.form.get("ai_count", 5))
            questions = generate_ai_questions(topic, count)
        else:
            raw_lines = request.form.get("manual_questions", "").splitlines()
            for line in raw_lines:
                parts = [p.strip() for p in line.split("|")]
                if len(parts) == 8:
                    questions.append(
                        {
                            "text": parts[0],
                            "option_a": parts[1],
                            "option_b": parts[2],
                            "option_c": parts[3],
                            "option_d": parts[4],
                            "correct_option": parts[5].upper(),
                            "image_url": parts[6],
                            "points": int(parts[7]),
                        }
                    )

        for q in questions:
            db.execute(
                """
                INSERT INTO questions(exam_id, text, option_a, option_b, option_c, option_d, correct_option, image_url, points)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    exam_id,
                    q["text"],
                    q["option_a"],
                    q["option_b"],
                    q["option_c"],
                    q["option_d"],
                    q["correct_option"],
                    q["image_url"],
                    q["points"],
                ),
            )

        db.commit()
        flash("Examen creado correctamente.", "success")
        return redirect(url_for("admin_dashboard"))

    return render_template("create_exam.html")


@app.route("/admin/exams/<int:exam_id>/edit", methods=["GET", "POST"])
@login_required(role="admin")
def edit_exam(exam_id):
    db = get_db()
    exam = db.execute("SELECT * FROM exams WHERE id = ?", (exam_id,)).fetchone()
    if not exam:
        flash("Examen no encontrado.", "error")
        return redirect(url_for("admin_dashboard"))

    if request.method == "POST":
        db.execute(
            "UPDATE exams SET title = ?, description = ?, duration_minutes = ? WHERE id = ?",
            (
                request.form["title"].strip(),
                request.form.get("description", "").strip(),
                int(request.form.get("duration_minutes", 30)),
                exam_id,
            ),
        )
        db.commit()
        flash("Examen actualizado.", "success")
        return redirect(url_for("admin_dashboard"))

    return render_template("edit_exam.html", exam=exam)


@app.route("/admin/exams/<int:exam_id>/publish")
@login_required(role="admin")
def publish_exam(exam_id):
    db = get_db()
    exam = db.execute("SELECT published FROM exams WHERE id = ?", (exam_id,)).fetchone()
    if exam:
        db.execute("UPDATE exams SET published = ? WHERE id = ?", (0 if exam["published"] else 1, exam_id))
        db.commit()
        flash("Estado de publicación actualizado.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/export")
@login_required(role="admin")
def export_grades():
    db = get_db()
    rows = db.execute(
        """
        SELECT e.title, u.name, u.email, s.status, s.score, s.max_score, s.started_at, s.submitted_at
        FROM submissions s
        JOIN exams e ON e.id = s.exam_id
        JOIN users u ON u.id = s.student_id
        ORDER BY e.title, u.name
        """
    ).fetchall()

    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(["Examen", "Estudiante", "Correo", "Estado", "Puntaje", "Puntaje Máximo", "Inicio", "Entrega"])
    for row in rows:
        writer.writerow(row)

    mem = io.BytesIO(stream.getvalue().encode("utf-8"))
    mem.seek(0)
    return send_file(mem, mimetype="text/csv", as_attachment=True, download_name="notas.csv")


@app.route("/student")
@login_required(role="student")
def student_dashboard():
    db = get_db()
    exams = db.execute(
        """
        SELECT e.*, (
            SELECT status FROM submissions s
            WHERE s.exam_id = e.id AND s.student_id = ?
            ORDER BY s.id DESC LIMIT 1
        ) as my_status
        FROM exams e
        WHERE e.published = 1
        ORDER BY e.created_at DESC
        """,
        (session["user_id"],),
    ).fetchall()
    return render_template("student_dashboard.html", exams=exams)


@app.route("/exams/<int:exam_id>/start")
@login_required(role="student")
def start_exam(exam_id):
    db = get_db()
    exam = db.execute("SELECT * FROM exams WHERE id = ? AND published = 1", (exam_id,)).fetchone()
    if not exam:
        flash("Examen no disponible.", "error")
        return redirect(url_for("student_dashboard"))

    existing = db.execute(
        "SELECT * FROM submissions WHERE exam_id = ? AND student_id = ? ORDER BY id DESC LIMIT 1",
        (exam_id, session["user_id"]),
    ).fetchone()

    if existing and existing["status"] == "submitted":
        flash("Ya entregaste este examen.", "error")
        return redirect(url_for("student_dashboard"))

    if existing and existing["status"] == "in_progress":
        submission_id = existing["id"]
    else:
        cursor = db.execute(
            "INSERT INTO submissions(exam_id, student_id, status, started_at) VALUES(?, ?, 'in_progress', ?)",
            (exam_id, session["user_id"], datetime.utcnow().isoformat()),
        )
        db.commit()
        submission_id = cursor.lastrowid

    return redirect(url_for("take_exam", exam_id=exam_id, submission_id=submission_id))


@app.route("/exams/<int:exam_id>/take/<int:submission_id>")
@login_required(role="student")
def take_exam(exam_id, submission_id):
    db = get_db()
    exam = db.execute("SELECT * FROM exams WHERE id = ?", (exam_id,)).fetchone()
    questions = db.execute("SELECT * FROM questions WHERE exam_id = ?", (exam_id,)).fetchall()
    submission = db.execute(
        "SELECT * FROM submissions WHERE id = ? AND student_id = ?",
        (submission_id, session["user_id"]),
    ).fetchone()
    if not submission or submission["status"] != "in_progress":
        flash("Intento no válido.", "error")
        return redirect(url_for("student_dashboard"))

    return render_template("take_exam.html", exam=exam, questions=questions, submission=submission)


@app.post("/exams/<int:exam_id>/cancel/<int:submission_id>")
@login_required(role="student")
def cancel_exam(exam_id, submission_id):
    db = get_db()
    submission = db.execute(
        "SELECT * FROM submissions WHERE id = ? AND exam_id = ? AND student_id = ?",
        (submission_id, exam_id, session["user_id"]),
    ).fetchone()
    if submission and submission["status"] == "in_progress":
        reason = request.form.get("reason", "Abandono de pantalla detectado")
        db.execute(
            "UPDATE submissions SET status = 'cancelled', submitted_at = ?, cancel_reason = ? WHERE id = ?",
            (datetime.utcnow().isoformat(), reason, submission_id),
        )
        db.commit()
    return ("", 204)


@app.post("/exams/<int:exam_id>/submit/<int:submission_id>")
@login_required(role="student")
def submit_exam(exam_id, submission_id):
    db = get_db()
    submission = db.execute(
        "SELECT * FROM submissions WHERE id = ? AND exam_id = ? AND student_id = ?",
        (submission_id, exam_id, session["user_id"]),
    ).fetchone()
    if not submission or submission["status"] != "in_progress":
        flash("No puedes entregar este examen.", "error")
        return redirect(url_for("student_dashboard"))

    questions = db.execute("SELECT * FROM questions WHERE exam_id = ?", (exam_id,)).fetchall()
    score = 0
    max_score = 0

    db.execute("DELETE FROM answers WHERE submission_id = ?", (submission_id,))
    for question in questions:
        selected = request.form.get(f"q_{question['id']}")
        is_correct = int(selected == question["correct_option"])
        points = question["points"]
        max_score += points
        if is_correct:
            score += points
        db.execute(
            "INSERT INTO answers(submission_id, question_id, selected_option, is_correct) VALUES(?, ?, ?, ?)",
            (submission_id, question["id"], selected, is_correct),
        )

    db.execute(
        "UPDATE submissions SET status = 'submitted', score = ?, max_score = ?, submitted_at = ? WHERE id = ?",
        (score, max_score, datetime.utcnow().isoformat(), submission_id),
    )
    db.commit()

    flash(f"Examen entregado inmediatamente. Puntaje: {score}/{max_score}", "success")
    return redirect(url_for("student_dashboard"))


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)
