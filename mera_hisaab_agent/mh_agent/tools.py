"""
ADK Tool functions for the Mera Hisaab Agent.

Provides:
- Read tools: query sales, inventory, udhaar ledger, customers.
- Write tools: create sale (POS), udhaar payments, charges, product CRUD, customer CRUD, void sale.
- Every write tool enforces the `confirm: bool = False` pattern.
"""
from typing import Any, Dict, List, Optional
from asgiref.sync import sync_to_async

from . import actions, repository


# ---------------------------------------------------------
# Read Tools
# ---------------------------------------------------------

async def get_sales_summary_tool(
    period: str = "today",
    start_date: str = "",
    end_date: str = "",
) -> Dict[str, Any]:
    """Get the shop's sales summary and totals for a period or an exact date range.

    Report the `net_*` figures to the user (they exclude voided bills); mention
    voided_count only when it is greater than zero.

    Args:
        period: Named window - 'today', 'yesterday', 'week' (last 7 days),
            'month' (this calendar month), 'year', or 'all'. Ignored when
            start_date/end_date are given.
        start_date: Optional range start as 'YYYY-MM-DD' (inclusive).
        end_date: Optional range end as 'YYYY-MM-DD' (inclusive).
    """
    try:
        data = await sync_to_async(repository.get_sales_summary)(
            period=period, start_date=start_date, end_date=end_date
        )
        return {"status": "success", "data": data}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


async def get_top_selling_products_tool(
    period: str = "week",
    start_date: str = "",
    end_date: str = "",
    sort_by: str = "quantity",
    limit: int = 10,
) -> Dict[str, Any]:
    """List the shop's best-selling / most popular products for a period.

    Use this for questions like "sabse zyada kya bika", "top products",
    "best sellers", or "which item earned the most". Voided bills are excluded
    and each row includes the product's current stock.

    Args:
        period: Named window - 'today', 'yesterday', 'week', 'month', 'year', 'all'.
        start_date: Optional range start as 'YYYY-MM-DD' (inclusive).
        end_date: Optional range end as 'YYYY-MM-DD' (inclusive).
        sort_by: 'quantity' for units sold, or 'revenue' for money earned.
        limit: How many products to return (1-50).
    """
    try:
        data = await sync_to_async(repository.get_top_selling_products)(
            period=period,
            start_date=start_date,
            end_date=end_date,
            sort_by=sort_by,
            limit=limit,
        )
        return {"status": "success", "data": data}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


async def list_low_stock_products_tool() -> Dict[str, Any]:
    """List all products in the shop that have reached or dropped below their minimum stock alert level."""
    try:
        data = await sync_to_async(repository.list_low_stock_products)()
        return {"status": "success", "count": len(data), "products": data}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


async def search_products_tool(query: str = "", limit: int = 20) -> Dict[str, Any]:
    """Search products by name, SKU, or barcode.
    
    Args:
        query: Search term (e.g. 'Maggi', 'Atta', 'Soap', or SKU).
        limit: Max products to return.
    """
    try:
        data = await sync_to_async(repository.search_products)(query=query, limit=limit)
        return {"status": "success", "count": len(data), "products": data}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


async def get_product_detail_tool(product_id_or_sku: str) -> Dict[str, Any]:
    """Get complete details of a specific product (stock, pricing, unit, category).
    
    Args:
        product_id_or_sku: Product ID, exact SKU, or name.
    """
    try:
        data = await sync_to_async(repository.get_product_detail)(product_id_or_sku=product_id_or_sku)
        if not data:
            return {"status": "not_found", "message": f"Product '{product_id_or_sku}' not found."}
        return {"status": "success", "product": data}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


async def search_customers_tool(query: str = "", limit: int = 20) -> Dict[str, Any]:
    """Search registered customers by name or phone number.
    
    Args:
        query: Customer name or phone number snippet.
        limit: Max results.
    """
    try:
        data = await sync_to_async(repository.search_customers)(query=query, limit=limit)
        return {"status": "success", "count": len(data), "customers": data}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


async def list_pending_udhaar_tool(limit: int = 20) -> Dict[str, Any]:
    """List customers with outstanding udhaar/credit balance, sorted highest first."""
    try:
        data = await sync_to_async(repository.list_pending_udhaar)(limit=limit)
        return {"status": "success", "count": len(data), "customers": data}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


async def get_customer_detail_tool(customer_id_or_name: str) -> Dict[str, Any]:
    """Get detailed customer info including recent udhaar ledger entries and WhatsApp reminder link.
    
    Args:
        customer_id_or_name: Customer ID, phone, or name.
    """
    try:
        data = await sync_to_async(repository.get_customer_detail)(customer_id_or_name=customer_id_or_name)
        if not data:
            return {"status": "not_found", "message": f"Customer '{customer_id_or_name}' not found."}
        return {"status": "success", "customer": data}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


async def list_recent_sales_tool(limit: int = 10) -> Dict[str, Any]:
    """List recent invoices/sales."""
    try:
        data = await sync_to_async(repository.list_recent_sales)(limit=limit)
        return {"status": "success", "count": len(data), "sales": data}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


async def get_sale_detail_tool(invoice_number_or_id: str) -> Dict[str, Any]:
    """Get full details of a specific sale invoice (items, payments, udhaar).
    
    Args:
        invoice_number_or_id: Invoice number (e.g. 'MH-2026-000001') or Sale ID.
    """
    try:
        data = await sync_to_async(repository.get_sale_detail)(invoice_number_or_id=invoice_number_or_id)
        if not data:
            return {"status": "not_found", "message": f"Sale '{invoice_number_or_id}' not found."}
        return {"status": "success", "sale": data}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


# ---------------------------------------------------------
# Write Tools (RULE SET F: require confirm: bool = False)
# ---------------------------------------------------------

async def create_sale_tool(
    items: List[Dict[str, Any]],
    customer_id_or_name: str = "",
    cash_amount: float = 0.0,
    upi_amount: float = 0.0,
    order_discount: float = 0.0,
    notes: str = "",
    confirm: bool = False,
) -> Dict[str, Any]:
    """Create a new sale invoice at POS.
    
    Decrements product inventory, records payments, and logs remaining balance to customer's udhaar ledger.
    
    Args:
        items: List of items, e.g. [{"product_id_or_name": "Milk", "quantity": 2, "unit_price": 30.0}]
        customer_id_or_name: Customer name/ID (Required if there is unpaid balance / udhaar).
        cash_amount: Cash payment received.
        upi_amount: UPI payment received.
        order_discount: Bill discount amount.
        notes: Invoice notes.
        confirm: Must be True to execute. If False, returns summary for user confirmation.
    """
    if not confirm:
        return {
            "status": "pending_confirmation",
            "action": "create_sale",
            "message": "Please review the sale details below and confirm to record this transaction.",
            "details": {
                "items": items,
                "customer": customer_id_or_name or "Walk-in (Cash)",
                "cash_paid": cash_amount,
                "upi_paid": upi_amount,
                "discount": order_discount,
            },
        }

    try:
        result = await sync_to_async(actions.record_sale)(
            items=items,
            customer_id_or_name=customer_id_or_name or None,
            cash_amount=cash_amount,
            upi_amount=upi_amount,
            order_discount=order_discount,
            notes=notes,
        )
        return {"status": "success", "message": "Sale recorded successfully.", "sale": result}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


async def record_customer_payment_tool(
    customer_id_or_name: str,
    amount: float,
    method: str = "Cash",
    description: str = "",
    confirm: bool = False,
) -> Dict[str, Any]:
    """Record payment received from a customer (jama / deposit) to decrease their udhaar.
    
    Args:
        customer_id_or_name: Customer name, phone, or ID.
        amount: Payment amount received (positive number).
        method: Payment method ('Cash', 'UPI', etc.).
        description: Note or reference.
        confirm: Must be True to execute. If False, returns summary for confirmation.
    """
    if not confirm:
        return {
            "status": "pending_confirmation",
            "action": "record_customer_payment",
            "message": f"Confirm receiving payment of ₹{amount:.2f} ({method}) from customer '{customer_id_or_name}'?",
            "details": {
                "customer": customer_id_or_name,
                "amount": amount,
                "method": method,
                "description": description,
            },
        }

    try:
        result = await sync_to_async(actions.record_customer_payment)(
            customer_id_or_name=customer_id_or_name,
            amount=amount,
            method=method,
            description=description,
        )
        return {"status": "success", "message": "Payment recorded successfully in ledger.", "data": result}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


async def record_customer_charge_tool(
    customer_id_or_name: str,
    amount: float,
    description: str = "",
    confirm: bool = False,
) -> Dict[str, Any]:
    """Record manual udhaar / debit charge for a customer (increases what customer owes).
    
    Args:
        customer_id_or_name: Customer name, phone, or ID.
        amount: Udhaar amount (positive number).
        description: Reason for charge (e.g. 'Old balance', 'Delivery fee').
        confirm: Must be True to execute. If False, returns summary for confirmation.
    """
    if not confirm:
        return {
            "status": "pending_confirmation",
            "action": "record_customer_charge",
            "message": f"Confirm adding udhaar charge of ₹{amount:.2f} to customer '{customer_id_or_name}'?",
            "details": {
                "customer": customer_id_or_name,
                "amount": amount,
                "description": description,
            },
        }

    try:
        result = await sync_to_async(actions.record_customer_charge)(
            customer_id_or_name=customer_id_or_name,
            amount=amount,
            description=description,
        )
        return {"status": "success", "message": "Udhaar charge added successfully to ledger.", "data": result}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


async def create_customer_tool(
    name: str,
    phone: str = "",
    email: str = "",
    address: str = "",
    credit_limit: float = 0.0,
    notes: str = "",
    confirm: bool = False,
) -> Dict[str, Any]:
    """Add a new customer to the shop khata.
    
    Args:
        name: Full customer name (Required).
        phone: Phone number (10 digits).
        email: Email address.
        address: Delivery / home address.
        credit_limit: Max allowed credit (0 = no limit).
        notes: Customer notes.
        confirm: Must be True to execute. If False, returns summary for confirmation.
    """
    if not confirm:
        return {
            "status": "pending_confirmation",
            "action": "create_customer",
            "message": f"Confirm creating customer profile '{name}' (Phone: {phone or 'N/A'})?",
            "details": {
                "name": name,
                "phone": phone,
                "email": email,
                "credit_limit": credit_limit,
            },
        }

    try:
        result = await sync_to_async(actions.create_new_customer)(
            name=name,
            phone=phone,
            email=email,
            address=address,
            credit_limit=credit_limit,
            notes=notes,
        )
        return {"status": "success", "message": "Customer profile created successfully.", "customer": result}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


async def update_customer_tool(
    customer_id_or_name: str,
    name: str = "",
    phone: str = "",
    email: str = "",
    address: str = "",
    credit_limit: float = -1.0,
    notes: str = "",
    confirm: bool = False,
) -> Dict[str, Any]:
    """Update contact or profile information of an existing customer.
    
    Args:
        customer_id_or_name: Customer ID, phone, or name.
        name: New name (leave empty to keep unchanged).
        phone: New phone number.
        email: New email.
        address: New address.
        credit_limit: New credit limit (-1 to keep unchanged).
        notes: New notes.
        confirm: Must be True to execute.
    """
    if not confirm:
        return {
            "status": "pending_confirmation",
            "action": "update_customer",
            "message": f"Confirm updating customer profile for '{customer_id_or_name}'?",
            "details": {
                "customer": customer_id_or_name,
                "name": name or None,
                "phone": phone or None,
                "credit_limit": credit_limit if credit_limit >= 0 else None,
            },
        }

    try:
        result = await sync_to_async(actions.update_existing_customer)(
            customer_id_or_name=customer_id_or_name,
            name=name or None,
            phone=phone or None,
            email=email or None,
            address=address or None,
            credit_limit=credit_limit if credit_limit >= 0 else None,
            notes=notes or None,
        )
        return {"status": "success", "message": "Customer updated successfully.", "customer": result}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


async def deactivate_customer_tool(
    customer_id_or_name: str,
    confirm: bool = False,
) -> Dict[str, Any]:
    """Soft-delete / deactivate a customer (marks inactive, preserving historical ledger).
    
    Args:
        customer_id_or_name: Customer ID, phone, or name.
        confirm: Must be True to execute.
    """
    if not confirm:
        return {
            "status": "pending_confirmation",
            "action": "deactivate_customer",
            "message": f"Confirm deactivating customer '{customer_id_or_name}'? (Historical ledger remains safe).",
            "details": {"customer": customer_id_or_name},
        }

    try:
        result = await sync_to_async(actions.deactivate_existing_customer)(
            customer_id_or_name=customer_id_or_name
        )
        return {"status": "success", "message": "Customer deactivated successfully.", "customer": result}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


async def create_product_tool(
    name: str,
    selling_price: float,
    purchase_price: float = 0.0,
    sku: str = "",
    barcode: str = "",
    category_name: str = "",
    brand: str = "",
    unit: str = "pcs",
    opening_stock: float = 0.0,
    min_stock_level: float = 0.0,
    confirm: bool = False,
) -> Dict[str, Any]:
    """Add a new product to shop inventory.
    
    Args:
        name: Product name (e.g. 'Parle-G 100g', 'Basmati Rice 1kg').
        selling_price: Selling retail price.
        purchase_price: Cost/purchase price.
        sku: Unique SKU code (optional).
        barcode: Barcode value (optional).
        category_name: Category (e.g. 'Biscuits', 'Grains').
        brand: Brand name.
        unit: Unit of measure ('pcs', 'kg', 'litre').
        opening_stock: Initial stock on hand.
        min_stock_level: Stock alert threshold.
        confirm: Must be True to execute.
    """
    if not confirm:
        return {
            "status": "pending_confirmation",
            "action": "create_product",
            "message": f"Confirm adding product '{name}' (Price: ₹{selling_price:.2f}, Opening Stock: {opening_stock} {unit})?",
            "details": {
                "name": name,
                "selling_price": selling_price,
                "purchase_price": purchase_price,
                "opening_stock": opening_stock,
                "unit": unit,
                "category": category_name,
            },
        }

    try:
        result = await sync_to_async(actions.create_new_product)(
            name=name,
            selling_price=selling_price,
            purchase_price=purchase_price,
            sku=sku,
            barcode=barcode,
            category_name=category_name or None,
            brand=brand,
            unit=unit,
            opening_stock=opening_stock,
            min_stock_level=min_stock_level,
        )
        return {"status": "success", "message": "Product created successfully.", "product": result}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


async def update_product_tool(
    product_id_or_sku: str,
    name: str = "",
    selling_price: float = -1.0,
    purchase_price: float = -1.0,
    sku: str = "",
    min_stock_level: float = -1.0,
    unit: str = "",
    confirm: bool = False,
) -> Dict[str, Any]:
    """Update catalog information of an existing product (current stock is changed only via sales/adjustments).
    
    Args:
        product_id_or_sku: Product ID or SKU.
        name: New name (leave empty to keep unchanged).
        selling_price: New selling price (-1 to keep unchanged).
        purchase_price: New cost price (-1 to keep unchanged).
        sku: New SKU.
        min_stock_level: New low-stock alert level (-1 to keep unchanged).
        unit: New unit.
        confirm: Must be True to execute.
    """
    if not confirm:
        return {
            "status": "pending_confirmation",
            "action": "update_product",
            "message": f"Confirm updating product '{product_id_or_sku}'?",
            "details": {
                "product": product_id_or_sku,
                "name": name or None,
                "selling_price": selling_price if selling_price >= 0 else None,
                "purchase_price": purchase_price if purchase_price >= 0 else None,
            },
        }

    try:
        result = await sync_to_async(actions.update_existing_product)(
            product_id_or_sku=product_id_or_sku,
            name=name or None,
            selling_price=selling_price if selling_price >= 0 else None,
            purchase_price=purchase_price if purchase_price >= 0 else None,
            sku=sku or None,
            min_stock_level=min_stock_level if min_stock_level >= 0 else None,
            unit=unit or None,
        )
        return {"status": "success", "message": "Product updated successfully.", "product": result}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


async def deactivate_product_tool(
    product_id_or_sku: str,
    confirm: bool = False,
) -> Dict[str, Any]:
    """Soft-delete / deactivate a product from the active catalog.
    
    Args:
        product_id_or_sku: Product ID or SKU.
        confirm: Must be True to execute.
    """
    if not confirm:
        return {
            "status": "pending_confirmation",
            "action": "deactivate_product",
            "message": f"Confirm deactivating product '{product_id_or_sku}'? (Stock movement history remains safe).",
            "details": {"product": product_id_or_sku},
        }

    try:
        result = await sync_to_async(actions.deactivate_existing_product)(
            product_id_or_sku=product_id_or_sku
        )
        return {"status": "success", "message": "Product deactivated successfully.", "product": result}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


async def void_sale_tool(
    invoice_number_or_id: str,
    reason: str = "",
    confirm: bool = False,
) -> Dict[str, Any]:
    """Void / cancel a sale invoice.
    
    Atomically returns sold inventory back to stock, creates refund payment records for received amounts,
    and reverses customer credit/udhaar. Original invoice remains for auditing.
    
    Args:
        invoice_number_or_id: Invoice number (e.g. 'MH-2026-000001') or Sale ID.
        reason: Cancellation reason (e.g. 'Customer returned items', 'Entry mistake').
        confirm: Must be True to execute.
    """
    if not confirm:
        return {
            "status": "pending_confirmation",
            "action": "void_sale",
            "message": f"Confirm VOIDING sale '{invoice_number_or_id}'? This will return stock, refund payments, and reverse customer udhaar.",
            "details": {
                "invoice": invoice_number_or_id,
                "reason": reason or "Customer cancelled",
            },
        }

    try:
        result = await sync_to_async(actions.void_existing_sale)(
            invoice_number_or_id=invoice_number_or_id,
            reason=reason,
        )
        return {"status": "success", "message": "Sale voided and reversed successfully.", "sale": result}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


# ---------------------------------------------------------
# Expenses / Suppliers / Purchases — Read Tools
# ---------------------------------------------------------

async def list_expenses_tool(
    period: str = "month",
    start_date: str = "",
    end_date: str = "",
    category: str = "",
    limit: int = 20,
) -> Dict[str, Any]:
    """Get the shop's expenses (kharcha) with a category-wise breakdown and total.

    Use for "kitna kharcha hua", "is mahine ka kharcha", "rent kitna diya".

    Args:
        period: 'today', 'yesterday', 'week', 'month', 'year' or 'all'.
        start_date: Optional range start 'YYYY-MM-DD' (inclusive).
        end_date: Optional range end 'YYYY-MM-DD' (inclusive).
        category: Optional category filter (e.g. 'Rent', 'Bijli').
        limit: Max individual expenses listed.
    """
    try:
        data = await sync_to_async(repository.list_expenses)(
            period=period,
            start_date=start_date,
            end_date=end_date,
            category=category,
            limit=limit,
        )
        return {"status": "success", "data": data}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


async def search_suppliers_tool(query: str = "", limit: int = 20) -> Dict[str, Any]:
    """Search the shop's suppliers (vendors / wholesalers) by name, phone or GST number.

    Args:
        query: Name, phone or GST snippet.
        limit: Max results.
    """
    try:
        data = await sync_to_async(repository.search_suppliers)(query=query, limit=limit)
        return {"status": "success", "count": len(data), "suppliers": data}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


async def list_supplier_dues_tool(limit: int = 20) -> Dict[str, Any]:
    """List suppliers the SHOP still owes money to, largest payable first.

    This is money going out (shop ka udhaar), the opposite of customer udhaar.
    """
    try:
        data = await sync_to_async(repository.list_supplier_dues)(limit=limit)
        return {"status": "success", "count": len(data), "suppliers": data}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


async def get_supplier_detail_tool(supplier_id_or_name: str) -> Dict[str, Any]:
    """Get a supplier's full profile and recent ledger entries.

    Args:
        supplier_id_or_name: Supplier ID, phone or name.
    """
    try:
        data = await sync_to_async(repository.get_supplier_detail)(
            supplier_id_or_name=supplier_id_or_name
        )
        if not data:
            return {"status": "not_found", "message": f"Supplier '{supplier_id_or_name}' not found."}
        return {"status": "success", "supplier": data}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


async def list_recent_purchases_tool(limit: int = 10) -> Dict[str, Any]:
    """List recent purchase bills (maal jo dukaan mein aaya)."""
    try:
        data = await sync_to_async(repository.list_recent_purchases)(limit=limit)
        return {"status": "success", "count": len(data), "purchases": data}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


async def get_purchase_detail_tool(number_or_id: str) -> Dict[str, Any]:
    """Get full details of one purchase bill including its items.

    Args:
        number_or_id: Purchase number, supplier invoice number, or ID.
    """
    try:
        data = await sync_to_async(repository.get_purchase_detail)(number_or_id=number_or_id)
        if not data:
            return {"status": "not_found", "message": f"Purchase '{number_or_id}' not found."}
        return {"status": "success", "purchase": data}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


# ---------------------------------------------------------
# Expenses / Suppliers / Purchases — Write Tools
# ---------------------------------------------------------

async def record_expense_tool(
    category_name: str,
    amount: float,
    method: str = "",
    spent_on: str = "",
    note: str = "",
    confirm: bool = False,
) -> Dict[str, Any]:
    """Book a shop expense (kharcha) such as rent, electricity, transport or salary.

    Call `list_expenses_tool` first if unsure which categories this shop uses —
    the category must already exist.

    Args:
        category_name: Existing expense category (e.g. 'Rent', 'Electricity').
        amount: Amount spent (positive number).
        method: Payment method name/code (e.g. 'Cash', 'UPI'). Leave empty to
            book the expense without touching the cashbook.
        spent_on: Date as 'YYYY-MM-DD'. Defaults to today.
        note: Free-text note.
        confirm: Must be True to execute. If False, returns a summary for confirmation.
    """
    if not confirm:
        return {
            "status": "pending_confirmation",
            "action": "record_expense",
            "message": f"Confirm booking an expense of \u20b9{amount:.2f} under '{category_name}'?",
            "details": {
                "category": category_name,
                "amount": amount,
                "method": method or "Not recorded in cashbook",
                "spent_on": spent_on or "today",
                "note": note,
            },
        }

    try:
        result = await sync_to_async(actions.record_new_expense)(
            category_name=category_name,
            amount=amount,
            method=method,
            spent_on=spent_on,
            note=note,
        )
        return {"status": "success", "message": "Expense recorded successfully.", "expense": result}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


async def create_supplier_tool(
    name: str,
    phone: str = "",
    email: str = "",
    address: str = "",
    gst_number: str = "",
    notes: str = "",
    confirm: bool = False,
) -> Dict[str, Any]:
    """Add a new supplier / wholesaler to the shop's vendor list.

    Args:
        name: Supplier or firm name (Required).
        phone: Contact number.
        email: Email address.
        address: Address.
        gst_number: GST number, if any.
        notes: Free-text notes.
        confirm: Must be True to execute.
    """
    if not confirm:
        return {
            "status": "pending_confirmation",
            "action": "create_supplier",
            "message": f"Confirm adding supplier '{name}' (Phone: {phone or 'N/A'})?",
            "details": {"name": name, "phone": phone, "gst_number": gst_number},
        }

    try:
        result = await sync_to_async(actions.create_new_supplier)(
            name=name,
            phone=phone,
            email=email,
            address=address,
            gst_number=gst_number,
            notes=notes,
        )
        return {"status": "success", "message": "Supplier added successfully.", "supplier": result}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


async def record_supplier_payment_tool(
    supplier_id_or_name: str,
    amount: float,
    method: str = "",
    description: str = "",
    confirm: bool = False,
) -> Dict[str, Any]:
    """Record money PAID TO a supplier, reducing what the shop owes them.

    Args:
        supplier_id_or_name: Supplier ID, phone or name.
        amount: Amount paid (positive number).
        method: Payment method label (e.g. 'Cash', 'UPI').
        description: Note or reference.
        confirm: Must be True to execute.
    """
    if not confirm:
        return {
            "status": "pending_confirmation",
            "action": "record_supplier_payment",
            "message": f"Confirm paying \u20b9{amount:.2f} to supplier '{supplier_id_or_name}'?",
            "details": {
                "supplier": supplier_id_or_name,
                "amount": amount,
                "method": method,
                "description": description,
            },
        }

    try:
        result = await sync_to_async(actions.record_supplier_payment)(
            supplier_id_or_name=supplier_id_or_name,
            amount=amount,
            method=method,
            description=description,
        )
        return {"status": "success", "message": "Supplier payment recorded.", "data": result}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


async def create_purchase_tool(
    items: List[Dict[str, Any]],
    supplier_id_or_name: str = "",
    cash_amount: float = 0.0,
    payment_method: str = "",
    order_discount: float = 0.0,
    supplier_invoice: str = "",
    notes: str = "",
    confirm: bool = False,
) -> Dict[str, Any]:
    """Record incoming stock (maal aaya) as a purchase bill.

    Increases product stock, updates cost price, and adds any unpaid amount to
    the supplier's payable ledger.

    Args:
        items: [{"product_id_or_name": "Maggi 70g", "quantity": 24, "unit_cost": 11.5}]
        supplier_id_or_name: Supplier name/ID (required when buying on credit).
        cash_amount: Amount paid to the supplier right now.
        payment_method: Method used for that payment (e.g. 'Cash', 'UPI').
        order_discount: Bill-level discount given by the supplier.
        supplier_invoice: The supplier's own bill number.
        notes: Free-text notes.
        confirm: Must be True to execute.
    """
    if not confirm:
        return {
            "status": "pending_confirmation",
            "action": "create_purchase",
            "message": "Please review this purchase and confirm to add the stock.",
            "details": {
                "items": items,
                "supplier": supplier_id_or_name or "Unknown",
                "paid_now": cash_amount,
                "payment_method": payment_method,
                "discount": order_discount,
                "supplier_invoice": supplier_invoice,
            },
        }

    try:
        result = await sync_to_async(actions.record_new_purchase)(
            items=items,
            supplier_id_or_name=supplier_id_or_name or None,
            cash_amount=cash_amount,
            payment_method=payment_method,
            order_discount=order_discount,
            supplier_invoice=supplier_invoice,
            notes=notes,
        )
        return {"status": "success", "message": "Purchase recorded and stock updated.", "purchase": result}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


ALL_TOOLS = [
    # Reads
    get_sales_summary_tool,
    get_top_selling_products_tool,
    list_low_stock_products_tool,
    search_products_tool,
    get_product_detail_tool,
    search_customers_tool,
    list_pending_udhaar_tool,
    get_customer_detail_tool,
    list_recent_sales_tool,
    get_sale_detail_tool,
    list_expenses_tool,
    search_suppliers_tool,
    list_supplier_dues_tool,
    get_supplier_detail_tool,
    list_recent_purchases_tool,
    get_purchase_detail_tool,
    # Writes
    create_sale_tool,
    record_customer_payment_tool,
    record_customer_charge_tool,
    create_customer_tool,
    update_customer_tool,
    deactivate_customer_tool,
    create_product_tool,
    update_product_tool,
    deactivate_product_tool,
    void_sale_tool,
    record_expense_tool,
    create_supplier_tool,
    record_supplier_payment_tool,
    create_purchase_tool,
]

