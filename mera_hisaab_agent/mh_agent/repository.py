"""
Read-only query repository for Mera Hisaab ADK Agent.

Enforces:
1. Every single query is strictly scoped to `business` via `.for_business(business)`.
2. Catalog queries filter `is_active=True`.
3. Read tools return clean Python dictionaries suitable for LLM responses.
"""
from datetime import datetime, time
from decimal import Decimal
from typing import Any, Dict, List, Optional
from django.db.models import F, Q, Sum
from django.utils import timezone

from .context import get_business, require_permission
from .django_setup import init_django

# Marker that ``sales.services.void_sale`` writes into ``Sale.notes``. Kept in one
# place so every report filters voided invoices the same way.
VOID_MARKER = "[VOIDED]"

# Named relative windows understood by ``resolve_period_range``. Anything else
# (including an empty value) means "no lower bound" / all time.
SUPPORTED_PERIODS = ("today", "yesterday", "week", "month", "year", "all")


def _parse_day(value: str):
    """Parse a 'YYYY-MM-DD' string into a date, or return None when unusable."""
    from django.utils.dateparse import parse_date

    raw = (value or "").strip()
    if not raw:
        return None
    return parse_date(raw)


def _start_of(day) -> datetime:
    """Timezone-aware local midnight at the start of ``day``."""
    return timezone.make_aware(datetime.combine(day, time.min), timezone.get_current_timezone())


def resolve_period_range(
    period: str = "today",
    start_date: str = "",
    end_date: str = "",
):
    """Resolve a reporting window into (start, end, label) datetimes.

    An explicit ``start_date``/``end_date`` pair (``YYYY-MM-DD``) always wins over
    ``period``; either side may be omitted for an open-ended range. ``end_date``
    is inclusive for the caller and converted to an exclusive upper bound here.
    Returns ``(start, end, label)`` where start/end may be None.
    """
    explicit_start = _parse_day(start_date)
    explicit_end = _parse_day(end_date)

    if explicit_start or explicit_end:
        start = _start_of(explicit_start) if explicit_start else None
        # Make the user-facing end date inclusive: stop at midnight of the NEXT day.
        end = _start_of(explicit_end + timezone.timedelta(days=1)) if explicit_end else None
        if start and end and end <= start:
            raise ValueError("end_date must not be earlier than start_date.")
        label = f"{explicit_start or 'beginning'} to {explicit_end or 'now'}"
        return start, end, label

    key = (period or "").strip().lower() or "today"
    today = timezone.localdate()

    if key == "today":
        return _start_of(today), None, "today"
    if key == "yesterday":
        yesterday = today - timezone.timedelta(days=1)
        return _start_of(yesterday), _start_of(today), "yesterday"
    if key == "week":
        return _start_of(today - timezone.timedelta(days=6)), None, "last 7 days"
    if key == "month":
        return _start_of(today.replace(day=1)), None, "this month"
    if key == "year":
        return _start_of(today.replace(month=1, day=1)), None, "this year"
    return None, None, "all time"


def _apply_range(qs, start, end, field: str = "created_at"):
    """Filter a queryset to [start, end) on the given datetime field."""
    if start is not None:
        qs = qs.filter(**{f"{field}__gte": start})
    if end is not None:
        qs = qs.filter(**{f"{field}__lt": end})
    return qs


def get_sales_summary(
    period: str = "today",
    start_date: str = "",
    end_date: str = "",
) -> Dict[str, Any]:
    """Return sales totals for a named period or an explicit date range."""
    require_permission("can_view_reports")
    business = get_business()
    init_django()
    from sales.models import Sale

    start, end, label = resolve_period_range(period, start_date, end_date)

    qs = _apply_range(Sale.objects.for_business(business), start, end)
    live = qs.exclude(notes__contains=VOID_MARKER)
    voided = qs.filter(notes__contains=VOID_MARKER)

    total_sales_count = qs.count()
    aggregates = qs.aggregate(
        total_revenue=Sum("total"),
        total_paid=Sum("paid_amount"),
        total_due=Sum("due_amount"),
    )
    net = live.aggregate(
        net_revenue=Sum("total"),
        net_received=Sum("paid_amount"),
        net_due=Sum("due_amount"),
    )
    voided_total = voided.aggregate(amount=Sum("total"))["amount"] or Decimal("0.00")

    currency = business.currency_symbol or "₹"
    return {
        "business": business.name,
        "currency": currency,
        "period": label,
        "period_start": start.isoformat() if start else None,
        "period_end": end.isoformat() if end else None,
        # Gross figures (every invoice, voided ones included) — unchanged meaning.
        "sales_count": total_sales_count,
        "total_revenue": str(aggregates["total_revenue"] or Decimal("0.00")),
        "total_received": str(aggregates["total_paid"] or Decimal("0.00")),
        "total_udhaar_added": str(aggregates["total_due"] or Decimal("0.00")),
        # Net figures exclude voided invoices — use these when reporting to the user.
        "net_sales_count": live.count(),
        "net_revenue": str(net["net_revenue"] or Decimal("0.00")),
        "net_received": str(net["net_received"] or Decimal("0.00")),
        "net_udhaar_added": str(net["net_due"] or Decimal("0.00")),
        "voided_count": voided.count(),
        "voided_amount": str(voided_total),
    }


def list_low_stock_products() -> List[Dict[str, Any]]:
    """List products that have stock less than or equal to their min_stock_level."""
    require_permission("can_manage_inventory")
    business = get_business()
    init_django()
    from products.models import Product

    qs = (
        Product.objects.for_business(business)
        .filter(is_active=True, current_stock__lte=F("min_stock_level"))
        .select_related("category")
        .order_by("current_stock")
    )

    results = []
    for p in qs:
        results.append({
            "id": p.id,
            "name": p.name,
            "sku": p.sku,
            "current_stock": str(p.current_stock),
            "min_stock_level": str(p.min_stock_level),
            "unit": p.unit,
            "selling_price": str(p.selling_price),
            "category": p.category.name if p.category else None,
        })
    return results


def search_products(query: str = "", category_id: Optional[int] = None, limit: int = 20) -> List[Dict[str, Any]]:
    """Search active products by name, SKU, or barcode."""
    business = get_business()
    init_django()
    from products.models import Product

    qs = Product.objects.for_business(business).filter(is_active=True).select_related("category")

    if query:
        q = query.strip()
        qs = qs.filter(
            Q(name__icontains=q) | Q(sku__icontains=q) | Q(barcode__icontains=q)
        )

    if category_id:
        qs = qs.filter(category_id=category_id)

    results = []
    for p in qs[:limit]:
        results.append({
            "id": p.id,
            "name": p.name,
            "sku": p.sku,
            "current_stock": str(p.current_stock),
            "unit": p.unit,
            "selling_price": str(p.selling_price),
            "purchase_price": str(p.purchase_price),
            "category": p.category.name if p.category else None,
            "is_low_stock": p.is_low_stock,
        })
    return results


def get_product_detail(product_id_or_sku: str) -> Optional[Dict[str, Any]]:
    """Get full details of a specific active product."""
    business = get_business()
    init_django()
    from products.models import Product

    identifier = str(product_id_or_sku).strip()
    qs = Product.objects.for_business(business).filter(is_active=True)

    product = None
    if identifier.isdigit():
        product = qs.filter(pk=int(identifier)).first()
    if not product:
        product = qs.filter(Q(sku__iexact=identifier) | Q(name__iexact=identifier)).first()

    if not product:
        return None

    return {
        "id": product.id,
        "name": product.name,
        "sku": product.sku,
        "barcode": product.barcode,
        "brand": product.brand,
        "category": product.category.name if product.category else None,
        "unit": product.unit,
        "current_stock": str(product.current_stock),
        "min_stock_level": str(product.min_stock_level),
        "purchase_price": str(product.purchase_price),
        "selling_price": str(product.selling_price),
        "tax_percent": str(product.tax_percent),
        "is_low_stock": product.is_low_stock,
        "stock_value": str(product.stock_value),
    }


def search_customers(query: str = "", limit: int = 20) -> List[Dict[str, Any]]:
    """Search active customers by name or phone number."""
    require_permission("can_manage_customers")
    business = get_business()
    init_django()
    from customers.models import Customer

    qs = Customer.objects.for_business(business).filter(is_active=True)
    if query:
        q = query.strip()
        qs = qs.filter(Q(name__icontains=q) | Q(phone__icontains=q))

    results = []
    for c in qs[:limit]:
        results.append({
            "id": c.id,
            "name": c.name,
            "phone": c.phone,
            "current_balance": str(c.current_balance),
            "has_udhaar": c.has_udhaar,
            "credit_limit": str(c.credit_limit),
        })
    return results


def list_pending_udhaar(limit: int = 20) -> List[Dict[str, Any]]:
    """List all customers who currently owe money to the shop (ordered by highest balance first)."""
    require_permission("can_manage_customers")
    business = get_business()
    init_django()
    from customers.models import Customer

    qs = (
        Customer.objects.for_business(business)
        .filter(is_active=True, current_balance__gt=0)
        .order_by("-current_balance")[:limit]
    )

    results = []
    for c in qs:
        results.append({
            "id": c.id,
            "name": c.name,
            "phone": c.phone,
            "current_balance": str(c.current_balance),
            "whatsapp_reminder_url": c.whatsapp_reminder_url(business),
        })
    return results


def get_customer_detail(customer_id_or_name: str) -> Optional[Dict[str, Any]]:
    """Get full details of a customer including recent ledger transactions."""
    require_permission("can_manage_customers")
    business = get_business()
    init_django()
    from customers.models import Customer

    identifier = str(customer_id_or_name).strip()
    qs = Customer.objects.for_business(business).filter(is_active=True)

    customer = None
    if identifier.isdigit():
        customer = qs.filter(pk=int(identifier)).first()
    if not customer:
        customer = qs.filter(Q(name__iexact=identifier) | Q(phone__iexact=identifier)).first()
    if not customer:
        # Partial match fallback
        customer = qs.filter(name__icontains=identifier).first()

    if not customer:
        return None

    # Get last 5 ledger entries
    ledger = []
    for entry in customer.ledger_entries.order_by("-created_at")[:5]:
        ledger.append({
            "entry_type": entry.entry_type,
            "amount": str(entry.amount),
            "balance_after": str(entry.balance_after),
            "description": entry.description,
            "created_at": entry.created_at.strftime("%Y-%m-%d %H:%M"),
        })

    return {
        "id": customer.id,
        "name": customer.name,
        "phone": customer.phone,
        "email": customer.email,
        "address": customer.address,
        "current_balance": str(customer.current_balance),
        "credit_limit": str(customer.credit_limit),
        "has_udhaar": customer.has_udhaar,
        "whatsapp_reminder_url": customer.whatsapp_reminder_url(business),
        "recent_entries": ledger,
    }


def list_recent_sales(limit: int = 10) -> List[Dict[str, Any]]:
    """List recent invoices/sales for the shop."""
    require_permission("can_access_pos")
    business = get_business()
    init_django()
    from sales.models import Sale

    qs = (
        Sale.objects.for_business(business)
        .select_related("customer")
        .order_by("-created_at")[:limit]
    )

    results = []
    for s in qs:
        results.append({
            "id": s.id,
            "invoice_number": s.invoice_number,
            "total": str(s.total),
            "paid_amount": str(s.paid_amount),
            "due_amount": str(s.due_amount),
            "payment_status": s.payment_status,
            "customer": s.customer.name if s.customer else "Walk-in",
            "created_at": s.created_at.strftime("%Y-%m-%d %H:%M"),
            "is_voided": "[VOIDED]" in (s.notes or ""),
        })
    return results


def get_sale_detail(invoice_number_or_id: str) -> Optional[Dict[str, Any]]:
    """Get full details of a specific invoice including items and payments."""
    require_permission("can_access_pos")
    business = get_business()
    init_django()
    from sales.models import Sale

    identifier = str(invoice_number_or_id).strip()
    qs = Sale.objects.for_business(business)

    sale = None
    if identifier.isdigit():
        sale = qs.filter(pk=int(identifier)).first()
    if not sale:
        sale = qs.filter(invoice_number__iexact=identifier).first()

    if not sale:
        return None

    items = []
    for item in sale.items.all():
        items.append({
            "product_name": item.product_name,
            "quantity": str(item.quantity),
            "unit_price": str(item.unit_price),
            "line_total": str(item.line_total),
        })

    payments = []
    for p in sale.payments.all():
        payments.append({
            "direction": p.direction,
            "method": p.method.name,
            "amount": str(p.amount),
        })

    return {
        "id": sale.id,
        "invoice_number": sale.invoice_number,
        "customer": sale.customer.name if sale.customer else "Walk-in",
        "subtotal": str(sale.subtotal),
        "discount_total": str(sale.discount_total),
        "tax_total": str(sale.tax_total),
        "total": str(sale.total),
        "paid_amount": str(sale.paid_amount),
        "due_amount": str(sale.due_amount),
        "payment_status": sale.payment_status,
        "notes": sale.notes,
        "is_voided": "[VOIDED]" in (sale.notes or ""),
        "created_at": sale.created_at.strftime("%Y-%m-%d %H:%M"),
        "items": items,
        "payments": payments,
    }



def get_top_selling_products(
    period: str = "week",
    start_date: str = "",
    end_date: str = "",
    sort_by: str = "quantity",
    limit: int = 10,
) -> Dict[str, Any]:
    """Rank the shop's best-selling products over a period or explicit date range.

    Voided invoices are excluded. Ranking is by units sold ('quantity') or by
    money earned ('revenue'). Current stock is attached so the shopkeeper can
    see straight away what needs reordering.
    """
    require_permission("can_view_reports")
    business = get_business()
    init_django()
    from django.db.models import Count
    from products.models import Product
    from sales.models import SaleItem

    start, end, label = resolve_period_range(period, start_date, end_date)

    order_field = "total_revenue" if str(sort_by).strip().lower() == "revenue" else "total_quantity"
    try:
        limit = max(1, min(int(limit), 50))
    except (TypeError, ValueError):
        limit = 10

    qs = SaleItem.objects.for_business(business).exclude(
        sale__notes__contains=VOID_MARKER
    )
    qs = _apply_range(qs, start, end, field="sale__created_at")

    rows = list(
        qs.values("product_id", "product_name")
        .annotate(
            total_quantity=Sum("quantity"),
            total_revenue=Sum("line_total"),
            times_sold=Count("id"),
        )
        .order_by(f"-{order_field}")[:limit]
    )

    # One extra query to enrich the ranked rows with live catalog data.
    product_ids = [r["product_id"] for r in rows if r["product_id"]]
    catalog = {
        p.id: p
        for p in Product.objects.for_business(business).filter(id__in=product_ids)
    } if product_ids else {}

    products = []
    for rank, row in enumerate(rows, start=1):
        product = catalog.get(row["product_id"])
        products.append({
            "rank": rank,
            "product_id": row["product_id"],
            "name": row["product_name"],
            "quantity_sold": str(row["total_quantity"] or Decimal("0")),
            "revenue": str(row["total_revenue"] or Decimal("0.00")),
            "times_sold": row["times_sold"],
            "unit": product.unit if product else None,
            "current_stock": str(product.current_stock) if product else None,
            "is_low_stock": product.is_low_stock if product else None,
        })

    return {
        "business": business.name,
        "currency": business.currency_symbol or "₹",
        "period": label,
        "period_start": start.isoformat() if start else None,
        "period_end": end.isoformat() if end else None,
        "sorted_by": "revenue" if order_field == "total_revenue" else "quantity",
        "count": len(products),
        "products": products,
    }


# ---------------------------------------------------------------------------
# Expenses (kharcha)
# ---------------------------------------------------------------------------


def list_expenses(
    period: str = "month",
    start_date: str = "",
    end_date: str = "",
    category: str = "",
    limit: int = 20,
) -> Dict[str, Any]:
    """Expenses for a period, with a per-category breakdown and grand total."""
    require_permission("can_manage_expenses")
    business = get_business()
    init_django()
    from expenses.models import Expense

    start, end, label = resolve_period_range(period, start_date, end_date)

    qs = Expense.objects.for_business(business).select_related("category", "method")
    # Expense.spent_on is a DATE, so compare against the local calendar days.
    if start is not None:
        qs = qs.filter(spent_on__gte=timezone.localtime(start).date())
    if end is not None:
        qs = qs.filter(spent_on__lt=timezone.localtime(end).date())
    if category:
        qs = qs.filter(category__name__icontains=category.strip())

    total = qs.aggregate(amount=Sum("amount"))["amount"] or Decimal("0.00")

    by_category = [
        {"category": row["category__name"], "amount": str(row["amount"] or Decimal("0.00"))}
        for row in qs.values("category__name")
        .annotate(amount=Sum("amount"))
        .order_by("-amount")
    ]

    recent = [
        {
            "id": e.id,
            "amount": str(e.amount),
            "category": e.category.name if e.category else None,
            "method": e.method.name if e.method else None,
            "spent_on": e.spent_on.isoformat(),
            "note": e.note,
        }
        for e in qs.order_by("-spent_on", "-id")[:limit]
    ]

    return {
        "business": business.name,
        "currency": business.currency_symbol or "₹",
        "period": label,
        "total_expense": str(total),
        "count": qs.count(),
        "by_category": by_category,
        "expenses": recent,
    }


# ---------------------------------------------------------------------------
# Suppliers (vendor / wholesaler)
# ---------------------------------------------------------------------------


def search_suppliers(query: str = "", limit: int = 20) -> List[Dict[str, Any]]:
    """Search active suppliers by name, phone or GST number."""
    require_permission("can_manage_suppliers")
    business = get_business()
    init_django()
    from suppliers.models import Supplier

    qs = Supplier.objects.for_business(business).filter(is_active=True)
    if query:
        q = query.strip()
        qs = qs.filter(
            Q(name__icontains=q) | Q(phone__icontains=q) | Q(gst_number__icontains=q)
        )

    return [
        {
            "id": s.id,
            "name": s.name,
            "phone": s.phone,
            "current_balance": str(s.current_balance),
            "gst_number": s.gst_number,
        }
        for s in qs[:limit]
    ]


def list_supplier_dues(limit: int = 20) -> List[Dict[str, Any]]:
    """Suppliers the shop still owes money to, largest payable first."""
    require_permission("can_manage_suppliers")
    business = get_business()
    init_django()
    from suppliers.models import Supplier

    qs = (
        Supplier.objects.for_business(business)
        .filter(is_active=True, current_balance__gt=0)
        .order_by("-current_balance")[:limit]
    )

    return [
        {
            "id": s.id,
            "name": s.name,
            "phone": s.phone,
            "amount_payable": str(s.current_balance),
        }
        for s in qs
    ]


def get_supplier_detail(supplier_id_or_name: str) -> Optional[Dict[str, Any]]:
    """Full supplier profile with their most recent ledger entries."""
    require_permission("can_manage_suppliers")
    business = get_business()
    init_django()
    from suppliers.models import Supplier

    identifier = str(supplier_id_or_name).strip()
    qs = Supplier.objects.for_business(business).filter(is_active=True)

    supplier = None
    if identifier.isdigit():
        supplier = qs.filter(pk=int(identifier)).first()
    if not supplier:
        supplier = qs.filter(Q(name__iexact=identifier) | Q(phone__iexact=identifier)).first()
    if not supplier:
        supplier = qs.filter(name__icontains=identifier).first()
    if not supplier:
        return None

    ledger = [
        {
            "entry_type": entry.entry_type,
            "amount": str(entry.amount),
            "balance_after": str(entry.balance_after),
            "description": entry.description,
            "created_at": entry.created_at.strftime("%Y-%m-%d %H:%M"),
        }
        for entry in supplier.ledger_entries.order_by("-created_at")[:5]
    ]

    return {
        "id": supplier.id,
        "name": supplier.name,
        "phone": supplier.phone,
        "email": supplier.email,
        "address": supplier.address,
        "gst_number": supplier.gst_number,
        "amount_payable": str(supplier.current_balance),
        "recent_entries": ledger,
    }


# ---------------------------------------------------------------------------
# Purchases (maal kharidna / stock-in)
# ---------------------------------------------------------------------------


def list_recent_purchases(limit: int = 10) -> List[Dict[str, Any]]:
    """Most recent purchase bills recorded for the shop."""
    require_permission("can_manage_inventory")
    business = get_business()
    init_django()
    from purchases.models import Purchase

    qs = (
        Purchase.objects.for_business(business)
        .select_related("supplier")
        .order_by("-created_at")[:limit]
    )

    return [
        {
            "id": p.id,
            "number": p.number,
            "supplier": p.supplier.name if p.supplier else "Unknown",
            "supplier_invoice": p.supplier_invoice,
            "total": str(p.total),
            "paid_amount": str(p.paid_amount),
            "due_amount": str(p.due_amount),
            "payment_status": p.payment_status,
            "created_at": p.created_at.strftime("%Y-%m-%d %H:%M"),
        }
        for p in qs
    ]


def get_purchase_detail(number_or_id: str) -> Optional[Dict[str, Any]]:
    """Full detail of one purchase bill, including its line items."""
    require_permission("can_manage_inventory")
    business = get_business()
    init_django()
    from purchases.models import Purchase

    identifier = str(number_or_id).strip()
    qs = Purchase.objects.for_business(business).select_related("supplier")

    purchase = None
    if identifier.isdigit():
        purchase = qs.filter(pk=int(identifier)).first()
    if not purchase:
        purchase = qs.filter(number__iexact=identifier).first()
    if not purchase:
        purchase = qs.filter(supplier_invoice__iexact=identifier).first()
    if not purchase:
        return None

    items = [
        {
            "product_name": item.product_name,
            "quantity": str(item.quantity),
            "unit_cost": str(item.unit_cost),
            "line_total": str(item.line_total),
        }
        for item in purchase.items.all()
    ]

    return {
        "id": purchase.id,
        "number": purchase.number,
        "supplier": purchase.supplier.name if purchase.supplier else "Unknown",
        "supplier_invoice": purchase.supplier_invoice,
        "subtotal": str(purchase.subtotal),
        "tax_total": str(purchase.tax_total),
        "total": str(purchase.total),
        "paid_amount": str(purchase.paid_amount),
        "due_amount": str(purchase.due_amount),
        "payment_status": purchase.payment_status,
        "notes": purchase.notes,
        "created_at": purchase.created_at.strftime("%Y-%m-%d %H:%M"),
        "items": items,
    }
