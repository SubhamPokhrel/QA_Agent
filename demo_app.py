"""
Demo Flask app with intentional bugs for QA agent to find.
Bugs planted:
  - No rate limiting on login
  - Password reset link broken (404)
  - Error messages reveal if email exists (security)
  - No CSRF protection
  - Session not invalidated on logout
  - SQL injection in search
"""

from flask import Flask, request, jsonify, session, redirect, url_for
import sqlite3
import hashlib
import os

app = Flask(__name__)
app.secret_key = "super-secret-key-123"  # Bug: hardcoded weak secret

DB_PATH = "demo.db"

def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            email TEXT UNIQUE,
            password TEXT,
            name TEXT
        )
    """)
    # Add demo user
    c.execute("INSERT OR IGNORE INTO users VALUES (1, 'demo@test.com', ?, 'Demo User')",
              (hashlib.md5(b"password123").hexdigest(),))  # Bug: MD5 password hashing
    conn.commit()
    conn.close()


@app.route("/")
def index():
    return """
    <!DOCTYPE html>
    <html>
    <head>
        <title>Demo App - Login</title>
        <style>
            body { font-family: Arial; max-width: 400px; margin: 100px auto; padding: 20px; }
            input { width: 100%; padding: 8px; margin: 8px 0; box-sizing: border-box; }
            button { width: 100%; padding: 10px; background: #007bff; color: white; border: none; cursor: pointer; }
            .error { color: red; }
            .links { margin-top: 15px; }
        </style>
    </head>
    <body>
        <h2>Login</h2>
        <form action="/login" method="POST" id="loginForm">
            <input type="email" name="email" placeholder="Email" required>
            <input type="password" name="password" placeholder="Password" required>
            <button type="submit">Login</button>
        </form>
        <div class="links">
            <a href="/forgot-password">Forgot Password?</a> |
            <a href="/register">Register</a>
        </div>
    </body>
    </html>
    """


@app.route("/login", methods=["POST"])
def login():
    email = request.form.get("email", "")
    password = request.form.get("password", "")

    if not email or not password:
        return jsonify({"error": "Email and password required"}), 400

    # Bug: SQL injection vulnerability
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    query = f"SELECT * FROM users WHERE email = '{email}'"  # SQLi bug
    c.execute(query)
    user = c.fetchone()
    conn.close()

    if not user:
        # Bug: reveals if email exists (should say "invalid credentials")
        return jsonify({"error": f"No account found for {email}"}), 401

    hashed = hashlib.md5(password.encode()).hexdigest()
    if user[2] != hashed:
        return jsonify({"error": "Wrong password"}), 401

    session["user_id"] = user[0]
    session["email"] = user[1]
    return jsonify({"success": True, "redirect": "/dashboard"})


@app.route("/dashboard")
def dashboard():
    if "user_id" not in session:
        return redirect("/")
    return f"""
    <h1>Welcome, {session.get('email')}!</h1>
    <a href="/logout">Logout</a>
    <a href="/search">Search</a>
    """


@app.route("/logout")
def logout():
    # Bug: session not properly cleared
    session.pop("user_id", None)
    # Bug: doesn't invalidate server-side session
    return redirect("/")


@app.route("/forgot-password")
def forgot_password():
    # Bug: This page doesn't exist - returns 404
    return "TODO: implement password reset", 404


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "GET":
        return """
        <form action="/register" method="POST">
            <input name="email" placeholder="Email" required>
            <input type="password" name="password" placeholder="Password" required>
            <button>Register</button>
        </form>
        """
    # Bug: No input validation, no password strength check
    email = request.form.get("email", "")
    password = request.form.get("password", "")
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    try:
        c.execute("INSERT INTO users (email, password, name) VALUES (?, ?, ?)",
                  (email, hashlib.md5(password.encode()).hexdigest(), "New User"))
        conn.commit()
        return jsonify({"success": True})
    except sqlite3.IntegrityError:
        return jsonify({"error": "Email already registered"}), 409
    finally:
        conn.close()


@app.route("/search")
def search():
    # Bug: SQL injection in search
    q = request.args.get("q", "")
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute(f"SELECT name, email FROM users WHERE name LIKE '%{q}%'")  # SQLi
    results = c.fetchall()
    conn.close()
    return jsonify({"results": results})


if __name__ == "__main__":
    init_db()
    print("🚀 Demo app running on http://localhost:5000")
    print("🐛 This app has intentional bugs for QA agent to find!")
    app.run(debug=True, port=5000)
