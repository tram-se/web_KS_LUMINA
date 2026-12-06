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
from django.views.decorators.csrf import ensure_csrf_cookie

import qrcode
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
    RefundQrForm,
    RoomSearchForm,
)
from ..models import (
    Booking,
    BookingGuest,
    BookingRoom,
    ChatMessage,
    ChatRoom,
    CheckInRequest,
    ConsultationRequest,
    Notification,
    User,
    VillaBooking,
)
from ..services import (
    cancellation_summary,
    cancel_booking,
    checkout_booking,
    mark_booking_paid,
    mark_villa_booking_paid,
)


# Tạo URL tuyệt đối cho các liên kết được nhúng trong mã QR.

from .common import *
from .common import _booking_confirmation_pdf

def _customer_booking_detail_context(booking, refund_qr_form=None):
    nights = (booking.check_out - booking.check_in).days
    cancellation = (
        cancellation_summary(booking)
        if booking.status in (Booking.Status.PENDING, Booking.Status.CONFIRMED)
        else None
    )
    needs_refund_qr = (
        cancellation is not None and cancellation["refund_amount"] > 0
    ) or (
        booking.status == Booking.Status.CANCELLED
        and booking.refund_status == Booking.RefundStatus.PENDING
        and not booking.refund_qr_image
    )
    if refund_qr_form is None:
        refund_qr_form = RefundQrForm(required=needs_refund_qr)
    if cancellation:
        total_seconds = max(0, int(cancellation["remaining"].total_seconds()))
        days, remainder = divmod(total_seconds, 86400)
        hours, remainder = divmod(remainder, 3600)
        minutes = remainder // 60
        cancellation["remaining_text"] = (
            f"{days} ngày {hours} giờ {minutes} phút"
        )
    review_room = booking.room_assignments.select_related("room__room_type").first()
    review_room_type_id = (
        review_room.room.room_type_id
        if review_room
        else booking.room.room_type_id
        if booking.room
        else None
    )
    return {
        "booking": booking,
        "nights": nights,
        "review_room_type_id": review_room_type_id,
        "cancellation": cancellation,
        "refund_qr_form": refund_qr_form,
    }


@customer_required
def customer_booking_detail(request, booking_id):
    """View customer booking detail, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    booking = get_object_or_404(
        Booking.objects.select_related("customer", "room").prefetch_related("guests", "room_assignments__room"),
        pk=booking_id,
        customer=request.customer_user,
    )
    return render(
        request,
        "accounts/chi_tiet_dat_phong.html",
        _customer_booking_detail_context(booking),
    )


@customer_required
def customer_edit_booking(request, booking_id):
    """Allow customers to edit booking details before payment is submitted."""
    booking = get_object_or_404(
        Booking.objects.select_related("customer", "room").prefetch_related(
            "guests", "room_assignments__room__room_type"
        ),
        pk=booking_id,
        customer=request.customer_user,
    )
    if (
        booking.status != Booking.Status.PENDING
        or booking.payment_status != Booking.PaymentStatus.UNPAID
        or booking.is_walk_in
    ):
        messages.error(request, "Đơn đặt phòng không còn trong trạng thái có thể chỉnh sửa.")
        return redirect("customer-booking-detail", booking_id=booking.pk)

    form = BookingRequestForm(
        request.POST or None,
        request.FILES or None,
        booking=booking,
    )
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        no_longer_editable = False
        with transaction.atomic():
            locked_booking = get_object_or_404(
                Booking.objects.select_for_update(),
                pk=booking.pk,
                customer=request.customer_user,
            )
            if (
                locked_booking.status != Booking.Status.PENDING
                or locked_booking.payment_status != Booking.PaymentStatus.UNPAID
                or locked_booking.is_walk_in
            ):
                no_longer_editable = True
            else:
                room_ids = list(
                    locked_booking.room_assignments.values_list("room_id", flat=True)
                )
                if not room_ids and locked_booking.room_id:
                    room_ids = [locked_booking.room_id]
                rooms = list(
                    Room.objects.select_for_update()
                    .select_related("room_type")
                    .filter(pk__in=room_ids)
                )
                room_type = rooms[0].room_type if rooms else None
                if len(rooms) < locked_booking.room_quantity:
                    form.add_error(
                        None,
                        "Không thể xác định đủ phòng của đơn này. Vui lòng liên hệ khách sạn.",
                    )
                elif room_type and data["guest_count"] > (
                    room_type.max_guests * locked_booking.room_quantity
                ):
                    form.add_error(
                        "guest_count",
                        f"Hạng phòng này chỉ phục vụ tối đa "
                        f"{room_type.max_guests * locked_booking.room_quantity} khách.",
                    )
                elif Booking.objects.filter(
                    Q(room_id__in=room_ids)
                    | Q(room_assignments__room_id__in=room_ids),
                    check_in__lt=data["check_out"],
                    check_out__gt=data["check_in"],
                ).exclude(pk=locked_booking.pk).exclude(
                    status__in=(Booking.Status.CANCELLED, Booking.Status.CHECKED_OUT)
                ).exists():
                    form.add_error(
                        None,
                        "Phòng đã được đặt trong khoảng ngày mới. Vui lòng chọn ngày khác.",
                    )
                else:
                    price = (
                        RoomPrice.objects.filter(
                            room_type=room_type,
                            is_active=True,
                            valid_from__lte=data["check_in"],
                        )
                        .filter(
                            Q(valid_to__isnull=True)
                            | Q(valid_to__gte=data["check_in"])
                        )
                        .order_by("-valid_from")
                        .first()
                        if room_type
                        else None
                    )
                    if not price:
                        form.add_error(
                            None,
                            "Hạng phòng chưa có giá áp dụng cho ngày nhận phòng mới.",
                        )
                    else:
                        locked_booking.guest_full_name = data["guest_full_name"]
                        locked_booking.guest_phone = data["guest_phone"]
                        locked_booking.guest_id_number = data["guest_id_number"]
                        locked_booking.id_card_front_image = (
                            data.get("id_card_front_image")
                            or locked_booking.id_card_front_image
                        )
                        locked_booking.id_card_back_image = (
                            data.get("id_card_back_image")
                            or locked_booking.id_card_back_image
                        )
                        locked_booking.check_in = data["check_in"]
                        locked_booking.check_in_time = data["check_in_time"]
                        locked_booking.check_out = data["check_out"]
                        locked_booking.check_out_time = data["check_out_time"]
                        locked_booking.guest_count = data["guest_count"]
                        locked_booking.notes = data["notes"]
                        nights = (data["check_out"] - data["check_in"]).days
                        locked_booking.total_price = (
                            price.price * nights * locked_booking.room_quantity
                        )
                        locked_booking.save()

                        existing_guests = {
                            guest.guest_number: guest
                            for guest in locked_booking.guests.all()
                        }
                        BookingGuest.objects.update_or_create(
                            booking=locked_booking,
                            guest_number=1,
                            defaults={
                                "full_name": data["guest_full_name"],
                                "phone": data["guest_phone"],
                                "id_number": data["guest_id_number"],
                                "id_card_front": locked_booking.id_card_front_image.name
                                or None,
                                "id_card_back": locked_booking.id_card_back_image.name
                                or None,
                            },
                        )
                        for number in range(2, data["guest_count"] + 1):
                            existing_guest = existing_guests.get(number)
                            BookingGuest.objects.update_or_create(
                                booking=locked_booking,
                                guest_number=number,
                                defaults={
                                    "full_name": data[f"guest_{number}_full_name"],
                                    "phone": data[f"guest_{number}_phone"],
                                    "id_number": data[f"guest_{number}_id_number"],
                                    "id_card_front": data.get(
                                        f"guest_{number}_id_card_front"
                                    )
                                    or (
                                        existing_guest.id_card_front
                                        if existing_guest
                                        else None
                                    ),
                                    "id_card_back": data.get(
                                        f"guest_{number}_id_card_back"
                                    )
                                    or (
                                        existing_guest.id_card_back
                                        if existing_guest
                                        else None
                                    ),
                                },
                            )
                        locked_booking.guests.filter(
                            guest_number__gt=data["guest_count"]
                        ).delete()

        if no_longer_editable:
            messages.error(
                request,
                "Đơn đặt phòng vừa thay đổi trạng thái nên không thể chỉnh sửa.",
            )
            return redirect("customer-booking-detail", booking_id=booking.pk)
        if not form.errors:
            messages.success(request, "Thông tin đặt phòng đã được cập nhật.")
            return redirect("customer-booking-detail", booking_id=booking.pk)

    return render(
        request,
        "accounts/chinh_sua_dat_phong.html",
        {"booking": booking, "form": form},
    )


@customer_required
def customer_cancel_booking(request, booking_id):
    if request.method != "POST":
        return redirect("customer-booking-detail", booking_id=booking_id)
    booking = get_object_or_404(
        Booking, pk=booking_id, customer=request.customer_user
    )
    if (
        booking.status == Booking.Status.CANCELLED
        and booking.refund_status == Booking.RefundStatus.PENDING
        and not booking.refund_qr_image
    ):
        refund_qr_form = RefundQrForm(request.POST, request.FILES, required=True)
        if refund_qr_form.is_valid():
            booking.refund_qr_image = refund_qr_form.cleaned_data["refund_qr_image"]
            booking.save(update_fields=("refund_qr_image", "updated_at"))
            messages.success(request, "Đã gửi mã QR nhận tiền cho Admin xử lý.")
            return redirect("customer-booking-detail", booking_id=booking.pk)
        return render(
            request,
            "accounts/chi_tiet_dat_phong.html",
            _customer_booking_detail_context(booking, refund_qr_form),
        )

    summary = cancellation_summary(booking)
    refund_qr_form = RefundQrForm(
        request.POST,
        request.FILES,
        required=summary["refund_amount"] > 0,
    )
    if not refund_qr_form.is_valid():
        return render(
            request,
            "accounts/chi_tiet_dat_phong.html",
            _customer_booking_detail_context(booking, refund_qr_form),
        )
    try:
        cancel_booking(
            booking.pk,
            request.customer_user,
            request.POST.get("reason", "")[:2000],
            refund_qr_form.cleaned_data.get("refund_qr_image"),
        )
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(
            request,
            f"Booking {booking.booking_code} đã được hủy. "
            f"Tiền hoàn dự kiến: {booking.refund_amount:,.0f} VNĐ.",
        )
    return redirect("customer-booking-detail", booking_id=booking.pk)


@customer_required
def customer_checkout(request, booking_id):
    """View customer checkout, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    if request.method != "POST":
        return redirect("customer-booking-detail", booking_id=booking_id)
    booking = get_object_or_404(
        Booking,
        pk=booking_id,
        customer=request.customer_user,
    )
    if booking.status != Booking.Status.CHECKED_IN:
        messages.error(request, "Booking chưa ở trạng thái có thể check-out.")
    else:
        _, changed = checkout_booking(booking.pk)
        if changed:
            messages.success(request, "Bạn đã check-out thành công.")
        else:
            messages.info(request, "Booking đã được check-out trước đó.")
    return redirect("customer-booking-detail", booking_id=booking.pk)


# Tiếp nhận ảnh chuyển khoản để đối chiếu thông tin thanh toán.

@customer_required
def booking_payment(request, booking_id):
    """View booking payment, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    booking = get_object_or_404(
        Booking.objects.select_related("customer", "room"),
        pk=booking_id,
        customer=request.customer_user,
    )
    payment_text = booking.booking_code
    proof_form = PaymentProofForm(
        request.POST or None,
        request.FILES or None,
        expected_booking_code=booking.booking_code,
    )
    if request.method == "POST" and proof_form.is_valid():
        booking.payment_reference = proof_form.cleaned_data["payment_reference"].strip()
        booking.payment_proof = proof_form.cleaned_data["payment_proof"]
        booking.payment_status = Booking.PaymentStatus.PENDING
        booking.save(update_fields=("payment_reference", "payment_proof", "payment_status", "updated_at"))
        mark_booking_paid(booking.pk, booking.payment_reference)
        messages.success(
            request,
            f"Ảnh chuyển khoản khớp mã {booking.booking_code}; "
            "thanh toán đã được tự động xác nhận.",
        )
        return redirect("booking-payment", booking_id=booking.pk)
    return render(
        request,
        "accounts/thanh_toan_dat_phong.html",
        {
            "booking": booking,
            "payment_text": payment_text,
            "proof_form": proof_form,
        },
    )


# Tạo ảnh QR thanh toán cho một booking.

@customer_required
def booking_payment_qr(request, booking_id):
    """View booking payment qr, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    booking = get_object_or_404(
        Booking,
        pk=booking_id,
        customer=request.customer_user,
    )
    scan_url = _public_absolute_url(
        request,
        reverse("payment-qr-scan", kwargs={"token": booking.qr_token}),
    )
    image = _branded_qr_png(scan_url, color="#0e716b", label="VietQR", subtitle="QUÉT ĐỂ THANH TOÁN")
    output = BytesIO()
    image.save(output, format="PNG")
    return HttpResponse(output.getvalue(), content_type="image/png")


# Xử lý khi người dùng quét mã QR thanh toán của booking.

def payment_qr_scan(request, token):
    """View payment qr scan, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    try:
        token = uuid.UUID(token)
    except (ValueError, TypeError, AttributeError):
        return render(
            request,
            "accounts/ket_qua_quet_thanh_toan.html",
            {"error": "Mã thanh toán không hợp lệ."},
            status=404,
        )
    booking = Booking.objects.filter(qr_token=token).first()
    if booking is None:
        return render(
            request,
            "accounts/ket_qua_quet_thanh_toan.html",
            {"error": "Không tìm thấy booking."},
            status=404,
        )
    if booking.status == Booking.Status.CANCELLED:
        return render(
            request,
            "accounts/ket_qua_quet_thanh_toan.html",
            {"error": "Booking đã bị hủy."},
            status=400,
        )
    if booking.is_walk_in and booking.payment_status != Booking.PaymentStatus.PAID:
        with transaction.atomic():
            booking = Booking.objects.select_for_update().get(pk=booking.pk)
            if booking.status == Booking.Status.CANCELLED:
                return render(
                    request,
                    "accounts/ket_qua_quet_thanh_toan.html",
                    {"error": "Booking đã bị hủy."},
                    status=400,
                )
            if booking.payment_status != Booking.PaymentStatus.PAID:
                mark_booking_paid(booking.pk)
            booking.refresh_from_db()
    return render(
        request,
        "accounts/ket_qua_quet_thanh_toan.html",
        {
            "booking": booking,
            "payment_pending": booking.payment_status != Booking.PaymentStatus.PAID,
        },
    )


def payment_confirmation_api(request, token):
    """Record a customer's manual payment confirmation for the QR-linked booking."""
    if request.method != "POST":
        return JsonResponse(
            {"success": False, "error": "Method not allowed"},
            status=405,
        )
    try:
        token = uuid.UUID(token)
    except (ValueError, TypeError, AttributeError):
        return JsonResponse(
            {"success": False, "error": "Invalid payment token"},
            status=400,
        )
    try:
        payload = json.loads(request.body)
    except (TypeError, ValueError, json.JSONDecodeError):
        return JsonResponse(
            {"success": False, "error": "Invalid JSON payload"},
            status=400,
        )
    if not isinstance(payload, dict) or payload.get("confirm") is not True:
        return JsonResponse(
            {"success": False, "error": "Payment confirmation is required"},
            status=400,
        )

    with transaction.atomic():
        booking = Booking.objects.select_for_update().filter(qr_token=token).first()
        if booking is not None:
            if booking.status == Booking.Status.CANCELLED:
                return JsonResponse(
                    {"success": False, "error": "Booking is cancelled"},
                    status=409,
                )
            marked_booking, _ = mark_booking_paid(booking.pk)
        else:
            villa_booking = (
                VillaBooking.objects.select_for_update()
                .filter(qr_token=token)
                .first()
            )
            if villa_booking is None:
                return JsonResponse(
                    {"success": False, "error": "Booking not found"},
                    status=404,
                )
            if villa_booking.status == VillaBooking.Status.CANCELLED:
                return JsonResponse(
                    {"success": False, "error": "Booking is cancelled"},
                    status=409,
                )
            marked_booking, _ = mark_villa_booking_paid(villa_booking.pk)

    return JsonResponse(
        {
            "success": True,
            "paid": True,
            "booking_code": marked_booking.booking_code,
            "confirmation_method": "manual",
        }
    )


# Trả về trạng thái thanh toán hiện tại dưới dạng JSON cho giao diện.

@customer_required
def booking_payment_status(request, booking_id):
    """View booking payment status, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    booking = get_object_or_404(
        Booking.objects.only("payment_status", "status"),
        pk=booking_id,
        customer=request.customer_user,
    )
    return JsonResponse(
        {
            "payment_status": booking.payment_status,
            "booking_status": booking.status,
            "paid": booking.payment_status == Booking.PaymentStatus.PAID,
        }
    )


# Tạo và trả về hóa đơn/PDF xác nhận đặt phòng

def booking_invoice(request, booking_id):
    """View booking invoice, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    queryset = Booking.objects.select_related("customer", "room")
    booking = get_object_or_404(queryset, pk=booking_id)
    if (
        not (
            request.customer_user is not None
            and booking.customer_id == request.customer_user.pk
        )
        and request.staff_user is None
    ):
        return redirect("login")
    return _booking_confirmation_pdf(booking)


# Tạo mã QR cho booking để khách sử dụng

@customer_required
def booking_qr(request, booking_id):
    # Sinh ảnh QR chứa URL tra cứu booking cho khách đã được xác nhận.
    """View booking qr, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    booking = get_object_or_404(
        Booking.objects.select_related("customer", "room"),
        pk=booking_id,
        customer=request.customer_user,
        status__in=(Booking.Status.CONFIRMED, Booking.Status.CHECKED_IN),
    )
    scan_url = _public_absolute_url(
        request,
        reverse("booking-qr-scan", kwargs={"token": booking.qr_token}),
    )
    image = _branded_qr_png(scan_url, color="#147a72")
    output = BytesIO()
    image.save(output, format="PNG")
    response = HttpResponse(output.getvalue(), content_type="image/png")
    response["Cache-Control"] = "no-store"
    if request.GET.get("download") == "1":
        response["Content-Disposition"] = (
            f'attachment; filename="{booking.booking_code}.png"'
        )
    return response


# Khi quét QR: kiểm tra booking → trạng thái → tạo yêu cầu check-in

def booking_qr_scan(request, token):
    # Giải mã token, kiểm tra trạng thái booking và tạo yêu cầu check-in nếu cần.
    """View booking qr scan, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    try:
        token = uuid.UUID(token)
    except (ValueError, TypeError, AttributeError):
        return render(
            request,
            "accounts/ket_qua_quet_qr.html",
            {"error": "QR Booking không tồn tại hoặc không hợp lệ."},
            status=404,
        )
    booking = (
        Booking.objects.select_related("customer", "room")
        .filter(qr_token=token)
        .first()
    )
    if booking is None:
        return render(
            request,
            "accounts/ket_qua_quet_qr.html",
            {"error": "QR Booking không tồn tại hoặc không hợp lệ."},
            status=404,
        )
    if booking.status == Booking.Status.CANCELLED:
        return render(
            request,
            "accounts/ket_qua_quet_qr.html",
            {"error": "Booking này đã bị hủy."},
        )
    if booking.status == Booking.Status.PENDING:
        return render(
            request,
            "accounts/ket_qua_quet_qr.html",
            {"error": "Booking chưa được xác nhận."},
        )
    if booking.status == Booking.Status.CHECKED_OUT:
        return render(
            request, "accounts/ket_qua_quet_qr.html", {"error": "Booking đã check-out."}
        )
    with transaction.atomic():
        locked_booking = Booking.objects.select_for_update().get(pk=booking.pk)
        request_record = getattr(locked_booking, "check_in_request", None)
        if locked_booking.status == Booking.Status.CHECKED_IN:
            pass
        elif request_record is None:
            request_record, created = CheckInRequest.objects.get_or_create(
                booking=locked_booking,
                defaults={"status": CheckInRequest.Status.PENDING},
            )
        elif request_record.status == CheckInRequest.Status.REJECTED:
            pass
    return _booking_confirmation_pdf(booking)


# Tạo file PDF xác nhận đặt phòng
