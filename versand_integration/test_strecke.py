import time
from datetime import date
from unittest import TestCase
from unittest.mock import patch

from versand_integration import strecke


@patch.object(strecke, "get_encryption_key", return_value="k" * 32)
class TestStreckeLink(TestCase):
	def _check(self, dn="DN-1", exp=None, sig=None, docstatus=1, lr_no=None):
		exp = exp or int(time.time()) + 3600
		sig = sig if sig is not None else strecke._signature("DN-1", exp)
		values = {"docstatus": docstatus, "lr_no": lr_no}
		with patch.object(strecke.frappe.db, "get_value", side_effect=lambda dt, n, f: values[f]):
			return strecke.check_link(dn, exp, sig)

	def test_valid(self, _key):
		self.assertIsNone(self._check())

	def test_forged_or_other_note(self, _key):
		self.assertIsNotNone(self._check(sig="x" * 40))
		self.assertIsNotNone(self._check(dn="DN-2"))

	def test_expired(self, _key):
		exp = int(time.time()) - 1
		self.assertIsNotNone(self._check(exp=exp, sig=strecke._signature("DN-1", exp)))

	def test_only_once(self, _key):
		self.assertIsNotNone(self._check(lr_no="0123"))

	def test_cancelled_note(self, _key):
		self.assertIsNotNone(self._check(docstatus=2))


class TestWorkdays(TestCase):
	def test_monday_counts_tue_wed(self):
		mon = date(2027, 1, 4)
		self.assertEqual(strecke.full_workdays_between(mon, date(2027, 1, 6), set()), 1)
		self.assertEqual(strecke.full_workdays_between(mon, date(2027, 1, 7), set()), 2)

	def test_weekend_and_holiday_skipped(self):
		fri = date(2027, 1, 8)
		self.assertEqual(strecke.full_workdays_between(fri, date(2027, 1, 13), set()), 2)
		self.assertEqual(strecke.full_workdays_between(fri, date(2027, 1, 13), {date(2027, 1, 11)}), 1)
