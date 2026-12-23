"""REAL Dhan Super Orders: LIVE_MAX_LOTS lots (default 1), index option BUY (NIFTY, or SENSEX on BSE), limit entry. Fails closed.

Off unless .env has LIVE_ORDERS=1 (LIVE_ORDERS_SENSEX=1 for the SENSEX app). Every order needs a click and a confirmation.
No automatic retries.
"""
import csv
import os
import threading
from datetime import date, datetime

from analysis.costs import day_pnl, round_trip_charges
from config import settings, underlying  # noqa: F401 - settings loads .env
from core import live_recorder as rec
from core import live_view
from core.client import get_client, is_ok

# The limits live in .env (LIVE_MAX_LOTS, LIVE_MAX_ORDERS_PER_DAY, LIVE_MAX_DAILY_LOSS), read in
# config/settings.py at startup. The defaults are the old fixed values: 1 lot, 10 orders, Rs 1500.
MAX_LOTS = settings.LIVE_MAX_LOTS
MAX_ORDERS_PER_DAY = settings.LIVE_MAX_ORDERS_PER_DAY
MAX_DAILY_LOSS = settings.LIVE_MAX_DAILY_LOSS
WAITING = {"TRANSIT", "PENDING", "PART_TRADED"}
FIELDS = ["id", "time", "name", "expiry", "quantity", "limit", "sl", "target", "trail",
          "order_id", "status", "message"]
_lock = threading.Lock()


class Blocked(RuntimeError):
    """The order was refused before anything was sent."""


def enabled() -> bool:
    return os.getenv(underlying.ACTIVE.orders_env, "").strip() == "1"


def _path():
    return rec.LIVE_DIR.parent / "live_orders.csv"


def log() -> list:
    if not _path().exists():
        return []
    with _path().open(newline="") as handle:
        return list(csv.DictReader(handle))


def _write(rows: list) -> None:
    _path().parent.mkdir(parents=True, exist_ok=True)
    temp = _path().with_suffix(".tmp")
    with temp.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    temp.replace(_path())


def contract(name: str, expiry: str):
    """Security id, segment and lot size from the instrument master."""
    from core.instrument_master import (_column_map, _find_column, _option_rows,
                                        load_security_master, resolve_option_contract)

    master = load_security_master()
    if master is None:
        raise Blocked("Fetch the instrument list in the Market Portal first.")
    side, strike = name.split("_")
    item = resolve_option_contract(master, date.fromisoformat(expiry), int(strike), side,
                                   underlying.ACTIVE.name)
    columns = _column_map(master)  # names differ in case between Dhan's list formats
    ids = _find_column(columns, "SEM_SMST_SECURITY_ID", "SECURITY_ID", "securityId")
    lots = _find_column(columns, "SEM_LOT_UNITS", "LOT_SIZE", "lotSize")
    if ids is None or lots is None:
        raise Blocked(f"Lot size not found. Columns: {', '.join(map(str, master.columns))[:200]}")
    rows, _ = _option_rows(master, underlying.ACTIVE.name)  # one exchange only: ids repeat across segments
    match = rows[rows[ids].astype(str).str.replace(r"\.0$", "", regex=True) == str(item.security_id)]
    sizes = {int(float(x)) for x in match[lots].dropna()}
    if len(sizes) != 1 or min(sizes) <= 0:
        raise Blocked("Lot size is unclear in the instrument list.")
    return item, sizes.pop()


def _data(response, what: str) -> list:
    if not is_ok(response):
        raise Blocked(f"Could not read {what} from Dhan: {str(response.get('remarks'))[:150]}")
    return response.get("data") or []


def account(client) -> dict:
    orders = _data(client.get_super_order_list(), "super orders")
    positions = _data(client.get_positions(), "positions")
    fills = _data(client.get_trade_book(), "the trade book")
    closed, charges = day_pnl(fills, lambda sid: _name_of(sid) or f"{underlying.ACTIVE.name} option {sid}")
    return {
        "closed": closed, "charges": charges,
        "orders": orders,
        "open": any(int(p.get("netQty", 0)) != 0 and "FNO" in str(p.get("exchangeSegment"))
                    for p in positions),
        "open_ids": {str(p.get("securityId")) for p in positions if int(p.get("netQty", 0)) != 0},
        "waiting": any(o.get("orderStatus") in WAITING for o in orders),
        "realised": sum(float(p.get("realizedProfit", 0)) for p in positions),
    }


def place(body: dict, client=None, now=None) -> dict:
    now = now or datetime.now(rec.IST)
    with _lock:
        if not enabled():
            raise Blocked(f"Live orders are off. Add {underlying.ACTIVE.orders_env}=1 to .env and restart.")
        if now.weekday() > 4 or not "09:20" <= f"{now:%H:%M}" < "15:00":
            raise Blocked("Real orders are allowed only 09:20 to 15:00 on weekdays.")
        name, expiry = str(body["name"]), str(body["expiry"])
        limit = round(round(float(body["limit"]) / 0.05) * 0.05, 2)
        sl, target, trail = (float(body[k]) for k in ("sl", "target", "trail"))
        max_sl, max_target, max_trail = underlying.ACTIVE.order_caps
        if not (1 <= sl <= max_sl and 1 <= target <= max_target and 0 <= trail <= max_trail
                and sl < limit):
            raise Blocked(f"Use SL 1-{max_sl}, target 1-{max_target} and trail 0-{max_trail} points.")
        quote = live_view.quote(name, expiry, live_view._book(), now)
        if not quote or not quote.get("live"):
            raise Blocked("No live price. Is the recorder running?")
        price = float(quote["levels"][0]["ask_price"])
        if body.get("waiting"):
            # A resting buy may sit well below the market; half the ask catches typing slips.
            if not price * 0.5 <= limit < price:
                raise Blocked(f"A waiting limit must be below the ask ({price}) "
                              f"and at least {price * 0.5:.2f}.")
        elif abs(limit - price) > max(3.0, price * 0.03):
            raise Blocked(f"Price moved: ask is now {price}. Review and try again.")
        rows = log()
        if any(r["id"] == str(body["id"]) for r in rows):
            raise Blocked("This order was already submitted.")
        today = f"{now:%Y-%m-%d}"
        if sum(r["time"].startswith(today) and r["status"] != "FAILED" for r in rows) >= MAX_ORDERS_PER_DAY:
            raise Blocked(f"Daily limit of {MAX_ORDERS_PER_DAY} orders reached.")
        item, lot = contract(name, expiry)
        quantity = lot * MAX_LOTS
        client = client or get_client()
        state = account(client)
        if state["open"] or state["waiting"]:
            raise Blocked("An F&O position or pending super order already exists.")
        risk = sl * quantity + round_trip_charges(limit, max(limit - sl, 0.05), quantity)
        if max(0.0, -(state["realised"] - state["charges"])) + risk > MAX_DAILY_LOSS:
            raise Blocked(f"Would exceed the daily loss limit of Rs {MAX_DAILY_LOSS:.0f}.")

        row = dict(id=str(int(body["id"])), time=f"{now:%Y-%m-%d %H:%M:%S}", name=name,
                   expiry=expiry, quantity=quantity, limit=limit, sl=round(limit - sl, 2),
                   target=round(limit + target, 2), trail=trail, order_id="",
                   status="SENDING", message="")
        try:
            _write(rows + [row])  # recorded before sending, so it counts even if the reply is lost
        except PermissionError as exc:
            raise Blocked(f"Cannot write {_path()}. Close it in Excel.") from exc
        try:
            reply = client.place_super_order(
                security_id=str(item.security_id), exchange_segment=underlying.ACTIVE.option_segment,
                transaction_type="BUY", quantity=quantity, order_type="LIMIT",
                product_type="INTRADAY", price=limit, targetPrice=row["target"],
                stopLossPrice=row["sl"], trailingJump=trail, tag=f"pt{row['id']}"[:25])
        except Exception as exc:  # noqa: BLE001 - outcome unknown, never retry
            row.update(status="UNKNOWN", message=f"{type(exc).__name__}: CHECK THE DHAN APP")
        else:
            data = reply.get("data") if isinstance(reply.get("data"), dict) else {}
            if is_ok(reply):
                row.update(order_id=data.get("orderId", ""),
                           status=data.get("orderStatus", "SENT"))
            else:
                row.update(status="FAILED", message=str(reply.get("remarks"))[:200])
        try:
            _write(rows + [row])
        except PermissionError:
            row["message"] += " (log not updated: close data/live_orders.csv)"
        return row


def cancel(order_id: str, client=None) -> None:
    """Cancel an entry that has not filled. Filled positions are managed in the Dhan app."""
    client = client or get_client()
    order = next((o for o in account(client)["orders"] if str(o.get("orderId")) == order_id), None)
    if not order or order.get("orderStatus") != "PENDING":
        raise Blocked("Only an unfilled PENDING entry can be cancelled here. Use the Dhan app.")
    reply = client.cancel_super_order(order_id, "ENTRY_LEG")
    if not is_ok(reply):
        raise Blocked(f"Cancel failed: {str(reply.get('remarks'))[:150]}")


def status(client=None) -> dict:
    if not enabled():
        return {"enabled": False, "trades": [], "error": ""}
    try:
        state = account(client or get_client())
    except Exception as exc:  # noqa: BLE001 - show on the page
        return {"enabled": True, "trades": [], "error": str(exc)[:200]}
    return {"enabled": True, "error": "", "realised": state["realised"], "open": state["open"],
            "charges": state["charges"], "net": round(state["realised"] - state["charges"], 2),
            "closed": state["closed"],
            "trades": trades(state, f"{datetime.now(rec.IST):%Y-%m-%d}")}


def ip_status(login=None, token: str = "") -> dict:
    """What Dhan sees for this computer and what is whitelisted."""
    if login is None:
        from dhanhq import DhanLogin
        settings.require_credentials()
        login, token = DhanLogin(settings.DHAN_CLIENT_ID), settings.DHAN_ACCESS_TOKEN
    reply = login.get_ip(token)
    data = reply.get("data") if isinstance(reply.get("data"), dict) else reply
    if "ordersAllowed" not in data:
        raise Blocked(f"Dhan replied: {str(reply.get('remarks') or data)[:160]}")
    return {k: data.get(k) for k in ("detectedIP", "primaryIP", "secondaryIP",
                                      "ordersAllowed", "modifyDatePrimary")}


def register_ip(expected: str, login=None, token: str = "") -> str:
    """Whitelist the IP Dhan detects as primary. Dhan locks changes for 7 days."""
    if login is None:
        from dhanhq import DhanLogin
        settings.require_credentials()
        login, token = DhanLogin(settings.DHAN_CLIENT_ID), settings.DHAN_ACCESS_TOKEN
    info = ip_status(login, token)
    if info["ordersAllowed"] or not info["detectedIP"] or info["detectedIP"] != expected:
        raise Blocked("IP status changed; check again.")
    change = login.modify_ip if info["primaryIP"] else login.set_ip
    reply = change(token, info["detectedIP"], "PRIMARY")
    if str(reply.get("status", "")).lower() not in ("success", ""):
        raise Blocked(f"Dhan refused: {str(reply)[:160]}")
    return str(reply.get("message") or reply.get("status") or reply)[:160]


_names: dict = {}


def _name_of(security_id: str) -> str:
    if not _names:
        try:
            from core.instrument_master import (_column_map, _find_column, _option_rows,
                                                load_security_master)
            rows, meta = _option_rows(load_security_master(), underlying.ACTIVE.name)
            columns = meta["columns"]
            ids = _find_column(columns, "SEM_SMST_SECURITY_ID", "SECURITY_ID", "securityId")
            side = _find_column(columns, "SEM_OPTION_TYPE", "OPTION_TYPE")
            for _, r in rows.iterrows():
                _names[str(r[ids]).removesuffix(".0")] = (
                    f"{r['_parsed_strike']:g} {r[side]} {r['_parsed_expiry']:%d-%b}")
        except Exception:  # noqa: BLE001 - names are cosmetic
            return ""
    return _names.get(security_id, "")


def trades(state: dict, today: str) -> list:
    """Today's Dhan super orders, plus older orders this portal sent."""
    ours = {r["order_id"]: r for r in log() if r["order_id"]}
    open_ids = state.get("open_ids", set())
    out = []
    for o in state["orders"]:
        legs = {leg.get("legName"): leg for leg in o.get("legDetails") or []}
        row = ours.get(str(o.get("orderId")), {})
        sid, status_ = str(o.get("securityId")), o.get("orderStatus")
        name = row.get("name", "").replace("_", " ")
        out.append({
            "order_id": o.get("orderId"), "time": str(o.get("createTime") or row.get("time") or today),
            "name": _name_of(sid) or name or f"{o.get('tradingSymbol')} {sid}",
            "qty": f"{o.get('filledQty') or 0}/{o.get('quantity')}",
            "entry": o.get("averageTradedPrice") or o.get("price"),
            "sl": legs.get("STOP_LOSS_LEG", {}).get("price", row.get("sl", "")),
            "target": legs.get("TARGET_LEG", {}).get("price", row.get("target", "")),
            "trail": legs.get("STOP_LOSS_LEG", {}).get("trailingJump", row.get("trail", "")),
            "status": status_, "error": o.get("omsErrorDescription") if status_ == "REJECTED" else "",
            "open": status_ in WAITING or (status_ == "TRADED" and sid in open_ids)})
    for r in log():
        if not r["time"].startswith(today):
            out.append({**{k: r[k] for k in ("order_id", "time", "sl", "target", "trail")},
                        "name": r["name"].replace("_", " "), "qty": r["quantity"],
                        "entry": r["limit"], "status": f"{r['status']} (at send)", "open": False})
    return sorted(out, key=lambda t: t["time"], reverse=True)
