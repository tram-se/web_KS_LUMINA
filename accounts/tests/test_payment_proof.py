from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, SimpleTestCase
from PIL import Image

from accounts.forms import PaymentProofForm, _read_payment_proof_text
from accounts.views.booking import booking_payment


class PaymentProofFormTests(SimpleTestCase):
    booking_code = "BK-20261206-88C2"

    def make_proof(self):
        image_buffer = BytesIO()
        Image.new("RGB", (20, 20), "white").save(image_buffer, format="PNG")
        return SimpleUploadedFile(
            "receipt.png",
            image_buffer.getvalue(),
            content_type="image/png",
        )

    @patch(
        "accounts.forms._read_payment_proof_text",
        return_value="Nội dung chuyển khoản BK 2026 1206 88C2",
    )
    def test_accepts_proof_with_expected_booking_code(self, _read_proof_text):
        form = PaymentProofForm(
            files={"payment_proof": self.make_proof()},
            expected_booking_code=self.booking_code,
        )

        self.assertTrue(form.is_valid(), form.errors)

    @patch(
        "accounts.forms._read_payment_proof_text",
        return_value="Nội dung chuyển khoản BK-20261206-1234",
    )
    def test_rejects_proof_with_another_booking_code(self, _read_proof_text):
        form = PaymentProofForm(
            files={"payment_proof": self.make_proof()},
            expected_booking_code=self.booking_code,
        )

        self.assertFalse(form.is_valid())
        self.assertIn("không khớp mã thanh toán", form.errors["payment_proof"][0])

    @patch(
        "accounts.forms._read_payment_proof_text",
        side_effect=RuntimeError("OCR unavailable"),
    )
    def test_reports_ocr_failure_for_a_new_upload(self, _read_proof_text):
        form = PaymentProofForm(
            files={"payment_proof": self.make_proof()},
            expected_booking_code=self.booking_code,
        )

        self.assertFalse(form.is_valid())
        self.assertIn("Không đọc được mã", form.errors["payment_proof"][0])

    @patch("accounts.forms._payment_ocr_engine")
    def test_downscales_large_images_before_ocr(self, ocr_engine):
        image_buffer = BytesIO()
        Image.new("RGB", (3024, 4032), "white").save(
            image_buffer,
            format="PNG",
        )
        proof = SimpleUploadedFile(
            "receipt.png",
            image_buffer.getvalue(),
            content_type="image/png",
        )
        ocr_engine.return_value.return_value = SimpleNamespace(
            txts=["BK-20261206-88C2"]
        )

        result = _read_payment_proof_text(proof)

        self.assertEqual(result, "BK-20261206-88C2")
        ocr_image = ocr_engine.return_value.call_args.args[0]
        self.assertEqual(max(ocr_image.shape[:2]), 1280)

    @patch("accounts.views.booking.messages.success")
    @patch("accounts.views.booking.mark_booking_paid")
    @patch("accounts.views.booking.PaymentProofForm")
    @patch("accounts.views.booking.get_object_or_404")
    def test_matching_proof_automatically_approves_booking(
        self,
        get_booking,
        payment_form,
        mark_paid,
        _success_message,
    ):
        booking = SimpleNamespace(
            pk=12,
            booking_code=self.booking_code,
            payment_reference="",
            payment_proof=None,
            save=Mock(),
        )
        form = SimpleNamespace(
            is_valid=lambda: True,
            cleaned_data={
                "payment_reference": "BANK-123",
                "payment_proof": self.make_proof(),
            },
        )
        get_booking.return_value = booking
        payment_form.return_value = form
        request = RequestFactory().post("/customer/thanh-toan/12/")
        request.customer_user = SimpleNamespace(pk=3)

        response = booking_payment.__wrapped__(request, booking.pk)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(booking.payment_reference, "BANK-123")
        mark_paid.assert_called_once_with(booking.pk, "BANK-123")
