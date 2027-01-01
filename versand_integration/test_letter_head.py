import unittest
from unittest.mock import patch

from versand_integration.setup import letter_head


class Doc(dict):
	__getattr__ = dict.get
	__setattr__ = dict.__setitem__


class TestFallbackAbsender(unittest.TestCase):
	def setUp(self):
		self.orders = {}
		patcher = patch.object(letter_head, "frappe")
		self.frappe = patcher.start()
		self.addCleanup(patcher.stop)
		self.frappe.db.get_value.side_effect = self._get_value

	def _get_value(self, doctype, name, field, **kwargs):
		if doctype == "Sales Order":
			return self.orders.get(name)
		if doctype == "Letter Head":
			return name == "Standard"
		return "Standard" if isinstance(name, dict) else name

	def _run(self, **values):
		doc = Doc(values)
		letter_head.set_letter_head_from_absender(doc)
		return doc.get("vi_versandabsender"), doc.get("letter_head")

	def test_manual_document_gets_standard(self):
		self.assertEqual(self._run(), ("Standard", "Standard"))

	def test_own_sender_stays(self):
		self.assertEqual(self._run(vi_versandabsender="Marke B", letter_head="Standard"), ("Marke B", "Marke B"))

	def test_sender_of_linked_order_wins(self):
		self.orders["SO-1"] = {"vi_versandabsender": "Marke B"}
		self.assertEqual(self._run(items=[{"sales_order": "SO-1"}])[0], "Marke B")

	def test_shop_documents_keep_channel_brand(self):
		self.orders["SO-1"] = {"ecommerce_sales_channel_name": "Shop"}
		self.assertIsNone(self._run(ecommerce_sales_channel_name="Shop")[0])
		self.assertIsNone(self._run(items=[{"against_sales_order": "SO-1"}])[0])


if __name__ == "__main__":
	unittest.main()
