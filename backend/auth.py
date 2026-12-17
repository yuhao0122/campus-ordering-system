"""Account registration, sign-in and request protection for the local demo."""
import re
import secrets
import sqlite3
import time
from collections import deque
from threading import Lock

from flask import abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from backend.models import get_db


def create_account(username, password, role, name, student_number=""):
    if role == "student":
        username = student_number
        name = student_number
    if role == "merchant" and not re.fullmatch(r"[A-Za-z0-9_.-]{3,32}", username):
        raise ValueError("帳號請使用 3–32 個英文字母、數字或 . _ -")
    if not 12 <= len(password) <= 128 or not password.strip():
        raise ValueError("密碼請使用 12–128 個字元，不能全為空白。")
    if role not in ("student", "merchant") or not 1 <= len(name) <= 60:
        raise ValueError("請選擇身分並填寫姓名或店名（最多 60 字）。")
    student = role == "student"
    if student and not re.fullmatch(r"[A-Za-z0-9-]{1,32}", student_number):
        raise ValueError("請填寫學號（最多 32 個英數字或連字號）。")

    digest = generate_password_hash(password)
    db = get_db()
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            shop = None
            if not student:
                shop = db.execute("INSERT INTO merchants(name) VALUES (?)", (name,)).lastrowid
            db.execute(
                "INSERT INTO users(username,password_hash,role,display_name,student_number,merchant_id,owner_token) "
                "VALUES(?,?,?,?,?,?,?)",
                (username, digest, role, name, student_number if student else None, shop,
                 secrets.token_hex(32) if student else None),
            )
    except sqlite3.IntegrityError as exc:
        raise ValueError("帳號、學號或商家名稱已被使用。") from exc


def install_auth(app):
    attempts = {}
    lock = Lock()

    def limited(ip):
        now = time.monotonic()
        with lock:
            for address in list(attempts):
                if attempts[address][-1] <= now - 60:
                    del attempts[address]
            window = attempts.setdefault(ip, deque())
            while window and window[0] <= now - 60:
                window.popleft()
            if len(window) >= 10:
                return True
            window.append(now)
            return False

    @app.context_processor
    def csrf_context():
        return {"csrf_token": session.setdefault("_csrf", secrets.token_hex(32))}

    @app.before_request
    def authenticate():
        if request.method == "POST" and app.config.get("CSRF_ENABLED", True):
            token = request.form.get("csrf_token", "")
            if not token.isascii() or not token or not secrets.compare_digest(token, session.get("_csrf", "")):
                abort(400, "表單已過期，請重新整理頁面。")
        if request.endpoint in (None, "static", "health"):
            return
        uid = session.get("user_id")
        g.user = get_db().execute(
            "SELECT id,role,merchant_id,owner_token,display_name FROM users WHERE id=?", (uid,)
        ).fetchone() if uid else None
        if request.endpoint == "order_updates":
            if not g.user:
                abort(401)
            return
        if g.user:
            for key, field in (("role", "role"), ("merchant_id", "merchant_id"), ("cart_token", "owner_token")):
                if session.get(key) != g.user[field]:
                    session[key] = g.user[field]
        else:
            if uid or "role" in session:
                session.clear()
            if request.endpoint not in ("login", "register"):
                flash("請先登入。", "warning")
                return redirect(url_for("login"))

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if g.user:
            return redirect(url_for("index"))
        if request.method == "POST":
            form = request.form
            try:
                if form.get("password") != form.get("confirm_password"):
                    raise ValueError("兩次密碼不一致。")
                create_account(form.get("username", "").strip(), form.get("password", ""),
                               form.get("role"), form.get("display_name", "").strip(),
                               form.get("student_number", "").strip())
            except ValueError as exc:
                flash(str(exc), "danger")
            else:
                flash("註冊成功，請登入。", "success")
                return redirect(url_for("login"))
        return render_template("register.html")

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if g.user:
            return redirect(url_for("index"))
        if request.method == "POST":
            if limited(request.remote_addr):
                flash("嘗試次數過多，請一分鐘後再試。", "warning")
                return render_template("login.html"), 429
            identifier = request.form.get("username", "").strip()
            user = get_db().execute("SELECT * FROM users WHERE (role=\'student\' AND student_number=?) OR (role=\'merchant\' AND username=?)",
                                    (identifier, identifier)).fetchone()
            password = request.form.get("password", "")
            if user and len(password) <= 128 and check_password_hash(user["password_hash"], password):
                with lock:
                    attempts.pop(request.remote_addr, None)
                session.clear()
                session["user_id"] = user["id"]
                return redirect(url_for("menu" if user["role"] == "student" else "merchant_products"))
            flash("帳號或密碼錯誤。", "danger")
        return render_template("login.html")

    @app.post("/logout")
    def logout():
        session.clear()
        flash("已登出。", "info")
        return redirect(url_for("login"))
