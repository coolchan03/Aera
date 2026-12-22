from datetime import date
from fractions import Fraction
import json
import unittest

from aera.inventory import (InventoryIncomplete, InventoryItem, Movement, compare_methods,
                            completeness, cost_flow, decimal_text, item_from_dict,
                            movement_from_dict, round_cents)

WIDGET = InventoryItem("W", "Widget")


def m(movement_id, day, kind, quantity, unit_cost=None, item_id="W"):
    return Movement(movement_id, item_id, date(2026, 1, day), kind, quantity, unit_cost)


def textbook():
    # Bought 400 units for 4,400.00 in total; sold 300; 100 left at the end.
    return [m("m1", 1, "purchase", "100", "10.00"),   # 100 x 10 = 1,000
            m("m2", 10, "purchase", "200", "11.00"),  # 200 x 11 = 2,200
            m("m3", 15, "sale", "150"),
            m("m4", 20, "purchase", "100", "12.00"),  # 100 x 12 = 1,200
            m("m5", 25, "sale", "150")]


class CostFlowTests(unittest.TestCase):
    def test_textbook_fifo(self):
        # Sale 1: 100 x 10 + 50 x 11 = 1,550. Sale 2: 150 x 11 = 1,650.
        # COGS 3,200; ending 100 x 12 = 1,200 (4,400 - 3,200).
        result = cost_flow([WIDGET], textbook(), "fifo")
        self.assertEqual(result.cost_of_goods_sold, Fraction(3200))
        self.assertEqual(result.ending_value, Fraction(1200))
        self.assertEqual([(l.movement_id, l.quantity) for l in result.items[0].layers], [("m4", 100)])

    def test_textbook_lifo(self):
        # Sale 1: 150 x 11 = 1,650 (leaves 100 @ 10, 50 @ 11).
        # Sale 2: 100 x 12 + 50 x 11 = 1,750. COGS 3,400; ending 100 x 10 = 1,000.
        result = cost_flow([WIDGET], textbook(), "lifo")
        self.assertEqual(result.cost_of_goods_sold, Fraction(3400))
        self.assertEqual(result.ending_value, Fraction(1000))
        self.assertEqual([(l.movement_id, l.quantity) for l in result.items[0].layers], [("m1", 100)])

    def test_textbook_weighted_average(self):
        # After m1, m2: 300 units, 3,200, average 10.666... Sale 1: 150 x 32/3 = 1,600.
        # Then 150 units, 1,600; + 100 x 12 = 250 units, 2,800, average 11.20.
        # Sale 2: 150 x 11.20 = 1,680. COGS 3,280; ending 100 x 11.20 = 1,120.
        result = cost_flow([WIDGET], textbook(), "weighted_average")
        self.assertEqual(result.cost_of_goods_sold, Fraction(3280))
        self.assertEqual(result.ending_value, Fraction(1120))
        self.assertEqual(result.items[0].layers, [])

    def test_compare_methods_side_by_side(self):
        view = compare_methods([WIDGET], textbook()).as_dict()
        self.assertEqual(view["methods"], {
            "fifo": {"cost_of_goods_sold": "3200.00", "ending_inventory": "1200.00"},
            "lifo": {"cost_of_goods_sold": "3400.00", "ending_inventory": "1000.00"},
            "weighted_average": {"cost_of_goods_sold": "3280.00", "ending_inventory": "1120.00"}})
        self.assertEqual(view["items"]["W"]["lifo"]["ending_inventory"], "1000.00")

    def test_period_start_and_end(self):
        # Opening at Jan 12 (FIFO): 100 x 10 + 200 x 11 = 3,200 for 300 units.
        # In period: purchase m4 1,200; sale m3 1,550. m5 (Jan 25) is after the end.
        # Ending 250 units: 150 x 11 + 100 x 12 = 2,850 = 3,200 + 1,200 - 1,550.
        result = cost_flow([WIDGET], textbook(), "fifo", date(2026, 1, 12), date(2026, 1, 22))
        flow = result.items[0]
        self.assertEqual((flow.quantities["opening"], flow.values["opening"]), (300, 3200))
        self.assertEqual((flow.quantities["purchases"], flow.values["purchases"]), (100, 1200))
        self.assertEqual((flow.quantities["cost_of_goods_sold"], flow.values["cost_of_goods_sold"]),
                         (150, 1550))
        self.assertEqual((flow.quantities["ending"], flow.values["ending"]), (250, 2850))

    def test_period_after_all_movements_only_has_opening(self):
        result = cost_flow([WIDGET], textbook(), "fifo", date(2026, 2, 1), date(2026, 2, 28))
        flow = result.items[0]
        self.assertEqual(flow.values["opening"], 1200)
        self.assertEqual(flow.values["ending"], 1200)
        self.assertEqual(flow.values["cost_of_goods_sold"], 0)

    def test_bad_period_and_method_refused(self):
        with self.assertRaises(ValueError):
            cost_flow([WIDGET], textbook(), "fifo", date(2026, 2, 1), date(2026, 1, 1))
        with self.assertRaises(ValueError):
            cost_flow([WIDGET], textbook(), "average")

    def test_adjustments(self):
        # 10 x 5 bought, 2 found at 5 (adjustment in), 3 damaged (adjustment out).
        # COGS = 3 x 5 = 15; ending 9 x 5 = 45.
        moves = [m("a1", 1, "purchase", "10", "5"), m("a2", 2, "adjustment_in", "2", "5"),
                 m("a3", 3, "adjustment_out", "3")]
        flow = cost_flow([WIDGET], moves, "fifo").items[0]
        self.assertEqual((flow.quantities["adjustments_in"], flow.values["adjustments_in"]), (2, 10))
        self.assertEqual((flow.quantities["cost_of_goods_sold"], flow.values["cost_of_goods_sold"]),
                         (3, 15))
        self.assertEqual((flow.quantities["ending"], flow.values["ending"]), (9, 45))

    def test_weighted_average_rounds_only_at_presentation(self):
        # 1 @ 10.00 + 2 @ 10.01 = 30.02 for 3 units (average 10.00666...).
        # Sale of 1 costs 10.00666... -> 10.01; ending 20.01333... -> 20.01.
        moves = [m("r1", 1, "purchase", "1", "10.00"), m("r2", 1, "purchase", "2", "10.01"),
                 m("r3", 2, "sale", "1")]
        result = cost_flow([WIDGET], moves, "weighted_average")
        self.assertEqual(result.cost_of_goods_sold, Fraction(3002, 300))
        self.assertEqual(result.ending_value, Fraction(3002, 100) - Fraction(3002, 300))
        totals = result.as_dict()["totals"]
        self.assertEqual(totals["cost_of_goods_sold"]["value"], "10.01")
        self.assertEqual(totals["ending"]["value"], "20.01")

    def test_round_half_up(self):
        self.assertEqual(round_cents(Fraction(125, 1000)), Fraction(13, 100))
        self.assertEqual(round_cents(Fraction(135, 1000)), Fraction(14, 100))
        result = cost_flow([WIDGET], [m("h1", 1, "purchase", "1", "0.125")], "fifo")
        self.assertEqual(result.as_dict()["totals"]["ending"]["value"], "0.13")

    def test_same_day_inbound_before_outbound(self):
        # The sale's id sorts first, but the purchase on the same day is counted first.
        moves = [m("a", 3, "sale", "5"), m("b", 3, "purchase", "5", "2")]
        self.assertEqual(completeness([WIDGET], moves), [])
        self.assertEqual(cost_flow([WIDGET], moves, "lifo").cost_of_goods_sold, 10)

    def test_items_without_movements_and_totals(self):
        gadget = InventoryItem("G", "Gadget", "box")
        moves = textbook() + [m("g1", 2, "purchase", "4", "2.50", item_id="G")]
        result = cost_flow([WIDGET, gadget], moves, "fifo")
        self.assertEqual(result.ending_value, 1200 + 10)
        self.assertEqual(result.total_quantities["ending"], 104)
        empty = cost_flow([InventoryItem("X", "Unused")], [], "fifo")
        self.assertEqual(empty.ending_value, 0)


class CompletenessTests(unittest.TestCase):
    def codes(self, items, moves):
        return [issue["code"] for issue in completeness(items, moves)]

    def test_negative_stock_detected(self):
        moves = [m("n1", 1, "purchase", "5", "1"), m("n2", 2, "sale", "7")]
        issues = completeness([WIDGET], moves)
        self.assertEqual([(i["code"], i["movement_id"], i["item_id"]) for i in issues],
                         [("negative_quantity", "n2", "W")])
        with self.assertRaises(InventoryIncomplete) as caught:
            cost_flow([WIDGET], moves, "fifo")
        self.assertIsInstance(caught.exception, ValueError)
        self.assertEqual(caught.exception.issues, issues)

    def test_sale_before_purchase_in_date_order_is_negative(self):
        moves = [m("p", 5, "purchase", "5", "1"), m("s", 4, "sale", "1")]
        self.assertEqual(self.codes([WIDGET], moves), ["negative_quantity"])

    def test_missing_cost_unknown_item_and_duplicates(self):
        moves = [m("x1", 1, "purchase", "5"), m("x2", 1, "adjustment_in", "1"),
                 m("x3", 1, "purchase", "1", "1", item_id="nope"), m("x1", 2, "sale", "1")]
        self.assertEqual(sorted(self.codes([WIDGET], moves)),
                         ["duplicate_movement", "missing_unit_cost", "missing_unit_cost", "unknown_item"])
        for issue in completeness([WIDGET], moves):
            self.assertEqual(set(issue), {"code", "item_id", "movement_id", "message"})
        with self.assertRaises(InventoryIncomplete):
            compare_methods([WIDGET], moves)

    def test_complete_records_have_no_issues(self):
        self.assertEqual(completeness([WIDGET], textbook()), [])


class RecordTests(unittest.TestCase):
    def test_floats_and_bools_refused(self):
        for bad in (1.5, True, False):
            with self.assertRaises(ValueError):
                m("f", 1, "purchase", bad, "1")
            with self.assertRaises(ValueError):
                m("f", 1, "purchase", "1", bad)

    def test_bad_values_refused(self):
        with self.assertRaises(ValueError):
            m("q", 1, "purchase", "0", "1")
        with self.assertRaises(ValueError):
            m("q", 1, "purchase", "-2", "1")
        with self.assertRaises(ValueError):
            m("q", 1, "purchase", "1", "-1")
        with self.assertRaises(ValueError):
            m("q", 1, "sale", "1", "1")
        with self.assertRaises(ValueError):
            m("q", 1, "transfer", "1")
        with self.assertRaises(ValueError):
            m("q", 1, "purchase", Fraction(1, 3), "1")
        with self.assertRaises(ValueError):
            Movement("q", "W", "2026-01-01", "sale", "1")
        with self.assertRaises(ValueError):
            InventoryItem("", "Nameless")

    def test_records_round_trip_through_json(self):
        item = item_from_dict(json.loads(json.dumps(InventoryItem("W", "Widget", "kg").as_dict())))
        self.assertEqual(item, InventoryItem("W", "Widget", "kg"))
        original = m("j1", 9, "purchase", "2.500", "3.125")
        record = json.loads(json.dumps(original.as_dict()))
        self.assertEqual(record, {"movement_id": "j1", "item_id": "W", "on": "2026-01-09",
                                  "kind": "purchase", "quantity": "2.5", "unit_cost": "3.125",
                                  "note": ""})
        self.assertEqual(movement_from_dict(record), original)
        self.assertIsNone(movement_from_dict(m("j2", 9, "sale", "1").as_dict()).unit_cost)
        with self.assertRaises(ValueError):
            movement_from_dict({**record, "on": "9 Jan"})

    def test_as_dict_is_all_strings(self):
        moves = textbook() + [m("w9", 26, "adjustment_out", "0.5")]
        for method in ("fifo", "lifo", "weighted_average"):
            view = cost_flow([WIDGET], moves, method, date(2026, 1, 5), date(2026, 1, 31)).as_dict()
            self.assertEqual(view["totals"]["ending"]["quantity"], "99.5")

            def walk(node):
                if isinstance(node, dict):
                    for value in node.values():
                        walk(value)
                elif isinstance(node, list):
                    for value in node:
                        walk(value)
                else:
                    self.assertIsInstance(node, str)
            walk(view)
        self.assertEqual(decimal_text(Fraction(-25, 10)), "-2.5")
        self.assertEqual(decimal_text(Fraction(1, 100)), "0.01")


if __name__ == "__main__":
    unittest.main()


class MoneyTextTests(unittest.TestCase):
    def test_fractions_of_a_cent_are_refused(self):
        from aera.money_text import money
        with self.assertRaises(ValueError):
            money(Fraction(1, 3))
