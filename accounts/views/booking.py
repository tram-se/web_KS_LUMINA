import hashlib
import hmac
import json
import logging
import re
import uuid
from datetime import date, datetime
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
    VillaBooking,
)
from ..services import (
    cancellation_summary,
    cancel_booking,
    checkout_booking,
    mark_booking_paid,
)


# Tạo URL tuyệt đối cho các liên kết được nhúng trong mã QR.

from .common import *
from .common import _booking_confirmation_pdf

logger = logging.getLogger(__name__)


@customer_required
def customer_booking_detail(request, booking_id):
    """View customer booking detail, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    booking = get_object_or_404(
        Booking.objects.select_related("customer", "room").prefetch_related("guests", "room_assignments__room"),
        pk=booking_id,
        customer=request.customer_user,
    )
    nights = (booking.check_out - booking.check_in).days
    cancellation = (
        cancellation_summary(booking)
        if booking.status in (Booking.Status.PENDING, Booking.Status.CONFIRMED)
        else None
    )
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
    return render(
        request,
        "accounts/chi_tiet_dat_phong.html",
        {
            "booking": booking,
            "nights": nights,
            "review_room_type_id": review_room_type_id,
            "cancellation": cancellation,
        },
    )


@customer_required
def customer_cancel_booking(request, booking_id):
    if request.method != "POST":
        return redirect("customer-booking-detail", booking_id=booking_id)
    booking = get_object_or_404(
        Booking, pk=booking_id, customer=request.customer_user
    )
    try:
        cancel_booking(
            booking.pk,
            request.customer_user,
            request.POST.get("reason", "")[:2000],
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


# Tiếp nhận ảnh chuyển khoản; trạng thái chỉ được duyệt bởi webhook SePay.

@customer_required
def booking_payment(request, booking_id):
    """View booking payment, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    booking = get_object_or_404(
        Booking.objects.select_related("customer", "room"),
        pk=booking_id,
        customer=request.customer_user,
    )
    payment_text = f"LUMINA {booking.booking_code}"
    proof_form = PaymentProofForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and proof_form.is_valid():
        booking.payment_reference = proof_form.cleaned_data["payment_reference"].strip()
        booking.payment_proof = proof_form.cleaned_data["payment_proof"]
        booking.payment_status = Booking.PaymentStatus.PENDING
        booking.save(update_fields=("payment_reference", "payment_proof", "payment_status", "updated_at"))
        mark_booking_paid(booking.pk, booking.payment_reference)
        messages.success(request, "Đã gửi ảnh bill và thanh toán đã được tự động xác nhận.")
        return redirect("booking-payment", booking_id=booking.pk)
        messages.success(
            request,
            "Đã nhận ảnh chuyển khoản. SePay sẽ tự động xác nhận khi giao dịch vào tài khoản.",
        )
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
    return render(
        request,
        "accounts/ket_qua_quet_thanh_toan.html",
        {"booking": booking, "payment_pending": True},
    )


# Chuyển khách hàng về trang chi tiết booking sau kết quả thanh toán MoMo.

def booking_payment_result(request, booking_id):
    """View booking payment result, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    return redirect("customer-booking-detail", booking_id=booking_id)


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


# Nhận webhook ngân hàng, đối chiếu token và cập nhật thanh toán.

@csrf_exempt
def bank_payment_webhook(request):
    """View bank payment webhook, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    if request.method != "POST":
        return HttpResponse(status=405)
    configured_token = settings.SEPAY_API_KEY
    authorization = request.headers.get("Authorization", "")
    supplied_token = ""
    if authorization.lower().startswith("apikey "):
        supplied_token = authorization[7:].strip()
    if not configured_token:
        logger.error("SePay webhook rejected: SEPAY_API_KEY is not configured.")
        return JsonResponse(
            {"success": False, "error": "SePay API key is not configured"}, status=503
        )
    if not hmac.compare_digest(configured_token, supplied_token):
        logger.warning("SePay webhook rejected: invalid Authorization API key.")
        return HttpResponse(status=403)
    try:
        payload = json.loads(request.body)
        raw_amount = str(
            payload.get("transferAmount", payload.get("amount", 0))
        ).replace(",", "").replace(".", "")
        amount = int(raw_amount)
    except (TypeError, ValueError, json.JSONDecodeError):
        return JsonResponse({"ok": False, "error": "Invalid payload"}, status=400)

    content = " ".join(
        str(payload.get(key, ""))
        for key in (
            "content",
            "description",
            "transferDescription",
            "orderInfo",
            "code",
            "referenceCode",
        )
    ).upper()
    if str(payload.get("transferType", "in")).lower() != "in":
        logger.info("SePay webhook ignored outgoing transfer: %s", payload.get("id"))
        return JsonResponse({"success": False, "error": "Not an incoming transfer"}, status=400)
    normalized_content = re.sub(r"[^A-Z0-9]", "", content)
    booking = next(
        (
            candidate
            for candidate in Booking.objects.exclude(
                status=Booking.Status.CANCELLED
            ).only("pk", "booking_code", "status", "payment_status", "total_price")
            if re.sub(r"[^A-Z0-9]", "", candidate.booking_code.upper())
            in normalized_content
        ),
        None,
    )
    if booking is None:
        villa_booking = next(
            (
                candidate
                for candidate in VillaBooking.objects.exclude(
                    status=VillaBooking.Status.CANCELLED
                ).only(
                    "pk", "booking_code", "status", "payment_status", "total_price"
                )
                if re.sub(r"[^A-Z0-9]", "", candidate.booking_code.upper())
                in normalized_content
            ),
            None,
        )
        if villa_booking is None or villa_booking.status == VillaBooking.Status.CANCELLED:
            logger.warning("SePay webhook could not match booking content: %s", content)
            return JsonResponse(
                {"ok": False, "error": "Booking is unavailable"}, status=400
            )
        if amount != int(villa_booking.total_price):
            logger.warning(
                "SePay amount mismatch for villa %s: received=%s expected=%s",
                villa_booking.booking_code,
                amount,
                villa_booking.total_price,
            )
            return JsonResponse(
                {"ok": False, "error": "Booking or amount mismatch"}, status=400
            )
        reference = str(
            payload.get("id")
            or payload.get("referenceCode")
            or payload.get("transactionId")
            or ""
        )
        marked_booking, changed = mark_villa_booking_paid(
            villa_booking.pk, reference
        )
        return JsonResponse({"success": True})
    if booking.status == Booking.Status.CANCELLED:
        return JsonResponse(
            {"ok": False, "error": "Booking is unavailable"}, status=400
        )
    if amount != int(booking.total_price):
        logger.warning(
            "SePay amount mismatch for booking %s: received=%s expected=%s",
            booking.booking_code,
            amount,
            booking.total_price,
        )
        return JsonResponse(
            {"ok": False, "error": "Booking or amount mismatch"}, status=400
        )

    reference = str(
        payload.get("id")
        or payload.get("referenceCode")
        or payload.get("transactionId")
        or ""
    )
    transaction_time = None
    raw_transaction_time = str(payload.get("transactionDate", "")).strip()
    if raw_transaction_time:
        try:
            transaction_time = datetime.strptime(
                raw_transaction_time, "%Y-%m-%d %H:%M:%S"
            )
        except ValueError:
            transaction_time = None
    marked_booking, changed = mark_booking_paid(
        booking.pk, reference, paid_at=transaction_time
    )
    logger.info(
        "SePay payment applied: booking=%s reference=%s changed=%s",
        marked_booking.booking_code,
        reference,
        changed,
    )
    return JsonResponse({"success": True})


# Nhận kết quả thanh toán từ MoMo, kiểm tra chữ ký và cập nhật trạng thái đã thanh toán

@csrf_exempt
def momo_ipn(request):
    """View momo ipn, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    if request.method != "POST":
        return HttpResponse(status=405)
    try:
        payload = json.loads(request.body)
    except (TypeError, ValueError):
        return HttpResponse(status=400)
    if payload.get("partnerCode") != settings.MOMO_PARTNER_CODE:
        return HttpResponse(status=400)
    raw_signature = (
        f"accessKey={settings.MOMO_ACCESS_KEY}&amount={payload.get('amount', '')}"
        f"&extraData={payload.get('extraData', '')}&message={payload.get('message', '')}"
        f"&orderId={payload.get('orderId', '')}&orderInfo={payload.get('orderInfo', '')}"
        f"&orderType={payload.get('orderType', '')}&partnerCode={payload.get('partnerCode', '')}"
        f"&payType={payload.get('payType', '')}&requestId={payload.get('requestId', '')}"
        f"&responseTime={payload.get('responseTime', '')}&resultCode={payload.get('resultCode', '')}"
        f"&transId={payload.get('transId', '')}"
    )
    expected = hmac.new(
        settings.MOMO_SECRET_KEY.encode(), raw_signature.encode(), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected, payload.get("signature", "")):
        return HttpResponse(status=403)
    booking = Booking.objects.filter(momo_order_id=payload.get("orderId")).first()
    if booking is None:
        return HttpResponse(status=404)
    if payload.get("resultCode") == 0:
        mark_booking_paid(booking.pk, str(payload.get("transId", "")))
    return HttpResponse(json.dumps({"resultCode": 0}), content_type="application/json")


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
