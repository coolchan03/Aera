"""Pure tests for saved printer alignment profiles."""
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from aera import check_stock, printer_alignment
from aera.printer_alignment import AlignmentError
from aera.storage import CompanyStore


class PrinterAlignmentTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "alignment.aera"
        CompanyStore.create(self.path, {"company_id": str(uuid4())}, b"synthetic")
        self.store = CompanyStore(self.path)
        self.stock_id = check_stock.list_stocks()[0]["id"]
        self.layout = check_stock.get_stock(self.stock_id)["layout"]

    def test_default_profile_and_apply(self):
        profile = printer_alignment.load_profile(self.store, self.stock_id)
        self.assertEqual((profile.x_offset_mm, profile.y_offset_mm, profile.scale_percent),
                         (Decimal("0.00"), Decimal("0.00"), Decimal("100.00")))
        adjusted = printer_alignment.make_profile(self.stock_id, "2.50", "-1.25", "98")
        layout = printer_alignment.apply_profile(self.layout, adjusted)
        original = self.layout.field("date")
        moved = layout.field("date")
        self.assertEqual(moved.x, original.x * Decimal("0.98") + Decimal("2.50"))
        self.assertEqual(moved.y, original.y * Decimal("0.98") - Decimal("1.25"))
        self.assertEqual(moved.width, original.width * Decimal("0.98"))

    def test_save_reload_and_reset(self):
        saved = printer_alignment.save_profile(self.store, self.stock_id, "1.5", "-0.5", "99.5")
        self.assertEqual(saved.x_offset_mm, Decimal("1.50"))
        loaded = printer_alignment.load_profile(CompanyStore(self.path), self.stock_id)
        self.assertEqual(loaded, saved)
        printer_alignment.reset_profile(self.store, self.stock_id)
        default = printer_alignment.load_profile(self.store, self.stock_id)
        self.assertEqual(default.scale_percent, Decimal("100.00"))

    def test_bad_values_and_page_bounds_are_refused(self):
        for values in (("30", "0", "100"), ("0", "0", "120"), ("x", "0", "100")):
            with self.assertRaises(AlignmentError):
                printer_alignment.make_profile(self.stock_id, *values)
        with self.assertRaises(AlignmentError):
            printer_alignment.apply_profile(
                self.layout, printer_alignment.make_profile(self.stock_id, "25", "0", "100"))
        before = printer_alignment.load_profile(self.store, self.stock_id)
        printer_alignment.save_profile(self.store, self.stock_id, "1", "1", "100")
        with self.assertRaises(AlignmentError):
            printer_alignment.save_profile(self.store, self.stock_id, "99", "0", "100")
        after = printer_alignment.load_profile(self.store, self.stock_id)
        self.assertEqual(after.x_offset_mm, Decimal("1.00"))
        self.assertNotEqual(before, after)
