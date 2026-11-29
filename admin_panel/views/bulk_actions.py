import calendar
from datetime import date

from django.contrib import messages
from django.db import transaction
from django.db.models import Exists, OuterRef, Q, Sum
from django.shortcuts import redirect, render

from accounts.decorators import admin_required
from accounts.models import Booking, User

from ..models import ActivityLog, Amenity, Room, RoomPrice, RoomType, Service


# Trang tổng quan Admin

@admin_required
def admin_bulk_approve(request):
    pending = Booking.objects.filter(status=Booking.Status.PENDING).order_by(
        "check_in", "created_at"
    )
    room_type_name = request.GET.get("room_type", "")
    if room_type_name:
        pending = pending.filter(room_type=room_type_name)
    if request.method == "POST":
        selected_ids = request.POST.getlist("booking_ids")
        approved = 0
        skipped = 0
        with transaction.atomic():
            for booking_id in selected_ids:
                booking = (
                    Booking.objects.select_for_update()
                    .filter(pk=booking_id, status=Booking.Status.PENDING)
                    .first()
                )
                if not booking:
                    continue
                overlapping_bookings = Booking.objects.filter(
                    Q(room=OuterRef("pk"))
                    | Q(room_assignments__room=OuterRef("pk")),
                    status__in=(Booking.Status.PENDING, Booking.Status.CONFIRMED),
                    check_in__lt=booking.check_out,
                    check_out__gt=booking.check_in,
                )
                room = (
                    Room.objects.select_for_update()
                    .filter(
                        room_type__name=booking.room_type,
                        status=Room.Status.AVAILABLE,
                    )
                    .filter(~Exists(overlapping_bookings))
                    .first()
                )
                if not room:
                    skipped += 1
                    continue
                booking.status = Booking.Status.CONFIRMED
                booking.room = room
                booking.save(update_fields=("status", "room", "updated_at"))
                ActivityLog.objects.create(
                    action=f"Duyệt hàng loạt đơn {booking.booking_code} - phòng {room.number}",
                    actor=request.user,
                    level=ActivityLog.Level.SUCCESS,
                )
                approved += 1
        messages.success(
            request, f"Đã duyệt {approved} đơn; {skipped} đơn không đủ phòng."
        )
        return redirect("admin-bulk-approve")
    room_types = RoomType.objects.filter(name__in=pending.values("room_type")).order_by(
        "name"
    )
    return render(
        request,
        "admin_panel/duyet_hang_loat.html",
        {
            "bookings": pending,
            "room_types": room_types,
            "active_room_type": room_type_name,
        },
    )
