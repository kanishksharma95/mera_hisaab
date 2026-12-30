"""
Write operations for Mera Hisaab ADK Agent.

STRICT DISCIPLINE:
1. Agent NEVER writes to the DB directly (no .save(), .create(), .update(), .delete(), raw SQL).
2. ALL writes strictly route through the respective Django app services (services.py).
3. All operations are tenant-scoped and pass actor user to the service.
"""
from decimal import Decimal
from typing import Any, Dict, List, Optional
from django.db.models import Q

from .context import get_actor, get_business, require_permission
from .django_setup import init_django


def record_sale(
    *,
    items: List[Dict[str, Any]],
    customer_id_or_name: Optional[str] = None,
    cash_amount: float = 0.0,
    upi_amount: float = 0.0,
    order_discount: float = 0.0,
    notes: str = "",
) -> Dict[str, Any]:
    """Create a sale atomically through sales.services.create_sale.
    
    `items` format: [{"product_id_or_name": "...", "quantity": 2, "unit_price": 50.0}]
    """
    require_permission("can_access_pos")
    business = get_business()
    actor = get_actor()
    init_django()

    from customers.models import Customer
    from payments.models import PaymentMethod
    from products.models import Product
    from sales.services import create_sale

    # 1. Resolve Customer if provided
    customer = None
    if customer_id_or_name:
        cid = str(customer_id_or_name).strip()
        qs = Customer.objects.for_business(business).filter(is_active=True)
        if cid.isdigit():
            customer = qs.filter(pk=int(cid)).first()
        if not customer:
            customer = qs.filter(Q(name__iexact=cid) | Q(phone__iexact=cid)).first()
        if not customer:
            customer = qs.filter(name__icontains=cid).first()
        if not customer:
            raise ValueError(f"Customer '{customer_id_or_name}' not found for this shop.")

    # 2. Resolve items
    service_items = []
    for item in items:
        p_ref = str(item.get("product_id_or_name") or item.get("product") or "").strip()
        p_qs = Product.objects.for_business(business).filter(is_active=True)
        product = None
        if p_ref.isdigit():
            product = p_qs.filter(pk=int(p_ref)).first()
        if not product:
            product = p_qs.filter(Q(name__iexact=p_ref) | Q(sku__iexact=p_ref) | Q(barcode__iexact=p_ref)).first()
        if not product:
            product = p_qs.filter(name__icontains=p_ref).first()
        if not product:
            raise ValueError(f"Product '{p_ref}' not found in active inventory.")

        qty = Decimal(str(item.get("quantity", 1)))
        price = item.get("unit_price")
        unit_price = Decimal(str(price)) if price is not None else product.selling_price
        discount = Decimal(str(item.get("discount", 0) or 0))

        service_items.append({
            "product": product,
            "quantity": qty,
            "unit_price": unit_price,
            "discount": discount,
        })

    # 3. Resolve payments
    payments = []
    if cash_amount and Decimal(str(cash_amount)) > 0:
        cash_method = PaymentMethod.objects.for_business(business).filter(code="cash").first()
        if not cash_method:
            cash_method = PaymentMethod.objects.for_business(business).filter(name__icontains="cash").first()
        if cash_method:
            payments.append({"method": cash_method, "amount": Decimal(str(cash_amount))})

    if upi_amount and Decimal(str(upi_amount)) > 0:
        upi_method = PaymentMethod.objects.for_business(business).filter(code="upi").first()
        if not upi_method:
            upi_method = PaymentMethod.objects.for_business(business).filter(name__icontains="upi").first()
        if upi_method:
            payments.append({"method": upi_method, "amount": Decimal(str(upi_amount))})

    # 4. Invoke service
    sale = create_sale(
        business=business,
        user=actor,
        items=service_items,
        customer=customer,
        order_discount=Decimal(str(order_discount or 0)),
        payments=payments,
        notes=notes or "Created via ADK Agent",
    )

    return {
        "id": sale.id,
        "invoice_number": sale.invoice_number,
        "total": str(sale.total),
        "paid_amount": str(sale.paid_amount),
        "due_amount": str(sale.due_amount),
        "payment_status": sale.payment_status,
        "customer": sale.customer.name if sale.customer else "Walk-in",
    }


def record_customer_payment(
    *,
    customer_id_or_name: str,
    amount: float,
    method: str = "Cash",
    description: str = "",
) -> Dict[str, Any]:
    """Record payment received from a customer to reduce their pending udhaar."""
    require_permission("can_manage_customers")
    business = get_business()
    actor = get_actor()
    init_django()

    from customers.models import Customer
    from customers.services import record_payment

    cid = str(customer_id_or_name).strip()
    qs = Customer.objects.for_business(business).filter(is_active=True)
    customer = None
    if cid.isdigit():
        customer = qs.filter(pk=int(cid)).first()
    if not customer:
        customer = qs.filter(Q(name__iexact=cid) | Q(phone__iexact=cid)).first()
    if not customer:
        customer = qs.filter(name__icontains=cid).first()
    if not customer:
        raise ValueError(f"Customer '{customer_id_or_name}' not found.")

    dec_amount = Decimal(str(amount))
    if dec_amount <= 0:
        raise ValueError("Payment amount must be positive.")

    entry = record_payment(
        customer=customer,
        amount=dec_amount,
        method=method or "Cash",
        description=description or "Payment received via ADK Agent",
        user=actor,
    )
    customer.refresh_from_db()

    return {
        "customer_id": customer.id,
        "customer_name": customer.name,
        "amount_paid": str(dec_amount),
        "new_balance": str(customer.current_balance),
        "reference": entry.reference or f"payment:{entry.id}",
    }


def record_customer_charge(
    *,
    customer_id_or_name: str,
    amount: float,
    description: str = "",
) -> Dict[str, Any]:
    """Record manual udhaar / debit charge against a customer."""
    require_permission("can_manage_customers")
    business = get_business()
    actor = get_actor()
    init_django()

    from customers.models import Customer
    from customers.services import record_charge

    cid = str(customer_id_or_name).strip()
    qs = Customer.objects.for_business(business).filter(is_active=True)
    customer = None
    if cid.isdigit():
        customer = qs.filter(pk=int(cid)).first()
    if not customer:
        customer = qs.filter(Q(name__iexact=cid) | Q(phone__iexact=cid)).first()
    if not customer:
        customer = qs.filter(name__icontains=cid).first()
    if not customer:
        raise ValueError(f"Customer '{customer_id_or_name}' not found.")

    dec_amount = Decimal(str(amount))
    if dec_amount <= 0:
        raise ValueError("Charge amount must be positive.")

    entry = record_charge(
        customer=customer,
        amount=dec_amount,
        description=description or "Manual udhaar added via ADK Agent",
        user=actor,
    )
    customer.refresh_from_db()

    return {
        "customer_id": customer.id,
        "customer_name": customer.name,
        "charge_amount": str(dec_amount),
        "new_balance": str(customer.current_balance),
        "reference": entry.reference or f"charge:{entry.id}",
    }


def create_new_customer(
    *,
    name: str,
    phone: str = "",
    email: str = "",
    address: str = "",
    credit_limit: float = 0.0,
    notes: str = "",
) -> Dict[str, Any]:
    """Create a new customer profile via customers.services.create_customer."""
    require_permission("can_manage_customers")
    business = get_business()
    actor = get_actor()
    init_django()

    from customers.services import create_customer

    customer = create_customer(
        business=business,
        name=name,
        phone=phone,
        email=email,
        address=address,
        credit_limit=Decimal(str(credit_limit or 0)),
        notes=notes,
        user=actor,
    )

    return {
        "id": customer.id,
        "name": customer.name,
        "phone": customer.phone,
        "current_balance": str(customer.current_balance),
        "credit_limit": str(customer.credit_limit),
    }


def update_existing_customer(
    *,
    customer_id_or_name: str,
    name: Optional[str] = None,
    phone: Optional[str] = None,
    email: Optional[str] = None,
    address: Optional[str] = None,
    credit_limit: Optional[float] = None,
    notes: Optional[str] = None,
) -> Dict[str, Any]:
    """Update profile details of an existing customer via customers.services.update_customer."""
    require_permission("can_manage_customers")
    business = get_business()
    actor = get_actor()
    init_django()

    from customers.models import Customer
    from customers.services import update_customer

    cid = str(customer_id_or_name).strip()
    qs = Customer.objects.for_business(business).filter(is_active=True)
    customer = None
    if cid.isdigit():
        customer = qs.filter(pk=int(cid)).first()
    if not customer:
        customer = qs.filter(Q(name__iexact=cid) | Q(phone__iexact=cid)).first()
    if not customer:
        customer = qs.filter(name__icontains=cid).first()
    if not customer:
        raise ValueError(f"Customer '{customer_id_or_name}' not found.")

    dec_limit = Decimal(str(credit_limit)) if credit_limit is not None else None
    updated = update_customer(
        customer=customer,
        name=name,
        phone=phone,
        email=email,
        address=address,
        credit_limit=dec_limit,
        notes=notes,
        user=actor,
    )

    return {
        "id": updated.id,
        "name": updated.name,
        "phone": updated.phone,
        "credit_limit": str(updated.credit_limit),
        "current_balance": str(updated.current_balance),
    }


def deactivate_existing_customer(*, customer_id_or_name: str) -> Dict[str, Any]:
    """Soft-delete an active customer via customers.services.deactivate_customer."""
    require_permission("can_manage_customers")
    business = get_business()
    actor = get_actor()
    init_django()

    from customers.models import Customer
    from customers.services import deactivate_customer

    cid = str(customer_id_or_name).strip()
    qs = Customer.objects.for_business(business).filter(is_active=True)
    customer = None
    if cid.isdigit():
        customer = qs.filter(pk=int(cid)).first()
    if not customer:
        customer = qs.filter(Q(name__iexact=cid) | Q(phone__iexact=cid)).first()
    if not customer:
        customer = qs.filter(name__icontains=cid).first()
    if not customer:
        raise ValueError(f"Customer '{customer_id_or_name}' not found.")

    deactivate_customer(customer=customer, user=actor)
    return {"id": customer.id, "name": customer.name, "is_active": False}


def create_new_product(
    *,
    name: str,
    selling_price: float,
    purchase_price: float = 0.0,
    sku: str = "",
    barcode: str = "",
    category_name: Optional[str] = None,
    brand: str = "",
    unit: str = "pcs",
    opening_stock: float = 0.0,
    min_stock_level: float = 0.0,
    tax_percent: float = 0.0,
) -> Dict[str, Any]:
    """Create a new product via products.services.create_product."""
    require_permission("can_manage_inventory")
    business = get_business()
    actor = get_actor()
    init_django()

    from products.models import ProductCategory
    from products.services import create_category, create_product

    category = None
    if category_name:
        cname = category_name.strip()
        cat = ProductCategory.objects.for_business(business).filter(name__iexact=cname).first()
        if not cat:
            cat = create_category(business=business, name=cname, user=actor)
        category = cat

    prod = create_product(
        business=business,
        name=name,
        sku=sku or "",
        barcode=barcode or "",
        category=category,
        brand=brand or "",
        purchase_price=Decimal(str(purchase_price or 0)),
        selling_price=Decimal(str(selling_price or 0)),
        tax_percent=Decimal(str(tax_percent or 0)),
        unit=unit or "pcs",
        min_stock_level=Decimal(str(min_stock_level or 0)),
        opening_stock=Decimal(str(opening_stock or 0)),
        user=actor,
    )

    return {
        "id": prod.id,
        "name": prod.name,
        "sku": prod.sku,
        "selling_price": str(prod.selling_price),
        "current_stock": str(prod.current_stock),
        "unit": prod.unit,
        "category": prod.category.name if prod.category else None,
    }


def update_existing_product(
    *,
    product_id_or_sku: str,
    name: Optional[str] = None,
    selling_price: Optional[float] = None,
    purchase_price: Optional[float] = None,
    sku: Optional[str] = None,
    min_stock_level: Optional[float] = None,
    unit: Optional[str] = None,
) -> Dict[str, Any]:
    """Update catalog attributes of an existing product via products.services.update_product."""
    require_permission("can_manage_inventory")
    business = get_business()
    actor = get_actor()
    init_django()

    from products.models import Product
    from products.services import update_product

    pid = str(product_id_or_sku).strip()
    qs = Product.objects.for_business(business).filter(is_active=True)
    product = None
    if pid.isdigit():
        product = qs.filter(pk=int(pid)).first()
    if not product:
        product = qs.filter(Q(sku__iexact=pid) | Q(name__iexact=pid)).first()
    if not product:
        product = qs.filter(name__icontains=pid).first()
    if not product:
        raise ValueError(f"Product '{product_id_or_sku}' not found.")

    dec_sp = Decimal(str(selling_price)) if selling_price is not None else None
    dec_pp = Decimal(str(purchase_price)) if purchase_price is not None else None
    dec_msl = Decimal(str(min_stock_level)) if min_stock_level is not None else None

    updated = update_product(
        product=product,
        name=name,
        sku=sku,
        purchase_price=dec_pp,
        selling_price=dec_sp,
        min_stock_level=dec_msl,
        unit=unit,
        user=actor,
    )

    return {
        "id": updated.id,
        "name": updated.name,
        "sku": updated.sku,
        "selling_price": str(updated.selling_price),
        "purchase_price": str(updated.purchase_price),
        "current_stock": str(updated.current_stock),
    }


def deactivate_existing_product(*, product_id_or_sku: str) -> Dict[str, Any]:
    """Soft-delete an active product via products.services.deactivate_product."""
    require_permission("can_manage_inventory")
    business = get_business()
    actor = get_actor()
    init_django()

    from products.models import Product
    from products.services import deactivate_product

    pid = str(product_id_or_sku).strip()
    qs = Product.objects.for_business(business).filter(is_active=True)
    product = None
    if pid.isdigit():
        product = qs.filter(pk=int(pid)).first()
    if not product:
        product = qs.filter(Q(sku__iexact=pid) | Q(name__iexact=pid)).first()
    if not product:
        product = qs.filter(name__icontains=pid).first()
    if not product:
        raise ValueError(f"Product '{product_id_or_sku}' not found.")

    deactivate_product(product=product, user=actor)
    return {"id": product.id, "name": product.name, "is_active": False}


def void_existing_sale(*, invoice_number_or_id: str, reason: str = "") -> Dict[str, Any]:
    """Void a sale and reverse its stock, ledger, and payments atomically via sales.services.void_sale."""
    require_permission("can_access_pos")
    business = get_business()
    actor = get_actor()
    init_django()

    from sales.services import void_sale

    sale = void_sale(
        business=business,
        sale=invoice_number_or_id,
        user=actor,
        reason=reason,
    )

    return {
        "id": sale.id,
        "invoice_number": sale.invoice_number,
        "is_voided": True,
        "total_reversed": str(sale.total),
        "notes": sale.notes,
    }



# ---------------------------------------------------------------------------
# Shared resolvers
# ---------------------------------------------------------------------------


def _resolve_payment_method(business, name_or_code: str):
    """Find one of the shop's payment methods by code or name.

    Methods are per-business and editable, so nothing is assumed about which
    ones exist — the caller gets a clear error listing the real options.
    """
    init_django()
    from payments.models import PaymentMethod

    ref = (name_or_code or "").strip()
    qs = PaymentMethod.objects.for_business(business).filter(is_active=True)
    if not ref:
        return None

    method = qs.filter(Q(code__iexact=ref) | Q(name__iexact=ref)).first()
    if not method:
        method = qs.filter(Q(code__icontains=ref) | Q(name__icontains=ref)).first()
    if not method:
        available = ", ".join(qs.values_list("name", flat=True)) or "none configured"
        raise ValueError(
            f"Payment method '{name_or_code}' not found for this shop. Available: {available}."
        )
    return method


def _resolve_supplier(business, supplier_id_or_name: str):
    """Find an active supplier by id, exact name/phone, then partial name."""
    init_django()
    from suppliers.models import Supplier

    ref = str(supplier_id_or_name or "").strip()
    qs = Supplier.objects.for_business(business).filter(is_active=True)

    supplier = None
    if ref.isdigit():
        supplier = qs.filter(pk=int(ref)).first()
    if not supplier:
        supplier = qs.filter(Q(name__iexact=ref) | Q(phone__iexact=ref)).first()
    if not supplier:
        supplier = qs.filter(name__icontains=ref).first()
    if not supplier:
        raise ValueError(f"Supplier '{supplier_id_or_name}' not found for this shop.")
    return supplier


# ---------------------------------------------------------------------------
# Expenses
# ---------------------------------------------------------------------------


def record_new_expense(
    *,
    category_name: str,
    amount: float,
    method: str = "",
    spent_on: str = "",
    note: str = "",
) -> Dict[str, Any]:
    """Book a shop expense through expenses.services.record_expense."""
    require_permission("can_manage_expenses")
    business = get_business()
    actor = get_actor()
    init_django()

    from django.utils.dateparse import parse_date
    from expenses.models import ExpenseCategory
    from expenses.services import record_expense

    ref = (category_name or "").strip()
    categories = ExpenseCategory.objects.for_business(business).filter(is_active=True)
    category = categories.filter(name__iexact=ref).first() if ref else None
    if not category and ref:
        category = categories.filter(name__icontains=ref).first()
    if not category:
        available = ", ".join(categories.values_list("name", flat=True)) or "none configured"
        raise ValueError(
            f"Expense category '{category_name}' not found. Available: {available}."
        )

    payment_method = _resolve_payment_method(business, method) if method else None

    day = parse_date(spent_on.strip()) if spent_on else None
    if spent_on and day is None:
        raise ValueError(f"'{spent_on}' is not a valid date. Use YYYY-MM-DD.")

    expense = record_expense(
        business=business,
        category=category,
        amount=Decimal(str(amount)),
        method=payment_method,
        spent_on=day,
        note=note,
        user=actor,
    )

    return {
        "id": expense.id,
        "amount": str(expense.amount),
        "category": category.name,
        "method": payment_method.name if payment_method else None,
        "spent_on": expense.spent_on.isoformat(),
        "note": expense.note,
    }


# ---------------------------------------------------------------------------
# Suppliers
# ---------------------------------------------------------------------------


def create_new_supplier(
    *,
    name: str,
    phone: str = "",
    email: str = "",
    address: str = "",
    gst_number: str = "",
    notes: str = "",
) -> Dict[str, Any]:
    """Add a supplier to the shop's vendor list."""
    require_permission("can_manage_suppliers")
    business = get_business()
    init_django()

    from suppliers.services import create_supplier

    supplier = create_supplier(
        business=business,
        name=name,
        phone=phone,
        email=email,
        address=address,
        gst_number=gst_number,
        notes=notes,
    )

    return {
        "id": supplier.id,
        "name": supplier.name,
        "phone": supplier.phone,
        "amount_payable": str(supplier.current_balance),
    }


def record_supplier_payment(
    *,
    supplier_id_or_name: str,
    amount: float,
    method: str = "",
    description: str = "",
) -> Dict[str, Any]:
    """Pay a supplier through suppliers.services.record_payment (reduces payable)."""
    require_permission("can_manage_suppliers")
    business = get_business()
    actor = get_actor()
    init_django()

    from suppliers.services import record_payment

    supplier = _resolve_supplier(business, supplier_id_or_name)
    entry = record_payment(
        supplier=supplier,
        amount=Decimal(str(amount)),
        description=description,
        method=(method or "").strip(),
        user=actor,
    )

    supplier.refresh_from_db()
    return {
        "supplier": supplier.name,
        "amount_paid": str(entry.amount),
        "balance_after": str(entry.balance_after),
        "amount_payable": str(supplier.current_balance),
    }


# ---------------------------------------------------------------------------
# Purchases
# ---------------------------------------------------------------------------


def record_new_purchase(
    *,
    items: List[Dict[str, Any]],
    supplier_id_or_name: Optional[str] = None,
    cash_amount: float = 0.0,
    payment_method: str = "",
    order_discount: float = 0.0,
    supplier_invoice: str = "",
    notes: str = "",
) -> Dict[str, Any]:
    """Record incoming stock through purchases.services.create_purchase.

    `items` format: [{"product_id_or_name": "...", "quantity": 10, "unit_cost": 42.0}]
    """
    require_permission("can_manage_inventory")
    business = get_business()
    actor = get_actor()
    init_django()

    from products.models import Product
    from purchases.services import create_purchase

    if not items:
        raise ValueError("At least one product is required for a purchase.")

    supplier = (
        _resolve_supplier(business, supplier_id_or_name) if supplier_id_or_name else None
    )

    service_items = []
    for item in items:
        ref = str(item.get("product_id_or_name") or item.get("product") or "").strip()
        qs = Product.objects.for_business(business).filter(is_active=True)
        product = None
        if ref.isdigit():
            product = qs.filter(pk=int(ref)).first()
        if not product:
            product = qs.filter(
                Q(name__iexact=ref) | Q(sku__iexact=ref) | Q(barcode__iexact=ref)
            ).first()
        if not product:
            product = qs.filter(name__icontains=ref).first()
        if not product:
            raise ValueError(f"Product '{ref}' not found in active inventory.")

        cost = item.get("unit_cost")
        service_items.append({
            "product": product,
            "quantity": Decimal(str(item.get("quantity", 1))),
            "unit_cost": Decimal(str(cost)) if cost is not None else product.purchase_price,
            "discount": Decimal(str(item.get("discount", 0) or 0)),
        })

    payments = []
    paid = Decimal(str(cash_amount or 0))
    if paid > 0:
        method = _resolve_payment_method(business, payment_method or "cash")
        if method is None:
            raise ValueError("A payment method is required to record money paid.")
        payments.append({"method": method, "amount": paid})

    purchase = create_purchase(
        business=business,
        user=actor,
        items=service_items,
        supplier=supplier,
        order_discount=Decimal(str(order_discount or 0)),
        payments=payments,
        supplier_invoice=supplier_invoice,
        notes=notes or "Created via AI Sahayak",
    )

    return {
        "id": purchase.id,
        "number": purchase.number,
        "supplier": purchase.supplier.name if purchase.supplier else "Unknown",
        "total": str(purchase.total),
        "paid_amount": str(purchase.paid_amount),
        "due_amount": str(purchase.due_amount),
        "payment_status": purchase.payment_status,
    }
