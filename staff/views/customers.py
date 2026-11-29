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
def staff_customers(request):
    """View staff customers, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    query = request.GET.get("q", "").strip()
    customers = User.objects.filter(role=User.Role.CUSTOMER)
    if query:
        customers = customers.filter(full_name__icontains=query) | customers.filter(
            phone_number__icontains=query
        )
    return render(
        request,
        "staff/danh_sach_khach_hang.html",
        {"customers": customers.distinct(), "query": query},
    )


# Chi tiết khách hàng

@staff_required
def staff_customer_detail(request, customer_id):
    """View staff customer detail, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    customer = get_object_or_404(User, pk=customer_id, role=User.Role.CUSTOMER)
    form = CustomerUpdateForm(request.POST or None, instance=customer)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Đã cập nhật thông tin khách hàng.")
        return redirect("staff-customer-detail", customer_id=customer.pk)
    return render(
        request,
        "staff/chi_tiet_khach_hang.html",
        {"customer": customer, "form": form, "bookings": customer.bookings.all()[:5]},
    )


# ==========================================================
# LIVE CHAT
# ==========================================================


# Lấy khách hàng hiện tại từ middleware hoặc phiên đăng nhập Django.
