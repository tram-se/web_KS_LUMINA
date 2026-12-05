import hashlib
import hmac
import json
import uuid
from datetime import date
from io import BytesIO
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate
from django.db import transaction
from django.db.models import Avg, Exists, OuterRef, Q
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
from admin_panel.models import Room, RoomPrice, RoomType, Villa

from ..decorators import customer_required
from ..forms import (
    BookingRequestForm,
    CustomerLoginForm,
    CustomerProfileForm,
    CustomerRegistrationForm,
    PaymentProofForm,
    RoomSearchForm,
    RoomReviewForm,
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
    RoomReview,
    User,
)
from ..services import mark_booking_paid
from math import ceil

# Tạo URL tuyệt đối cho các liên kết được nhúng trong mã QR.

from .common import *

# Hàm tính số lượng phòng có trạng thái AVAILABLE
def _available_quantity(room_type, check_in=None, check_out=None):
    """Hàm hỗ trợ available quantity, phục vụ xử lý nội bộ cho module."""
    rooms = room_type.rooms.exclude(status=Room.Status.MAINTENANCE)
    if check_in and check_out:
        return _available_rooms(check_in, check_out).filter(
            room_type=room_type
        ).count()
    return rooms.count()

def room_list(request):
    """
    Tìm kiếm phòng theo:
    - Ngày nhận và trả phòng
    - Số lượng phòng
    - Số khách
    - Loại phòng
    - Ngân sách

    Kiểm tra sức chứa và gợi ý phương án phù hợp.
    """

    form = RoomSearchForm(request.GET or None)

    rooms = []
    search_summary = None
    capacity_warning = None
    suggested_rooms = []

    if form.is_valid():

        cleaned_data = form.cleaned_data

        requested_quantity = (
            cleaned_data.get("room_quantity") or 1
        )

        selected_room_type = cleaned_data.get("room_type")
        guests = cleaned_data.get("guests")
        max_price = cleaned_data.get("max_price")
        check_in = cleaned_data.get("check_in")
        check_out = cleaned_data.get("check_out")

        # ================================================
        # DANH SÁCH LOẠI PHÒNG ĐANG KINH DOANH
        # ================================================

        room_types = RoomType.objects.filter(
            is_active=True,
            listing_status=RoomType.ListingStatus.PUBLISHED,
            is_under_maintenance=False,
        ).prefetch_related(
            "rooms",
            "images",
            "prices",
        )

        # Lấy tất cả loại phòng để tạo gợi ý
        all_room_types = list(room_types)

        # ================================================
        # TÍNH THÔNG TIN TỪNG LOẠI PHÒNG
        # ================================================

        room_type_data = []

        for room_type in all_room_types:

            available_quantity = _available_quantity(
                room_type,
                check_in,
                check_out
            )

            price_obj = _room_price(
                room_type,
                check_in
            )

            current_price = (
                price_obj.price if price_obj else None
            )

            max_guests = room_type.max_guests or 1

            # Số phòng tối thiểu để chứa đủ số khách
            if guests:
                required_rooms = ceil(
                    guests / max_guests
                )
            else:
                required_rooms = requested_quantity

            # Số phòng cần để vừa đáp ứng số khách
            # vừa đáp ứng số phòng khách yêu cầu
            suggested_quantity = max(
                requested_quantity,
                required_rooms
            )

            total_capacity = (
                requested_quantity * max_guests
            )

            enough_capacity = (
                guests is None
                or total_capacity >= guests
            )

            enough_rooms = (
                available_quantity >= requested_quantity
            )

            can_suggest = (
                available_quantity >= suggested_quantity
            )

            # Áp dụng ngân sách tối đa mỗi phòng/đêm
            within_budget = (
                max_price is None
                or (
                    current_price is not None
                    and current_price <= max_price
                )
            )

            room_type_data.append({
                "room_type": room_type,
                "available_quantity": available_quantity,
                "max_guests": max_guests,
                "total_capacity": total_capacity,
                "required_rooms": required_rooms,
                "suggested_quantity": suggested_quantity,
                "current_price": current_price,
                "price_obj": price_obj,
                "enough_capacity": enough_capacity,
                "enough_rooms": enough_rooms,
                "can_suggest": can_suggest,
                "within_budget": within_budget,
            })

        # ================================================
        # LỌC THEO LOẠI PHÒNG ĐƯỢC CHỌN
        # ================================================

        if selected_room_type:

            filtered_types = [
                item
                for item in room_type_data
                if item["room_type"].pk == selected_room_type.pk
            ]

        else:

            filtered_types = room_type_data

        # ================================================
        # TÌM PHÒNG PHÙ HỢP
        # ================================================

        for item in filtered_types:

            room_type = item["room_type"]

            if not item["within_budget"]:
                continue

            room = (
                Room.objects.select_related("room_type")
                .filter(
                    room_type=room_type
                )
                .order_by("pk")
                .first()
            )

            if not room:
                continue

            # Số phòng còn trống
            room.available_quantity = item[
                "available_quantity"
            ]

            # Kiểm tra đủ số phòng yêu cầu
            # Vẫn hiển thị hạng phòng còn ít nhất một phòng để khách
            # có thể xem chi tiết và điều chỉnh số lượng đặt.
            room.is_available = item["available_quantity"] > 0

            # Thông tin tìm kiếm
            room.requested_quantity = requested_quantity
            room.selected_check_in = check_in
            room.selected_check_out = check_out

            # Giá phòng
            room.current_price = item[
                "current_price"
            ]

            # ================================================
            # LẤY ẢNH ĐẠI DIỆN PHÒNG
            # ================================================

            room.room_type.image_url = None

            uploaded_image = room.room_type.images.first()

            if uploaded_image and uploaded_image.image:
                room.room_type.image_url = uploaded_image.image.url

            # Thêm phòng vào danh sách
            
            rooms.append(room)

        # ================================================
        # KIỂM TRA SỨC CHỨA
        # ================================================

        if guests:

            # Những loại phòng đủ sức chứa theo yêu cầu
            capacity_matches = [
                item
                for item in filtered_types
                if item["enough_capacity"]
                and item["within_budget"]
            ]

            # Những loại phòng vừa đủ sức chứa,
            # vừa đủ số lượng phòng
            fully_suitable = [
                item
                for item in capacity_matches
                if item["enough_rooms"]
            ]

            if not fully_suitable:
                capacity_candidates = sorted(
                    (
                        item["max_guests"]
                        for item in filtered_types
                        if item["within_budget"]
                        for _ in range(item["available_quantity"])
                    ),
                    reverse=True,
                )
                available_requested_capacity = sum(
                    capacity_candidates
                )
                available_requested_rooms = len(capacity_candidates)

                if selected_room_type:

                    max_capacity = (
                        requested_quantity
                        * (selected_room_type.max_guests or 1)
                    )

                    actual_capacity = min(
                        available_requested_capacity,
                        max_capacity,
                    )

                    if guests > actual_capacity:

                        minimum_rooms = ceil(
                            guests
                            / (selected_room_type.max_guests or 1)
                        )

                        capacity_warning = (
                            f"Bạn đang tìm {requested_quantity} phòng "
                            f"cho {guests} khách. "
                            f"Hiện chỉ còn {available_requested_rooms} phòng "
                            f"{selected_room_type.name}, đáp ứng tối đa "
                            f"{actual_capacity} khách. "
                            f"Bạn cần ít nhất {minimum_rooms} phòng "
                            f"loại này hoặc chọn thêm hạng phòng khác."
                        )

                    else:

                        capacity_warning = (
                            f"Loại phòng {selected_room_type.name} "
                            f"đáp ứng sức chứa cho {guests} khách, "
                            f"nhưng hiện không đủ "
                            f"{requested_quantity} phòng "
                            f"theo tình trạng phòng đang ghi nhận."
                        )

                else:

                    capacity_warning = (
                        f"Yêu cầu {requested_quantity} phòng cho {guests} khách "
                        f"chưa thể đáp ứng trọn vẹn. Với số phòng đang trống, "
                        f"hệ thống hiện đáp ứng tối đa khoảng "
                        f"{available_requested_capacity} khách. "
                        f"Dưới đây là phương án tối ưu nhất và các lựa chọn thay thế."
                    )

        # ================================================
        # GỢI Ý PHÒNG KHÁC
        # ================================================

        if guests:

            for item in room_type_data:

                    if not item["within_budget"]:
                        continue
                    if item["available_quantity"] <= 0:
                        continue
                    required_rooms = ceil(guests / item["max_guests"])
                    if required_rooms > item["available_quantity"]:
                        continue

                    suggested_rooms.append({
                        "room_type": item["room_type"],
                    "available_quantity": item[
                        "available_quantity"
                    ],
                    "max_guests": item["max_guests"],
                    "required_rooms": required_rooms,
                    "suggested_quantity": required_rooms,
                    "total_capacity": (
                        required_rooms
                        * item["max_guests"]
                    ),
                    "current_price": item["current_price"],
                    "estimated_price_per_night": (
                        item["current_price"]
                        * required_rooms
                        if item["current_price"] is not None
                        else None
                    ),
                })

            # Ưu tiên phương án ít phòng,
            # sau đó đến tổng giá thấp hơn
            suggested_rooms.sort(
                key=lambda item: (
                    item["suggested_quantity"],
                    item["estimated_price_per_night"] is None,
                    item["estimated_price_per_night"] or 0,
                    item["room_type"].name,
                )
            )

            # Giới hạn 5 gợi ý
            suggested_rooms = suggested_rooms[:5]

            available_items = [
                item
                for item in filtered_types
                if item["available_quantity"] > 0
                and item["within_budget"]
            ]
            available_items.sort(
                key=lambda item: (
                    -(item["max_guests"] or 1),
                    item["current_price"] is None,
                    item["current_price"] or 0,
                    item["room_type"].name,
                )
            )
            remaining_guests = guests
            # Khi số phòng khách yêu cầu không đủ sức chứa, phương án kết hợp
            # được phép dùng toàn bộ phòng còn trống để không bỏ sót tồn kho.
            remaining_room_inventory = sum(
                item["available_quantity"] for item in available_items
            )
            mixed_items = []
            total_capacity = 0
            mixed_room_count = 0
            for item in available_items:
                if remaining_guests <= 0 or remaining_room_inventory <= 0:
                    break
                room_capacity = item["max_guests"] or 1
                quantity = min(
                    item["available_quantity"],
                    remaining_room_inventory,
                    ceil(remaining_guests / room_capacity),
                )
                mixed_items.append(
                    {
                        "room_type": item["room_type"],
                        "quantity": quantity,
                        "max_guests": item["max_guests"],
                        "capacity": quantity * item["max_guests"],
                    }
                )
                total_capacity += quantity * item["max_guests"]
                mixed_room_count += quantity
                remaining_guests -= quantity * room_capacity
                remaining_room_inventory -= quantity
            single_item_has_matching_suggestion = (
                len(mixed_items) == 1
                and any(
                    not suggestion.get("is_mixed")
                    and suggestion["room_type"].pk
                    == mixed_items[0]["room_type"].pk
                    and suggestion["suggested_quantity"] == mixed_room_count
                    for suggestion in suggested_rooms
                )
            )
            if mixed_items and (
                len(mixed_items) > 1
                or remaining_guests > 0
                or not single_item_has_matching_suggestion
            ):
                mixed_price = sum(
                    item["quantity"]
                    * (
                        _room_price(item["room_type"], check_in).price
                        if _room_price(item["room_type"], check_in)
                        else 0
                    )
                    for item in mixed_items
                )
                suggested_rooms.insert(
                    0,
                    {
                        "is_mixed": True,
                        "items": mixed_items,
                        "suggested_quantity": mixed_room_count,
                        "total_capacity": total_capacity,
                        "current_price": mixed_price,
                        "estimated_price_per_night": mixed_price,
                        "available_quantity": mixed_room_count,
                        "shortage": max(guests - total_capacity, 0),
                        "guests": guests,
                    },
                )
            suggested_rooms = suggested_rooms[:5]

        # ================================================
        # GIỮ THÔNG BÁO THIẾU PHÒNG CŨ
        # ================================================

        if check_in and check_out:

            inventory = _room_type_inventory(
                check_in,
                check_out
            )

            total_available = sum(
                item["available_quantity"]
                for item in inventory
            )
            total_capacity = sum(
                item["available_quantity"] * item["room_type"].max_guests
                for item in inventory
            )

            if selected_room_type:

                target_available = _available_quantity(
                    selected_room_type,
                    check_in,
                    check_out
                )

                if target_available < requested_quantity:

                    alternative_options = (
                        _build_alternative_room_options(
                            selected_room_type,
                            requested_quantity,
                            check_in,
                            check_out,
                        )
                    )

                    search_summary = {
                        "target_room_type": selected_room_type,
                        "target_available": target_available,
                        "requested_quantity": requested_quantity,
                        "total_available": total_available,
                        "total_capacity": total_capacity,
                        "shortage": max(
                            0,
                            requested_quantity - total_available
                        ),
                        "alternative_options": alternative_options,
                        "inventory": inventory,
                        "hotel_shortage": (
                            total_available < requested_quantity
                        ),
                        "check_in": check_in,
                        "check_out": check_out,
                        "villa": Villa.objects.filter(is_active=True)
                        .order_by("-created_at", "-pk")
                        .first(),
                    }

            elif requested_quantity > total_available:

                search_summary = {
                    "requested_quantity": requested_quantity,
                    "total_available": total_available,
                    "total_capacity": total_capacity,
                    "shortage": max(
                        0,
                        requested_quantity - total_available
                    ),
                    "alternative_options": [],
                    "inventory": inventory,
                    "hotel_shortage": True,
                    "check_in": check_in,
                    "check_out": check_out,
                    "villa": Villa.objects.filter(is_active=True)
                    .order_by("-created_at", "-pk")
                    .first(),
                }

    # ================================================
    # TRẢ DỮ LIỆU VỀ HTML
    # ================================================

    context = {
        "form": form,
        "rooms": rooms,
        "search_summary": search_summary,
        "capacity_warning": capacity_warning,
        "suggested_rooms": suggested_rooms,
    }

    return render(
        request,
        "accounts/danh_sach_phong.html",
        context
    )
# Hiển thị chi tiết phòng + xử lý đặt phòng

def room_detail(request, room_id):
    # Hiển thị chi tiết phòng và xử lý yêu cầu đặt phòng của khách.
    """View room detail, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    room = get_object_or_404(
        Room.objects.select_related("room_type"),
        pk=room_id,
        room_type__is_active=True,
        room_type__listing_status=RoomType.ListingStatus.PUBLISHED,
    )
    form = BookingRequestForm(
        request.POST or None,
        request.FILES or None,
        customer=request.customer_user,
    )
    requested_quantity = 1
    if request.method != "POST":
        try:
            requested_quantity = max(1, int(request.GET.get("room_quantity", 1)))
        except (TypeError, ValueError):
            requested_quantity = 1
        form.fields["room_quantity"].initial = requested_quantity
    uploaded_image = room.room_type.images.first()
    if uploaded_image:
        room.room_type.image_url = uploaded_image.image.url
    selected_check_in = selected_check_out = None
    if request.method == "POST":
        selected_check_in = selected_check_out = None
    else:
        try:
            selected_check_in = date.fromisoformat(request.GET.get("check_in", ""))
            selected_check_out = date.fromisoformat(request.GET.get("check_out", ""))
        except (TypeError, ValueError):
            selected_check_in = selected_check_out = None
    room.available_quantity = _available_quantity(
        room.room_type,
        selected_check_in,
        selected_check_out,
    )
    # Phòng được coi là "available" (hiện form đặt phòng) nếu còn ít nhất 1 phòng trống.
    # Trường hợp số lượng ít hơn yêu cầu sẽ được xử lý bằng quantity_shortage.
    room.is_available = room.available_quantity > 0
    room.selected_check_in = selected_check_in
    room.selected_check_out = selected_check_out
    price = _room_price(room.room_type, selected_check_in)
    hotel_inventory = (
        _room_type_inventory(selected_check_in, selected_check_out)
        if selected_check_in and selected_check_out
        else []
    )
    hotel_available_total = sum(
        item["available_quantity"] for item in hotel_inventory
    )
    alternative_options = (
        _build_alternative_room_options(
            room.room_type,
            requested_quantity,
            selected_check_in,
            selected_check_out,
        )
        if selected_check_in and selected_check_out
        else []
    )
    if request.method == "POST" and request.customer_user is None:
        login_url = reverse("login")
        return redirect(f"{login_url}?next={request.path}")
    if request.method == "POST" and room.room_type.is_under_maintenance:
        form.add_error(None, "Hạng phòng đang được sửa chữa và tạm ngưng nhận đặt.")
    elif request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        available_quantity = _available_quantity(
            room.room_type,
            data["check_in"],
            data["check_out"],
        )
        room.available_quantity = available_quantity
        room.is_available = available_quantity >= data["room_quantity"]
        if available_quantity < data["room_quantity"]:
            alternative_options = _build_alternative_room_options(
                room.room_type,
                data["room_quantity"],
                data["check_in"],
                data["check_out"],
            )
            form.add_error(
                None,
                f"Số lượng phòng {room.room_type.name} hiện không đủ theo yêu cầu. Lumina chỉ còn {available_quantity} phòng {room.room_type.name}.",
            )
            room.available_quantity = available_quantity
            # Phòng vẫn còn nhưng ít hơn yêu cầu → vẫn hiện form đặt phòng với giới hạn
            room.is_available = available_quantity > 0
            room.selected_check_in = data["check_in"]
            room.selected_check_out = data["check_out"]
            return render(
                request,
                "accounts/chi_tiet_phong.html",
                {
                    "room": room,
                    "price": price,
                    "form": form,
                    "availability_error": True,
                    "quantity_shortage": available_quantity > 0,
                    "available_quantity": available_quantity,
                    "alternative_options": alternative_options,
                    "hotel_inventory": _room_type_inventory(
                        data["check_in"], data["check_out"]
                    ),
                    "hotel_available_total": sum(
                        item["available_quantity"]
                        for item in _room_type_inventory(
                            data["check_in"], data["check_out"]
                        )

                    ),
                    "requested_quantity": data["room_quantity"],
                },
            )
        elif data["guest_count"] > room.room_type.max_guests * data["room_quantity"]:
            total_capacity = room.room_type.max_guests * data["room_quantity"]
            form.add_error(
                "guest_count",
                f"Số khách vượt quá sức chứa của {data['room_quantity']} phòng "
                f"(tối đa {total_capacity} khách).",
            )
        elif price is None:
            form.add_error(None, "Phòng chưa có giá áp dụng cho thời gian này.")
        else:
            with transaction.atomic():
                available_rooms = list(
                    _available_rooms(data["check_in"], data["check_out"])
                    .select_for_update()
                    .filter(room_type=room.room_type)[: data["room_quantity"]]
                )
                if len(available_rooms) < data["room_quantity"]:
                    form.add_error(
                        None,
                        f"Số lượng phòng {room.room_type.name} hiện không đủ theo yêu cầu. Lumina chỉ còn {len(available_rooms)} phòng {room.room_type.name}.",
                    )
                    room.selected_check_in = data["check_in"]
                    room.selected_check_out = data["check_out"]
                    room.available_quantity = len(available_rooms)
                    # Phòng vẫn còn nhưng ít hơn yêu cầu → vẫn hiện form với giới hạn
                    room.is_available = len(available_rooms) > 0
                    return render(
                        request,
                        "accounts/chi_tiet_phong.html",
                        {
                            "room": room,
                            "price": price,
                            "form": form,
                            "availability_error": True,
                            "quantity_shortage": len(available_rooms) > 0,
                            "available_quantity": len(available_rooms),
                            "alternative_options": _build_alternative_room_options(
                                room.room_type,
                                data["room_quantity"],
                                data["check_in"],
                                data["check_out"],
                            ),
                            "hotel_inventory": _room_type_inventory(
                                data["check_in"], data["check_out"]
                            ),
                            "hotel_available_total": sum(
                                item["available_quantity"]
                                for item in _room_type_inventory(
                                    data["check_in"], data["check_out"]
                                )
                            ),
                            "requested_quantity": data["room_quantity"],
                        },
                    )
                nights = (data["check_out"] - data["check_in"]).days
                total_price = price.price * nights * data["room_quantity"]
                booking = Booking.objects.create(
                    customer=request.customer_user,
                    guest_full_name=data["guest_full_name"],
                    guest_phone=data["guest_phone"],
                    guest_id_number=data["guest_id_number"],
                    id_card_front_image=data["id_card_front_image"],
                    id_card_back_image=data["id_card_back_image"],
                    room=available_rooms[0],
                    booking_code=f"BK-{data['check_in']:%Y%m%d}-{uuid.uuid4().hex[:4].upper()}",
                    room_type=room.room_type.name,
                    check_in=data["check_in"],
                    check_in_time=data["check_in_time"],
                    check_out=data["check_out"],
                    check_out_time=data["check_out_time"],
                    guest_count=data["guest_count"],
                    room_quantity=data["room_quantity"],
                    total_price=total_price,
                    notes=data["notes"],
                )
                BookingRoom.objects.bulk_create(
                    [
                        BookingRoom(booking=booking, room=assigned_room)
                        for assigned_room in available_rooms
                    ]
                )
                Room.objects.filter(
                    pk__in=[assigned_room.pk for assigned_room in available_rooms]
                ).update(status=Room.Status.DEPOSIT)
                # Lưu khách đại diện (khách 1) vào BookingGuest
                BookingGuest.objects.create(
                    booking=booking,
                    guest_number=1,
                    full_name=data["guest_full_name"],
                    phone=data["guest_phone"],
                    id_number=data["guest_id_number"],
                    id_card_front=data.get("id_card_front_image") or None,
                    id_card_back=data.get("id_card_back_image") or None,
                )
                # Lưu thông tin khách phụ (khách 2 trở đi) vào BookingGuest
                guest_count_val = data.get("guest_count", 1)
                for number in range(2, guest_count_val + 1):
                    full_name = data.get(f"guest_{number}_full_name", "")
                    phone = data.get(f"guest_{number}_phone", "")
                    id_number = data.get(f"guest_{number}_id_number", "")
                    if full_name or phone or id_number:
                        BookingGuest.objects.create(
                            booking=booking,
                            guest_number=number,
                            full_name=full_name,
                            phone=phone,
                            id_number=id_number,
                            id_card_front=data.get(f"guest_{number}_id_card_front") or None,
                            id_card_back=data.get(f"guest_{number}_id_card_back") or None,
                        )
                # Báo cho toàn bộ nhân viên active biết có booking cần duyệt.
                staff_users = User.objects.filter(role=User.Role.STAFF, is_active=True)
                Notification.objects.bulk_create(
                    [
                        Notification(
                            recipient=staff_user,
                            booking=booking,
                            title="Có yêu cầu đặt phòng mới",
                            message=f"{booking.booking_code} đang chờ duyệt cho hạng {booking.room_type}.",
                        )
                        for staff_user in staff_users
                    ]
                )
            messages.success(
                request,
                f"Đã tạo booking {booking.booking_code}. Vui lòng thanh toán để xác nhận phòng.",
            )
            return redirect("customer-booking-detail", booking_id=booking.pk)

    # Có thiếu số lượng (còn phòng nhưng ít hơn yêu cầu) → hiển thị form + cảnh báo giới hạn
    quantity_shortage = bool(
        selected_check_in
        and selected_check_out
        and 0 < room.available_quantity < requested_quantity
    )
    reviewable_booking = None
    review_pending_booking = None
    review_form = None
    if request.customer_user:
        eligible_bookings = (
            Booking.objects.filter(
                customer=request.customer_user,
                status__in=(
                    Booking.Status.CHECKED_IN,
                    Booking.Status.CHECKED_OUT,
                ),
            )
            .filter(
                Q(room_type=room.room_type.name)
                | Q(room_assignments__room__room_type=room.room_type)
            )
            .order_by("-check_out")
        )
        reviewable_booking = (
            eligible_bookings.filter(status=Booking.Status.CHECKED_OUT)
            .first()
        )
        review_pending_booking = (
            eligible_bookings.filter(status=Booking.Status.CHECKED_IN).first()
        )
        if reviewable_booking:
            review_form = RoomReviewForm(
                instance=RoomReview.objects.filter(
                    customer=request.customer_user,
                    booking=reviewable_booking,
                    room_type=room.room_type,
                ).first()
            )
    return render(
        request,
        "accounts/chi_tiet_phong.html",
        {
            "room": room,
            "price": price,
            "form": form,
            "availability_error": bool(
                selected_check_in
                and selected_check_out
                and room.available_quantity < requested_quantity
            ),
            "quantity_shortage": quantity_shortage,
            "available_quantity": room.available_quantity,
            "hotel_inventory": hotel_inventory,
            "hotel_available_total": hotel_available_total,
            "requested_quantity": requested_quantity,
            "alternative_options": alternative_options,
            "reviews": room.room_type.reviews.select_related("customer", "booking"),
            "average_rating": room.room_type.reviews.aggregate(average=Avg("rating"))[
                "average"
            ],
            "reviewable_booking": reviewable_booking,
            "review_pending_booking": review_pending_booking,
            "review_form": review_form,
        },
    )


def villa_detail(request, villa_id):
    """View villa detail, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    villa = get_object_or_404(Villa, pk=villa_id, is_active=True)
    return render(request, "accounts/chi_tiet_villa.html", {"villa": villa})


@customer_required
def room_review(request, booking_id, room_type_id):
    """View room review, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    room_type = get_object_or_404(
        RoomType,
        pk=room_type_id,
        is_active=True,
        listing_status=RoomType.ListingStatus.PUBLISHED,
    )
    booking = get_object_or_404(
        Booking,
        pk=booking_id,
        customer=request.customer_user,
        status=Booking.Status.CHECKED_OUT,
    )
    if not (
        booking.room_type == room_type.name
        or booking.room_assignments.filter(room__room_type=room_type).exists()
    ):
        messages.error(request, "Đơn đặt phòng không thuộc loại phòng này.")
        return redirect("room-list")
    review = RoomReview.objects.filter(
        customer=request.customer_user, booking=booking, room_type=room_type
    ).first()
    form = RoomReviewForm(request.POST or None, instance=review)
    if request.method == "POST" and form.is_valid():
        assigned_room = (
            booking.room_assignments.filter(room__room_type=room_type)
            .select_related("room")
            .first()
        )
        if assigned_room is None and booking.room_id:
            assigned_room = booking.room
        review = form.save(commit=False)
        review.booking = booking
        review.customer = request.customer_user
        review.room_type = room_type
        review.room = getattr(assigned_room, "room", assigned_room)
        review.save()
        messages.success(request, "Đánh giá của bạn đã được lưu.")
        return redirect("room-detail", room_id=review.room_id or room_type.rooms.first().pk)
    return render(
        request,
        "accounts/form_danh_gia_phong.html",
        {
            "room_type": room_type,
            "booking": booking,
            "review_form": form,
        },
    )


# Hiển thị thông báo của khách hàng và đánh dấu đã đọc
