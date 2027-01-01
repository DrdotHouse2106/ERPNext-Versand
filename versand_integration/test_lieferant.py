import io
from unittest import TestCase

from versand_integration.lieferant import clean_image, grams, summarize_sales
from versand_integration.strecke import invoice_extension


class TestUploads(TestCase):
	def test_invoice_type_from_content(self):
		self.assertEqual(invoice_extension(b"%PDF-1.7 ..."), "pdf")
		self.assertEqual(invoice_extension(b'<?xml version="1.0"?><rsm:CrossIndustryInvoice>'), "xml")
		self.assertIsNone(invoice_extension(b"<html><script>"))
		self.assertIsNone(invoice_extension(b"<?xml version='1.0'?><svg>"))
		self.assertIsNone(invoice_extension(b""))

	def test_sales_use_price_of_invoice_date(self):
		periods = {
			"A": [
				{"price_list_rate": 2, "valid_from": "2026-01-01", "valid_upto": "2027-01-14"},
				{"price_list_rate": 3, "valid_from": "2027-01-15", "valid_upto": None},
			]
		}
		line = lambda code, day, qty: {"item_code": code, "item_name": code, "posting_date": day, "qty": qty}  # noqa: E731
		rows = summarize_sales(
			[line("A", "2027-01-14", 5), line("A", "2027-01-14", -1), line("A", "2027-01-15", 2), line("B", "2027-01-15", 1)],
			periods,
		)
		self.assertEqual([(r["item_code"], r["menge"], r["ek"], r["summe"]) for r in rows], [("A", 4, 2, 8), ("A", 2, 3, 6), ("B", 1, None, 0)])

	def test_weight_in_grams(self):
		self.assertEqual(grams(0.05, "Kg"), 50)
		self.assertEqual(grams(50, "Gram"), 50)
		self.assertEqual(grams(0, None), 0)

	def test_image_is_reencoded_without_metadata(self):
		from PIL import Image

		raw = io.BytesIO()
		exif = Image.Exif()
		exif[271] = "Kamera"
		Image.new("RGB", (3000, 100)).save(raw, "JPEG", exif=exif)
		result = Image.open(io.BytesIO(clean_image(raw.getvalue())))
		self.assertEqual(result.width, 2400)
		self.assertFalse(dict(result.getexif()))
