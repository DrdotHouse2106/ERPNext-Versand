import unittest
from types import SimpleNamespace

from versand_integration.dropship import split_items


class TestSplitItems(unittest.TestCase):
	def setUp(self):
		self.rows = [SimpleNamespace(item_code=c) for c in ("MINE", "THEIRS", "SHIPPING")]

	def _codes(self, first):
		return [r.item_code for r in split_items(self.rows, {"THEIRS"}, {"SHIPPING"}, first)]

	def test_shipping_cost_goes_on_first_delivery_only(self):
		self.assertEqual(self._codes(True), ["THEIRS", "SHIPPING"])
		self.assertEqual(self._codes(False), ["THEIRS"])


if __name__ == "__main__":
	unittest.main()
