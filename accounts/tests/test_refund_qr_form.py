from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from PIL import Image

from accounts.forms import RefundQrForm


class RefundQrFormTests(SimpleTestCase):
    def make_qr_image(self):
        image_buffer = BytesIO()
        Image.new("RGB", (20, 20), "white").save(image_buffer, format="PNG")
        return SimpleUploadedFile(
            "refund-qr.png",
            image_buffer.getvalue(),
            content_type="image/png",
        )

    def test_requires_customer_qr_when_refund_is_due(self):
        form = RefundQrForm(data={}, files={}, required=True)

        self.assertFalse(form.is_valid())
        self.assertIn("refund_qr_image", form.errors)

    def test_accepts_a_valid_customer_qr_image(self):
        form = RefundQrForm(
            data={},
            files={"refund_qr_image": self.make_qr_image()},
            required=True,
        )

        self.assertTrue(form.is_valid(), form.errors)
