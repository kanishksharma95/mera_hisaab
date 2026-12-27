"""Turn a read tool's result into a card the shopkeeper can glance at.

The agent's most useful answers are numbers — today's takings, who still owes,
what is about to run out. Prose is a poor container for those: a shopkeeper
holding a phone over a counter needs the figure, not a sentence around it.

Every read tool already returns structured data; this module maps the handful
worth showing into two shapes the browser knows how to draw:

``stats``  a row of figures (one headline, the rest supporting).
``list``   rows of name / detail / amount, each optionally with one action.

Rules this module keeps to:

* **Never invent.** A field that is missing yields no row, not a zero. The
  card must agree with the prose above it, because both come from one payload.
* **Never raise.** A card is a nicety; a malformed payload must cost the
  shopkeeper their answer. Every builder is wrapped by :func:`build_card`.
* **Only reads.** Writes are confirmed through the pending card and audited
  separately; drawing them here would duplicate that flow.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from django.utils.translation import gettext

# How many rows a list card shows before it says "+N aur".
_MAX_ROWS = 6


def _num(value: Any) -> Decimal | None:
    """Parse a repository amount (they arrive as strings) or give up."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _money(value: Any, currency: str) -> str | None:
    amount = _num(value)
    if amount is None:
        return None
    quantised = amount.quantize(Decimal("1")) if amount == amount.to_integral() else amount
    return f"{currency}{quantised:,}"


def _qty(value: Any, unit: Any = None) -> str | None:
    amount = _num(value)
    if amount is None:
        return None
    text = str(int(amount)) if amount == amount.to_integral() else str(amount.normalize())
    return f"{text} {unit}".strip() if unit else text


def _rows(items: list[dict], total: int | None = None) -> tuple[list[dict], int]:
    """Cap the visible rows and report how many were left out."""
    shown = items[:_MAX_ROWS]
    count = total if isinstance(total, int) else len(items)
    return shown, max(0, count - len(shown))


# --------------------------------------------------------------------------
# Builders — one per tool worth drawing.
# --------------------------------------------------------------------------

def _sales_summary(payload: dict) -> dict | None:
    data = payload.get("data")
    if not isinstance(data, dict):
        return None
    currency = str(data.get("currency") or "₹")

    # Net figures exclude voided bills, which is what the agent is told to
    # quote; the card must not disagree with the sentence above it.
    figures = [
        (gettext("Kul bikri"), _money(data.get("net_revenue"), currency), True),
        (gettext("Bills"), _qty(data.get("net_sales_count")), False),
        (gettext("Jama hua"), _money(data.get("net_received"), currency), False),
        (gettext("Udhaar gaya"), _money(data.get("net_udhaar_added"), currency), False),
    ]
    items = [
        {"label": label, "value": value, "lead": lead}
        for label, value, lead in figures
        if value is not None
    ]
    if not items:
        return None

    note = None
    voided = _num(data.get("voided_count"))
    if voided and voided > 0:
        amount = _money(data.get("voided_amount"), currency)
        note = gettext("%(n)s bill void hue%(amt)s — upar ke total mein nahi hain.") % {
            "n": int(voided),
            "amt": f" ({amount})" if amount else "",
        }

    return {
        "kind": "stats",
        "title": str(data.get("period") or gettext("Bikri")),
        "items": items,
        "note": note,
    }


def _low_stock(payload: dict) -> dict | None:
    products = payload.get("products")
    if not isinstance(products, list) or not products:
        return None

    rows = []
    for p in products:
        if not isinstance(p, dict) or not p.get("name"):
            continue
        stock = _num(p.get("current_stock"))
        rows.append({
            "title": str(p["name"]),
            "subtitle": str(p.get("sku") or p.get("category") or ""),
            "value": _qty(p.get("current_stock"), p.get("unit")) or "",
            # Out of stock is a different problem from merely low.
            "tone": "danger" if stock is not None and stock <= 0 else "warn",
        })
    if not rows:
        return None

    shown, more = _rows(rows, payload.get("count"))
    return {
        "kind": "list",
        "title": gettext("Khatam hone wala maal"),
        "rows": shown,
        "more": more,
    }


def _pending_udhaar(payload: dict) -> dict | None:
    customers = payload.get("customers")
    if not isinstance(customers, list) or not customers:
        return None

    rows, total = [], Decimal("0")
    for c in customers:
        if not isinstance(c, dict) or not c.get("name"):
            continue
        balance = _num(c.get("current_balance"))
        if balance is not None:
            total += balance
        row = {
            "title": str(c["name"]),
            "subtitle": str(c.get("phone") or ""),
            "value": _money(c.get("current_balance"), "₹") or "",
            "tone": "warn",
        }
        # The repository already builds this link; reusing it keeps the card
        # honest about which number the reminder would go to.
        url = c.get("whatsapp_reminder_url")
        if url:
            row["action"] = {"label": gettext("Reminder"), "href": str(url), "icon": "whatsapp"}
        rows.append(row)
    if not rows:
        return None

    shown, more = _rows(rows, payload.get("count"))
    return {
        "kind": "list",
        "title": gettext("Udhaar baaki"),
        "rows": shown,
        "more": more,
        "note": gettext("Dikhaye gaye grahakon ka kul: %(t)s") % {"t": f"₹{total:,}"},
    }


def _supplier_dues(payload: dict) -> dict | None:
    suppliers = payload.get("suppliers")
    if not isinstance(suppliers, list) or not suppliers:
        return None

    rows = []
    for s in suppliers:
        if not isinstance(s, dict) or not s.get("name"):
            continue
        rows.append({
            "title": str(s["name"]),
            "subtitle": str(s.get("phone") or ""),
            "value": _money(s.get("amount_payable"), "₹") or "",
            "tone": "danger",
        })
    if not rows:
        return None

    shown, more = _rows(rows, payload.get("count"))
    return {
        "kind": "list",
        # Money going out — worded so it cannot be read as customer udhaar.
        "title": gettext("Supplier ko dena hai"),
        "rows": shown,
        "more": more,
    }


def _top_products(payload: dict) -> dict | None:
    data = payload.get("data")
    if not isinstance(data, dict):
        return None
    products = data.get("products")
    if not isinstance(products, list) or not products:
        return None

    currency = str(data.get("currency") or "₹")
    by_revenue = data.get("sorted_by") == "revenue"

    rows = []
    for p in products:
        if not isinstance(p, dict) or not p.get("name"):
            continue
        sold = _qty(p.get("quantity_sold"), p.get("unit"))
        revenue = _money(p.get("revenue"), currency)
        # The figure the list was ranked by leads; the other one supports it.
        if by_revenue:
            value = revenue
            subtitle = gettext("Bika: %(q)s") % {"q": sold} if sold else ""
        else:
            value = sold
            subtitle = revenue or ""
        rows.append({
            "title": str(p["name"]),
            "subtitle": subtitle,
            "value": value or "",
            "tone": "ok",
        })
    if not rows:
        return None

    shown, more = _rows(rows, data.get("count"))
    return {
        "kind": "list",
        "title": gettext("Sabse zyada bika (%(p)s)") % {"p": data.get("period") or ""},
        "rows": shown,
        "more": more,
    }


_BUILDERS: dict[str, Callable[[dict], dict | None]] = {
    "get_sales_summary_tool": _sales_summary,
    "list_low_stock_products_tool": _low_stock,
    "list_pending_udhaar_tool": _pending_udhaar,
    "list_supplier_dues_tool": _supplier_dues,
    "get_top_selling_products_tool": _top_products,
}


def build_card(tool_name: str, payload: Any) -> dict | None:
    """Best-effort card for one successful read, or ``None``.

    Never raises: a card that cannot be built is simply not shown, and the
    shopkeeper still gets the agent's written answer.
    """
    builder = _BUILDERS.get(tool_name)
    if builder is None or not isinstance(payload, dict):
        return None
    if str(payload.get("status") or "").lower() != "success":
        return None
    try:
        return builder(payload)
    except Exception:  # pragma: no cover - defensive; a card is never critical
        import logging

        logging.getLogger(__name__).warning(
            "Could not build an assistant card for %s", tool_name, exc_info=True
        )
        return None


# --------------------------------------------------------------------------
# Follow-up suggestions
# --------------------------------------------------------------------------
#
# A good answer usually has an obvious next step, and today every reply is a
# dead end: the shopkeeper has to type again. These are plain prompts sent
# back through the normal chat path, so nothing new happens on the server —
# the model simply receives a well-worded question.
#
# Keyed by the tool that produced the answer, so the suggestion follows what
# was actually looked up rather than guessing from the prose.

def _suggestions_for(tool_name: str) -> list[dict]:
    if tool_name == "get_sales_summary_tool":
        return [
            {"label": gettext("Top products"),
             "prompt": gettext("Isi period ki sabse zyada bikne wali cheezein batao")},
            {"label": gettext("Kharche"),
             "prompt": gettext("Isi period ke kharche dikhao")},
        ]
    if tool_name == "list_low_stock_products_tool":
        return [
            {"label": gettext("Kharid entry"),
             "prompt": gettext("Mujhe ek nayi kharid (purchase) entry karni hai")},
            {"label": gettext("Supplier dues"),
             "prompt": gettext("Kis supplier ko kitna paisa dena hai?")},
        ]
    if tool_name == "list_pending_udhaar_tool":
        return [
            {"label": gettext("Jama record karo"),
             "prompt": gettext("Ek grahak se jama (payment) record karna hai")},
            {"label": gettext("Aaj ki bikri"),
             "prompt": gettext("Aaj ki bikri ka summary batao")},
        ]
    if tool_name == "list_supplier_dues_tool":
        return [
            {"label": gettext("Bhugtaan record karo"),
             "prompt": gettext("Ek supplier ko bhugtaan record karna hai")},
        ]
    if tool_name == "get_top_selling_products_tool":
        return [
            {"label": gettext("Low stock"),
             "prompt": gettext("Kaunsa maal khatam hone wala hai?")},
        ]
    return []


def build_suggestions(tool_names: list[str]) -> list[dict]:
    """Up to three next steps for the tools this turn actually used.

    Order follows the tools as they ran, so the most recent lookup leads.
    Duplicates are dropped by prompt, not by label, since two tools can
    reasonably point at the same next question.
    """
    out: list[dict] = []
    seen: set[str] = set()
    for name in reversed(tool_names):
        for item in _suggestions_for(name):
            if item["prompt"] in seen:
                continue
            seen.add(item["prompt"])
            out.append(item)
            if len(out) == 3:
                return out
    return out
