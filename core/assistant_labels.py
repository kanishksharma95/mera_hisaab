"""Human-readable names for the AI Sahayak confirmation card.

The agent proposes a write by its *tool* name (``create_sale_tool``) with the
tool's own argument names (``customer_id_or_name``). That is the right
vocabulary for the model and the wrong one for a shopkeeper, who sees this card
at the exact moment real money is about to be recorded.

These maps are resolved per request (not at import) so the active locale
applies, and they are handed to the browser as data — ``assistant.js`` falls
back to the raw name for anything missing, so an unmapped new tool degrades to
today's behaviour instead of breaking.
"""
from django.utils.translation import gettext


def action_labels() -> dict[str, str]:
    """Tool name -> what the shopkeeper is actually being asked to approve."""
    return {
        "create_sale_tool": gettext("Nayi bikri (sale)"),
        "void_sale_tool": gettext("Bill radd (void) karna"),
        "record_customer_payment_tool": gettext("Grahak se jama"),
        "record_customer_charge_tool": gettext("Grahak ka naya udhaar"),
        "create_customer_tool": gettext("Naya grahak jodna"),
        "update_customer_tool": gettext("Grahak ki jaankari badalna"),
        "deactivate_customer_tool": gettext("Grahak ko band karna"),
        "create_product_tool": gettext("Naya item jodna"),
        "update_product_tool": gettext("Item ki jaankari badalna"),
        "deactivate_product_tool": gettext("Item band karna"),
        "record_expense_tool": gettext("Naya kharcha"),
        "create_supplier_tool": gettext("Naya supplier jodna"),
        "record_supplier_payment_tool": gettext("Supplier ko bhugtaan"),
        "create_purchase_tool": gettext("Nayi kharid (purchase)"),
    }


def field_labels() -> dict[str, str]:
    """Tool argument -> the word the shopkeeper uses for it."""
    return {
        "customer_id_or_name": gettext("Grahak"),
        "supplier_id_or_name": gettext("Supplier"),
        "product_id_or_sku": gettext("Item"),
        "invoice_number_or_id": gettext("Bill number"),
        "supplier_invoice": gettext("Supplier bill no."),
        "items": gettext("Saman"),
        "amount": gettext("Rakam"),
        "cash_amount": gettext("Cash"),
        "upi_amount": gettext("UPI"),
        "method": gettext("Payment method"),
        "payment_method": gettext("Payment method"),
        "order_discount": gettext("Discount"),
        "name": gettext("Naam"),
        "phone": gettext("Phone"),
        "email": gettext("Email"),
        "address": gettext("Pata"),
        "gst_number": gettext("GST number"),
        "credit_limit": gettext("Udhaar limit"),
        "category_name": gettext("Category"),
        "brand": gettext("Brand"),
        "sku": gettext("SKU"),
        "barcode": gettext("Barcode"),
        "unit": gettext("Unit"),
        "selling_price": gettext("Bechne ka rate"),
        "purchase_price": gettext("Kharid rate"),
        "opening_stock": gettext("Shuruati stock"),
        "min_stock_level": gettext("Minimum stock"),
        "description": gettext("Vivaran"),
        "note": gettext("Note"),
        "notes": gettext("Note"),
        "reason": gettext("Wajah"),
        "spent_on": gettext("Kharch ki tareekh"),
    }
