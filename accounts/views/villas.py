import uuid
from io import BytesIO

from django.conf import settings
from django.contrib import messages
from django.db.models import Avg
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
import qrcode
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from reportlab.lib import colors

from accounts.decorators import customer_required
from accounts.forms import VillaBookingForm, VillaReviewForm
from accounts.models import VillaBooking, VillaReview
from admin_panel.models import Villa
from .common import _public_absolute_url


@customer_required
def villa_detail(request, villa_id):
    """View villa detail, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    villas = Villa.objects.prefetch_related("images", "reviews__customer").filter(
        is_active=True
    )
    villa = villas.filter(pk=villa_id).first()
    if villa is None:
        villa = villas.first()
    if villa is None:
        messages.error(request, "Hiện chưa có Villa nào được đăng bán.")
        return redirect("room-list")
    form = VillaBookingForm(request.POST or None, villa=villa)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        conflict = VillaBooking.objects.filter(
            villa=villa,
            check_in__lt=data["check_out"],
            check_out__gt=data["check_in"],
        ).exclude(status=VillaBooking.Status.CANCELLED).exists()
        if conflict:
            form.add_error(None, "Villa đã có booking trong khoảng ngày này.")
        else:
            nights = (data["check_out"] - data["check_in"]).days
            booking = form.save(commit=False)
            booking.customer = request.customer_user
            booking.villa = villa
            booking.booking_code = f"VL-{data['check_in']:%Y%m%d}-{uuid.uuid4().hex[:5].upper()}"
            booking.total_price = villa.price * nights
            booking.save()
            messages.success(request, "Đã tạo yêu cầu đặt Villa. Vui lòng thanh toán để lễ tân xác nhận.")
            return redirect("villa-booking-detail", booking_id=booking.pk)
    return render(
        request,
        "accounts/chi_tiet_villa.html",
        {
            "villa": villa,
            "booking_form": form,
            "reviews": villa.reviews.select_related("customer"),
            "average_rating": villa.reviews.aggregate(average=Avg("rating"))["average"],
        },
    )


@customer_required
def villa_booking_detail(request, booking_id):
    """View villa booking detail, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    booking = get_object_or_404(VillaBooking, pk=booking_id, customer=request.customer_user)
    review_form = None
    if booking.status == VillaBooking.Status.CHECKED_OUT:
        review_form = VillaReviewForm(instance=getattr(booking, "review", None))
    return render(request, "accounts/chi_tiet_dat_villa.html", {"booking": booking, "review_form": review_form})


@customer_required
def villa_payment(request, booking_id):
    """View villa payment, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    booking = get_object_or_404(VillaBooking, pk=booking_id, customer=request.customer_user)
    return render(
        request,
        "accounts/thanh_toan_villa.html",
        {
            "booking": booking,
            "payment_text": f"LUMINA {booking.booking_code}",
        },
    )


@customer_required
def villa_payment_qr(request, booking_id):
    """View villa payment qr, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    booking = get_object_or_404(
        VillaBooking, pk=booking_id, customer=request.customer_user
    )
    payment_url = _public_absolute_url(
        request,
        reverse("villa-payment-qr-scan", kwargs={"token": booking.qr_token}),
    )
    image = qrcode.make(payment_url)
    output = BytesIO()
    image.save(output, format="PNG")
    return HttpResponse(output.getvalue(), content_type="image/png")


def villa_payment_qr_scan(request, token):
    """View villa payment qr scan, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    try:
        token = uuid.UUID(token)
    except (ValueError, TypeError, AttributeError):
        return render(
            request,
            "accounts/ket_qua_quet_thanh_toan.html",
            {"error": "Mã thanh toán Villa không hợp lệ."},
            status=404,
        )
    booking = VillaBooking.objects.filter(qr_token=token).first()
    if booking is None:
        return render(
            request,
            "accounts/ket_qua_quet_thanh_toan.html",
            {"error": "Không tìm thấy booking Villa."},
            status=404,
        )
    if booking.status == VillaBooking.Status.CANCELLED:
        return render(
            request,
            "accounts/ket_qua_quet_thanh_toan.html",
            {"error": "Booking Villa đã bị hủy."},
            status=400,
        )
    return render(
        request,
        "accounts/ket_qua_quet_thanh_toan.html",
        {
            "booking": booking,
            "payment_pending": (
                booking.payment_status != VillaBooking.PaymentStatus.PAID
            ),
            "is_villa": True,
            "nights": (booking.check_out - booking.check_in).days,
        },
    )


@customer_required
def villa_payment_status(request, booking_id):
    """View villa payment status, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    booking = get_object_or_404(
        VillaBooking.objects.only("payment_status", "status"),
        pk=booking_id,
        customer=request.customer_user,
    )
    return JsonResponse(
        {
            "payment_status": booking.payment_status,
            "booking_status": booking.status,
            "paid": booking.payment_status == VillaBooking.PaymentStatus.PAID,
        }
    )


@customer_required
def villa_invoice(request, booking_id):
    """View villa invoice, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    booking = get_object_or_404(
        VillaBooking.objects.select_related("customer", "villa"),
        pk=booking_id,
        customer=request.customer_user,
    )
    if booking.payment_status != VillaBooking.PaymentStatus.PAID:
        messages.error(request, "Hóa đơn chỉ có sau khi thanh toán được xác nhận.")
        return redirect("villa-payment", booking_id=booking.pk)

    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = (
        f'attachment; filename="hoa-don-villa-{booking.booking_code}.pdf"'
    )
    document = SimpleDocTemplate(response, pagesize=A4, rightMargin=40, leftMargin=40)
    styles = getSampleStyleSheet()
    nights = (booking.check_out - booking.check_in).days
    story = [
        Paragraph("LUMINA HOTEL - HOA DON VILLA", styles["Title"]),
        Spacer(1, 16),
        Paragraph(f"Ma booking: <b>{booking.booking_code}</b>", styles["Normal"]),
        Paragraph(f"Villa: <b>{booking.villa.name}</b>", styles["Normal"]),
        Spacer(1, 10),
        Table(
            [
                ["Ngay nhan", booking.check_in.strftime("%d/%m/%Y")],
                ["Gio nhan", booking.check_in_time.strftime("%H:%M")],
                ["Ngay tra", booking.check_out.strftime("%d/%m/%Y")],
                ["Gio tra", booking.check_out_time.strftime("%H:%M")],
                ["So dem", str(nights)],
                ["So khach", str(booking.guest_count)],
                ["Phong doi / don", f"{booking.double_room_count} / {booking.single_room_count}"],
                ["Tong thanh toan", f"{booking.total_price:,.0f} VND"],
                ["Trang thai", "Da thanh toan"],
                ["Thoi gian thanh toan", booking.paid_at.strftime("%d/%m/%Y %H:%M") if booking.paid_at else ""],
            ],
            colWidths=[170, 330],
            style=TableStyle(
                [
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#d5e4de")),
                    ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#edf8f2")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("PADDING", (0, 0), (-1, -1), 9),
                ]
            ),
        ),
    ]
    document.build(story)
    return response


@customer_required
def villa_review(request, booking_id):
    """View villa review, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    booking = get_object_or_404(
        VillaBooking,
        pk=booking_id,
        customer=request.customer_user,
        status=VillaBooking.Status.CHECKED_OUT,
    )
    review = VillaReview.objects.filter(booking=booking).first()
    form = VillaReviewForm(request.POST or None, instance=review)
    if request.method == "POST" and form.is_valid():
        review = form.save(commit=False)
        review.booking = booking
        review.customer = request.customer_user
        review.villa = booking.villa
        review.save()
        messages.success(request, "Đánh giá Villa đã được lưu.")
    return redirect("villa-booking-detail", booking_id=booking.pk)
