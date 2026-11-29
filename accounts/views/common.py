import hashlib
import hmac
import json
import socket
import uuid
from datetime import date
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit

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
)
from ..services import mark_booking_paid


# Tạo URL tuyệt đối cho các liên kết được nhúng trong mã QR.


def _booking_confirmation_pdf(booking):
    """
    Tạo phiếu PDF xác nhận đặt phòng.
    Hiển thị khách đại diện và toàn bộ khách đi cùng.
    """

    from xml.sax.saxutils import escape

    output = BytesIO()

    # Cấu hình font chữ hỗ trợ tiếng Việt
    font_path = Path("C:/Windows/Fonts/arial.ttf")
    bold_font_path = Path("C:/Windows/Fonts/arialbd.ttf")

    font_name = "Helvetica"
    bold_font_name = "Helvetica-Bold"

    if font_path.exists() and bold_font_path.exists():
        pdfmetrics.registerFont(
            TTFont("LuminaArial", str(font_path))
        )

        pdfmetrics.registerFont(
            TTFont("LuminaArialBold", str(bold_font_path))
        )

        font_name = "LuminaArial"
        bold_font_name = "LuminaArialBold"

    # Tạo tài liệu PDF
    document = SimpleDocTemplate(
        output,
        pagesize=A4,
        rightMargin=42,
        leftMargin=42,
        topMargin=42,
        bottomMargin=42,
        title=f"Xac nhan dat phong {booking.booking_code}",
    )

    styles = getSampleStyleSheet()

    title_style = styles["Title"]
    title_style.fontName = bold_font_name
    title_style.fontSize = 17
    title_style.leading = 23
    title_style.spaceAfter = 10

    body_style = styles["BodyText"]
    body_style.fontName = font_name
    body_style.fontSize = 10
    body_style.leading = 16

    section_style = styles["Heading2"]
    section_style.fontName = bold_font_name
    section_style.fontSize = 12
    section_style.leading = 17
    section_style.spaceBefore = 10
    section_style.spaceAfter = 8

    def safe_text(value):
        """View safe text, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
        if value is None or value == "":
            return "Chưa cập nhật"
        return escape(str(value))

    def pdf_text(value):
        """View pdf text, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
        return Paragraph(
            safe_text(value),
            body_style
        )

    # Định dạng bảng dùng chung
    def create_info_table(rows):
        """View create info table, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
        formatted_rows = []

        for label, value in rows:
            formatted_rows.append([
                pdf_text(label),
                pdf_text(value),
            ])

        table = Table(
            formatted_rows,
            colWidths=[125, 350],
            hAlign="LEFT",
        )

        table.setStyle(
            TableStyle([
                (
                    "FONTNAME",
                    (0, 0),
                    (-1, -1),
                    font_name
                ),
                (
                    "FONTNAME",
                    (0, 0),
                    (0, -1),
                    bold_font_name
                ),
                (
                    "FONTSIZE",
                    (0, 0),
                    (-1, -1),
                    10
                ),
                (
                    "GRID",
                    (0, 0),
                    (-1, -1),
                    0.5,
                    colors.HexColor("#d9e3df")
                ),
                (
                    "BACKGROUND",
                    (0, 0),
                    (0, -1),
                    colors.HexColor("#edf5f1")
                ),
                (
                    "VALIGN",
                    (0, 0),
                    (-1, -1),
                    "TOP"
                ),
                (
                    "LEFTPADDING",
                    (0, 0),
                    (-1, -1),
                    9
                ),
                (
                    "RIGHTPADDING",
                    (0, 0),
                    (-1, -1),
                    9
                ),
                (
                    "TOPPADDING",
                    (0, 0),
                    (-1, -1),
                    8
                ),
                (
                    "BOTTOMPADDING",
                    (0, 0),
                    (-1, -1),
                    8
                ),
            ])
        )

        return table

    # Tiêu đề PDF
    story = [
        Paragraph(
            "PHIẾU XÁC NHẬN ĐẶT PHÒNG",
            title_style
        ),
        Spacer(1, 10),
        Paragraph(
            f"Mã booking: {safe_text(booking.booking_code)}",
            body_style
        ),
        Spacer(1, 12),
    ]

    # ==========================================
    # DANH SÁCH TẤT CẢ KHÁCH LƯU TRÚ
    # ==========================================

    story.append(
        Paragraph(
            f"DANH SÁCH KHÁCH LƯU TRÚ "
            f"({booking.guest_count} khách)",
            section_style
        )
    )

    # KHÁCH 1: NGƯỜI ĐẠI DIỆN
    story.append(Spacer(1, 8))

    story.append(
        Paragraph(
            "Khách 1 – Đại diện",
            section_style
        )
    )

    # Thông tin khách đại diện lấy từ Booking
    representative_name = (
        booking.guest_full_name
        or (
            booking.customer.full_name
            if booking.customer
            else "Chưa cập nhật"
        )
    )

    representative_phone = (
        booking.guest_phone
        or (
            booking.customer.phone_number
            if booking.customer
            else "Chưa cập nhật"
        )
    )

    representative_id = (
        booking.guest_id_number
        or "Chưa cập nhật"
    )

    representative_rows = [
        ["Họ và tên", representative_name],
        ["Số điện thoại", representative_phone],
        ["Số CCCD", representative_id],
    ]

    story.append(
        create_info_table(representative_rows)
    )

    # ==========================================
    # KHÁCH 2, 3, 4... ĐI CÙNG
    # ==========================================

    guests = booking.guests.order_by("guest_number")

    for guest in guests:

        # Không hiển thị trùng khách đại diện
        if guest.guest_number == 1:
            continue

        story.append(Spacer(1, 10))

        story.append(
            Paragraph(
                f"Khách {guest.guest_number}",
                section_style
            )
        )

        guest_rows = [
            [
                "Họ và tên",
                guest.full_name or "Chưa cập nhật"
            ],
            [
                "Số điện thoại",
                guest.phone or "Chưa cập nhật"
            ],
            [
                "Số CCCD",
                guest.id_number or "Chưa cập nhật"
            ],
        ]

        story.append(
            create_info_table(guest_rows)
        )

    # ==========================================
    # THÔNG TIN PHÒNG VÀ LƯU TRÚ
    # ==========================================

    story.append(Spacer(1, 15))

    story.append(
        Paragraph(
            "THÔNG TIN LƯU TRÚ",
            section_style
        )
    )

    # Danh sách số phòng được gán
    assigned_rooms = ", ".join(
        str(number)
        for number in booking.room_assignments.values_list(
            "room__number",
            flat=True
        )
    )

    if not assigned_rooms:
        assigned_rooms = (
            str(booking.room.number)
            if booking.room
            else "Chưa được gán"
        )

    # Thông tin lưu trú
    rows = [
        [
            "Hạng phòng",
            booking.room_type
        ],
        [
            "Số phòng",
            assigned_rooms
        ],
        [
            "Số lượng phòng",
            str(booking.room_quantity)
        ],
        [
            "Số lượng khách",
            f"{booking.guest_count} người"
        ],
        [
            "Check-in",
            (
                f"{booking.check_in:%d/%m/%Y} - "
                f"{booking.check_in_time:%H:%M}"
            )
        ],
        [
            "Check-out",
            (
                f"{booking.check_out:%d/%m/%Y} - "
                f"{booking.check_out_time:%H:%M}"
            )
        ],
        [
            "Tổng tiền",
            f"{booking.total_price:,.0f} VND"
        ],
        [
            "Thanh toán",
            booking.get_payment_status_display()
        ],
        [
            "Mã giao dịch",
            booking.payment_reference or "Chưa có"
        ],
        [
            "Trạng thái",
            booking.get_status_display()
        ],
    ]

    story.append(
        create_info_table(rows)
    )

    # Lời cảm ơn
    story.append(Spacer(1, 18))

    story.append(
        Paragraph(
            "Cảm ơn Quý khách đã lựa chọn Lumina Hotel!",
            body_style
        )
    )

    # Xuất PDF
    document.build(story)

    response = HttpResponse(
        output.getvalue(),
        content_type="application/pdf"
    )

    response["Content-Disposition"] = (
        f'inline; filename="{booking.booking_code}-confirmation.pdf"'
    )

    return response


# Xác định URL chuyển hướng hợp lệ sau đăng nhập hoặc đăng ký.

def _branded_qr_png(data, color="#0e716b", label="LUMINA HOTEL", subtitle=""):
    """Hàm hỗ trợ branded qr png, phục vụ xử lý nội bộ cho module."""
    qr = qrcode.QRCode(
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=12,
        border=4,
    )
    qr.add_data(data)
    qr.make(fit=True)
    qr_image = qr.make_image(fill_color=color, back_color="#ffffff").convert("RGB")

    canvas_padding = 36
    label_height = 92 if subtitle else 70
    canvas = Image.new(
        "RGB",
        (
            qr_image.width + canvas_padding * 2,
            qr_image.height + canvas_padding * 2 + label_height,
        ),
        "#ffffff",
    )
    canvas.paste(qr_image, (canvas_padding, canvas_padding))

    draw = ImageDraw.Draw(canvas)
    font_paths = (
        r"C:\Windows\Fonts\segoeuib.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
    )
    regular_font_paths = (
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\arial.ttf",
    )

    # Tải font đầu tiên tồn tại trong danh sách đường dẫn dự phòng.
    def load_font(paths, size):
        """View load font, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
        for path in paths:
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
        return ImageFont.load_default()

    title_font = load_font(font_paths, 30)
    subtitle_font = load_font(regular_font_paths, 18)
    title_box = draw.textbbox((0, 0), label, font=title_font)
    title_x = (canvas.width - (title_box[2] - title_box[0])) // 2
    title_y = qr_image.height + canvas_padding + 12
    draw.text((title_x, title_y), label, fill=color, font=title_font)

    if subtitle:
        subtitle_box = draw.textbbox((0, 0), subtitle, font=subtitle_font)
        subtitle_x = (canvas.width - (subtitle_box[2] - subtitle_box[0])) // 2
        draw.text(
            (subtitle_x, title_y + 38),
            subtitle,
            fill="#526b68",
            font=subtitle_font,
        )

    return canvas


# Tìm mức giá phòng đang có hiệu lực tại ngày nhận phòng.

def _build_alternative_room_options(target_room_type, required_quantity, check_in=None, check_out=None):
    """Hàm hỗ trợ build alternative room options, phục vụ xử lý nội bộ cho module."""
    if not target_room_type or not required_quantity:
        return []

    target_available = _available_quantity(target_room_type, check_in, check_out)
    if target_available >= required_quantity:
        return []

    inventory = _room_type_inventory(check_in, check_out)
    other_types = [
        item for item in inventory if item["room_type"] != target_room_type and item["available_quantity"] > 0
    ]
    if not other_types and target_available <= 0:
        return []

    suggestions = []
    seen = set()
    max_target_count = min(required_quantity, max(target_available, 0))
    for target_count in range(max_target_count, 0, -1):
        remaining = required_quantity - target_count
        if remaining <= 0:
            combo = [{"room_type": target_room_type, "quantity": target_count}]
            key = tuple((item["room_type"].pk, item["quantity"]) for item in combo)
            if key not in seen:
                suggestions.append({"items": combo, "total_price": 0})
                seen.add(key)
            if len(suggestions) >= 3:
                break
            continue

        total_other_quantity = sum(item["available_quantity"] for item in other_types)
        if remaining > total_other_quantity:
            continue

        selected = []
        remaining_to_fill = remaining
        for item in other_types:
            if remaining_to_fill <= 0:
                break
            quantity = min(item["available_quantity"], remaining_to_fill)
            if quantity <= 0:
                continue
            selected.append({"room_type": item["room_type"], "quantity": quantity})
            remaining_to_fill -= quantity
        if remaining_to_fill != 0:
            continue
        combo = [{"room_type": target_room_type, "quantity": target_count}] + selected
        key = tuple((item["room_type"].pk, item["quantity"]) for item in combo)
        if key not in seen:
            total_price = sum(
                (_room_price(item["room_type"], check_in).price if _room_price(item["room_type"], check_in) else 0)
                * item["quantity"]
                for item in combo
            )
            suggestions.append({"items": combo, "total_price": total_price})
            seen.add(key)
        if len(suggestions) >= 3:
            break

    if not suggestions and other_types:
        remaining = required_quantity
        selected = []
        for item in other_types:
            if remaining <= 0:
                break
            quantity = min(item["available_quantity"], remaining)
            if quantity <= 0:
                continue
            selected.append({"room_type": item["room_type"], "quantity": quantity})
            remaining -= quantity
        if remaining == 0:
            suggestions.append({"items": selected, "total_price": sum(
                (_room_price(item["room_type"], check_in).price if _room_price(item["room_type"], check_in) else 0)
                * item["quantity"]
                for item in selected
            )})

    return suggestions


# Tìm kiếm, lọc phòng theo ngày, số khách, loại phòng và giá

def _available_rooms(check_in=None, check_out=None):
    """Hàm hỗ trợ available rooms, phục vụ xử lý nội bộ cho module."""
    rooms = Room.objects.select_related("room_type").filter(
        room_type__is_active=True,
        room_type__listing_status=RoomType.ListingStatus.PUBLISHED,
        room_type__is_under_maintenance=False,
    )

    if check_in and check_out:
        overlapping_bookings = Booking.objects.filter(
            Q(room=OuterRef("pk")) | Q(room_assignments__room=OuterRef("pk")),
            check_in__lt=check_out,
            check_out__gt=check_in,
        ).exclude(
            status__in=(
                Booking.Status.CANCELLED,
                Booking.Status.CHECKED_OUT,
            )
        )
        overlap = Exists(overlapping_bookings)

        rooms = rooms.filter(
            status__in=[
                Room.Status.AVAILABLE,
                Room.Status.DEPOSIT,
                Room.Status.BOOKED,
            ]
        ).filter(~overlap)
    else:
        rooms = rooms.filter(status=Room.Status.AVAILABLE)

    return rooms.distinct()


# Đếm số phòng còn trống của một hạng phòng trong khoảng ngày đã chọn.

def _public_absolute_url(request, path):
    """Hàm hỗ trợ public absolute url, phục vụ xử lý nội bộ cho module."""
    if settings.PUBLIC_BASE_URL:
        return f"{settings.PUBLIC_BASE_URL}/{path.lstrip('/')}"

    request_host = request.get_host()
    parsed_host = urlsplit(f"//{request_host}")
    host_name = parsed_host.hostname
    loopback_hosts = {"127.0.0.1", "localhost", "::1", "0.0.0.0"}

    if host_name and host_name not in loopback_hosts:
        return request.build_absolute_uri(path)

    # Khi trang được mở trên máy chủ bằng localhost, QR phải dùng IP LAN
    # để điện thoại trong cùng mạng có thể truy cập được.
    local_ip = None
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("8.8.8.8", 80))
            local_ip = probe.getsockname()[0]
    except OSError:
        try:
            local_ip = socket.gethostbyname(socket.gethostname())
        except OSError:
            local_ip = None

    if not local_ip or local_ip.startswith("127."):
        return request.build_absolute_uri(path)

    scheme = "https" if request.is_secure() else "http"
    port = parsed_host.port or request.get_port()
    port_suffix = f":{port}" if port else ""
    return f"{scheme}://{local_ip}{port_suffix}/{path.lstrip('/')}"


# Sinh ảnh QR có nhãn thương hiệu Lumina từ dữ liệu được cung cấp.

def _next_url(request, default="/"):
    """Hàm hỗ trợ next url, phục vụ xử lý nội bộ cho module."""
    target = request.POST.get("next") or request.GET.get("next") or default
    if url_has_allowed_host_and_scheme(
        target,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return target
    return default


# đăng nhập khách hàng, xác thực role và active, lưu session và chuyển hướng

def _room_price(room_type, check_in=None):
    """Hàm hỗ trợ room price, phục vụ xử lý nội bộ cho module."""
    price_date = check_in or date.today()
    return (
        RoomPrice.objects.filter(
            room_type=room_type,
            is_active=True,
            valid_from__lte=price_date,
        )
        .filter(Q(valid_to__isnull=True) | Q(valid_to__gte=price_date))
        .order_by("-valid_from")
        .first()
    )

def _available_quantity(room_type, check_in=None, check_out=None):
    """Hàm hỗ trợ available quantity, phục vụ xử lý nội bộ cho module."""
    rooms = room_type.rooms.exclude(status=Room.Status.MAINTENANCE)
    if check_in and check_out:
        return _available_rooms(check_in, check_out).filter(
            room_type=room_type
        ).count()
    return rooms.count()

# Lọc các phòng có thể đặt theo hạng phòng và khoảng ngày lưu trú.

def _room_type_inventory(check_in=None, check_out=None):
    """Hàm hỗ trợ room type inventory, phục vụ xử lý nội bộ cho module."""
    inventory = []

    for room_type in RoomType.objects.filter(
        is_active=True,
        listing_status=RoomType.ListingStatus.PUBLISHED,
    ).exclude(is_under_maintenance=True):

        available_quantity = _available_quantity(
            room_type,
            check_in,
            check_out
        )

        price = _room_price(room_type, check_in)

        inventory.append(
            {
                "room_type": room_type,
                "available_quantity": available_quantity,
                "current_price": price.price if price else None,
                "price_obj": price,
            }
        )

    inventory.sort(
        key=lambda item: (
            item["current_price"] is None,
            item["current_price"] or 0,
            item["room_type"].name,
        )
    )

    return inventory


__all__ = [
    name for name in globals()
    if not name.startswith("__")
]