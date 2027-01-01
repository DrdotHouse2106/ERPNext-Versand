import io
from unittest import TestCase

from versand_integration.lieferant import clean_image, grams
from versand_integration.strecke import invoice_extension


class TestUploads(TestCase):
	def test_invoice_type_from_content(self):
		self.assertEqual(invoice_extension(b"%PDF-1.7 ..."), "pdf")
		self.assertEqual(invoice_extension(b'<?xml version="1.0"?><rsm:CrossIndustryInvoice>'), "xml")
		self.assertIsNone(invoice_extension(b"<html><script>"))
		self.assertIsNone(invoice_extension(b"<?xml version='1.0'?><svg>"))
		self.assertIsNone(invoice_extension(b""))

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
