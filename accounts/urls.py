from django.urls import path

# Import thêm send_customer_chat và get_customer_chat_messages từ staff.views
from staff.views import send_customer_chat, get_customer_chat_messages

from .views.auth import (
    customer_home,
    customer_login,
    customer_logout,
    dashboard,
    register,
)
from .views.profile import (
    customer_consultation,
    customer_notifications,
    customer_notification_status,
    customer_profile,
    mark_all_customer_notifications_read,
    mark_customer_notification_read,
)
from .views.booking import (
    bank_payment_webhook,
    booking_invoice,
    booking_payment,
    booking_payment_qr,
    booking_payment_result,
    booking_payment_status,
    booking_qr,
    booking_qr_scan,
    customer_booking_detail,
    customer_cancel_booking,
    customer_checkout,
    momo_ipn,
    payment_qr_scan,
)
from .views.profile import (
    customer_consultation,
    customer_notifications,
    customer_profile,
)
from .views.rooms import (
    room_review,
    room_detail,
    room_list,
)
from .views.villas import (
    villa_booking_detail,
    villa_detail,
    villa_payment,
    villa_payment_qr,
    villa_payment_qr_scan,
    villa_payment_status,
    villa_invoice,
    villa_review,
)

urlpatterns = [
    path("", customer_home, name="customer-home"),
    path("dang-nhap/", customer_login, name="login"),
    path("dang-ky/", register, name="register"),
    path("dang-xuat/", customer_logout, name="logout"),
    path("dashboard/", dashboard, name="dashboard"),
    path("customer/", customer_home),
    path("customer/tai-khoan/", customer_profile, name="customer-profile"),
    path("customer/thong-bao/", customer_notifications, name="customer-notifications"),
    path(
        "customer/thong-bao/trang-thai/",
        customer_notification_status,
        name="customer-notification-status",
    ),
    path(
        "customer/thong-bao/da-doc/",
        mark_all_customer_notifications_read,
        name="mark-all-customer-notifications-read",
    ),
    path(
        "customer/dat-phong/<int:booking_id>/",
        customer_booking_detail,
        name="customer-booking-detail",
    ),
    path(
        "customer/dat-phong/<int:booking_id>/huy/",
        customer_cancel_booking,
        name="customer-cancel-booking",
    ),
    path(
        "customer/dat-phong/<int:booking_id>/check-out/",
        customer_checkout,
        name="customer-checkout",
    ),
    path("customer/dat-phong/<int:booking_id>/qr/", booking_qr, name="booking-qr"),
    path("booking/qr/<str:token>/", booking_qr_scan, name="booking-qr-scan"),
    path("customer/phong/", room_list, name="room-list"),
    path("customer/phong/<int:room_id>/", room_detail, name="room-detail"),
    path("customer/villa/<int:villa_id>/", villa_detail, name="villa-detail"),
    path("customer/villa-booking/<int:booking_id>/", villa_booking_detail, name="villa-booking-detail"),
    path("customer/villa-booking/<int:booking_id>/thanh-toan/", villa_payment, name="villa-payment"),
    path("customer/villa-booking/<int:booking_id>/thanh-toan/qr/", villa_payment_qr, name="villa-payment-qr"),
    path("thanh-toan/villa/qr/<str:token>/", villa_payment_qr_scan, name="villa-payment-qr-scan"),
    path("thanh-toan/villa/trang-thai/<int:booking_id>/", villa_payment_status, name="villa-payment-status"),
    path("customer/villa-booking/<int:booking_id>/hoa-don/", villa_invoice, name="villa-invoice"),
    path("customer/villa-booking/<int:booking_id>/danh-gia/", villa_review, name="villa-review"),
    path(
        "customer/danh-gia/<int:booking_id>/<int:room_type_id>/",
        room_review,
        name="room-review",
    ),
    path(
        "customer/dat-phong/<int:booking_id>/thanh-toan/",
        booking_payment,
        name="booking-payment",
    ),
    path(
        "customer/dat-phong/<int:booking_id>/thanh-toan/qr/",
        booking_payment_qr,
        name="booking-payment-qr",
    ),
    path("thanh-toan/qr/<str:token>/", payment_qr_scan, name="payment-qr-scan"),
    path(
        "dat-phong/<int:booking_id>/hoa-don/", booking_invoice, name="booking-invoice"
    ),
    path(
        "thanh-toan/momo/ket-qua/<int:booking_id>/",
        booking_payment_result,
        name="booking-payment-result",
    ),
    path("thanh-toan/momo/ipn/", momo_ipn, name="momo-ipn"),
    path(
        "thanh-toan/trang-thai/<int:booking_id>/",
        booking_payment_status,
        name="booking-payment-status",
    ),
    path("thanh-toan/webhook/", bank_payment_webhook, name="bank-payment-webhook"),
    path("thanh-toan/sepay/webhook/", bank_payment_webhook, name="sepay-webhook"),
    path(
        "customer/tu-van/",
        customer_consultation,
        name="customer-consultation",
    ),
    # THÊM ĐƯỜNG DẪN API CHAT TẠI ĐÂY
    path("api/send-chat/", send_customer_chat, name="send-customer-chat"),
    path("api/get-chat/", get_customer_chat_messages, name="get-customer-chat"),
    path(
        "customer/thong-bao/<int:notification_id>/da-doc/",
        mark_customer_notification_read,
        name="mark-customer-notification-read",
    ),
]
