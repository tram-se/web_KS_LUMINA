from datetime import date

from django import forms
from django.contrib import admin
from django.contrib import messages
from PIL import Image, UnidentifiedImageError
from django.utils.html import format_html, format_html_join

from accounts.models import Booking

from .models import (
    ActivityLog,
    Amenity,
    Room,
    RoomImage,
    RoomPrice,
    RoomType,
    Service,
    Villa,
    VillaImage,
    compress_image,
)


class MultipleFileInput(forms.ClearableFileInput):
    """Lớp MultipleFileInput, dùng để cấu hình và xử lý nghiệp vụ liên quan."""
    allow_multiple_selected = True


class MultipleImageField(forms.FileField):
    """Lớp MultipleImageField, dùng để cấu hình và xử lý nghiệp vụ liên quan."""
    def clean(self, data, initial=None):
        """View clean, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
        if not data:
            return []
        if not isinstance(data, (list, tuple)):
            data = [data]
        cleaned = []
        for image in data:
            image = super().clean(image, initial)
            try:
                image.seek(0)
                with Image.open(image) as opened:
                    opened.verify()
                image.seek(0)
            except (UnidentifiedImageError, OSError):
                raise forms.ValidationError("Tệp được chọn không phải là ảnh hợp lệ.")
            cleaned.append(image)
        return cleaned


class RoomTypeAdminForm(forms.ModelForm):
    """Lớp RoomTypeAdminForm, dùng để cấu hình và xử lý nghiệp vụ liên quan."""
    gallery_images = MultipleImageField(
        label="Ảnh gallery",
        required=False,
        widget=MultipleFileInput(attrs={"multiple": True, "accept": "image/*"}),
    )

    class Meta:
        """Lớp Meta, dùng để cấu hình và xử lý nghiệp vụ liên quan."""
        model = RoomType
        fields = "__all__"

    def clean_gallery_images(self):
        """View clean gallery images, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
        images = self.cleaned_data.get("gallery_images", [])
        for image in images:
            if image.size > 20 * 1024 * 1024:
                raise forms.ValidationError("Mỗi ảnh không được vượt quá 20MB.")
        return images

    class Media:
        """Lớp Media, dùng để cấu hình và xử lý nghiệp vụ liên quan."""
        js = ("admin/room_gallery_preview.js",)


@admin.register(RoomType)
class RoomTypeAdmin(admin.ModelAdmin):
    """Lớp RoomTypeAdmin, dùng để cấu hình và xử lý nghiệp vụ liên quan."""
    form = RoomTypeAdminForm
    actions = ("approve_selected_room_types",)
    list_display = (
        "name",
        "code",
        "listing_status",
        "max_guests",
        "is_active",
        "is_under_maintenance",
    )
    list_filter = ("listing_status", "is_active", "is_under_maintenance")
    search_fields = ("name", "code")
    filter_horizontal = ("amenities",)

    def save_model(self, request, obj, form, change):
        # Lưu loại phòng trước để trạng thái bảo trì có hiệu lực trong CSDL.
        """View save model, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
        if obj.image_url:
            obj.image_url = compress_image(obj.image_url)
        super().save_model(request, obj, form, change)
        if obj.is_under_maintenance:
            # Bảo trì cả hạng phòng: mọi phòng con chuyển sang MAINTENANCE.
            obj.rooms.exclude(status=Room.Status.MAINTENANCE).update(
                status=Room.Status.MAINTENANCE
            )
        else:
            # Tắt bảo trì chỉ mở lại các phòng đang ở trạng thái MAINTENANCE.
            obj.rooms.filter(status=Room.Status.MAINTENANCE).update(
                status=Room.Status.AVAILABLE
            )
        for image in form.cleaned_data.get("gallery_images", []):
            RoomImage.objects.create(room_type=obj, image=image)

    @admin.action(description="Duyệt tất cả loại phòng đã chọn")
    def approve_selected_room_types(self, request, queryset):
        """View approve selected room types, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
        pending = queryset.filter(listing_status=RoomType.ListingStatus.PENDING)
        approved_count = pending.update(
            listing_status=RoomType.ListingStatus.PUBLISHED,
            is_active=True,
        )
        if approved_count:
            self.message_user(
                request,
                f"Đã duyệt {approved_count} loại phòng đã chọn.",
                messages.SUCCESS,
            )
        else:
            self.message_user(
                request,
                "Không có loại phòng đang chờ duyệt trong lựa chọn.",
                messages.WARNING,
            )


@admin.register(Room)
class RoomAdmin(admin.ModelAdmin):
    """Lớp RoomAdmin, dùng để cấu hình và xử lý nghiệp vụ liên quan."""
    list_display = (
        "number",
        "room_type",
        "floor",
        "availability_today",
        "booking_periods",
        "status",
        "updated_at",
    )
    list_filter = ("status", "room_type")
    search_fields = ("number", "room_type__name")
    autocomplete_fields = ("room_type",)

    def get_queryset(self, request):
        # Đồng bộ trạng thái phòng hôm nay dựa trên booking đang hiệu lực.
        """View get queryset, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
        today = date.today()
        active_bookings = Booking.objects.filter(
            room__isnull=False,
            check_in__lte=today,
            check_out__gt=today,
        ).exclude(status=Booking.Status.CANCELLED)
        occupied_room_ids = set(
            active_bookings.filter(status=Booking.Status.CHECKED_IN).values_list(
                "room_id", flat=True
            )
        )
        booked_room_ids = set(
            active_bookings.exclude(status=Booking.Status.CHECKED_IN).values_list(
                "room_id", flat=True
            )
        )
        if occupied_room_ids:
            Room.objects.filter(
                pk__in=occupied_room_ids,
                status__in=(Room.Status.AVAILABLE, Room.Status.BOOKED),
            ).update(status=Room.Status.OCCUPIED)
        if booked_room_ids:
            Room.objects.filter(
                pk__in=booked_room_ids,
                status=Room.Status.AVAILABLE,
            ).update(status=Room.Status.BOOKED)
        Room.objects.filter(
            status__in=(Room.Status.BOOKED, Room.Status.OCCUPIED)
        ).exclude(pk__in=occupied_room_ids | booked_room_ids).update(
            status=Room.Status.AVAILABLE
        )
        return super().get_queryset(request)

    def _today_booking(self, obj):
        """Hàm hỗ trợ today booking, phục vụ xử lý nội bộ cho module."""
        return (
            obj.bookings.filter(
                check_in__lte=date.today(),
                check_out__gt=date.today(),
            )
            .exclude(status="CANCELLED")
            .order_by("check_in")
            .first()
        )

    @admin.display(description="Trạng thái hôm nay")
    def availability_today(self, obj):
        """View availability today, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
        if obj.status == Room.Status.MAINTENANCE:
            return format_html(
                '<span style="color:#a66b00;font-weight:700">● Đang sửa</span>'
            )
        if self._today_booking(obj) or obj.status in (
            Room.Status.BOOKED,
            Room.Status.OCCUPIED,
        ):
            return format_html(
                '<span style="color:#c43d32;font-weight:700">● Đã đặt</span>'
            )
        return format_html('<span style="color:#2378b5;font-weight:700">● Trống</span>')

    @admin.display(description="Booking / thời gian đặt")
    def booking_periods(self, obj):
        """View booking periods, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
        bookings = obj.bookings.exclude(status="CANCELLED").order_by("check_in")[:3]
        if not bookings:
            return "-"
        return format_html_join(
            "<br>",
            "{}: {} - {}",
            (
                (
                    booking.booking_code,
                    booking.check_in.strftime("%d/%m/%Y"),
                    booking.check_out.strftime("%d/%m/%Y"),
                )
                for booking in bookings
            ),
        )


@admin.register(RoomImage)
class RoomImageAdmin(admin.ModelAdmin):
    """Lớp RoomImageAdmin, dùng để cấu hình và xử lý nghiệp vụ liên quan."""
    list_display = ("room_type", "image", "uploaded_at")
    list_filter = ("room_type",)
    autocomplete_fields = ("room_type",)


@admin.register(RoomPrice)
class RoomPriceAdmin(admin.ModelAdmin):
    """Lớp RoomPriceAdmin, dùng để cấu hình và xử lý nghiệp vụ liên quan."""
    list_display = ("room_type", "price", "unit", "valid_from", "valid_to", "is_active")
    list_filter = ("unit", "is_active", "room_type")
    autocomplete_fields = ("room_type",)


@admin.register(Amenity)
class AmenityAdmin(admin.ModelAdmin):
    """Lớp AmenityAdmin, dùng để cấu hình và xử lý nghiệp vụ liên quan."""
    list_display = ("name", "description", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name",)


@admin.register(Service)
class ServiceAdmin(admin.ModelAdmin):
    """Lớp ServiceAdmin, dùng để cấu hình và xử lý nghiệp vụ liên quan."""
    list_display = ("name", "price", "unit", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name",)


class VillaAdminForm(forms.ModelForm):
    """Lớp VillaAdminForm, dùng để cấu hình và xử lý nghiệp vụ liên quan."""
    gallery_images = MultipleImageField(
        label="Ảnh gallery",
        required=False,
        widget=MultipleFileInput(attrs={"multiple": True, "accept": "image/*"}),
    )

    class Meta:
        """Lớp Meta, dùng để cấu hình và xử lý nghiệp vụ liên quan."""
        model = Villa
        fields = "__all__"

    def clean_gallery_images(self):
        """View clean gallery images, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
        images = self.cleaned_data.get("gallery_images", [])
        for image in images:
            if image.size > 20 * 1024 * 1024:
                raise forms.ValidationError("Mỗi ảnh không được vượt quá 20MB.")
        return images


@admin.register(Villa)
class VillaAdmin(admin.ModelAdmin):
    """Lớp VillaAdmin, dùng để cấu hình và xử lý nghiệp vụ liên quan."""
    form = VillaAdminForm
    list_display = (
        "name",
        "code",
        "room_count",
        "double_room_count",
        "single_room_count",
        "max_guests",
        "is_active",
    )
    list_filter = ("is_active",)
    search_fields = ("name", "code")
    inlines = ()

    def save_model(self, request, obj, form, change):
        """View save model, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
        if obj.image:
            obj.image = compress_image(obj.image)
        super().save_model(request, obj, form, change)
        for image in form.cleaned_data.get("gallery_images", []):
            VillaImage.objects.create(villa=obj, image=image)

    class Media:
        """Lớp Media, dùng để cấu hình và xử lý nghiệp vụ liên quan."""
        js = ("admin/room_gallery_preview.js",)


@admin.register(VillaImage)
class VillaImageAdmin(admin.ModelAdmin):
    """Lớp VillaImageAdmin, dùng để cấu hình và xử lý nghiệp vụ liên quan."""
    list_display = ("villa", "image", "uploaded_at")
    list_filter = ("villa",)
    autocomplete_fields = ("villa",)


@admin.register(ActivityLog)
class ActivityLogAdmin(admin.ModelAdmin):
    """Lớp ActivityLogAdmin, dùng để cấu hình và xử lý nghiệp vụ liên quan."""
    list_display = ("action", "actor", "level", "created_at")
    list_filter = ("level", "created_at")
    search_fields = ("action", "actor__full_name")
    readonly_fields = ("created_at",)
