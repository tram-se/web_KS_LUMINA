from django.urls import path

from .auth import (
    staff_login,
    staff_logout,
    staff_register,
     staff_activate,
)

from .views.bookings import (
    staff_booking_edit,
    staff_booking_detail,
    staff_bookings,
    staff_checkin_request_action,
    staff_payment_action,
    staff_refund_action,
    staff_refund_qr,
    staff_refund_qr_scan,
    staff_checkout,
    staff_walkin_booking,
    staff_booking_payment_qr,
)

from .views.chat import (
    api_get_room_messages,
    api_staff_unread_messages,
    send_customer_chat,
    staff_consultations,
)

from .views.customers import (
    staff_customer_detail,
    staff_customers,
)

from .views.dashboard import (
    staff_home,
    staff_notifications,
)

from .views.rooms import (
    staff_room_create,
    staff_room_detail,
    staff_villa_detail,
    staff_villa_create,
    staff_villa_edit,
    staff_villas,
    staff_room_edit,
    staff_room_map,
    staff_rooms,
)


urlpatterns = [

    # ==================================================
    # ĐĂNG NHẬP / ĐĂNG KÝ / ĐĂNG XUẤT
    # ==================================================

    path(
        "staff/dang-nhap/",
        staff_login,
        name="staff-login",
    ),

    path(
        "staff/dang-ky/",
        staff_register,
        name="staff-register",
    ),

    path(
        "staff/dang-xuat/",
        staff_logout,
        name="staff-logout",
    ),

    # ==================================================
    # TRANG TỔNG QUAN NHÂN VIÊN
    # ==================================================

    path(
        "staff/",
        staff_home,
        name="staff-home",
    ),

    path(
        "staff/thong-bao/",
        staff_notifications,
        name="staff-notifications",
    ),

    # ==================================================
    # QUẢN LÝ ĐẶT PHÒNG
    # ==================================================

    path(
        "staff/dat-phong/",
        staff_bookings,
        name="staff-bookings",
    ),
    path(
        "staff/dat-phong-truc-tiep/",
        staff_walkin_booking,
        name="staff-walkin-booking",
    ),

    path(
        "staff/dat-phong/<int:booking_id>/",
        staff_booking_detail,
        name="staff-booking-detail",
    ),
    path(
        "staff/dat-phong/<int:booking_id>/chinh-sua/",
        staff_booking_edit,
        name="staff-booking-edit",
    ),
    path(
        "staff/dat-phong/<int:booking_id>/thanh-toan/qr/",
        staff_booking_payment_qr,
        name="staff-booking-payment-qr",
    ),

    path(
        "staff/check-in-requests/<int:request_id>/<str:action>/",
        staff_checkin_request_action,
        name="staff-checkin-request-action",
    ),

    path(
        "staff/thanh-toan/<int:booking_id>/<str:action>/",
        staff_payment_action,
        name="staff-payment-action",
    ),
    path(
        "staff/dat-phong/<int:booking_id>/xac-nhan-hoan-tien/",
        staff_refund_action,
        name="staff-refund-action",
    ),
    path(
        "staff/dat-phong/<int:booking_id>/qr-hoan-tien/",
        staff_refund_qr,
        name="staff-refund-qr",
    ),
    path(
        "staff/hoan-tien/qr/<str:token>/",
        staff_refund_qr_scan,
        name="staff-refund-qr-scan",
    ),
    path(
        "staff/dat-phong/<int:booking_id>/check-out/",
        staff_checkout,
        name="staff-checkout",
    ),

    # ==================================================
    # QUẢN LÝ PHÒNG
    # ==================================================

    path(
        "staff/so-do-phong/",
        staff_room_map,
        name="staff-room-map",
    ),

    path(
        "staff/dang-phong/",
        staff_room_create,
        name="staff-room-create",
    ),

    path(
        "staff/phong-da-dang/",
        staff_rooms,
        name="staff-rooms",
    ),
    path(
        "staff/phong-da-dang/<int:room_type_id>/",
        staff_room_detail,
        name="staff-room-detail",
    ),
    path("staff/villa/", staff_villas, name="staff-villas"),
    path("staff/villa/tao/", staff_villa_create, name="staff-villa-create"),
    path("staff/villa/<int:villa_id>/sua/", staff_villa_edit, name="staff-villa-edit"),
    path(
        "staff/villa/<int:villa_id>/",
        staff_villa_detail,
        name="staff-villa-detail",
    ),

    path(
        "staff/phong-da-dang/<int:room_type_id>/sua/",
        staff_room_edit,
        name="staff-room-edit",
    ),

    # ==================================================
    # QUẢN LÝ KHÁCH HÀNG
    # ==================================================

    path(
        "staff/khach-hang/",
        staff_customers,
        name="staff-customers",
    ),

    path(
        "staff/khach-hang/<int:customer_id>/",
        staff_customer_detail,
        name="staff-customer-detail",
    ),

    # ==================================================
    # TƯ VẤN KHÁCH HÀNG & LIVE CHAT
    # ==================================================

    path(
        "staff/tu-van/",
        staff_consultations,
        name="staff-consultations",
    ),

    path(
        "staff/tu-van/<int:room_id>/",
        staff_consultations,
        name="staff-consultations-detail",
    ),

    # ==================================================
    # API CHAT
    # ==================================================

    # Khách hàng gửi tin nhắn
    path(
        "api/send-chat/",
        send_customer_chat,
        name="api-send-chat",
    ),

    # Nhân viên lấy danh sách tin nhắn theo phòng
    path(
        "api/staff/chat/<int:room_id>/",
        api_get_room_messages,
        name="api-staff-room-messages",
    ),

    # Đếm số tin nhắn chưa đọc giống Zalo
    path(
        "api/staff/chat/unread/",
        api_staff_unread_messages,
        name="staff-chat-unread",
    ),
    path(
        "staff/xac-nhan-email/<uidb64>/<token>/",
        staff_activate,
        name="staff-activate",
    ),

]