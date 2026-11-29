from datetime import datetime, timedelta
from decimal import Decimal
import requests

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from admin_panel.models import Room

from .models import Booking, Notification, User, VillaBooking


def sepay_payment_qr_url(booking_code, amount):
    """Build the bank QR URL used by SePay for an incoming payment."""
    from urllib.parse import urlencode

    return f"{settings.SEPAY_QR_URL}?{urlencode({
        'acc': settings.PAYMENT_BANK_ACCOUNT,
        'bank': settings.PAYMENT_BANK_ID,
        'amount': int(amount),
        'des': booking_code,
        'template': 'compact',
        'showinfo': 'true',
        'holder': settings.PAYMENT_BANK_ACCOUNT_NAME,
    })}"


def request_sepay_refund(booking):
    """Ask the configured SePay API to refund the original transaction."""
    if not settings.SEPAY_REFUND_API_URL or not settings.SEPAY_API_TOKEN:
        raise ValueError(
            "Chưa cấu hình SEPAY_REFUND_API_URL và SEPAY_API_TOKEN trong file .env."
        )
    if not booking.payment_reference:
        raise ValueError("Booking chưa có mã giao dịch SePay để hoàn tiền.")

    response = requests.post(
        settings.SEPAY_REFUND_API_URL,
        headers={
            "Authorization": f"Bearer {settings.SEPAY_API_TOKEN}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        json={
            "transaction_id": booking.payment_reference,
            "amount": int(booking.refund_amount),
            "reason": f"Hoàn tiền booking {booking.booking_code}",
        },
        timeout=settings.SEPAY_REFUND_TIMEOUT,
    )
    if response.status_code not in (200, 201, 202):
        raise ValueError(
            f"SePay từ chối yêu cầu hoàn tiền (HTTP {response.status_code})."
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise ValueError("SePay trả về dữ liệu hoàn tiền không hợp lệ.") from exc
    if payload.get("success") is False or payload.get("status") in (
        "failed",
        "rejected",
    ):
        raise ValueError(payload.get("message") or "SePay không tạo được yêu cầu hoàn tiền.")
    return payload


def cancellation_summary(booking, at=None):
    """Calculate the refund policy using the exact, timezone-aware check-in instant."""
    at = at or timezone.now()
    check_in = datetime.combine(booking.check_in, booking.check_in_time)
    if timezone.is_aware(at):
        check_in = timezone.make_aware(
            check_in,
            timezone.get_current_timezone(),
        )
    remaining = check_in - at
    if remaining >= timedelta(hours=48):
        rate = Decimal("100")
    elif remaining >= timedelta(hours=24):
        rate = Decimal("50")
    else:
        rate = Decimal("0")
    paid = booking.paid_amount if booking.payment_status == Booking.PaymentStatus.PAID else Decimal("0")
    if booking.payment_status == Booking.PaymentStatus.PAID and not paid:
        paid = booking.total_price
    refund = (paid * rate / Decimal("100")).quantize(Decimal("1"))
    return {
        "check_in_at": check_in,
        "remaining": remaining,
        "rate": rate,
        "paid_amount": paid,
        "refund_amount": refund,
        "non_refund_amount": paid - refund,
    }


@transaction.atomic
def cancel_booking(booking_id, actor, reason=""):
    booking = Booking.objects.select_for_update().select_related("customer").get(pk=booking_id)
    if booking.status not in (Booking.Status.PENDING, Booking.Status.CONFIRMED):
        raise ValueError("Booking không còn đủ điều kiện để hủy.")
    summary = cancellation_summary(booking)
    if summary["remaining"].total_seconds() <= 0:
        raise ValueError("Đã quá giờ nhận phòng, không thể hủy booking.")
    if booking.payment_status == Booking.PaymentStatus.PAID and not booking.paid_amount:
        booking.paid_amount = booking.total_price
    booking.status = Booking.Status.CANCELLED
    booking.cancelled_at = timezone.now()
    booking.cancelled_by = actor
    booking.cancellation_reason = reason.strip()
    booking.refund_rate = summary["rate"]
    booking.refund_amount = summary["refund_amount"]
    booking.refund_status = (
        Booking.RefundStatus.PENDING
        if summary["refund_amount"] > 0
        else Booking.RefundStatus.NONE
    )
    booking.save(update_fields=(
        "status", "cancelled_at", "cancelled_by", "cancellation_reason",
        "paid_amount", "refund_rate", "refund_amount", "refund_status", "updated_at",
    ))
    room_ids = list(booking.room_assignments.values_list("room_id", flat=True))
    if booking.room_id:
        room_ids.append(booking.room_id)
    conflicting = Booking.objects.filter(
        status__in=(Booking.Status.PENDING, Booking.Status.CONFIRMED),
        check_in__lt=booking.check_out,
        check_out__gt=booking.check_in,
    ).filter(Q(room_id__in=room_ids) | Q(room_assignments__room_id__in=room_ids)).exists()
    if not conflicting:
        Room.objects.filter(pk__in=room_ids).update(status=Room.Status.AVAILABLE)
    Notification.objects.create(
        recipient=booking.customer,
        booking=booking,
        title="Hủy đặt phòng thành công",
        message=f"Booking {booking.booking_code} đã được hủy. Số tiền hoàn: {summary['refund_amount']:,.0f} VNĐ.",
    )
    for staff_user in User.objects.filter(role__in=(User.Role.STAFF, User.Role.ADMIN), is_active=True):
        Notification.objects.create(
            recipient=staff_user, booking=booking, title="Booking đã bị hủy",
            message=f"{booking.booking_code} cần xử lý hoàn {summary['refund_amount']:,.0f} VNĐ.",
        )
    return booking, summary


@transaction.atomic
def confirm_refund(booking_id, actor=None, proof=None, require_proof=True):
    booking = Booking.objects.select_for_update().get(pk=booking_id)
    if booking.status != Booking.Status.CANCELLED:
        raise ValueError("Chỉ booking đã hủy mới được xác nhận hoàn tiền.")
    if booking.refund_status != Booking.RefundStatus.PENDING:
        raise ValueError("Yêu cầu hoàn tiền này đã được xử lý hoặc không có tiền hoàn.")
    if proof is None and require_proof:
        raise ValueError("Cần tải ảnh chứng từ hoàn tiền trước khi xác nhận.")
    booking.refund_status = Booking.RefundStatus.REFUNDED
    booking.refunded_at = timezone.now()
    booking.refunded_by = actor
    if proof is not None:
        booking.refund_proof = proof
    update_fields = ["refund_status", "refunded_at", "refunded_by", "updated_at"]
    if proof is not None:
        update_fields.append("refund_proof")
    booking.save(update_fields=update_fields)
    Notification.objects.create(
        recipient=booking.customer, booking=booking,
        title="Đã hoàn tiền booking",
        message=f"Booking {booking.booking_code} đã được xác nhận hoàn {booking.refund_amount:,.0f} VNĐ.",
    )
    return booking


@transaction.atomic
def mark_booking_paid(booking_id, payment_reference="", paid_at=None):
    booking = (
        Booking.objects.select_for_update()
        .select_related("customer", "room")
        .get(pk=booking_id)
    )
    if booking.payment_status == Booking.PaymentStatus.PAID:
        return booking, False

    booking.payment_status = Booking.PaymentStatus.PAID
    booking.paid_amount = booking.total_price
    booking.payment_reference = payment_reference or booking.payment_reference
    booking.paid_at = paid_at or timezone.now()
    update_fields = ["payment_status", "paid_amount", "paid_at", "updated_at"]
    if payment_reference:
        update_fields.append("payment_reference")

    if booking.status == Booking.Status.PENDING:
        booking.status = Booking.Status.CONFIRMED
        update_fields.append("status")
    booking.save(update_fields=update_fields)

    assigned_room_ids = list(booking.room_assignments.values_list("room_id", flat=True))
    if not assigned_room_ids and booking.room_id:
        assigned_room_ids = [booking.room_id]
    Room.objects.filter(pk__in=assigned_room_ids).exclude(
        status=Room.Status.OCCUPIED
    ).update(status=Room.Status.BOOKED)

    staff_users = User.objects.filter(
        role__in=(User.Role.STAFF, User.Role.ADMIN), is_active=True
    )
    Notification.objects.bulk_create(
        [
            Notification(
                recipient=staff_user,
                booking=booking,
                title="Đã nhận thanh toán tự động",
                message=f"Booking {booking.booking_code} đã thanh toán đủ {booking.total_price:,.0f} VND.",
            )
            for staff_user in staff_users
        ]
    )
    Notification.objects.create(
        recipient=booking.customer,
        booking=booking,
        title="Thanh toán thành công",
        message=f"Booking {booking.booking_code} đã được xác nhận sau khi nhận đủ tiền.",
    )
    return booking, True


@transaction.atomic
def mark_villa_booking_paid(booking_id, payment_reference=""):
    villa_booking = VillaBooking.objects.select_for_update().select_related(
        "customer", "villa"
    ).get(pk=booking_id)
    if villa_booking.payment_status == VillaBooking.PaymentStatus.PAID:
        return villa_booking, False

    villa_booking.payment_status = VillaBooking.PaymentStatus.PAID
    villa_booking.payment_reference = payment_reference or villa_booking.payment_reference
    villa_booking.paid_at = timezone.now()
    update_fields = ["payment_status", "paid_at", "updated_at"]
    if payment_reference:
        update_fields.append("payment_reference")
    if villa_booking.status == VillaBooking.Status.PENDING:
        villa_booking.status = VillaBooking.Status.CONFIRMED
        update_fields.append("status")
    villa_booking.save(update_fields=update_fields)

    staff_users = User.objects.filter(
        role__in=(User.Role.STAFF, User.Role.ADMIN), is_active=True
    )
    Notification.objects.bulk_create(
        [
            Notification(
                recipient=staff_user,
                title="Đã nhận thanh toán Villa",
                message=(
                    f"Booking Villa {villa_booking.booking_code} đã thanh toán "
                    f"{villa_booking.total_price:,.0f} VND."
                ),
            )
            for staff_user in staff_users
        ]
    )
    Notification.objects.create(
        recipient=villa_booking.customer,
        title="Thanh toán Villa thành công",
        message=f"Villa {villa_booking.booking_code} đã được xác nhận.",
    )
    return villa_booking, True


@transaction.atomic
def checkout_booking(booking_id):
    booking = (
        Booking.objects.select_for_update()
        .select_related("customer")
        .get(pk=booking_id)
    )
    if booking.status != Booking.Status.CHECKED_IN:
        return booking, False

    booking.status = Booking.Status.CHECKED_OUT
    booking.actual_check_out_at = timezone.now()
    booking.save(
        update_fields=("status", "actual_check_out_at", "updated_at")
    )

    room_ids = list(booking.room_assignments.values_list("room_id", flat=True))
    if not room_ids and booking.room_id:
        room_ids = [booking.room_id]
    Room.objects.filter(pk__in=room_ids).update(status=Room.Status.AVAILABLE)

    staff_users = User.objects.filter(
        role__in=(User.Role.STAFF, User.Role.ADMIN),
        is_active=True,
    )
    Notification.objects.bulk_create(
        [
            Notification(
                recipient=staff_user,
                booking=booking,
                title="Khách đã check-out",
                message=f"Booking {booking.booking_code} đã hoàn tất check-out.",
            )
            for staff_user in staff_users
        ]
    )
    Notification.objects.create(
        recipient=booking.customer,
        booking=booking,
        title="Check-out thành công",
        message=f"Booking {booking.booking_code} đã được ghi nhận check-out.",
    )
    return booking, True
