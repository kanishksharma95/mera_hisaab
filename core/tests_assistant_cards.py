"""Cards must agree with the tool payload they were built from.

A card sits next to the agent's prose, and both come from the same tool
result. If a card rounds, guesses or invents a figure, the shopkeeper sees two
different answers to one question — so these tests pin the arithmetic-free
contract: show what is there, skip what is not, never raise.
"""
from django.test import SimpleTestCase

from core.assistant_cards import build_card, build_suggestions


SALES_PAYLOAD = {
    "status": "success",
    "data": {
        "currency": "₹",
        "period": "Aaj",
        "net_revenue": "1386.00",
        "net_sales_count": 37,
        "net_received": "1100.00",
        "net_udhaar_added": "286.00",
        "voided_count": 1,
        "voided_amount": "120.00",
    },
}


class SalesSummaryCardTests(SimpleTestCase):
    def test_quotes_the_net_figures_the_agent_is_told_to_report(self):
        card = build_card("get_sales_summary_tool", SALES_PAYLOAD)
        self.assertEqual(card["kind"], "stats")
        values = {i["label"]: i["value"] for i in card["items"]}
        self.assertEqual(values["Kul bikri"], "₹1,386")
        self.assertEqual(values["Bills"], "37")
        # Gross revenue is not in the payload above; nothing may invent it.
        self.assertNotIn("1506", str(card))

    def test_voided_bills_are_called_out_rather_than_hidden(self):
        card = build_card("get_sales_summary_tool", SALES_PAYLOAD)
        self.assertIn("void", card["note"].lower())
        self.assertIn("120", card["note"])

    def test_no_note_when_nothing_was_voided(self):
        payload = {"status": "success", "data": dict(SALES_PAYLOAD["data"], voided_count=0)}
        self.assertIsNone(build_card("get_sales_summary_tool", payload)["note"])

    def test_missing_figures_are_skipped_not_zeroed(self):
        payload = {"status": "success", "data": {"currency": "₹", "net_revenue": "500"}}
        card = build_card("get_sales_summary_tool", payload)
        self.assertEqual([i["label"] for i in card["items"]], ["Kul bikri"])

    def test_a_payload_with_no_usable_figure_yields_no_card(self):
        self.assertIsNone(
            build_card("get_sales_summary_tool", {"status": "success", "data": {}})
        )


class ListCardTests(SimpleTestCase):
    def test_out_of_stock_is_toned_apart_from_merely_low(self):
        payload = {
            "status": "success",
            "count": 2,
            "products": [
                {"name": "Parle-G", "current_stock": "0", "unit": "pc", "sku": "PG1"},
                {"name": "Maggi", "current_stock": "4", "unit": "pc", "sku": "MG1"},
            ],
        }
        rows = build_card("list_low_stock_products_tool", payload)["rows"]
        self.assertEqual(rows[0]["tone"], "danger")
        self.assertEqual(rows[1]["tone"], "warn")
        self.assertEqual(rows[1]["value"], "4 pc")

    def test_udhaar_card_reuses_the_servers_whatsapp_link(self):
        payload = {
            "status": "success",
            "count": 1,
            "customers": [{
                "name": "Ramesh",
                "phone": "9876543210",
                "current_balance": "450.00",
                "whatsapp_reminder_url": "https://wa.me/919876543210?text=hi",
            }],
        }
        row = build_card("list_pending_udhaar_tool", payload)["rows"][0]
        self.assertEqual(row["action"]["href"], "https://wa.me/919876543210?text=hi")
        self.assertEqual(row["value"], "₹450")

    def test_a_customer_without_a_phone_simply_has_no_action(self):
        payload = {
            "status": "success",
            "customers": [{"name": "Ramesh", "current_balance": "450.00"}],
        }
        self.assertNotIn("action", build_card("list_pending_udhaar_tool", payload)["rows"][0])

    def test_long_lists_are_capped_and_say_how_many_were_left_out(self):
        payload = {
            "status": "success",
            "count": 20,
            "customers": [
                {"name": f"C{i}", "current_balance": "10"} for i in range(20)
            ],
        }
        card = build_card("list_pending_udhaar_tool", payload)
        self.assertEqual(len(card["rows"]), 6)
        self.assertEqual(card["more"], 14)

    def test_supplier_dues_are_worded_as_money_going_out(self):
        payload = {
            "status": "success",
            "suppliers": [{"name": "Gupta Traders", "amount_payable": "8000"}],
        }
        card = build_card("list_supplier_dues_tool", payload)
        self.assertIn("dena", card["title"].lower())

    def test_an_empty_list_yields_no_card(self):
        self.assertIsNone(
            build_card("list_low_stock_products_tool", {"status": "success", "products": []})
        )


class CardSafetyTests(SimpleTestCase):
    def test_failed_and_pending_results_never_produce_a_card(self):
        for status in ("error", "forbidden", "pending_confirmation"):
            self.assertIsNone(
                build_card("get_sales_summary_tool", {"status": status, "data": {}}),
                msg=status,
            )

    def test_write_tools_are_not_drawn_here(self):
        self.assertIsNone(
            build_card("create_sale_tool", {"status": "success", "sale": {"id": 1}})
        )

    def test_a_malformed_payload_is_survived_rather_than_raised(self):
        for payload in ({"status": "success", "data": "nonsense"},
                        {"status": "success", "products": "nonsense"},
                        {"status": "success", "customers": [None, 5, {}]},
                        {}, None, []):
            self.assertIsNone(build_card("get_sales_summary_tool", payload))
            self.assertIsNone(build_card("list_pending_udhaar_tool", payload))

    def test_unparseable_amounts_are_dropped_not_shown_as_zero(self):
        payload = {"status": "success", "data": {"net_revenue": "abc", "net_sales_count": 3}}
        card = build_card("get_sales_summary_tool", payload)
        self.assertEqual([i["label"] for i in card["items"]], ["Bills"])


class SuggestionTests(SimpleTestCase):
    def test_suggestions_follow_the_tool_that_answered(self):
        out = build_suggestions(["list_pending_udhaar_tool"])
        self.assertTrue(any("jama" in s["prompt"].lower() for s in out))

    def test_the_most_recent_lookup_leads(self):
        out = build_suggestions(["get_sales_summary_tool", "list_low_stock_products_tool"])
        self.assertIn("kharid", out[0]["prompt"].lower())

    def test_at_most_three_and_no_repeated_prompts(self):
        out = build_suggestions([
            "get_sales_summary_tool", "list_low_stock_products_tool",
            "list_pending_udhaar_tool", "list_supplier_dues_tool",
        ])
        self.assertLessEqual(len(out), 3)
        self.assertEqual(len({s["prompt"] for s in out}), len(out))

    def test_tools_with_no_obvious_next_step_suggest_nothing(self):
        self.assertEqual(build_suggestions(["search_products_tool"]), [])
        self.assertEqual(build_suggestions([]), [])
