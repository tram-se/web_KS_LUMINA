from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from accounts.models import Booking, User
from accounts.services import confirm_refund


class RefundNotificationTests(SimpleTestCase):
    @patch("accounts.services.Notification.objects.create")
    @patch("accounts.services.Booking.objects")
    def test_confirming_refund_notifies_customer_with_amount_and_proof(
        self, bookings, create_notification
    ):
        proof = object()
        customer = object()
        booking = SimpleNamespace(
            pk=1,
            status=Booking.Status.CANCELLED,
            refund_status=Booking.RefundStatus.PENDING,
            refund_amount=Decimal("125000"),
            booking_code="BK-REFUND-1",
            customer=customer,
            refunded_at=None,
            refunded_by=None,
            refund_proof=None,
            save=Mock(),
        )
        bookings.select_for_update.return_value.get.return_value = booking

        result = confirm_refund.__wrapped__(
            booking.pk,
            SimpleNamespace(role=User.Role.ADMIN),
            proof,
        )

        self.assertIs(result, booking)
        self.assertEqual(booking.refund_status, Booking.RefundStatus.REFUNDED)
        self.assertIs(booking.refund_proof, proof)
        notification = create_notification.call_args.kwargs
        self.assertIs(notification["recipient"], customer)
        self.assertIn("125,000 VNĐ", notification["message"])
        self.assertIn("Ảnh chứng từ", notification["message"])
