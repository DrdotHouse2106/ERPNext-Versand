import unittest

from versand_integration.www.bestand import summarize


class TestSummarize(unittest.TestCase):
	def test_empty_first_and_never_negative(self):
		rows = [
			{"item_code": "A", "item_name": "a", "stock_uom": "Nos", "actual": 5, "reserved": 2},
			{"item_code": "B", "item_name": "b", "stock_uom": "Nos", "actual": 1, "reserved": 3},
		]
		self.assertEqual([(r["item_code"], r["available"]) for r in summarize(rows)], [("B", 0), ("A", 3)])


if __name__ == "__main__":
	unittest.main()
