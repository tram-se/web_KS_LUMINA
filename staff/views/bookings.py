from io import BytesIO

from datetime import date, timedelta
import json

# pyrefly: ignore [missing-import]
from django.contrib import messages

# pyrefly: ignore [missing-import]
from django.db import transaction
from django.http import JsonResponse
from django.http import HttpResponse
from django.urls import reverse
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
from accounts.views.common import _branded_qr_png, _public_absolute_url
from admin_panel.models import Room, RoomImage, RoomPrice, RoomType

from ..forms import (
    BookingStatusForm,
    ConsultationStatusForm,
    CustomerUpdateForm,
    RoomListingEditForm,
    RoomListingForm,
    RefundProofForm,
)
from accounts.services import (
    cancel_booking,
    checkout_booking,
    confirm_refund,
    mark_booking_paid,
)


# Trang tổng quan Staff – thống kê booking, check-in, tư vấn, khách hàng và booking gần đây

from .common import *

@staff_required
def staff_bookings(request):
    """View staff bookings, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    room_bookings = list(Booking.objects.select_related("customer", "room").all())
    villa_bookings = list(
        VillaBooking.objects.select_related("customer", "villa").all()
    )
    for booking in room_bookings:
        booking.is_villa = False
    for booking in villa_bookings:
        booking.is_villa = True
    bookings = room_bookings + villa_bookings
    status = request.GET.get("status")
    query = request.GET.get("q", "").strip()
    if status in Booking.Status.values:
        bookings = [
            booking for booking in bookings if booking.status == status
        ]
    if query:
        bookings = [
            booking for booking in bookings if booking.booking_code == query
        ]
    bookings.sort(key=lambda booking: booking.created_at, reverse=True)
    active_bookings = (
        Booking.objects.select_related("customer", "room")
        .exclude(status=Booking.Status.CANCELLED)
        .order_by("room_type", "check_in", "check_out")
    )
    schedule_by_type = {}
    for booking in active_bookings:
        schedule = schedule_by_type.setdefault(
            booking.room_type,
            {
                "name": booking.room_type,
                "bookings": [],
                "start": booking.check_in,
                "end": booking.check_out,
            },
        )
        schedule["start"] = min(schedule["start"], booking.check_in)
        schedule["end"] = max(schedule["end"], booking.check_out)
        schedule["bookings"].append(booking)
    return render(
        request,
        "staff/danh_sach_dat_phong.html",
        {
            "bookings": bookings,
            "active_status": status,
            "query": query,
            "room_schedule": schedule_by_type.values(),
        },
    )


# Sơ đồ phòng / Room Map
@staff_required
def staff_booking_detail(request, booking_id):
    """View staff booking detail, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    booking = get_object_or_404(
        Booking.objects.select_related(
            "customer",
            "room"
        ).prefetch_related(
            "check_in_request",
            "room_assignments__room",
            "guests"
        ),
        pk=booking_id,
    )

    form = BookingStatusForm(
        request.POST or None,
        instance=booking
    )

    # ==================================================
    # CẬP NHẬT TRẠNG THÁI ĐƠN ĐẶT PHÒNG
    # ==================================================

    if request.method == "POST" and form.is_valid():
        if (
            booking.status == Booking.Status.CANCELLED
            and form.cleaned_data["status"] != Booking.Status.CANCELLED
        ):
            messages.error(request, "Booking đã hủy không thể mở lại.")
            return redirect("staff-booking-detail", booking_id=booking.pk)
        if (
            form.cleaned_data["status"] == Booking.Status.CANCELLED
            and booking.status != Booking.Status.CANCELLED
        ):
            try:
                cancel_booking(
                    booking.pk,
                    _get_current_staff(request),
                    form.cleaned_data["notes"],
                )
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, f"Đã hủy booking {booking.booking_code}.")
            return redirect("staff-booking-detail", booking_id=booking.pk)
        with transaction.atomic():
            locked_booking = Booking.objects.select_for_update().get(
                pk=booking.pk
            )
            previous_status = locked_booking.status

            assigned_rooms = list(
                locked_booking.room_assignments.select_related(
                    "room"
                ).all()
            )

            if not assigned_rooms and locked_booking.room_id:
                assigned_rooms = [None]

            locked_booking.status = form.cleaned_data["status"]
            locked_booking.notes = form.cleaned_data["notes"]

            locked_booking.save(
                update_fields=(
                    "status",
                    "notes",
                    "updated_at"
                )
            )

            # Xác nhận đặt phòng
            if locked_booking.status == Booking.Status.CONFIRMED:
                room_ids = [
                    assignment.room_id
                    for assignment in assigned_rooms
                    if assignment
                ]

                if locked_booking.room_id and not room_ids:
                    room_ids = [locked_booking.room_id]

                Room.objects.filter(
                    pk__in=room_ids
                ).update(
                    status=Room.Status.BOOKED
                )

            # Hủy đặt phòng
            if locked_booking.status == Booking.Status.CANCELLED:
                room_ids = [
                    assignment.room_id
                    for assignment in assigned_rooms
                    if assignment
                ]

                if locked_booking.room_id and not room_ids:
                    room_ids = [locked_booking.room_id]

                Room.objects.filter(
                    pk__in=room_ids
                ).update(
                    status=Room.Status.AVAILABLE
                )

            # Chỉ báo cho khách khi trạng thái thực sự chuyển đổi.
            if (
                locked_booking.status != previous_status
                and locked_booking.status in (
                    Booking.Status.CONFIRMED,
                    Booking.Status.CANCELLED,
                )
            ):
                if locked_booking.status == Booking.Status.CONFIRMED:
                    title = "Đặt phòng đã được xác nhận"
                    message = (
                        f"Booking {locked_booking.booking_code} "
                        "đã được nhân viên duyệt."
                    )
                else:
                    title = "Đặt phòng đã bị hủy"
                    message = (
                        f"Booking {locked_booking.booking_code} "
                        "đã được nhân viên hủy."
                    )
                Notification.objects.create(
                    recipient=locked_booking.customer,
                    booking=locked_booking,
                    title=title,
                    message=message,
                )

        # Lấy danh sách số phòng được gán
        room_numbers = list(
            locked_booking.room_assignments.values_list(
                "room__number",
                flat=True
            )
        )

        if not room_numbers and locked_booking.room:
            room_numbers = [locked_booking.room.number]

        messages.success(
            request,
            (
                f"Đã cập nhật đơn {booking.booking_code}. "
                f"Số phòng: {', '.join(room_numbers) or 'chưa gán'}."
            ),
        )

        return redirect(
            "staff-booking-detail",
            booking_id=booking.pk
        )

    # ==================================================
    # THÔNG TIN KHÁCH ĐẠI DIỆN
    # ==================================================

    representative_name = (
        booking.guest_full_name
        or booking.customer.full_name
        or ""
    ).strip().casefold()

    representative_phone = (
        booking.guest_phone
        or booking.customer.phone_number
        or ""
    ).strip()

    representative_id = (
        booking.guest_id_number or ""
    ).strip()

    # ==================================================
    # DANH SÁCH KHÁCH PHÁT SINH
    # LOẠI TRỪ KHÁCH ĐẠI DIỆN
    # ==================================================

    additional_guests = []

    for guest in booking.guests.all():
        guest_name = (
            guest.full_name or ""
        ).strip().casefold()

        guest_phone = (
            guest.phone or ""
        ).strip()

        guest_id = (
            guest.id_number or ""
        ).strip()

        # Kiểm tra trùng CCCD
        same_id = (
            bool(representative_id)
            and bool(guest_id)
            and guest_id == representative_id
        )

        # Kiểm tra trùng họ tên và số điện thoại
        same_person = (
            bool(representative_name)
            and bool(representative_phone)
            and guest_name == representative_name
            and guest_phone == representative_phone
        )

        # Bỏ qua nếu là khách đại diện
        if same_id or same_person:
            continue

        # Chỉ thêm khách phát sinh thực sự
        additional_guests.append(guest)

    # ==================================================
    # HIỂN THỊ CHI TIẾT ĐƠN
    # ==================================================

    return render(
        request,
        "staff/chi_tiet_dat_phong_nhan_vien.html",
        {
            "booking": booking,
            "form": form,
            "additional_guests": additional_guests,
            "check_in_request": getattr(
                booking,
                "check_in_request",
                None
            ),
        },
    )

# Xử lý yêu cầu Check-in

@staff_required
def staff_checkin_request_action(request, request_id, action):
    """View staff checkin request action, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    if request.method != "POST" or action not in ("approve", "reject"):
        return redirect("staff-home")
    with transaction.atomic():
        check_in_request = get_object_or_404(
            CheckInRequest.objects.select_for_update().select_related("booking"),
            pk=request_id,
        )
        booking = Booking.objects.select_for_update().get(
            pk=check_in_request.booking_id
        )
        if check_in_request.status != CheckInRequest.Status.PENDING:
            messages.info(request, "Yêu cầu này đã được xử lý trước đó.")
        elif action == "approve" and booking.status == Booking.Status.CONFIRMED:
            if not (booking.check_in <= date.today() < booking.check_out):
                messages.error(
                    request, "Đơn không nằm trong thời gian nhận phòng hôm nay."
                )
            else:
                booking.status = Booking.Status.CHECKED_IN
                booking.actual_check_in_at = timezone.now()
                booking.save(
                    update_fields=("status", "actual_check_in_at", "updated_at")
                )
                check_in_request.status = CheckInRequest.Status.APPROVED
                check_in_request.save(update_fields=("status",))
                Notification.objects.create(
                    recipient=booking.customer,
                    booking=booking,
                    title="Check-in đã được xác nhận",
                    message=(
                        f"Booking {booking.booking_code} "
                        "đã được nhân viên xác nhận check-in."
                    ),
                )
                messages.success(
                    request, f"Đã check-in booking {booking.booking_code}."
                )
        elif action == "reject" and booking.status == Booking.Status.CONFIRMED:
            check_in_request.status = CheckInRequest.Status.REJECTED
            check_in_request.reviewed_at = timezone.now()
            check_in_request.save(update_fields=("status", "reviewed_at"))
            Notification.objects.create(
                recipient=booking.customer,
                booking=booking,
                title="Yêu cầu check-in bị từ chối",
                message=(
                    f"Yêu cầu check-in của booking {booking.booking_code} "
                    "đã bị nhân viên từ chối."
                ),
            )
            messages.warning(
                request, f"Đã từ chối yêu cầu check-in {booking.booking_code}."
            )
        else:
            messages.error(request, "Booking không còn đủ điều kiện check-in.")
    return redirect("staff-booking-detail", booking_id=booking.pk)


# Xử lý thanh toán

@staff_required
def staff_payment_action(request, booking_id, action):
    """View staff payment action, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    if request.method != "POST" or action not in ("approve", "reject"):
        return redirect("staff-bookings")
    booking = get_object_or_404(Booking, pk=booking_id)
    if booking.payment_status != Booking.PaymentStatus.PENDING:
        messages.info(
            request, "Thanh toán này đã được xử lý hoặc chưa được khách gửi xác nhận."
        )
    elif action == "approve":
        mark_booking_paid(booking.pk, booking.payment_reference)
        messages.success(request, f"Đã xác nhận thanh toán đơn {booking.booking_code}.")
    else:
        booking.payment_status = Booking.PaymentStatus.REJECTED
        booking.save(update_fields=("payment_status", "updated_at"))
        Notification.objects.create(
            recipient=booking.customer,
            booking=booking,
            title="Thanh toán chưa được chấp nhận",
            message=(
                f"Thanh toán của booking {booking.booking_code} "
                "chưa được nhân viên chấp nhận. Vui lòng kiểm tra lại."
            ),
        )
        messages.warning(request, f"Đã từ chối thanh toán đơn {booking.booking_code}.")
    return redirect("staff-booking-detail", booking_id=booking.pk)


@staff_required
def staff_refund_action(request, booking_id):
    if request.method != "POST":
        return redirect("staff-booking-detail", booking_id=booking_id)
    try:
        confirm_refund(booking_id, _get_current_staff(request))
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Đã xác nhận hoàn tiền cho booking.")
    return redirect("staff-booking-detail", booking_id=booking_id)


@staff_required
def staff_refund_qr(request, booking_id):
    booking = get_object_or_404(Booking, pk=booking_id)
    scan_url = _public_absolute_url(
        request,
        reverse("staff-refund-qr-scan", kwargs={"token": booking.qr_token})
    )
    image = _branded_qr_png(
        scan_url, color="#a63d35", label="LUMINA", subtitle="HOÀN TIỀN"
    )
    output = BytesIO()
    image.save(output, format="PNG")
    return HttpResponse(output.getvalue(), content_type="image/png")


def staff_refund_qr_scan(request, token):
    booking = get_object_or_404(Booking, qr_token=token)
    form = RefundProofForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            confirm_refund(
                booking.pk,
                _get_current_staff(request),
                form.cleaned_data["refund_proof"],
            )
        except ValueError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(
                request, "Đã tải chứng từ và tự động xác nhận hoàn tiền."
            )
            return redirect("staff-booking-detail", booking_id=booking.pk)
    return render(
        request,
        "accounts/ket_qua_hoan_tien.html",
        {"booking": booking, "form": form},
    )


@staff_required
def staff_checkout(request, booking_id):
    """View staff checkout, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    if request.method != "POST":
        return redirect("staff-booking-detail", booking_id=booking_id)
    booking = get_object_or_404(Booking, pk=booking_id)
    if booking.status != Booking.Status.CHECKED_IN:
        messages.error(request, "Chỉ booking đang check-in mới có thể check-out.")
    else:
        _, changed = checkout_booking(booking.pk)
        if changed:
            messages.success(request, f"Đã check-out booking {booking.booking_code}.")
        else:
            messages.info(request, "Booking đã được check-out trước đó.")
    return redirect("staff-booking-detail", booking_id=booking.pk)


# Danh sách khách hàng
