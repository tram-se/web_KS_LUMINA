import hashlib
import hmac
import json
import uuid
from datetime import date
from io import BytesIO
from pathlib import Path

import qrcode
import requests
from PIL import Image, ImageDraw, ImageFont

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt, ensure_csrf_cookie

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from admin_panel.models import Room, RoomPrice, RoomType

from ..decorators import customer_required

from ..forms import (
    BookingRequestForm,
    CustomerLoginForm,
    CustomerProfileForm,
    CustomerRegistrationForm,
    PaymentProofForm,
    RoomSearchForm,
)

from ..models import (
    Booking,
    BookingRoom,
    ChatMessage,
    ChatRoom,
    CheckInRequest,
    ConsultationRequest,
    Notification,
    User,
    VillaBooking,
)

from ..services import mark_booking_paid

from .common import *


# ============================================================
# HÀM HỖ TRỢ TÍNH SỐ LƯỢNG PHÒNG TRỐNG
# ============================================================

def _available_quantity(room_type):
    """
    Đếm số phòng thuộc loại phòng hiện tại
    có trạng thái AVAILABLE.

    Lưu ý:
    Chưa tính số phòng đã được đặt trước
    theo ngày nhận phòng và trả phòng.
    """

    return room_type.rooms.exclude(status=Room.Status.MAINTENANCE).count()


# ============================================================
# ĐĂNG NHẬP KHÁCH HÀNG
# ============================================================

@never_cache
@ensure_csrf_cookie
def customer_login(request):

    """View customer login, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    form = CustomerLoginForm(
        request,
        data=request.POST or None
    )

    if request.method == "POST" and form.is_valid():

        user = form.get_user()

        if (
            user
            and user.role == User.Role.CUSTOMER
            and user.is_active
        ):

            request.session.cycle_key()

            request.session["customer_user_id"] = user.pk

            messages.success(
                request,
                "Đăng nhập khu vực khách hàng thành công."
            )

            return redirect(_next_url(request))

        form.add_error(
            None,
            "Tài khoản này không thuộc khu vực Customer."
        )

    return render(
        request,
        "accounts/dang_nhap.html",
        {
            "form": form,
            "login_area": "Customer",
            "next_url": _next_url(request),
        },
    )


# ============================================================
# ĐĂNG KÝ KHÁCH HÀNG
# ============================================================

@never_cache
@ensure_csrf_cookie
def register(request):

    """View register, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    form = CustomerRegistrationForm(
        request.POST or None
    )

    if request.method == "POST" and form.is_valid():

        user = form.save()

        request.session.cycle_key()

        request.session["customer_user_id"] = user.pk

        messages.success(
            request,
            "Đăng ký tài khoản thành công."
        )

        return redirect(_next_url(request))

    return render(
        request,
        "accounts/dang_ky.html",
        {
            "form": form,
            "next_url": _next_url(request),
        },
    )


# ============================================================
# PHÂN QUYỀN ADMIN / STAFF / CUSTOMER
# ============================================================

def dashboard(request):

    # Quản trị viên
    """View dashboard, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    if (
        request.user.is_authenticated
        and request.user.role == User.Role.ADMIN
    ):
        return redirect("admin-home")

    # Nhân viên
    if request.staff_user is not None:
        return redirect("staff-home")

    # Khách hàng
    if request.customer_user is not None:
        return redirect("customer-home")

    # Chưa đăng nhập
    return redirect("login")


# ============================================================
# TRANG CHỦ KHÁCH HÀNG
# ============================================================

def customer_home(request):

    """View customer home, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    recent_bookings = []

    # Lấy 5 booking gần đây của khách hàng
    if request.customer_user is not None:

        room_bookings = Booking.objects.filter(
            customer=request.customer_user
        ).select_related("room")
        villa_bookings = VillaBooking.objects.filter(
            customer=request.customer_user
        ).select_related("villa")
        recent_bookings = sorted(
            [
                *room_bookings,
                *villa_bookings,
            ],
            key=lambda booking: booking.created_at,
            reverse=True,
        )[:5]

    # Lấy các loại phòng đang được công khai
    room_types = list(
        RoomType.objects.filter(
            is_active=True,
            listing_status=RoomType.ListingStatus.PUBLISHED,
        ).prefetch_related(
            "rooms",
            "prices",
            "images",
            "amenities"
        )
    )

    # Xử lý thông tin từng loại phòng
    for room_type in room_types:

        # Phòng đại diện
        room_type.featured_room = (
            room_type.rooms.filter(
                status=Room.Status.AVAILABLE
            ).first()
            or room_type.rooms.first()
        )

        # Số lượng phòng có trạng thái AVAILABLE
        room_type.available_quantity = _available_quantity(
            room_type
        )

        # Giá phòng hiện tại
        room_type.current_price = _room_price(
            room_type
        )

        # Ảnh đại diện
        uploaded_image = room_type.images.first()

        if uploaded_image:
            room_type.image_url = uploaded_image.image.url

    # Hiển thị trang chủ
    return render(
        request,
        "accounts/trang_chu_khach_hang.html",
        {
            "recent_bookings": recent_bookings,
            "room_types": room_types,
            "search_form": RoomSearchForm(),
        },
    )


# ============================================================
# ĐĂNG XUẤT KHÁCH HÀNG
# ============================================================

def customer_logout(request):

    """View customer logout, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    if request.method == "POST":

        # Xóa session đăng nhập khách hàng
        request.session.pop(
            "customer_user_id",
            None
        )

        # Chuyển về trang chủ
        return redirect("customer-home")

    return render(
        request,
        "accounts/dang_xuat.html",
        {
            "logout_area": "Customer",
            "cancel_url": "/customer/",
        },
    )