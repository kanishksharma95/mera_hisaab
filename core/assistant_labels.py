"""Human-readable names for the AI Sahayak confirmation card.

The agent proposes a write by its *tool* name (``create_sale_tool``) with the
tool's own argument names (``customer_id_or_name``). That is the right
vocabulary for the model and the wrong one for a shopkeeper, who sees this card
at the exact moment real money is about to be recorded.

Two gates can ask for confirmation and they word it differently. A tool that
returns ``pending_confirmation`` itself names the action without the suffix
(``create_sale``) and hand-picks its ``details`` keys; the defence-in-depth
guardrail names the tool (``create_sale_tool``) and passes the raw arguments.
Both spellings are mapped here, because which one the shopkeeper sees depends
on which gate fired.

These maps are resolved per request (not at import) so the active locale
applies, and they are handed to the browser as data — ``assistant.js`` falls
back to the raw name for anything missing, so an unmapped new tool degrades to
today's behaviour instead of breaking.
"""
from django.utils.translation import gettext


def action_labels() -> dict[str, str]:
    """Action name -> what the shopkeeper is actually being asked to approve.

    Keyed by the bare action and by the tool name, since the two gates spell
    it differently.
    """
    named = {
        "create_sale": gettext("Nayi bikri (sale)"),
        "void_sale": gettext("Bill radd (void) karna"),
        "record_customer_payment": gettext("Grahak se jama"),
        "record_customer_charge": gettext("Grahak ka naya udhaar"),
        "create_customer": gettext("Naya grahak jodna"),
        "update_customer": gettext("Grahak ki jaankari badalna"),
        "deactivate_customer": gettext("Grahak ko band karna"),
        "create_product": gettext("Naya item jodna"),
        "update_product": gettext("Item ki jaankari badalna"),
        "deactivate_product": gettext("Item band karna"),
        "record_expense": gettext("Naya kharcha"),
        "create_supplier": gettext("Naya supplier jodna"),
        "record_supplier_payment": gettext("Supplier ko bhugtaan"),
        "create_purchase": gettext("Nayi kharid (purchase)"),
    }
    # The guardrail path names the tool instead of the action.
    named.update({f"{name}_tool": label for name, label in list(named.items())})
    return named


def field_labels() -> dict[str, str]:
    """Detail key -> the word the shopkeeper uses for it.

    Covers both the keys the tools pick for their own cards and the raw
    argument names the guardrail passes through.
    """
    return {
        # Who / what the action is about.
        "customer": gettext("Grahak"),
        "customer_id_or_name": gettext("Grahak"),
        "supplier": gettext("Supplier"),
        "supplier_id_or_name": gettext("Supplier"),
        "product": gettext("Item"),
        "product_id_or_sku": gettext("Item"),
        "invoice": gettext("Bill number"),
        "invoice_number_or_id": gettext("Bill number"),
        "supplier_invoice": gettext("Supplier bill no."),
        "items": gettext("Saman"),
        # Money.
        "amount": gettext("Rakam"),
        "cash_paid": gettext("Cash"),
        "cash_amount": gettext("Cash"),
        "upi_paid": gettext("UPI"),
        "upi_amount": gettext("UPI"),
        "paid_now": gettext("Abhi diya"),
        "discount": gettext("Discount"),
        "order_discount": gettext("Discount"),
        "method": gettext("Payment method"),
        "payment_method": gettext("Payment method"),
        "credit_limit": gettext("Udhaar limit"),
        # Catalogue.
        "name": gettext("Naam"),
        "category": gettext("Category"),
        "category_name": gettext("Category"),
        "brand": gettext("Brand"),
        "sku": gettext("SKU"),
        "barcode": gettext("Barcode"),
        "unit": gettext("Unit"),
        "selling_price": gettext("Bechne ka rate"),
        "purchase_price": gettext("Kharid rate"),
        "opening_stock": gettext("Shuruati stock"),
        "min_stock_level": gettext("Minimum stock"),
        # Contact and free text.
        "phone": gettext("Phone"),
        "email": gettext("Email"),
        "address": gettext("Pata"),
        "gst_number": gettext("GST number"),
        "description": gettext("Vivaran"),
        "note": gettext("Note"),
        "notes": gettext("Note"),
        "reason": gettext("Wajah"),
        "spent_on": gettext("Kharch ki tareekh"),
    }
