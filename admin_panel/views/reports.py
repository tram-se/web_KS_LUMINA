import calendar
from datetime import date

from django.contrib import messages
from django.db import transaction
from django.db.models import Q, Sum
from django.shortcuts import redirect, render

from accounts.decorators import admin_required
from accounts.models import Booking, User

from ..models import ActivityLog, Amenity, Room, RoomPrice, RoomType, Service, Villa


# Trang tổng quan Admin

def _month_bounds(request):
    today = date.today()
    try:
        year = int(request.GET.get("year", today.year))
        month = int(request.GET.get("month", today.month))
        selected = date(year, month, 1)
    except (TypeError, ValueError):
        selected = date(today.year, today.month, 1)
    return selected, date(
        selected.year,
        selected.month,
        calendar.monthrange(selected.year, selected.month)[1],
    )

@admin_required
def admin_booking_report(request):
    month_start, month_end = _month_bounds(request)
    month_end_exclusive = date(
        month_end.year + (month_end.month == 12),
        1 if month_end.month == 12 else month_end.month + 1,
        1,
    )
    bookings = Booking.objects.select_related("customer", "room").filter(
        check_in__lt=month_end_exclusive,
        check_out__gt=month_start,
    )
    non_cancelled = bookings.exclude(status=Booking.Status.CANCELLED)
    confirmed = bookings.filter(status=Booking.Status.CONFIRMED)
    total_rooms = Room.objects.filter(status=Room.Status.AVAILABLE).count()
    booked_rooms = (
        Room.objects.filter(
            Q(
                bookings__status=Booking.Status.CONFIRMED,
                bookings__check_in__lt=month_end_exclusive,
                bookings__check_out__gt=month_start,
            )
            | Q(
                booking_assignments__booking__status=Booking.Status.CONFIRMED,
                booking_assignments__booking__check_in__lt=month_end_exclusive,
                booking_assignments__booking__check_out__gt=month_start,
            )
        )
        .distinct()
        .count()
    )
    available_rooms = max(total_rooms - booked_rooms, 0)
    revenue_expected = non_cancelled.aggregate(total=Sum("total_price"))["total"] or 0
    revenue_actual = confirmed.aggregate(total=Sum("total_price"))["total"] or 0
    paid_collected = bookings.aggregate(total=Sum("paid_amount"))["total"] or 0
    refunded = bookings.aggregate(total=Sum("refund_amount"))["total"] or 0
    daily_stats = []
    for day in range(1, month_end.day + 1):
        current_day = date(month_start.year, month_start.month, day)
        day_bookings = bookings.filter(check_in=current_day)
        daily_stats.append(
            {
                "day": day,
                "count": day_bookings.count(),
                "revenue": day_bookings.exclude(
                    status=Booking.Status.CANCELLED
                ).aggregate(total=Sum("total_price"))["total"]
                or 0,
            }
        )
    context = {
        "bookings": bookings,
        "month_start": month_start,
        "month_end": month_end,
        "total_bookings": bookings.count(),
        "revenue_expected": revenue_expected,
        "revenue_actual": revenue_actual,
        "paid_collected": paid_collected,
        "refunded": refunded,
        "total_rooms": total_rooms,
        "booked_rooms": booked_rooms,
        "available_rooms": available_rooms,
        "occupancy_rate": (
            round(booked_rooms / total_rooms * 100, 1) if total_rooms else 0
        ),
        "pending_count": bookings.filter(status=Booking.Status.PENDING).count(),
        "confirmed_count": bookings.filter(status=Booking.Status.CONFIRMED).count(),
        "cancelled_count": bookings.filter(status=Booking.Status.CANCELLED).count(),
        "daily_stats": daily_stats,
        "villa_count": Villa.objects.filter(is_active=True).count(),
        "villa_room_capacity": sum(
            villa.max_guests for villa in Villa.objects.filter(is_active=True)
        ),
    }
    return render(request, "admin_panel/bao_cao_dat_phong.html", context)
