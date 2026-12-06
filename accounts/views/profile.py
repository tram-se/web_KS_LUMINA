import hashlib
import hmac
import json
import uuid
from datetime import date
from io import BytesIO
from pathlib import Path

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

import qrcode
import requests
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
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
)
from ..services import mark_booking_paid


# Tạo URL tuyệt đối cho các liên kết được nhúng trong mã QR.

from .common import *


@customer_required
@ensure_csrf_cookie
def customer_notifications(request):
    """View customer notifications, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    recipient = request.customer_user

    if request.method == "GET":
        Notification.objects.filter(
            recipient=recipient,
            is_read=False,
        ).update(is_read=True)

    notifications = Notification.objects.filter(
        recipient=recipient
    ).order_by("-created_at")

    return render(
        request,
        "accounts/thong_bao.html",
        {"notifications": notifications},
    )


@customer_required
def customer_notification_status(request):
    """View customer notification status, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    recipient = request.customer_user
    latest_notification_id = (
        Notification.objects.filter(recipient=recipient)
        .order_by("-pk")
        .values_list("pk", flat=True)
        .first()
        or 0
    )
    unread_count = Notification.objects.filter(
        recipient=recipient,
        is_read=False,
    ).count()
    return JsonResponse(
        {
            "latest_notification_id": latest_notification_id,
            "unread_count": unread_count,
        }
    )


@customer_required
def mark_all_customer_notifications_read(request):
    """Đánh dấu toàn bộ thông báo của khách hàng hiện tại là đã đọc."""
    if request.method != "POST":
        return JsonResponse(
            {
                "success": False,
                "message": "Phương thức không hợp lệ.",
            },
            status=405,
        )

    updated_count = Notification.objects.filter(
        recipient=request.customer_user,
        is_read=False,
    ).update(is_read=True)

    return JsonResponse(
        {
            "success": True,
            "updated_count": updated_count,
            "unread_count": 0,
        }
    )


@customer_required
def mark_customer_notification_read(request, notification_id):
    """View mark customer notification read, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    if request.method != "POST":
        return JsonResponse(
            {
                "success": False,
                "message": "Phương thức không hợp lệ.",
            },
            status=405,
        )

    notification = Notification.objects.filter(
        pk=notification_id,
        recipient=request.customer_user,
    ).first()

    if notification is None:
        return JsonResponse(
            {
                "success": False,
                "message": "Không tìm thấy thông báo.",
            },
            status=404,
        )

    if not notification.is_read:
        notification.is_read = True
        notification.save(update_fields=["is_read"])

    unread_count = Notification.objects.filter(
        recipient=request.customer_user,
        is_read=False,
    ).count()

    return JsonResponse(
        {
            "success": True,
            "updated": True,
            "notification_id": notification.pk,
            "unread_count": unread_count,
        }
    )
# Xem/chỉnh sửa thông tin tài khoản khách hàng

@customer_required
def customer_profile(request):
    """View customer profile, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    form = CustomerProfileForm(request.POST or None, instance=request.customer_user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Đã cập nhật thông tin tài khoản.")
        return redirect("customer-profile")
    return render(request, "accounts/ho_so_khach_hang.html", {"form": form})


# đăng xuất khách hàng, xóa session và chuyển hướng về trang đăng nhập

@customer_required
def customer_consultation(request):
    """View customer consultation, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    return render(request, "accounts/tu_van_khach_hang.html")
