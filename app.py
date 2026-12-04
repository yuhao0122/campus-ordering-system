import os
from functools import wraps

from flask import (
    Flask,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-ui-skeleton")

ROLE_STUDENT = "student"
ROLE_MERCHANT = "merchant"
ROLE_LABELS = {ROLE_STUDENT: "學生", ROLE_MERCHANT: "商家"}
ROLE_HOME = {
    ROLE_STUDENT: "menu",
    ROLE_MERCHANT: "merchant_products",
}
PUBLIC_ENDPOINTS = {"login", "static"}


def current_role():
    return session.get("role")


def home_endpoint(role):
    return ROLE_HOME.get(role, "login")


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if current_role() not in ROLE_HOME:
            flash("請先登入。", "warning")
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapped


def role_required(role):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if current_role() != role:
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator


student_required = role_required(ROLE_STUDENT)
merchant_required = role_required(ROLE_MERCHANT)


@app.before_request
def require_login():
    if request.endpoint in PUBLIC_ENDPOINTS or request.endpoint is None:
        return None
    if current_role() not in ROLE_HOME:
        flash("請先登入。", "warning")
        return redirect(url_for("login"))
    return None


@app.get("/")
def index():
    return redirect(url_for(home_endpoint(current_role())))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        role = request.form.get("role")
        if role not in ROLE_HOME:
            flash("請選擇學生或商家身分。", "danger")
            return redirect(url_for("login"))

        session.clear()
        session["role"] = role
        flash(f"已以{ROLE_LABELS[role]}身分登入。", "success")
        return redirect(url_for(home_endpoint(role)))

    if current_role() in ROLE_HOME:
        return redirect(url_for(home_endpoint(current_role())))

    return render_template("login.html")


@app.post("/logout")
def logout():
    session.clear()
    flash("已登出。", "info")
    return redirect(url_for("login"))


@app.errorhandler(403)
def forbidden(_error):
    return render_template("error.html"), 403


@app.get("/menu")
@student_required
def menu():
    return render_template("student/menu.html", products=[])


@app.get("/cart")
@student_required
def cart():
    return render_template("student/cart.html", cart_items=[], total=0)


@app.post("/cart/add")
@student_required
def add_to_cart():
    flash("加入購物車功能尚未串接後端。", "warning")
    return redirect(url_for("menu"))


@app.post("/cart/update")
@student_required
def update_cart():
    flash("更新購物車功能尚未串接後端。", "warning")
    return redirect(url_for("cart"))


@app.post("/cart/remove")
@student_required
def remove_cart_item():
    flash("移除商品功能尚未串接後端。", "warning")
    return redirect(url_for("cart"))


@app.get("/checkout")
@student_required
def checkout():
    return render_template("student/checkout.html", cart_items=[], total=0)


@app.post("/orders/create")
@student_required
def create_order():
    flash("建立訂單功能尚未串接後端。", "warning")
    return redirect(url_for("checkout"))


@app.post("/payment/mock")
@student_required
def mock_payment():
    flash("模擬付款功能尚未串接後端。", "warning")
    return redirect(url_for("checkout"))


@app.get("/merchant/products")
@merchant_required
def merchant_products():
    return render_template("merchant/products.html", products=[])


@app.post("/merchant/products")
@merchant_required
def merchant_create_product():
    flash("新增商品功能尚未串接後端。", "warning")
    return redirect(url_for("merchant_products"))


@app.get("/merchant/orders")
@merchant_required
def merchant_orders():
    # Orders will be supplied by the order service when the database integration is complete.
    orders = []
    completed_order_ids = session.get("completed_order_ids", [])
    for order in orders:
        order["completed"] = str(order["order_id"]) in completed_order_ids

    completed_orders = [order for order in orders if order["completed"]]
    show_completed = request.args.get("show_completed") == "1"
    visible_orders = orders if show_completed else [order for order in orders if not order["completed"]]
    return render_template(
        "merchant/orders.html",
        orders=visible_orders,
        show_completed=show_completed,
        completed_count=len(completed_orders),
        completed_total=sum(
            order["total"] for order in completed_orders if order["payment_status"] == "paid"
        ),
    )


@app.post("/merchant/orders/<int:order_id>/complete")
@merchant_required
def merchant_complete_order(order_id):
    # Completion must be persisted and order ownership checked by the order service.
    flash("訂單完成狀態尚未串接資料庫，請先完成後端訂單功能。", "warning")
    return redirect(url_for("merchant_orders", show_completed=request.form.get("show_completed", "0")))


if __name__ == "__main__":
    app.run(debug=True)
