"""Account registration, sign-in and request protection for the local demo."""
import re
import secrets
import sqlite3
import time
from collections import deque
from threading import Lock

import click
from flask import abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from backend.models import get_db


def create_account(username, password, role, name, student_number="", *, existing_merchant_id=None):
    if role == "student":
        username = student_number
        name = student_number
    if role == "merchant" and not re.fullmatch(r"[A-Za-z0-9_.-]{3,32}", username):
        raise ValueError("帳號請使用 3–32 個英文字母、數字或 . _ -")
    if not 12 <= len(password) <= 128 or not password.strip():
        raise ValueError("密碼請使用 12–128 個字元，不能全為空白。")
    if role not in ("student", "merchant") or (existing_merchant_id is None and not 1 <= len(name) <= 60):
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
            if existing_merchant_id is not None:
                # Only the local CLI can provision an existing shop. Web registration always creates a new one.
                store = db.execute(
                    "SELECT name FROM merchants WHERE id=? AND NOT EXISTS "
                    "(SELECT 1 FROM users WHERE merchant_id=merchants.id)", (existing_merchant_id,)
                ).fetchone()
                if student or store is None:
                    raise ValueError("找不到該店家，或店家已有帳號。")
                shop, name = existing_merchant_id, store["name"]
            elif not student:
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

    @app.cli.command("unlinked-merchants")
    def unlinked_merchants():
        """List shops that have no login yet."""
        stores = get_db().execute(
            "SELECT m.id, m.name FROM merchants m LEFT JOIN users u ON u.merchant_id=m.id "
            "WHERE u.id IS NULL ORDER BY m.id"
        ).fetchall()
        if not stores:
            click.echo("所有店家皆已綁定帳號。")
        for store in stores:
            click.echo(f"{store['id']}  {store['name']}")

    @app.cli.command("link-merchant")
    @click.argument("merchant_id", type=click.IntRange(1, 2**63 - 1))
    @click.argument("username")
    @click.password_option()
    def link_merchant(merchant_id, username, password):
        """Create the first login for an existing merchant without changing its orders or products."""
        try:
            create_account(username, password, "merchant", "", existing_merchant_id=merchant_id)
        except ValueError as error:
            raise click.ClickException(str(error)) from error
        click.echo(f"店家 {merchant_id} 已綁定帳號 {username}。")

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
