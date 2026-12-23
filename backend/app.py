import logging
import os
import re
import secrets
from datetime import datetime, timezone
from functools import wraps

import click
from flask import Flask, abort, current_app, flash, g, jsonify, redirect, render_template, request, session, url_for

from backend import models
from backend.dashboard import merchant_dashboard, resolve_range
from backend.auth import install_auth


ROLE_STUDENT = "student"
ROLE_MERCHANT = "merchant"
ROLE_LABELS = {ROLE_STUDENT: "學生", ROLE_MERCHANT: "商家"}
ROLE_HOME = {
    ROLE_STUDENT: "menu",
    ROLE_MERCHANT: "merchant_products",
}


def keep_access_log(record):
    """Suppress only successful polling in the Werkzeug development server."""
    return record.levelno != logging.INFO or not re.search(
        r'"GET /orders/updates(?:\?[^" ]*)? HTTP/[\d.]+" 200 ', record.getMessage()
    )


def current_role():
    return session.get("role")


def home_endpoint(role):
    return ROLE_HOME.get(role, "login")


def role_required(role):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if current_role() != role:
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator


student_required = role_required(ROLE_STUDENT)
merchant_required = role_required(ROLE_MERCHANT)


def _positive_int(value):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if str(value).strip() == str(number) and 0 < number <= 2**63 - 1 else None


def _number(field, maximum, *, optional=False):
    value = request.form.get(field, "").strip()
    if optional and not value:
        return None
    if not re.fullmatch(r"[0-9]{1,10}", value) or int(value) > maximum:
        label = "備餐分鐘數" if field == "minutes" else "庫存"
        raise models.DomainError(f"{label}必須是 0 到 {maximum} 的整數。")
    return int(value)


def create_app(test_config=None):
    app = Flask(
        __name__,
        template_folder=str(models.REPO_ROOT / "templates"),
        static_folder=str(models.REPO_ROOT / "static"),
    )
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
        DATABASE=str(models.DEFAULT_DATABASE),
    )
    if test_config:
        app.config.update(test_config)
    logging.getLogger("werkzeug").addFilter(keep_access_log)
    app.logger.setLevel(logging.INFO)
    app.teardown_appcontext(models.close_db)

    install_auth(app)
    app.jinja_env.globals["business_labels"] = models.BUSINESS_LABELS

    @app.before_request
    def release_expired_stock():
        if g.get("user") is not None and request.endpoint not in ("static", "health"):
            models.expire_orders()

    @app.template_filter("local_time")
    def local_time(value):
        return datetime.fromisoformat(value).replace(tzinfo=timezone.utc).astimezone().strftime("%m/%d %H:%M")

    @app.cli.command("init-db")
    def init_db_command():
        models.init_db()
        click.echo("資料庫已初始化；既有資料未被刪除。")

    @app.cli.command("migrate-db")
    def migrate_db_command():
        changed = models.migrate_legacy_db()
        click.echo("舊版資料庫已保留資料並升級。" if changed else "資料庫已是最新版。")
        click.echo("可執行 flask --app app unlinked-merchants 查看尚未綁定帳號的店家。")

    @app.get("/")
    def index():
        return redirect(url_for(home_endpoint(current_role())))

    @app.errorhandler(403)
    def forbidden(_error):
        return render_template("error.html"), 403

    @app.get("/health")
    def health():
        return jsonify(status="ok")

    @app.get("/orders/updates")
    def order_updates():
        active, latest = models.order_updates(g.user)
        response = jsonify(user=g.user["id"], orders=active, latest=latest)
        response.headers["Cache-Control"] = "private, no-store"
        return response

    @app.get("/menu")
    @student_required
    def menu():
        return render_template("student/menu.html", products=models.list_products())

    @app.get("/cart")
    @student_required
    def cart():
        groups, total, _ = models.get_cart_summary(session["cart_token"])
        return render_template("student/cart.html", merchant_groups=groups, total=total)

    @app.post("/cart/add")
    @student_required
    def add_to_cart():
        product_id = _positive_int(request.form.get("product_id"))
        quantity = _positive_int(request.form.get("quantity"))
        if product_id is None or quantity is None:
            flash("商品或數量格式不正確。", "warning")
            return redirect(url_for("menu"))
        try:
            models.add_cart_item(session["cart_token"], product_id, quantity)
        except models.DomainError as error:
            flash(str(error), "danger")
            return redirect(url_for("menu"))
        flash("已加入購物車。", "success")
        return redirect(url_for("menu"))

    @app.post("/cart/update")
    @student_required
    def update_cart():
        product_id = _positive_int(request.form.get("product_id"))
        quantity = _positive_int(request.form.get("quantity"))
        if product_id is None or quantity is None:
            flash("數量必須是大於 0 的整數；若不要此商品請使用移除。", "warning")
            return redirect(url_for("cart"))
        try:
            models.update_cart_item(session["cart_token"], product_id, quantity)
            flash("購物車數量已更新。", "success")
        except models.DomainError as error:
            flash(str(error), "warning")
        return redirect(url_for("cart"))

    @app.post("/cart/remove")
    @student_required
    def remove_cart_item():
        product_id = _positive_int(request.form.get("product_id"))
        if product_id and models.remove_cart_item(session["cart_token"], product_id):
            flash("商品已從購物車移除。", "success")
        else:
            flash("購物車中沒有這項商品。", "info")
        return redirect(url_for("cart"))

    @app.get("/checkout")
    @student_required
    def checkout():
        groups, total, key = models.get_cart_summary(session["cart_token"])
        return render_template(
            "student/checkout.html",
            merchant_groups=groups,
            total=total,
            idempotency_key=key,
            orders=models.get_recent_orders(session["cart_token"]),
        )

    @app.get("/orders")
    @student_required
    def student_orders():
        return render_template("student/orders.html", orders=models.list_orders_by_student(session["cart_token"]))

    @app.post("/orders/create")
    @student_required
    def create_order():
        key = request.form.get("idempotency_key", "").strip()
        if not key:
            flash("結帳資訊已過期，請重新確認購物車。", "danger")
            return redirect(url_for("checkout"))
        try:
            _, replayed = models.create_orders_from_cart(session["cart_token"], key)
            flash("訂單已建立。" if not replayed else "訂單已建立，未重複送出。", "info" if replayed else "success")
        except models.DomainError as error:
            flash(str(error), "danger")
        except Exception:
            current_app.logger.exception("建立訂單失敗")
            flash("建立訂單失敗，購物車內容已保留。", "danger")
        return redirect(url_for("checkout"))

    @app.post("/payment/mock")
    @student_required
    def mock_payment():
        destination = "student_orders" if request.form.get("return_to") == "orders" else "checkout"
        order_id = _positive_int(request.form.get("order_id"))
        if order_id is None:
            flash("訂單資料不正確。", "danger")
            return redirect(url_for(destination))
        try:
            changed = models.pay_order(session["cart_token"], order_id)
            flash("模擬付款成功。" if changed else "此訂單已付款。", "success" if changed else "info")
        except models.DomainError as error:
            flash(str(error), "danger")
        return redirect(url_for(destination))

    @app.post("/orders/<int:order_id>/cancel")
    @student_required
    def cancel_order(order_id):
        if order_id > 2**63 - 1 or request.form.get("confirm") != "yes":
            abort(400)
        try:
            flash(models.cancel_order(session["cart_token"], order_id), "success")
        except models.DomainError as error:
            flash(str(error), "warning")
        destination = "checkout" if request.form.get("return_to") == "checkout" else "student_orders"
        return redirect(url_for(destination))

    def current_merchant_id():
        merchant_id = session.get("merchant_id")
        if merchant_id is None:
            raise models.DomainError("目前沒有可用商家，請先註冊商家。")
        return merchant_id

    @app.get("/merchant/dashboard")
    @merchant_required
    def merchant_dashboard_page():
        period = request.args.get("period", "today")
        start_text = request.args.get("start", "")
        end_text = request.args.get("end", "")
        try:
            start, end, lower, upper = resolve_range(period, start_text, end_text)
        except ValueError as error:
            return render_template("merchant/dashboard.html", period=period, start_text=start_text,
                                   end_text=end_text, error=str(error), report=None), 400
        report = merchant_dashboard(current_merchant_id(), start, end, lower, upper)
        response = app.make_response(render_template(
            "merchant/dashboard.html", period=period, start_text=start.isoformat(),
            end_text=end.isoformat(), report=report, error=None
        ))
        response.headers["Cache-Control"] = "private, no-store"
        return response

    @app.get("/merchant/products")
    @merchant_required
    def merchant_products():
        try:
            products = models.list_products_by_merchant(current_merchant_id())
        except models.DomainError as error:
            flash(str(error), "warning")
            products = []
        return render_template("merchant/products.html", products=products,
                               business_status=models.business_status(current_merchant_id()))

    @app.post("/merchant/business-status")
    @merchant_required
    def change_business_status():
        try:
            models.set_business_status(current_merchant_id(), request.form.get("status"))
            flash("營業狀態已更新。", "success")
        except models.DomainError as error:
            flash(str(error), "warning")
        return redirect(url_for("merchant_products"))

    @app.post("/merchant/products")
    @merchant_required
    def merchant_create_product():
        name = request.form.get("name", "").strip()
        price = _positive_int(request.form.get("price"))
        if not name or price is None:
            flash("商品名稱不可空白，價格必須是正整數。", "warning")
        else:
            try:
                models.create_product(current_merchant_id(), name, price, _number("stock", 999999999, optional=True))
                flash("商品新增成功。", "success")
            except models.DomainError as error:
                flash(str(error), "danger")
        return redirect(url_for("merchant_products"))

    @app.post("/merchant/products/<int:product_id>/edit")
    @merchant_required
    def merchant_edit_product(product_id):
        if product_id > 2**63 - 1:
            abort(404)
        name = request.form.get("name", "").strip()
        price = _positive_int(request.form.get("price"))
        if not name or price is None:
            flash("商品名稱不可空白，價格必須是正整數。", "warning")
        else:
            try:
                stock_fields = {
                    field: _number(field, 999999999, optional=True)
                    for field in ("stock", "original") if field in request.form
                }
                models.update_product(current_merchant_id(), product_id, name, price, **stock_fields)
                flash("商品資訊已更新。", "success")
            except models.DomainError as error:
                flash(str(error), "warning")
        return redirect(url_for("merchant_products"))

    @app.post("/merchant/products/<int:product_id>/availability")
    @merchant_required
    def merchant_product_availability(product_id):
        if product_id > 2**63 - 1:
            abort(404)
        availability = request.form.get("is_available")
        if availability not in ("0", "1"):
            flash("商品狀態格式不正確。", "warning")
        else:
            try:
                models.set_product_availability(current_merchant_id(), product_id, availability == "1")
                flash("商品已上架。" if availability == "1" else "商品已下架。", "success")
            except models.DomainError as error:
                flash(str(error), "warning")
        return redirect(url_for("merchant_products"))

    @app.get("/merchant/orders")
    @merchant_required
    def merchant_orders():
        shop = current_merchant_id()
        return render_template("merchant/orders.html", orders=models.list_orders_by_merchant(shop),
                               default_minutes=models.default_minutes(shop))

    @app.post("/merchant/minutes", defaults={"order_id": None})
    @app.post("/merchant/orders/<int:order_id>/minutes")
    @merchant_required
    def merchant_minutes(order_id):
        if order_id is not None and order_id > 2**63 - 1:
            abort(404)
        try:
            models.set_minutes(current_merchant_id(), _number("minutes", 1440), order_id)
            flash("備餐時間已更新。", "success")
        except models.DomainError as error:
            flash(str(error), "warning")
        return redirect(url_for("merchant_orders"))

    @app.post("/merchant/orders/<int:order_id>/cancel")
    @merchant_required
    def merchant_cancel_order(order_id):
        if order_id > 2**63 - 1 or request.form.get("confirm") != "yes":
            abort(400)
        try:
            flash(models.cancel_merchant_order(current_merchant_id(), order_id), "success")
        except models.DomainError as error:
            flash(str(error), "warning")
        return redirect(url_for("merchant_orders"))

    @app.post("/merchant/orders/<int:order_id>/preparation")
    @merchant_required
    def merchant_update_preparation(order_id):
        if order_id > 2**63 - 1:
            abort(404)
        try:
            minutes = _number("minutes", 1440) if "minutes" in request.form else None
            models.advance_preparation(
                current_merchant_id(), order_id, request.form.get("target_status"),
                minutes=minutes, pickup_code=request.form.get("pickup_code", "").strip(),
            )
            flash(f"訂單 {order_id} 的備餐狀態已更新。", "success")
        except models.DomainError as error:
            flash(str(error), "warning")
        return redirect(url_for("merchant_orders"))

    return app


app = create_app()
