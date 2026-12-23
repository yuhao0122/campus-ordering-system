"""Merchant reporting using order creation dates in Taiwan time."""

from datetime import date, datetime, time, timedelta, timezone

from backend.models import get_db

TAIPEI = timezone(timedelta(hours=8))


def today_in_taipei():
    return datetime.now(TAIPEI).date()


def resolve_range(period, start_text=None, end_text=None):
    today = today_in_taipei()
    if period in ("today", "week", "month"):
        days = {"today": 1, "week": 7, "month": 30}[period]
        start, end = today - timedelta(days=days - 1), today
    elif period == "custom":
        try:
            start, end = date.fromisoformat(start_text or ""), date.fromisoformat(end_text or "")
            if start.isoformat() != start_text or end.isoformat() != end_text or start > end:
                raise ValueError
        except ValueError:
            raise ValueError("請輸入有效日期，且開始日期須早於或等於結束日期。") from None
    else:
        raise ValueError("日期範圍類型不正確。")
    try:
        lower = datetime.combine(start, time.min, TAIPEI).astimezone(timezone.utc)
        upper = datetime.combine(end + timedelta(days=1), time.min, TAIPEI).astimezone(timezone.utc)
    except (OverflowError, ValueError):
        raise ValueError("日期超出可查詢範圍。") from None
    return start, end, lower.replace(tzinfo=None).isoformat(" "), upper.replace(tzinfo=None).isoformat(" ")


def merchant_dashboard(merchant_id, start, end, lower, upper):
    db = get_db()
    scope = "o.merchant_id=? AND o.created_at>=? AND o.created_at<?"
    params = (merchant_id, lower, upper)
    source = "orders o LEFT JOIN order_fulfillment f ON f.order_id=o.id"
    eligible = "o.closed_reason IS NULL AND f.refunded_at IS NULL AND o.payment_status='paid'"
    summary = db.execute(
        f"SELECT COUNT(*) AS count, COALESCE(SUM(o.total_amount),0) AS revenue "
        f"FROM {source} WHERE {scope} AND {eligible}", params
    ).fetchone()
    progress = dict.fromkeys(("pending", "preparing", "ready", "picked_up", "cancelled"), 0)
    for row in db.execute(
        f"SELECT CASE WHEN o.closed_reason='cancelled' THEN 'cancelled' ELSE o.preparation_status END AS state, "
        f"COUNT(*) AS count FROM {source} WHERE {scope} "
        "AND (o.closed_reason='cancelled' OR (o.closed_reason IS NULL AND f.refunded_at IS NULL)) GROUP BY state", params
    ):
        progress[row["state"]] = row["count"]
    products = [dict(row) for row in db.execute(
        f"SELECT oi.product_id, MAX(oi.product_name) AS name, SUM(oi.quantity) AS quantity "
        f"FROM {source} JOIN order_items oi ON oi.order_id=o.id WHERE {scope} AND {eligible} "
        "GROUP BY oi.product_id, CASE WHEN oi.product_id IS NULL THEN oi.product_name END "
        "ORDER BY quantity DESC, name, oi.product_id LIMIT 10", params
    )]
    daily = {date.fromisoformat(row["day"]): row["revenue"] for row in db.execute(
        f"SELECT date(o.created_at,'+8 hours') AS day, SUM(o.total_amount) AS revenue "
        f"FROM {source} WHERE {scope} AND {eligible} GROUP BY day ORDER BY day", params
    )}
    # Include zero points around sales and at both boundaries for long, sparse ranges.
    days = (end - start).days
    if days <= 366:
        points = [(start + timedelta(days=i), daily.get(start + timedelta(days=i), 0)) for i in range(days + 1)]
    else:
        dates = {start, end, *daily}
        for day in daily:
            if day > start:
                dates.add(day - timedelta(days=1))
            if day < end:
                dates.add(day + timedelta(days=1))
        points = [(day, daily.get(day, 0)) for day in sorted(dates)]
    maximum = max((value for _, value in points), default=0)
    chart = [{"day": day.isoformat(), "value": value,
              "x": round(20 + 860 * (day - start).days / days, 2) if days else 450,
              "y": round(180 - 150 * value / max(maximum, 1), 2)} for day, value in points]
    return {"count": summary["count"], "revenue": summary["revenue"],
            "average": summary["revenue"] / summary["count"] if summary["count"] else 0,
            "progress": progress, "products": products, "chart": chart, "maximum": maximum}
