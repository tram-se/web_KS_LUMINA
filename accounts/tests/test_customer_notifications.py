from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from accounts.views.profile import customer_notifications


class CustomerNotificationTests(SimpleTestCase):
    @patch("accounts.views.profile.render")
    @patch("accounts.views.profile.Notification.objects.filter")
    def test_opening_notifications_marks_all_customer_notifications_read(
        self, filter_notifications, render
    ):
        recipient = object()
        queryset = filter_notifications.return_value
        queryset.order_by.return_value = ["notification"]
        response = object()
        render.return_value = response
        request = RequestFactory().get("/customer/thong-bao/")
        request.customer_user = recipient

        result = customer_notifications.__wrapped__.__wrapped__(request)

        self.assertIs(result, response)
        filter_notifications.assert_any_call(recipient=recipient, is_read=False)
        queryset.update.assert_called_once_with(is_read=True)
        render.assert_called_once_with(
            request,
            "accounts/thong_bao.html",
            {"notifications": queryset.order_by.return_value},
        )

    @patch("accounts.views.profile.render")
    @patch("accounts.views.profile.Notification.objects.filter")
    def test_non_get_request_does_not_mark_customer_notifications_read(
        self, filter_notifications, render
    ):
        recipient = object()
        request = RequestFactory().post("/customer/thong-bao/")
        request.customer_user = recipient
        filter_notifications.return_value.order_by.return_value = []

        customer_notifications.__wrapped__.__wrapped__(request)

        filter_notifications.assert_called_once_with(recipient=recipient)
        filter_notifications.return_value.update.assert_not_called()
        render.assert_called_once()
