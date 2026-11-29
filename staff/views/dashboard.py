from datetime import date, timedelta
import json

# pyrefly: ignore [missing-import]
from django.contrib import messages

# pyrefly: ignore [missing-import]
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from accounts.decorators import staff_required
from accounts.chatbot import generate_bot_response, parse_intent
from accounts.models import (
    Booking,
    ChatMessage,
    ChatRoom,
    CheckInRequest,
    ConsultationRequest,
    Notification,
    User,
)
from admin_panel.models import Room, RoomImage, RoomPrice, RoomType

from ..forms import (
    BookingStatusForm,
    ConsultationStatusForm,
    CustomerUpdateForm,
    RoomListingEditForm,
    RoomListingForm,
)
from accounts.services import mark_booking_paid


# Trang tổng quan Staff – thống kê booking, check-in, tư vấn, khách hàng và booking gần đây

from .common import *

@staff_required
def staff_home(request):
    """View staff home, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    context = {
        "pending_bookings": Booking.objects.filter(
            status=Booking.Status.PENDING
        ).count(),
        "confirmed_bookings": Booking.objects.filter(
            status=Booking.Status.CONFIRMED
        ).count(),
        "pending_checkin_requests": CheckInRequest.objects.filter(
            status=CheckInRequest.Status.PENDING,
            booking__status=Booking.Status.CONFIRMED,
        ).count(),
        "pending_checkin_requests_list": CheckInRequest.objects.filter(
            status=CheckInRequest.Status.PENDING,
            booking__status=Booking.Status.CONFIRMED,
        ).select_related("booking", "booking__customer", "booking__room")[:10],
        "new_consultations": ConsultationRequest.objects.filter(
            status=ConsultationRequest.Status.NEW
        ).count(),
        "customer_count": User.objects.filter(role=User.Role.CUSTOMER).count(),
        "recent_bookings": Booking.objects.select_related("customer")[:5],
        "recent_consultations": ConsultationRequest.objects.filter(
            status=ConsultationRequest.Status.NEW
        )[:4],
    }
    return render(request, "staff/trang_chu_nhan_vien.html", context)


# Thông báo Staff – lấy thông báo và tự đánh dấu đã đọc

@staff_required
def staff_notifications(request):
    """View staff notifications, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    Notification.objects.filter(
        recipient=request.staff_user, is_read=False
    ).update(is_read=True)
    notifications = Notification.objects.filter(recipient=request.staff_user)
    return render(
        request, "staff/thong_bao_nhan_vien.html", {"notifications": notifications}
    )


# Quản lý đặt phòng
