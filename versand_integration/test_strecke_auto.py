import unittest

from versand_integration.strecke_auto import skip_reason


class TestSkipReason(unittest.TestCase):
	def test_paid_order_with_supplier_goods_is_forwarded(self):
		self.assertIsNone(skip_reason({"A"}, {"A"}, "Germany", ""))

	def test_order_without_supplier_goods_is_ignored(self):
		self.assertEqual(skip_reason({"A"}, set(), "Germany", ""), "")
		self.assertEqual(skip_reason(set(), set(), "Germany", ""), "")

	def test_human_has_to_look(self):
		self.assertIn("Lager", skip_reason({"A", "B"}, {"A"}, "Germany", ""))
		self.assertIn("Ausland", skip_reason({"A"}, {"A"}, "Austria", ""))
		self.assertIn("Ausland", skip_reason({"A"}, {"A"}, None, ""))
		self.assertIn("Kommentar".lower(), skip_reason({"A"}, {"A"}, "Germany", "Bitte erst am 15.").lower())


if __name__ == "__main__":
	unittest.main()
