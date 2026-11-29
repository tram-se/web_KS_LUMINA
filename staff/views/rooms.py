"""Các view để nhân viên quản lý phòng, villa và sơ đồ đặt phòng."""

# Thư viện chuẩn dùng để xử lý ngày tháng và dữ liệu JSON.
from datetime import date, timedelta
import json

# Bỏ qua cảnh báo import khi Pyrefly chưa nhận diện đầy đủ môi trường Django.
# pyrefly: ignore [missing-import]
from django.contrib import messages

# pyrefly: ignore [missing-import]
# Transaction giúp nhóm nhiều thao tác database thành một giao dịch nguyên tử.
from django.db import transaction
# Avg dùng để tính điểm đánh giá trung bình của loại phòng.
from django.db.models import Avg
# Các lớp HTTP và hàm hỗ trợ render/redirect của Django.
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
# timezone dùng để lấy ngày/giờ theo cấu hình múi giờ của Django.
from django.utils import timezone
# csrf_exempt được dùng cho các endpoint cần xử lý CSRF đặc biệt.
from django.views.decorators.csrf import csrf_exempt

# Decorator giới hạn quyền truy cập cho tài khoản nhân viên.
from accounts.decorators import staff_required
# Các hàm xử lý câu hỏi và sinh phản hồi chatbot.
from accounts.chatbot import generate_bot_response, parse_intent
# Các model nghiệp vụ của ứng dụng tài khoản và đặt phòng.
from accounts.models import (
    Booking,
    ChatMessage,
    ChatRoom,
    CheckInRequest,
    ConsultationRequest,
    Notification,
    RoomReview,
    User,
)
# Các model quản lý phòng, giá, hình ảnh và villa.
from admin_panel.models import Room, RoomImage, RoomPrice, RoomType, Villa, VillaImage

# Các form dùng để nhận và kiểm tra dữ liệu từ giao diện nhân viên.
from ..forms import (
    BookingStatusForm,
    ConsultationStatusForm,
    CustomerUpdateForm,
    RoomListingEditForm,
    RoomListingForm,
    VillaListingForm,
)
# Hàm nghiệp vụ xác nhận thanh toán booking.
from accounts.services import mark_booking_paid


# Import các hàm dùng chung cho nhóm view staff.
from .common import *


# Sơ đồ phòng
@staff_required
def staff_room_map(request):
    """Hiển thị sơ đồ phòng và lịch đặt phòng theo ngày hoặc theo tuần."""
    # Xác định ngày bắt đầu mặc định là ngày hiện tại.
    window_start = date.today()

    # Đọc bộ lọc từ URL để người dùng có thể chuyển ngày/chế độ xem/trạng thái.
    date_value = request.GET.get("date", "").strip()
    view_mode = request.GET.get("view", "week")

    # Chỉ cho phép hai chế độ xem hợp lệ; dữ liệu không hợp lệ dùng chế độ tuần.
    if view_mode not in ("day", "week"):
        view_mode = "week"

    active_filter = request.GET.get("status", "all")

    # Giới hạn các trạng thái được phép lọc trên sơ đồ phòng.
    if active_filter not in ("all", "available", "booked", "maintenance"):
        active_filter = "all"

    # Chuyển chuỗi ngày từ URL thành đối tượng date.
    if date_value:
        try:
            window_start = date.fromisoformat(date_value)
        except ValueError:
            # Nếu ngày sai định dạng, để hệ thống dùng ngày mặc định.
            date_value = ""

    if not date_value:
        date_value = window_start.isoformat()

    # Chế độ ngày có một cột thời gian, chế độ tuần có bảy cột.
    window_days = 1 if view_mode == "day" else 7
    window_end = window_start + timedelta(days=window_days)

    # Tạo danh sách ngày để template vẽ phần tiêu đề của lịch.
    calendar_days = [
        {
            "value": window_start + timedelta(days=offset),
            "is_today": (window_start + timedelta(days=offset) == date.today()),
        }
        for offset in range(window_days)
    ]

    # Gom các booking theo mã phòng để dễ dựng timeline.
    bookings_by_room = {}

    # Lấy các booking giao với khoảng thời gian đang xem.
    bookings = (
        Booking.objects.filter(
            check_in__lt=window_end,
            check_out__gt=window_start,
        )
        .exclude(
            status__in=(
                Booking.Status.CANCELLED,
                Booking.Status.CHECKED_OUT,
            )
        )
        .select_related("customer", "room")
        .prefetch_related("room_assignments__room")
        .order_by("check_in", "check_out")
    )

    # Mỗi booking có thể được gán một hoặc nhiều phòng.
    for booking in bookings:
        assigned_room_ids = list(
            booking.room_assignments.values_list("room_id", flat=True)
        )
        if not assigned_room_ids and booking.room_id:
            assigned_room_ids = [booking.room_id]
        for room_id in assigned_room_ids:
            bookings_by_room.setdefault(room_id, []).append(booking)

    # Nhóm phòng theo tầng để template hiển thị thành từng khu vực.
    floor_groups = {}

    # Lấy danh sách phòng cùng loại phòng, sắp xếp theo tầng và số phòng.
    rooms = Room.objects.select_related("room_type").order_by("floor", "number")

    for room in rooms:
        # Danh sách booking được gắn thêm thuộc tính phục vụ giao diện timeline.
        room.timeline_bookings = []

        for booking_index, booking in enumerate(bookings_by_room.get(room.pk, [])):
            # Cắt thời gian booking theo phạm vi đang được hiển thị.
            bar_start = max(booking.check_in, window_start)

            # Mỗi ngày được biểu diễn bằng hai đơn vị để đặt thanh chính xác.
            start_units = (bar_start - window_start).days * 2

            end_units = min(
                (booking.check_out - window_start).days * 2 + 1,
                window_days * 2,
            )

            width_units = max(1, end_units - start_units)

            # Xác định vị trí dọc khi một phòng có nhiều booking liên quan.
            booking.bar_top = 8 + booking_index * 29

            # Tạo class CSS biểu diễn vị trí, độ dài và dòng của thanh booking.
            booking.bar_position_class = (
                f"booking-left-{start_units} "
                f"booking-span-{width_units} "
                f"booking-row-{min(booking_index, 5)}"
            )

            room.timeline_bookings.append(booking)

        # Ưu tiên trạng thái bảo trì; nếu không thì dựa vào booking trong lịch.
        if room.status == Room.Status.MAINTENANCE:
            room.map_status = "maintenance"

        elif room.timeline_bookings:
            room.map_status = "booked"

        else:
            room.map_status = "available"

        if active_filter != "all" and room.map_status != active_filter:
            continue

        # Tính chiều cao vùng timeline theo số lượng booking của phòng.
        room.timeline_height = max(58, 16 + len(room.timeline_bookings) * 29)

        room.timeline_height_class = (
            f"timeline-height-" f"{min(len(room.timeline_bookings), 6)}"
        )

        floor_groups.setdefault(room.floor, []).append(room)

    # Tính các số liệu tổng quan sau khi áp dụng bộ lọc.
    total_available = sum(
        1
        for r_list in floor_groups.values()
        for r in r_list
        if r.map_status == "available"
    )

    total_booked = sum(
        1
        for r_list in floor_groups.values()
        for r in r_list
        if r.map_status == "booked"
    )

    total_maintenance = sum(
        1
        for r_list in floor_groups.values()
        for r in r_list
        if r.map_status == "maintenance"
    )

    # Truyền dữ liệu đã xử lý sang template sơ đồ phòng.
    return render(
        request,
        "staff/so_do_phong.html",
        {
            "window_start": window_start,
            "window_end": window_end,
            "calendar_days": calendar_days,
            "previous_date": (window_start - timedelta(days=window_days)).isoformat(),
            "next_date": (window_start + timedelta(days=window_days)).isoformat(),
            "date_value": date_value,
            "view_mode": view_mode,
            "timeline_class": (
                "timeline-day" if view_mode == "day" else "timeline-week"
            ),
            "active_filter": active_filter,
            "floor_groups": floor_groups.items(),
            "total_rooms": (total_available + total_booked + total_maintenance),
            "total_available": total_available,
            "total_booked": total_booked,
            "total_maintenance": total_maintenance,
        },
    )


# Quản lý loại phòng

@staff_required
def staff_room_create(request):
    """Tạo loại phòng, giá, các phòng vật lý và hình ảnh đi kèm."""
    # Khởi tạo form bằng dữ liệu POST và các tệp hình ảnh được tải lên.
    form = RoomListingForm(request.POST or None, request.FILES or None)

    if request.method == "POST" and form.is_valid():
        # Đảm bảo toàn bộ dữ liệu phòng được lưu thành công hoặc rollback cùng nhau.
        with transaction.atomic():
            # Lưu loại phòng ở trạng thái chờ Admin duyệt.
            room_type = form.save(commit=False)
            room_type.is_active = False
            room_type.listing_status = RoomType.ListingStatus.PENDING
            room_type.created_by = request.staff_user
            room_type.save()

            # Lưu các lựa chọn ManyToMany của form sau khi loại phòng đã có khóa chính.
            form.save_m2m()

            # Lưu giá hiện tại, quy đổi đơn vị nhập về VND.
            RoomPrice.objects.create(
                room_type=room_type,
                price=form.cleaned_data["price"] * 1000,
                unit=form.cleaned_data["price_unit"],
                valid_from=date.today(),
            )

            # Tạo mã phòng theo tiền tố và số lượng phòng mà nhân viên nhập.
            prefix = form.cleaned_data["room_prefix"].strip().upper()

            for number in range(1, form.cleaned_data["quantity"] + 1):
                Room.objects.create(
                    number=f"{prefix}{number:02d}",
                    room_type=room_type,
                    floor=form.cleaned_data["floor"],
                )

            # Lưu từng hình ảnh vào bảng ảnh của loại phòng.
            for image in form.cleaned_data["images"]:
                RoomImage.objects.create(
                    room_type=room_type,
                    image=image,
                )

        # Thông báo kết quả và quay lại trang tạo phòng.
        messages.success(request, "Đã đăng phòng và gửi yêu cầu Admin duyệt.")
        return redirect("staff-room-create")

    return render(
        request,
        "staff/tao_loai_phong.html",
        {"form": form},
    )


# Danh sách và chi tiết loại phòng
@staff_required
def staff_rooms(request):
    """Lấy danh sách loại phòng và số lượng phòng còn trống."""
    # Prefetch dữ liệu liên quan để hạn chế số lần truy vấn cơ sở dữ liệu.
    rooms = RoomType.objects.prefetch_related(
        "rooms", "prices", "images", "amenities"
    ).all()
    for room_type in rooms:
        # Chỉ đếm phòng còn trống và không gắn với booking đang hoạt động.
        room_type.available_quantity = (
            room_type.rooms.filter(status=Room.Status.AVAILABLE)
            .exclude(bookings__status__in=("PENDING", "CONFIRMED"))
            .distinct()
            .count()
        )
    # Hiển thị danh sách loại phòng cho nhân viên.
    return render(request, "staff/danh_sach_loai_phong.html", {"room_types": rooms})


@staff_required
def staff_room_detail(request, room_type_id):
    """Hiển thị chi tiết một loại phòng và các đánh giá của khách."""
    # Nếu không tồn tại loại phòng, Django tự trả về trang 404.
    room_type = get_object_or_404(
        RoomType.objects.prefetch_related(
            "rooms", "prices", "images", "amenities"
        ),
        pk=room_type_id,
    )
    # Lấy đánh giá cùng thông tin khách, booking và phòng liên quan.
    reviews = room_type.reviews.select_related(
        "customer", "booking", "room"
    ).order_by("-updated_at")
    # Tính điểm trung bình và gửi toàn bộ dữ liệu sang template.
    return render(
        request,
        "staff/chi_tiet_loai_phong.html",
        {
            "room_type": room_type,
            "reviews": reviews,
            "average_rating": reviews.aggregate(average=Avg("rating"))["average"],
        },
    )


# Tạo villa
@staff_required
def staff_villa_create(request):
    """Tạo villa mới và lưu các hình ảnh của villa."""
    # Form nhận đồng thời dữ liệu văn bản và file hình ảnh.
    form = VillaListingForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        # Lưu villa trước để có khóa chính làm liên kết cho ảnh.
        villa = form.save(commit=False)
        villa.save()
        # Tạo bản ghi ảnh cho từng file được tải lên.
        for image in form.cleaned_data["images"]:
            VillaImage.objects.create(villa=villa, image=image)
        messages.success(request, "Đã tạo villa.")
        return redirect("staff-villa-edit", villa_id=villa.pk)
    # Hiển thị form khi mở trang hoặc khi dữ liệu chưa hợp lệ.
    return render(request, "staff/tao_villa.html", {"form": form})


# Danh sách villa
@staff_required
def staff_villas(request):
    """Hiển thị danh sách toàn bộ villa."""
    # Truy vấn tất cả villa để nhân viên xem danh sách.
    villas = Villa.objects.all()
    # Render danh sách villa trên giao diện quản lý.
    return render(request, "staff/danh_sach_villa.html", {"villas": villas})


# Chi tiết villa
@staff_required
def staff_villa_detail(request, villa_id):
    """Hiển thị thông tin và hình ảnh của một villa."""
    # Lấy villa theo ID hoặc trả về 404 nếu không tồn tại.
    villa = get_object_or_404(Villa.objects.prefetch_related("images"), pk=villa_id)
    # Render thông tin chi tiết villa và các hình ảnh đã tải lên.
    return render(request, "staff/chi_tiet_villa.html", {"villa": villa})


# Chỉnh sửa villa
@staff_required
def staff_villa_edit(request, villa_id):
    """Cập nhật thông tin villa, thêm hoặc xóa hình ảnh."""
    # Lấy villa hiện tại để đổ dữ liệu vào form chỉnh sửa.
    villa = get_object_or_404(Villa, pk=villa_id)
    # Gắn dữ liệu POST/file vào form; nếu GET thì hiển thị dữ liệu hiện tại.
    form = VillaListingForm(
        request.POST or None, request.FILES or None, instance=villa
    )
    if request.method == "POST" and form.is_valid():
        # Lưu thông tin cơ bản của villa.
        villa = form.save()
        # Thêm các hình ảnh mới được tải lên.
        for image in form.cleaned_data["images"]:
            VillaImage.objects.create(villa=villa, image=image)
        # Lấy danh sách ID ảnh mà nhân viên đánh dấu để xóa.
        VillaImage.objects.filter(
            villa=villa, pk__in=request.POST.getlist("delete_images")
        ).delete()
        # Thông báo thành công và tải lại trang chỉnh sửa.
        messages.success(request, "Đã cập nhật villa.")
        return redirect("staff-villa-edit", villa_id=villa.pk)
    return render(
        request,
        "staff/sua_villa.html",
        {"form": form, "villa": villa},
    )


# Chỉnh sửa phòng

@staff_required
def staff_room_edit(request, room_type_id):
    """Cập nhật thông tin loại phòng, giá, số lượng và hình ảnh."""
    # Lấy loại phòng cần chỉnh sửa và khởi tạo form với dữ liệu hiện tại.
    room_type = get_object_or_404(RoomType, pk=room_type_id)
    form = RoomListingEditForm(
        request.POST or None, request.FILES or None, instance=room_type
    )
    if request.method == "POST" and form.is_valid():
        # Dùng transaction để tránh lưu dở dang nếu một bước cập nhật thất bại.
        with transaction.atomic():
            # Cập nhật thông tin loại phòng.
            room_type = form.save()
            # Lấy giá đang hoạt động hoặc tạo giá mới nếu chưa có.
            price = room_type.prices.filter(is_active=True).first()
            if price is None:
                price = RoomPrice(room_type=room_type, valid_from=timezone.localdate())
            price.price = form.cleaned_data["price"] * 1000
            price.unit = form.cleaned_data["price_unit"]
            price.save()
            # Lấy danh sách phòng hiện có để cập nhật hoặc tạo thêm phòng.
            rooms = list(room_type.rooms.order_by("number"))
            prefix = form.cleaned_data["room_prefix"]
            quantity = form.cleaned_data["quantity"]
            for index in range(quantity):
                # Tái sử dụng phòng cũ theo thứ tự, chỉ tạo mới khi thiếu phòng.
                number = f"{prefix}-{index + 1:02d}"
                if index < len(rooms):
                    rooms[index].number = number
                    rooms[index].floor = form.cleaned_data["floor"]
                    rooms[index].save(update_fields=("number", "floor", "updated_at"))
                else:
                    Room.objects.create(
                        number=number,
                        room_type=room_type,
                        floor=form.cleaned_data["floor"],
                    )
            # Xóa các phòng dư nếu chúng không còn booking đang hoạt động.
            for extra_room in rooms[quantity:]:
                if not extra_room.bookings.filter(
                    status__in=("PENDING", "CONFIRMED")
                ).exists():
                    extra_room.delete()
            # Lưu ảnh mới và xóa các ảnh được chọn trên form.
            for image in form.cleaned_data["images"]:
                RoomImage.objects.create(room_type=room_type, image=image)
            delete_ids = request.POST.getlist("delete_images")
            RoomImage.objects.filter(room_type=room_type, pk__in=delete_ids).delete()
        # Thông báo cập nhật thành công và quay lại trang chỉnh sửa.
        messages.success(request, "Đã cập nhật thông tin phòng.")
        return redirect("staff-room-edit", room_type_id=room_type.pk)
    # Nếu chưa gửi form hoặc form lỗi, hiển thị lại giao diện chỉnh sửa.
    return render(
        request, "staff/sua_loai_phong.html", {"form": form, "room_type": room_type}
    )


# Chi tiết & duyệt booking
