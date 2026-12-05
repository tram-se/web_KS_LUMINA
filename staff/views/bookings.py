from io import BytesIO

from datetime import date, timedelta
import json
import uuid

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
from accounts.views.common import (
    _branded_qr_png,
    _public_absolute_url,
    _room_price,
    _available_rooms,
)
from admin_panel.models import Room, RoomImage, RoomPrice, RoomType

from ..forms import (
    BookingEditForm,
    BookingStatusForm,
    ConsultationStatusForm,
    CustomerUpdateForm,
    RoomListingEditForm,
    RoomListingForm,
    RefundProofForm,
    WalkInBookingForm,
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


@staff_required
def staff_walkin_booking(request):
    """Create an on-site booking for one currently available physical room."""
    now = timezone.now()
    if timezone.is_aware(now):
        now = timezone.localtime(now)
    today = now.date()
    initial = {
        "check_in": today,
        "check_out": today + timedelta(days=1),
        "check_in_time": now.time().replace(second=0, microsecond=0),
    }
    if request.method == "GET":
        for field_name in ("check_in", "check_out"):
            raw_value = request.GET.get(field_name)
            if raw_value:
                try:
                    initial[field_name] = date.fromisoformat(raw_value)
                except ValueError:
                    pass
        if initial["check_out"] <= initial["check_in"]:
            initial["check_out"] = initial["check_in"] + timedelta(days=1)

    form = WalkInBookingForm(
        request.POST or None,
        request.FILES or None,
        initial=initial if request.method == "GET" else None,
    )
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        booking = None
        with transaction.atomic():
            room = (
                _available_rooms(data["check_in"], data["check_out"])
                .select_for_update()
                .select_related("room_type")
                .filter(pk=data["room"].pk)
                .first()
            )
            if room is None:
                form.add_error(
                    "room",
                    "Phòng vừa được đặt hoặc không còn trống trong thời gian này. "
                    "Vui lòng kiểm tra lại.",
                )
            else:
                price = _room_price(room.room_type, data["check_in"])
                if price is None:
                    form.add_error(
                        None,
                        "Hạng phòng chưa có giá áp dụng cho ngày nhận phòng.",
                    )
                else:
                    try:
                        customer = _get_or_create_walkin_customer(data)
                    except ValueError as exc:
                        form.add_error("guest_email", str(exc))
                    else:
                        nights = (data["check_out"] - data["check_in"]).days
                        booking = Booking.objects.create(
                            customer=customer,
                            guest_full_name=data["guest_full_name"].strip(),
                            guest_phone=data["guest_phone"],
                            guest_id_number=data["guest_id_number"].strip(),
                            id_card_front_image=data["id_card_front_image"],
                            id_card_back_image=data["id_card_back_image"],
                            room=room,
                            booking_code=(
                                f"BK-{data['check_in']:%Y%m%d}-"
                                f"{uuid.uuid4().hex[:6].upper()}"
                            ),
                            room_type=room.room_type.name,
                            check_in=data["check_in"],
                            check_in_time=data["check_in_time"],
                            check_out=data["check_out"],
                            check_out_time=data["check_out_time"],
                            guest_count=data["guest_count"],
                            room_quantity=1,
                            total_price=price.price * nights,
                            is_walk_in=True,
                            notes=data["notes"].strip(),
                        )
                        BookingRoom.objects.create(booking=booking, room=room)
                        BookingGuest.objects.create(
                            booking=booking,
                            guest_number=1,
                            full_name=data["guest_full_name"].strip(),
                            phone=data["guest_phone"],
                            id_number=data["guest_id_number"].strip(),
                        )
                        for number in range(2, data["guest_count"] + 1):
                            BookingGuest.objects.create(
                                booking=booking,
                                guest_number=number,
                                full_name=data[f"guest_{number}_full_name"].strip(),
                                phone=data[f"guest_{number}_phone"].strip(),
                                id_number=data[f"guest_{number}_id_number"].strip(),
                            )
                        Room.objects.filter(pk=room.pk).update(
                            status=Room.Status.DEPOSIT
                        )

        if booking:
            messages.success(
                request,
                f"Đã tạo booking {booking.booking_code}. "
                "Mời khách quét QR tại chi tiết đơn để thanh toán.",
            )
            return redirect("staff-booking-detail", booking_id=booking.pk)

    check_in_display = initial["check_in"]
    check_out_display = initial["check_out"]
    if request.method == "POST":
        try:
            check_in_display = date.fromisoformat(request.POST.get("check_in", ""))
        except ValueError:
            pass
        try:
            check_out_display = date.fromisoformat(request.POST.get("check_out", ""))
        except ValueError:
            pass

    available_rooms = list(form.fields["room"].queryset)
    available_room_groups = []
    for room in available_rooms:
        room_type_name = room.room_type.name
        group = next(
            (
                item
                for item in available_room_groups
                if item["name"] == room_type_name
            ),
            None,
        )
        if group is None:
            group = {"name": room_type_name, "rooms": []}
            available_room_groups.append(group)
        group["rooms"].append(room)

    return render(
        request,
        "staff/tao_dat_phong_truc_tiep.html",
        {
            "form": form,
            "check_in": check_in_display,
            "check_out": check_out_display,
            "available_rooms": available_rooms,
            "available_room_groups": available_room_groups,
        },
    )


def _get_or_create_walkin_customer(data):
    """Reuse a matching customer profile or create a login-disabled walk-in profile."""
    email = data.get("guest_email", "")
    customer = None
    if email:
        customer = User.objects.filter(email__iexact=email).first()
        if customer and customer.role != User.Role.CUSTOMER:
            raise ValueError("Email này đang được dùng cho tài khoản nhân viên.")
    if customer is None:
        customer = User.objects.filter(
            phone_number=data["guest_phone"],
            role=User.Role.CUSTOMER,
        ).first()

    if customer:
        if customer.phone_number != data["guest_phone"]:
            raise ValueError(
                "Email này đã được gắn với một số điện thoại khác."
            )
        if email and customer.email.casefold() != email.casefold():
            raise ValueError(
                "Số điện thoại này đã được gắn với một email khác."
            )
        return customer

    token = uuid.uuid4().hex
    customer = User(
        username=f"walkin_{token}",
        full_name=data["guest_full_name"].strip(),
        email=email or f"walkin-{token}@guest.lumina.invalid",
        phone_number=data["guest_phone"],
        role=User.Role.CUSTOMER,
    )
    customer.set_unusable_password()
    customer.save()
    return customer


# Sơ đồ phòng / Room Map
@staff_required
def staff_booking_edit(request, booking_id):
    """Edit guest and stay information before payment is completed."""
    booking = get_object_or_404(
        Booking.objects.select_related("customer", "room"),
        pk=booking_id,
    )
    allowed_statuses = (
        Booking.PaymentStatus.UNPAID,
        Booking.PaymentStatus.PENDING,
        Booking.PaymentStatus.REJECTED,
    )
    if booking.status == Booking.Status.CANCELLED or booking.payment_status not in allowed_statuses:
        messages.error(request, "Đơn đã thanh toán hoặc đã hủy không thể chỉnh sửa.")
        return redirect("staff-booking-detail", booking_id=booking.pk)

    form = BookingEditForm(request.POST or None, instance=booking)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        room = data["room"]
        check_in = data["check_in"]
        check_out = data["check_out"]
        if check_out <= check_in:
            form.add_error("check_out", "Ngày trả phòng phải sau ngày nhận phòng.")
        else:
            price = _room_price(room.room_type, check_in)
            if price is None:
                form.add_error(
                    None,
                    "Hạng phòng chưa có giá áp dụng cho ngày nhận phòng.",
                )
            else:
                nights = (check_out - check_in).days
                with transaction.atomic():
                    locked = Booking.objects.select_for_update().select_related(
                        "customer", "room"
                    ).get(pk=booking.pk)
                    old_room = locked.room
                    locked.guest_full_name = data["guest_full_name"].strip()
                    locked.guest_phone = data["guest_phone"].strip()
                    locked.guest_id_number = data["guest_id_number"].strip()
                    locked.check_in = check_in
                    locked.check_in_time = data["check_in_time"]
                    locked.check_out = check_out
                    locked.check_out_time = data["check_out_time"]
                    locked.guest_count = data["guest_count"]
                    locked.room = room
                    locked.room_type = room.room_type.name
                    locked.total_price = price.price * nights
                    locked.notes = data["notes"].strip()
                    locked.save()

                    customer = locked.customer
                    customer.full_name = locked.guest_full_name
                    customer.phone_number = locked.guest_phone
                    customer.save(update_fields=("full_name", "phone_number"))

                    BookingRoom.objects.filter(booking=locked).exclude(
                        room=room
                    ).delete()
                    BookingRoom.objects.update_or_create(
                        booking=locked,
                        room=room,
                        defaults={},
                    )

                    if old_room and old_room.pk != room.pk:
                        old_room.status = Room.Status.AVAILABLE
                        old_room.save(update_fields=("status",))
                    room.status = Room.Status.DEPOSIT
                    room.save(update_fields=("status",))

                    BookingGuest.objects.filter(booking=locked).delete()
                    BookingGuest.objects.create(
                        booking=locked,
                        guest_number=1,
                        full_name=locked.guest_full_name,
                        phone=locked.guest_phone,
                        id_number=locked.guest_id_number,
                    )
                    for number in range(2, locked.guest_count + 1):
                        BookingGuest.objects.create(
                            booking=locked,
                            guest_number=number,
                            full_name=data[f"guest_{number}_full_name"].strip(),
                            phone=data[f"guest_{number}_phone"].strip(),
                            id_number=data[f"guest_{number}_id_number"].strip(),
                        )

                messages.success(request, f"Đã chỉnh sửa booking {booking.booking_code}.")
                return redirect("staff-booking-detail", booking_id=booking.pk)

    additional_guests = [
        guest for guest in booking.guests.all()
        if guest.guest_number > 1
    ]
    return render(
        request,
        "staff/chinh_sua_dat_phong.html",
        {
            "booking": booking,
            "form": form,
            "additional_guests": additional_guests,
        },
    )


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
    original_status = booking.status

    form = BookingStatusForm(
        request.POST or None,
        instance=booking
    )

    # ==================================================
    # CẬP NHẬT TRẠNG THÁI ĐƠN ĐẶT PHÒNG
    # ==================================================

    if request.method == "POST" and form.is_valid():
        if (
            original_status == Booking.Status.CANCELLED
            and form.cleaned_data["status"] != Booking.Status.CANCELLED
        ):
            messages.error(request, "Booking đã hủy không thể mở lại.")
            return redirect("staff-booking-detail", booking_id=booking.pk)
        if (
            form.cleaned_data["status"] == Booking.Status.CANCELLED
            and original_status != Booking.Status.CANCELLED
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
        if (
            form.cleaned_data["status"] == Booking.Status.CHECKED_IN
            and original_status != Booking.Status.CHECKED_IN
        ):
            now = timezone.now()
            today = (
                timezone.localtime(now).date()
                if timezone.is_aware(now)
                else now.date()
            )
            if not (booking.check_in <= today < booking.check_out):
                messages.error(
                    request,
                    "Chỉ có thể check-in trong khoảng ngày lưu trú của booking.",
                )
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
            update_fields = ["status", "notes", "updated_at"]
            if (
                locked_booking.status == Booking.Status.CHECKED_IN
                and previous_status != Booking.Status.CHECKED_IN
            ):
                locked_booking.actual_check_in_at = timezone.now()
                update_fields.append("actual_check_in_at")

            locked_booking.save(
                update_fields=update_fields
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
            elif locked_booking.status == Booking.Status.CHECKED_IN:
                room_ids = [
                    assignment.room_id
                    for assignment in assigned_rooms
                    if assignment
                ]
                if locked_booking.room_id and not room_ids:
                    room_ids = [locked_booking.room_id]
                Room.objects.filter(pk__in=room_ids).update(
                    status=Room.Status.OCCUPIED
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


@staff_required
def staff_booking_payment_qr(request, booking_id):
    booking = get_object_or_404(
        Booking.objects.exclude(status=Booking.Status.CANCELLED),
        pk=booking_id,
        payment_status__in=(
            Booking.PaymentStatus.UNPAID,
            Booking.PaymentStatus.PENDING,
            Booking.PaymentStatus.REJECTED,
        ),
    )
    scan_url = _public_absolute_url(
        request,
        reverse("payment-qr-scan", kwargs={"token": booking.qr_token}),
    )
    image = _branded_qr_png(
        scan_url,
        color="#0e716b",
        label="LUMINA",
        subtitle="THANH TOÁN ĐẶT PHÒNG",
    )
    output = BytesIO()
    image.save(output, format="PNG")
    return HttpResponse(output.getvalue(), content_type="image/png")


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
