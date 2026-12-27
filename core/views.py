"""
Core views: landing redirect and the main dashboard.

The Phase 1 dashboard shows real, tenant-scoped values. The cards that depend
on data from later phases (sales, products, udhaar) are computed from the
relevant models when those apps exist; until then they read zero from an empty
tenant rather than showing hardcoded numbers.
"""
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db import connection
from django.http import JsonResponse, StreamingHttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone

from businesses.models import BusinessMembership
from core.mixins import business_required, role_required

import json

from django.views.decorators.http import require_POST


def healthz(request):
    """Additive liveness/readiness probe.

    Checks the DB connection (fatal: returns 503 if down) and does a cache
    round-trip (non-fatal: reported but never fails the probe, so a flaky
    cache can't take the whole service offline). Unauthenticated so platform
    health checks can reach it.
    """
    payload = {"status": "ok"}
    status_code = 200

    # Database — fatal to the probe.
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1;")
            cursor.fetchone()
        payload["database"] = "connected"
    except Exception as exc:  # pragma: no cover - defensive probe
        payload["status"] = "error"
        payload["database"] = str(exc)
        status_code = 503

    # Cache / Redis — non-fatal; reports which backend is live and whether a
    # set/get round-trip works.
    payload["cache_backend"] = settings.CACHES["default"]["BACKEND"].rsplit(".", 1)[-1]
    try:
        cache.set("healthz", "ok", 10)
        payload["cache"] = "connected" if cache.get("healthz") == "ok" else "unavailable"
    except Exception as exc:  # pragma: no cover - defensive probe
        payload["cache"] = f"error: {exc}"

    # Integration readiness — booleans only (never secret values), so ops can
    # confirm which optional features are wired without logging into the host.
    try:
        from payments.gateway import is_configured as _razorpay_ready
        payload["razorpay"] = "configured" if _razorpay_ready() else "disabled"
    except Exception:  # pragma: no cover - defensive probe
        payload["razorpay"] = "unknown"
    _email_backend = settings.EMAIL_BACKEND
    if "brevo" in _email_backend or "anymail" in _email_backend:
        payload["email"] = "brevo"
    elif "smtp" in _email_backend:
        payload["email"] = "smtp"
    else:
        payload["email"] = "console"
    payload["media"] = (
        "r2" if settings.STORAGES["default"]["BACKEND"].endswith("S3Storage") else "local"
    )

    return JsonResponse(payload, status=status_code)


@login_required
def home(request):
    """Send logged-in users to their dashboard or onboarding."""
    if request.business is None:
        return redirect("businesses:onboarding")
    return redirect("core:dashboard")


@business_required
def dashboard(request):
    """Main tenant dashboard."""
    business = request.business
    period = request.GET.get("period", "today")
    start, end, label = _resolve_period(period, request)

    # Real, tenant-scoped aggregates. Values from apps not yet built (sales,
    # purchases, expenses, customers) stay 0 until those phases land — never
    # hardcoded. Product/low-stock counts are live as of Phase 2.
    from decimal import Decimal

    from django.db.models import DecimalField, F, Sum, Value
    from django.db.models.functions import Coalesce

    from customers.models import Customer
    from expenses.models import Expense
    from products.models import Product
    from purchases.models import Purchase
    from sales.models import Sale, SaleItem

    active_products = Product.objects.for_business(business).filter(is_active=True)
    active_customers = Customer.objects.for_business(business).filter(is_active=True)

    _zero = Value(Decimal("0"), output_field=DecimalField(max_digits=14, decimal_places=2))

    pending_udhaar = active_customers.filter(current_balance__gt=0).aggregate(
        total=Coalesce(Sum("current_balance"), _zero)
    )["total"]

    # Sales + gross profit for the selected period (real, tenant-scoped).
    period_sales = Sale.objects.for_business(business).filter(
        created_at__gte=start, created_at__lt=end
    )
    sales_agg = period_sales.aggregate(
        revenue=Coalesce(Sum("total"), _zero),
        net_rev=Coalesce(Sum(F("subtotal") - F("order_discount")), _zero),
    )
    cogs = SaleItem.objects.for_business(business).filter(
        sale__created_at__gte=start, sale__created_at__lt=end
    ).aggregate(
        c=Coalesce(Sum(F("cost_price") * F("quantity")), _zero)
    )["c"]
    gross_profit = (sales_agg["net_rev"] or Decimal("0")) - (cogs or Decimal("0"))

    purchases_total = Purchase.objects.for_business(business).filter(
        created_at__gte=start, created_at__lt=end
    ).aggregate(total=Coalesce(Sum("total"), _zero))["total"]

    # Operating expenses for the period (by the date the money was spent).
    # ``end`` may be "now" (same day) or a midnight boundary; subtracting a
    # microsecond gives the correct inclusive last date either way.
    end_date = (end - timedelta(microseconds=1)).date()
    expenses_total = Expense.objects.for_business(business).filter(
        spent_on__gte=start.date(), spent_on__lte=end_date
    ).aggregate(total=Coalesce(Sum("amount"), _zero))["total"]

    # Net profit = gross profit − operating expenses.
    net_profit = gross_profit - (expenses_total or Decimal("0"))

    metrics = {
        "sales_total": sales_agg["revenue"],
        "purchases_total": purchases_total,
        "expenses_total": expenses_total,
        "profit_total": net_profit,
        "total_customers": active_customers.count(),
        "pending_udhaar": pending_udhaar,
        "total_products": active_products.count(),
        "low_stock_count": active_products.filter(
            current_stock__lte=F("min_stock_level")
        ).count(),
    }

    context = {
        "business": business,
        "period": period,
        "period_label": label,
        "period_start": start,
        "period_end": end,
        "period_choices": PERIOD_CHOICES,
        "metrics": metrics,
        "greeting": _greeting(),
    }
    return render(request, "core/dashboard.html", context)


@role_required(
    BusinessMembership.Role.OWNER,
    BusinessMembership.Role.MANAGER,
    BusinessMembership.Role.ACCOUNTANT,
)
def reports(request):
    """Business reports: P&L, sales trend, top products, tax & money position."""

    from decimal import Decimal

    from django.db.models import Count, DecimalField, F, Sum, Value
    from django.db.models.functions import Coalesce, TruncDate, TruncMonth

    from customers.models import Customer
    from expenses.models import Expense
    from purchases.models import Purchase
    from sales.models import Sale, SaleItem
    from suppliers.models import Supplier

    business = request.business
    period = request.GET.get("period", "month")
    start, end, label = _resolve_period(period, request)

    _zero = Value(Decimal("0"), output_field=DecimalField(max_digits=14, decimal_places=2))

    sales = Sale.objects.for_business(business).filter(
        created_at__gte=start, created_at__lt=end
    )
    items = SaleItem.objects.for_business(business).filter(
        sale__created_at__gte=start, sale__created_at__lt=end
    )

    sales_agg = sales.aggregate(
        revenue=Coalesce(Sum("total"), _zero),
        net_rev=Coalesce(Sum(F("subtotal") - F("order_discount")), _zero),
        tax=Coalesce(Sum("tax_total"), _zero),
        count=Count("id"),
    )
    cogs = items.aggregate(c=Coalesce(Sum(F("cost_price") * F("quantity")), _zero))["c"]
    gross_profit = (sales_agg["net_rev"] or Decimal("0")) - (cogs or Decimal("0"))

    end_date = (end - timedelta(microseconds=1)).date()
    expenses_total = Expense.objects.for_business(business).filter(
        spent_on__gte=start.date(), spent_on__lte=end_date
    ).aggregate(t=Coalesce(Sum("amount"), _zero))["t"]
    net_profit = gross_profit - (expenses_total or Decimal("0"))

    purchases_total = Purchase.objects.for_business(business).filter(
        created_at__gte=start, created_at__lt=end
    ).aggregate(t=Coalesce(Sum("total"), _zero))["t"]

    pnl = {
        "revenue": sales_agg["revenue"],
        "net_rev": sales_agg["net_rev"],
        "cogs": cogs,
        "gross_profit": gross_profit,
        "expenses": expenses_total,
        "net_profit": net_profit,
        "tax": sales_agg["tax"],
        "sales_count": sales_agg["count"],
    }

    # Top products by revenue (with quantity), within the period.
    top_products = list(
        items.values("product_name")
        .annotate(
            revenue=Coalesce(Sum("line_total"), _zero),
            qty=Coalesce(Sum("quantity"), Value(Decimal("0"))),
        )
        .order_by("-revenue")[:8]
    )

    # Sales trend: bucket by day for short spans, by month for long ones.
    span_days = (end - start).days
    if span_days > 62:
        buckets = (
            sales.annotate(b=TruncMonth("created_at"))
            .values("b").annotate(total=Coalesce(Sum("total"), _zero)).order_by("b")
        )
        fmt = "%b %Y"
    else:
        buckets = (
            sales.annotate(b=TruncDate("created_at"))
            .values("b").annotate(total=Coalesce(Sum("total"), _zero)).order_by("b")
        )
        fmt = "%d %b"
    trend = [
        {"label": row["b"].strftime(fmt), "total": row["total"]}
        for row in buckets if row["b"]
    ]
    trend_max = max((r["total"] for r in trend), default=Decimal("0")) or Decimal("1")

    # Money position (point-in-time, not period-bound).
    receivables = Customer.objects.for_business(business).filter(
        is_active=True, current_balance__gt=0
    ).aggregate(t=Coalesce(Sum("current_balance"), _zero))["t"]
    payables = Supplier.objects.for_business(business).filter(
        is_active=True, current_balance__gt=0
    ).aggregate(t=Coalesce(Sum("current_balance"), _zero))["t"]

    context = {
        "business": business,
        "period": period,
        "period_label": label,
        "period_start": start,
        "period_end": end,
        "period_choices": PERIOD_CHOICES,
        "pnl": pnl,
        "purchases_total": purchases_total,
        "top_products": top_products,
        "trend": trend,
        "trend_max": trend_max,
        "receivables": receivables,
        "payables": payables,
    }
    return render(request, "core/reports.html", context)


PERIOD_CHOICES = [
    ("today", "Today"),
    ("yesterday", "Yesterday"),
    ("week", "This Week"),
    ("month", "This Month"),
    ("last_month", "Last Month"),
    ("year", "This Year"),
    ("custom", "Custom Range"),
]


def _greeting():
    hour = timezone.localtime().hour
    if hour < 12:
        return "Good Morning"
    if hour < 17:
        return "Good Afternoon"
    return "Good Evening"


def _resolve_period(period, request):
    """Return (start, end, human_label) for a dashboard period filter."""
    now = timezone.localtime()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)

    if period == "yesterday":
        y = today - timedelta(days=1)
        return y, today, "Yesterday"
    if period == "week":
        start = today - timedelta(days=today.weekday())
        return start, now, "This Week"
    if period == "month":
        return today.replace(day=1), now, "This Month"
    if period == "last_month":
        first_this = today.replace(day=1)
        last_month_end = first_this
        last_month_start = (first_this - timedelta(days=1)).replace(day=1)
        return last_month_start, last_month_end, "Last Month"
    if period == "year":
        return today.replace(month=1, day=1), now, "This Year"
    if period == "custom":
        start = _parse_date(request.GET.get("start")) or today
        end = _parse_date(request.GET.get("end")) or now
        return start, end, "Custom Range"
    # default: today
    return today, now, "Today"


def _parse_date(value):
    from django.utils.dateparse import parse_date

    if not value:
        return None
    d = parse_date(value)
    if d is None:
        return None
    return timezone.make_aware(
        timezone.datetime(d.year, d.month, d.day)
    )


# ---------------------------------------------------------------------------
# AI Sahayak (in-process ADK assistant)
# ---------------------------------------------------------------------------


def _assistant_history_qs(request):
    """Stored conversation for the logged-in shopkeeper, oldest first."""
    from core.models import AssistantMessage

    return AssistantMessage.objects.for_business(request.business).filter(
        user=request.user
    )


def _recent_assistant_messages(request):
    """The last N stored messages (chronological), as configured."""
    limit = max(0, int(getattr(settings, "ASSISTANT_HISTORY_MESSAGES", 20)))
    if not limit:
        return []
    # Take the newest `limit` rows, then flip back to reading order.
    newest = list(_assistant_history_qs(request).order_by("-created_at", "-id")[:limit])
    return list(reversed(newest))


def _store_assistant_messages(request, turns):
    """Persist (role, text) turns and prune anything past the retention cap."""
    from core.models import AssistantMessage

    AssistantMessage.objects.bulk_create([
        AssistantMessage(
            business=request.business,
            user=request.user,
            role=role,
            text=text,
        )
        for role, text in turns
        if (text or "").strip()
    ])

    cap = int(getattr(settings, "ASSISTANT_MAX_STORED_MESSAGES", 0) or 0)
    if cap <= 0:
        return
    qs = _assistant_history_qs(request)
    stale_ids = list(
        qs.order_by("-created_at", "-id").values_list("id", flat=True)[cap:]
    )
    if stale_ids:
        qs.filter(id__in=stale_ids).delete()


def _store_assistant_actions(request, prompt, actions):
    """Audit the writes the assistant attempted during one turn."""
    from core.models import AssistantAction

    if not actions:
        return

    AssistantAction.objects.bulk_create([
        AssistantAction(
            business=request.business,
            user=request.user,
            tool=str(action.get("tool") or "")[:80],
            status=str(action.get("status") or AssistantAction.Status.ERROR)[:16],
            arguments=action.get("arguments") or {},
            result=action.get("result") or {},
            prompt=prompt,
        )
        for action in actions
    ])


@business_required
def ai_assistant(request):
    """Chat page for the natural-language AI shop assistant."""
    from core.assistant_images import max_upload_bytes, photos_enabled

    return render(
        request,
        "core/ai_assistant.html",
        {
            "business": request.business,
            "chat_history": [
                {
                    "role": m.role,
                    "text": m.text,
                    "time": timezone.localtime(m.created_at).strftime("%H:%M"),
                }
                for m in _recent_assistant_messages(request)
            ],
            "speech_langs": getattr(settings, "ASSISTANT_SPEECH_LANGS", []),
            "photos_enabled": photos_enabled(),
            "max_image_bytes": max_upload_bytes(),
        },
    )


_UNAVAILABLE_MESSAGE = (
    "AI Sahayak abhi uplabdh nahi hai. Thodi der baad koshish karein."
)
_GENERIC_ERROR_MESSAGE = "Kuch gadbad ho gayi. Dobara koshish karein."
_PHOTO_ONLY_PROMPT = (
    "Is photo ko padhiye aur bataiye ismein kya likha hai. Agar yeh supplier "
    "bill ya khata page hai to uske items/amounts nikaal kar entry ka sujhav dein."
)
_BUSY_MESSAGE = (
    "AI Sahayak abhi doosre sawaalon mein vyast hai. Ek minute baad poochhein."
)


def _rate_limit_message(limited):
    """Tell the shopkeeper how long to wait, using the guard's own window."""
    return (
        f"Bahut saare sawaal ek saath. {limited.retry_after} second baad "
        f"dobara koshish karein."
    )


def _page_context_note(context):
    """Turn the browser's "where am I" hint into one line of context.

    The shopkeeper can ask "is bill ko cancel kar do" while looking at a bill,
    so the agent is told which page they are on. Values come from the client,
    so they are trimmed and stripped of newlines before being used.
    """
    if not isinstance(context, dict):
        return ""

    def clean(value, length):
        return " ".join(str(value or "").split())[:length]

    path = clean(context.get("path"), 200)
    title = clean(context.get("title"), 120)
    if not (path or title):
        return ""
    return (
        f"[Page context: the shopkeeper is currently viewing \"{title}\" at {path}. "
        f"Use this only if it helps answer; otherwise ignore it.]\n"
    )


# Appended to the stored transcript when a turn carried a photo. The image
# itself is never persisted — only the fact that one was sent.
PHOTO_MARKER = "\U0001F4F7"


class ChatRequest:
    """One validated chat turn: what to store, what to send, what was attached."""

    def __init__(self, message, agent_message, image=None, has_photo=False):
        self.message = message
        self.agent_message = agent_message
        self.image = image
        self.has_photo = has_photo

    @property
    def stored_message(self):
        """What goes in the transcript: their words, plus a photo marker."""
        if not self.has_photo:
            return self.message
        return f"{self.message} {PHOTO_MARKER}".strip()


def _read_chat_request(request):
    """Validate a chat POST. Returns (ChatRequest, error_response).

    Accepts JSON, or multipart/form-data when a photo is attached.
    """
    image = None

    if (request.content_type or "").startswith("multipart/"):
        message = (request.POST.get("message") or "").strip()
        raw_context = request.POST.get("context") or ""
        try:
            context = json.loads(raw_context) if raw_context else None
        except ValueError:
            context = None

        upload = request.FILES.get("image")
        if upload is not None:
            from core.assistant_images import InvalidImage, prepare_image

            try:
                image = prepare_image(upload)
            except InvalidImage as exc:
                return None, JsonResponse({"error": str(exc)}, status=400)
    else:
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            return None, JsonResponse({"error": "Invalid request."}, status=400)
        message = (payload.get("message") or "").strip()
        context = payload.get("context")

    # A photo on its own is a complete request; words are optional then.
    if not message and image is None:
        return None, JsonResponse({"error": "Message khaali hai."}, status=400)
    if len(message) > 2000:
        return None, JsonResponse({"error": "Message bahut lamba hai."}, status=400)

    if not message:
        message = _PHOTO_ONLY_PROMPT

    # The context note is prepended for the agent only; the stored transcript
    # keeps the shopkeeper's own words.
    return ChatRequest(
        message=message,
        agent_message=_page_context_note(context) + message,
        image=image,
        has_photo=image is not None,
    ), None


@business_required
@require_POST
def ai_chat_stream(request):
    """Server-sent events for one agent turn: tool steps, then text, then done.

    The browser falls back to :func:`ai_chat` when streaming is unavailable, so
    this endpoint is an enhancement rather than a requirement.
    """
    from core.agent_runner import AgentUnavailable, stream_turn
    from core.assistant_limits import (
        AssistantBusy,
        AssistantRateLimited,
        capacity_slot,
        check_rate_limit,
    )

    chat, error = _read_chat_request(request)
    if error is not None:
        return error

    history = [(m.role, m.text) for m in _recent_assistant_messages(request)]

    def events():
        def pack(payload):
            return f"data: {json.dumps(payload)}\n\n"

        # Refusals are delivered as a normal SSE error event, not an HTTP
        # error, so the browser shows the message instead of retrying the
        # whole turn down the fallback path (which would count again).
        try:
            check_rate_limit(request.business.id)
        except AssistantRateLimited as limited:
            # retry_after lets the browser offer a timed retry instead of a
            # dead end; the wording still comes from the server.
            yield pack({
                "type": "error",
                "message": _rate_limit_message(limited),
                "retry_after": limited.retry_after,
                "retryable": True,
            })
            return

        try:
            with capacity_slot():
                yield from _stream_events(request, chat, history, pack)
        except AssistantBusy:
            yield pack({"type": "error", "message": _BUSY_MESSAGE, "retryable": True})

    response = StreamingHttpResponse(events(), content_type="text/event-stream")
    response["Cache-Control"] = "no-cache"
    # Stop nginx from buffering the stream into one lump at the end.
    response["X-Accel-Buffering"] = "no"
    return response


def _stream_events(request, chat, history, pack):
    """Run one streaming turn, recording it once it completes."""
    from core.agent_runner import AgentUnavailable, stream_turn

    try:
        for event in stream_turn(
            business_id=request.business.id,
            user_id=request.user.id,
            message=chat.agent_message,
            history=history,
            image=chat.image,
        ):
            if event.get("type") != "done":
                yield pack(event)
                continue

            reply = event.get("reply") or ""
            _store_assistant_actions(request, chat.message, event.get("actions") or [])
            _store_assistant_messages(
                request, [("user", chat.stored_message), ("assistant", reply)]
            )
            yield pack({
                "type": "done",
                "reply": reply,
                "pending": event.get("pending"),
                "cards": event.get("cards") or [],
                "suggestions": event.get("suggestions") or [],
            })
    except AgentUnavailable:
        yield pack({"type": "error", "message": _UNAVAILABLE_MESSAGE, "retryable": True})
    except Exception:  # pragma: no cover - defensive; don't leak internals
        import logging

        logging.getLogger(__name__).exception("AI assistant stream failed")
        yield pack({"type": "error", "message": _GENERIC_ERROR_MESSAGE, "retryable": True})


@business_required
@require_POST
def ai_chat(request):
    """JSON endpoint: run one agent turn scoped to the logged-in shopkeeper.

    The agent resolves its data and permissions from THIS user's business and
    membership (never a hardcoded tenant), so every shopkeeper only ever sees
    and changes their own shop's data.
    """
    chat, error = _read_chat_request(request)
    if error is not None:
        return error

    from core.agent_runner import AgentUnavailable, run_turn
    from core.assistant_limits import (
        AssistantBusy,
        AssistantRateLimited,
        capacity_slot,
        check_rate_limit,
    )

    try:
        check_rate_limit(request.business.id)
    except AssistantRateLimited as limited:
        response = JsonResponse(
            {
                "error": _rate_limit_message(limited),
                "retry_after": limited.retry_after,
                "retryable": True,
            },
            status=429,
        )
        response["Retry-After"] = str(limited.retry_after)
        return response

    # Replayed only when this worker has no live session for the user (restart,
    # redeploy, or a different worker picked up the request).
    history = [(m.role, m.text) for m in _recent_assistant_messages(request)]

    try:
        with capacity_slot():
            result = run_turn(
                business_id=request.business.id,
                user_id=request.user.id,
                message=chat.agent_message,
                history=history,
                image=chat.image,
            )
    except AssistantBusy:
        return JsonResponse({"error": _BUSY_MESSAGE, "retryable": True}, status=503)
    except AgentUnavailable:
        return JsonResponse(
            {"error": _UNAVAILABLE_MESSAGE, "retryable": True}, status=503
        )
    except Exception:  # pragma: no cover - defensive; don't leak internals
        import logging

        logging.getLogger(__name__).exception("AI assistant turn failed")
        return JsonResponse(
            {"error": _GENERIC_ERROR_MESSAGE, "retryable": True}, status=500
        )

    reply = result.get("reply") or ""
    _store_assistant_actions(request, chat.message, result.get("actions") or [])
    _store_assistant_messages(
        request,
        [
            ("user", chat.stored_message),
            ("assistant", reply),
        ],
    )

    return JsonResponse({
        "reply": reply,
        "pending": result.get("pending"),
        "cards": result.get("cards") or [],
        "suggestions": result.get("suggestions") or [],
    })


@business_required
@require_POST
def ai_chat_clear(request):
    """Forget this shopkeeper's conversation: stored turns + live agent session."""
    from core.agent_runner import reset_session

    _assistant_history_qs(request).delete()
    reset_session(business_id=request.business.id, user_id=request.user.id)
    return JsonResponse({"cleared": True})
