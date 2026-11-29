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
    VillaBooking,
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

def _get_current_customer(request):
    """Hàm hỗ trợ get current customer, phục vụ xử lý nội bộ cho module."""
    return getattr(request, "customer_user", None) or (
        request.user
        if hasattr(request, "user") and request.user.is_authenticated
        else None
    )


# Lấy nhân viên hiện tại từ middleware hoặc phiên đăng nhập Django.

def _get_current_staff(request):
    """Hàm hỗ trợ get current staff, phục vụ xử lý nội bộ cho module."""
    return getattr(request, "staff_user", None) or (
        request.user
        if hasattr(request, "user") and request.user.is_authenticated
        else None
    )


# Lấy phòng chat của khách hoặc tạo phòng chat mới nếu chưa tồn tại.

def _get_or_create_customer_room(request, booking=None, booking_id=None):
    """Hàm hỗ trợ get or create customer room, phục vụ xử lý nội bộ cho module."""
    user = _get_current_customer(request)
    if user is None:
        return None
    if user and booking is None:
        booking_id = booking_id or request.GET.get("booking_id")
        if booking_id:
            booking = user.bookings.filter(pk=booking_id).exclude(
                status=Booking.Status.CANCELLED
            ).first()
        if booking is None and booking_id:
            villa_booking = VillaBooking.objects.filter(
                pk=booking_id,
                customer=user,
            ).exclude(status=VillaBooking.Status.CANCELLED).first()
            if villa_booking is not None:
                booking = None
        if booking is None and not booking_id:
            booking = user.bookings.exclude(
                status=Booking.Status.CANCELLED
            ).order_by("-created_at").first()
        if booking is None and booking_id:
            room = ChatRoom.objects.filter(
                customer=user,
                booking__isnull=True,
            ).order_by("-updated_at").first()
            if room is not None:
                return room
        if booking is None and not booking_id:
            return None
    if user:
        cust_name = (
            getattr(user, "full_name", "") or user.get_full_name() or user.username
        )
        cust_phone = getattr(user, "phone_number", "")
        if (
            not cust_phone
            and hasattr(user, "profile")
            and hasattr(user.profile, "phone_number")
        ):
            cust_phone = user.profile.phone_number
        if not cust_phone:
            cust_phone = "Chưa có"

        if booking is not None:
            # Một phòng vật lý dùng chung một đoạn chat qua nhiều booking.
            # Tìm room cũ theo phòng trước khi tạo room theo booking mới.
            room = (
                ChatRoom.objects.filter(
                    booking__room=booking.room,
                )
                .order_by("-updated_at")
                .first()
                if booking.room_id
                else None
            )
            if room is None and booking.room_assignments.exists():
                room = (
                    ChatRoom.objects.filter(
                        booking__room_assignments__room__in=booking.room_assignments.values(
                            "room_id"
                        ),
                    )
                    .order_by("-updated_at")
                    .first()
                )
            if room is not None and room.booking_id != booking.pk:
                room.booking = booking
                room.customer = user
                room.save(update_fields=("booking", "customer", "updated_at"))
        else:
            room = None

        if room is None and booking is None:
            room, _ = ChatRoom.objects.get_or_create(
                customer=user,
                booking__isnull=True,
                defaults={
                    "customer_name": cust_name,
                    "customer_phone": cust_phone,
                },
            )
        elif room is None:
            room, _ = ChatRoom.objects.get_or_create(
                booking=booking,
                defaults={
                    "customer": user,
                    "customer_name": cust_name,
                    "customer_phone": cust_phone,
                },
            )
        if not room.customer_name or room.customer_name == "Khách vãng lai":
            room.customer_name = cust_name
        if (
            cust_phone
            and cust_phone != "Chưa có"
            and (not room.customer_phone or room.customer_phone == "Chưa có")
        ):
            room.customer_phone = cust_phone
        return room

    return None


# Tiếp nhận tin nhắn từ khách, xử lý chatbot hoặc chuyển cho nhân viên.

__all__ = [name for name in globals() if not name.startswith('__')]
