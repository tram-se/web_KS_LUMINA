from datetime import date

from django import forms
from django.contrib import admin
from django.contrib import messages
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.db import transaction
from django.db.models import Q, Sum
from django.http import HttpRequest
from django.urls import reverse
from django.utils.html import format_html

from admin_panel.models import ActivityLog, Room

from .services import confirm_refund
from .models import (
    Booking,
    ConsultationRequest,
    RoomReview,
    User,
)

from .staff_invitation import send_staff_invitation


# ============================================================
# QUẢN LÝ USER - ADMIN / STAFF / CUSTOMER
# ============================================================

@admin.register(User)
class UserAdmin(BaseUserAdmin):

    # ==================================================
    # DANH SÁCH TÀI KHOẢN
    # ==================================================

    """Lớp UserAdmin, dùng để cấu hình và xử lý nghiệp vụ liên quan."""
    list_display = (
        "username",
        "full_name",
        "email",
        "phone_number",
        "role",
        "email_status",
        "email_verified_at",
        "invitation_sent_at",
        "is_active",
        "created_at",
    )

    list_filter = (
        "role",
        "email_verified",
        "is_active",
        "is_staff",
    )

    search_fields = (
        "username",
        "full_name",
        "email",
        "phone_number",
    )

    ordering = ("-date_joined",)

    # ==================================================
    # THÔNG TIN KHI CHỈNH SỬA USER
    # ==================================================

    fieldsets = BaseUserAdmin.fieldsets + (
        (
            "Thông tin Lumina Hotel",
            {
                "fields": (
                    "full_name",
                    "phone_number",
                    "role",
                    "created_at",
                ),
            },
        ),
        (
            "Xác nhận email nhân viên",
            {
                "fields": (
                    "email_verified",
                    "email_verified_at",
                    "invitation_sent_at",
                ),
            },
        ),
    )

    readonly_fields = (
        "created_at",
        "email_verified",
        "email_verified_at",
        "invitation_sent_at",
    )

    # ==================================================
    # FORM TẠO TÀI KHOẢN
    # ADMIN NHẬP SẴN MẬT KHẨU
    # ==================================================

    add_fieldsets = BaseUserAdmin.add_fieldsets + (
        (
            "Thông tin tài khoản Lumina Hotel",
            {
                "classes": ("wide",),
                "fields": (
                    "full_name",
                    "email",
                    "phone_number",
                    "role",
                ),
            },
        ),
    )

    # ==================================================
    # THAO TÁC TRÊN DANH SÁCH USER
    # ==================================================

    actions = (
        "resend_staff_invitation",
    )

    # ==================================================
    # HIỂN THỊ TRẠNG THÁI XÁC NHẬN EMAIL
    # ==================================================

    @admin.display(
        description="Trạng thái email",
        ordering="email_verified",
    )
    def email_status(self, obj):

        """View email status, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
        if obj.role != User.Role.STAFF:
            return "Không áp dụng"

        if obj.email_verified:

            return format_html(
                '<span style="color:#16803c;font-weight:600">'
                '✓ Đã xác nhận'
                '</span>'
            )

        if obj.invitation_sent_at:

            return format_html(
                '<span style="color:#b7791f;font-weight:600">'
                '● Chờ xác nhận'
                '</span>'
            )

        return format_html(
            '<span style="color:#b91c1c;font-weight:600">'
            'Chưa gửi email'
            '</span>'
        )

    # ==================================================
    # ADMIN TẠO TÀI KHOẢN STAFF
    # ==================================================



    # ==================================================
    # ADMIN TẠO TÀI KHOẢN STAFF VÀ GỬI EMAIL
    # ==================================================

    def save_model(self, request, obj, form, change):

        """View save model, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
        is_new = not change
        is_new_staff = is_new and obj.role == User.Role.STAFF

        initial_password = None

        if is_new_staff:

            # Lấy đúng mật khẩu Admin vừa nhập
            initial_password = form.cleaned_data.get("password1")

            # Staff chưa được đăng nhập trước khi xác nhận
            obj.is_active = False
            obj.email_verified = False
            obj.email_verified_at = None
            obj.invitation_sent_at = None

        # Lưu tài khoản vào cơ sở dữ liệu
        super().save_model(request, obj, form, change)

        # Chỉ gửi email khi tạo tài khoản Staff mới
        if not is_new_staff:
            return

        # Kiểm tra email nhân viên
        if not obj.email:

            self.message_user(
                request,
                "Tài khoản đã được tạo nhưng chưa có email nhân viên.",
                messages.ERROR,
            )

            return

        # Kiểm tra mật khẩu
        if not initial_password:

            self.message_user(
                request,
                (
                    "Tài khoản đã được tạo nhưng không lấy được "
                    "mật khẩu Admin vừa nhập. "
                    "Vì vậy chưa gửi email kích hoạt."
                ),
                messages.ERROR,
            )

            return

        # Gửi email chứa tên đăng nhập, mật khẩu và nút xác nhận
        try:

            send_staff_invitation(
                request,
                obj,
                initial_password=initial_password,
            )

            self.message_user(
                request,
                (
                    f"Đã tạo tài khoản {obj.username} "
                    f"và gửi email kích hoạt đến {obj.email}."
                ),
                messages.SUCCESS,
            )

        except Exception as error:

            self.message_user(
                request,
                (
                    f"Đã tạo tài khoản {obj.username} "
                    f"nhưng gửi email thất bại. "
                    f"Chi tiết lỗi: {type(error).__name__}: {error}"
                ),
                messages.ERROR,
            )
    # ==================================================
    # GỬI LẠI EMAIL XÁC NHẬN
    # ==================================================

    @admin.action(
        description="Gửi lại email xác nhận cho Staff đã chọn"
    )
    def resend_staff_invitation(self, request, queryset):

        """View resend staff invitation, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
        sent = 0
        failures = []

        staff_users = queryset.filter(
            role=User.Role.STAFF,
            email_verified=False,
            is_active=False,
        )

        for user in staff_users:

            try:

                send_staff_invitation(
                    request,
                    user,
                    initial_password=None,
                )

                sent += 1

            except Exception as error:
                failures.append(
                    f"{user.email}: {type(error).__name__}: {str(error)[:180]}"
                )

        if sent:

            self.message_user(
                request,
                f"Đã gửi lại {sent} email xác nhận Staff.",
                messages.SUCCESS,
            )

        if failures:

            self.message_user(
                request,
                "Email chưa gửi được: " + " | ".join(failures[:3]),
                messages.ERROR,
            )

# ============================================================
# QUẢN LÝ BOOKING
# ============================================================

class BookingAdminForm(forms.ModelForm):
    refund_status = forms.ChoiceField(
        choices=Booking.RefundStatus.choices,
        help_text="Admin chỉ chọn “Đã hoàn tiền” sau khi đã chuyển khoản và tải bill.",
    )

    class Meta:
        model = Booking
        fields = "__all__"

    def clean(self):
        cleaned_data = super().clean()
        refund_status = cleaned_data.get("refund_status")
        proof = cleaned_data.get("refund_proof")
        if proof and proof.size > 10 * 1024 * 1024:
            self.add_error("refund_proof", "Bill hoàn tiền không được vượt quá 10MB.")

        if (
            refund_status == Booking.RefundStatus.REFUNDED
            and self.instance.refund_status != Booking.RefundStatus.REFUNDED
        ):
            if (
                cleaned_data.get("status", self.instance.status)
                != Booking.Status.CANCELLED
                or not cleaned_data.get("refund_amount", self.instance.refund_amount)
            ):
                self.add_error(
                    "refund_status",
                    "Chỉ booking đã hủy có khoản hoàn tiền mới được xác nhận.",
                )
            if self.instance.refund_status != Booking.RefundStatus.PENDING:
                self.add_error(
                    "refund_status",
                    "Chỉ yêu cầu đang chờ hoàn tiền mới được xác nhận.",
                )
            if not proof:
                self.add_error(
                    "refund_proof",
                    "Admin cần tải bill chuyển khoản trước khi chọn đã hoàn tiền.",
                )
        elif (
            self.instance.refund_status == Booking.RefundStatus.REFUNDED
            and not proof
        ):
            self.add_error(
                "refund_proof",
                "Không thể xóa bill của khoản hoàn tiền đã xác nhận.",
            )
        return cleaned_data


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):

    """Lớp BookingAdmin, dùng để cấu hình và xử lý nghiệp vụ liên quan."""
    form = BookingAdminForm
    change_list_template = (
        "admin/accounts/booking/danh_sach_thay_doi.html"
    )

    actions = (
        "approve_selected_bookings",
    )

    list_display = (
        "booking_code",
        "guest_name",
        "guest_phone",
        "guest_id_number",
        "room_type",
        "assigned_room",
        "check_in",
        "check_out",
        "status",
        "payment_status",
        "refund_status",
        "refund_amount",
        "cancelled_at",
        "payment_proof_link",
        "refund_qr_link",
        "refund_proof_link",
        "quick_edit",
    )

    list_filter = (
        "status",
        "payment_status",
        "refund_status",
        "room_type",
        "check_in",
    )

    search_fields = (
        "booking_code",
        "guest_full_name",
        "guest_phone",
        "guest_id_number",
        "customer__full_name",
        "customer__phone_number",
        "room_type",
        "room__number",
    )

    autocomplete_fields = (
        "customer",
        "room",
    )

    date_hierarchy = "check_in"

    # ==================================================
    # HỌ TÊN KHÁCH
    # ==================================================

    @admin.display(
        description="Họ tên khách",
        ordering="guest_full_name",
    )
    def guest_name(self, obj):

        """View guest name, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
        return (
            obj.guest_full_name
            or obj.customer.full_name
        )

    # ==================================================
    # SỐ ĐIỆN THOẠI KHÁCH
    # ==================================================

    @admin.display(
        description="SĐT",
        ordering="guest_phone",
    )
    def guest_phone(self, obj):

        """View guest phone, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
        return (
            obj.guest_phone
            or obj.customer.phone_number
            or "-"
        )

    # ==================================================
    # PHÒNG ĐƯỢC GÁN
    # ==================================================

    @admin.display(
        description="Phòng gán",
        ordering="room__number",
    )
    def assigned_room(self, obj):

        """View assigned room, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
        return (
            obj.room.number
            if obj.room
            else "Chưa gán"
        )

    @admin.display(description="Ảnh bill")
    def payment_proof_link(self, obj):
        if not obj.payment_proof:
            return "Chưa có"
        return format_html(
            '<a href="{}" target="_blank" rel="noopener noreferrer">Xem bill</a>',
            obj.payment_proof.url,
        )

    @admin.display(description="QR nhận tiền")
    def refund_qr_link(self, obj):
        if not obj.refund_qr_image:
            return "Chưa có"
        return format_html(
            '<a href="{}" target="_blank" rel="noopener noreferrer">Xem mã QR</a>',
            obj.refund_qr_image.url,
        )

    @admin.display(description="Bill hoàn tiền")
    def refund_proof_link(self, obj):
        if not obj.refund_proof:
            return "Chưa có"
        return format_html(
            '<a href="{}" target="_blank" rel="noopener noreferrer">Xem bill</a>',
            obj.refund_proof.url,
        )

    def save_model(self, request, obj, form, change):
        previous = self.get_object(request, str(obj.pk)) if change else None
        confirming_refund = (
            previous is not None
            and previous.refund_status != Booking.RefundStatus.REFUNDED
            and obj.refund_status == Booking.RefundStatus.REFUNDED
        )
        if confirming_refund:
            proof = obj.refund_proof
            obj.refund_status = previous.refund_status
            super().save_model(request, obj, form, change)
            confirm_refund(obj.pk, request.user, proof)
            obj.refresh_from_db()
            return
        super().save_model(request, obj, form, change)

    # ==================================================
    # NÚT MỞ ĐƠN
    # ==================================================

    @admin.display(
        description="Thao tác"
    )
    def quick_edit(self, obj):

        """View quick edit, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
        url = reverse(
            "admin:accounts_booking_change",
            args=(obj.pk,),
        )

        return format_html(
            '<a class="button" href="{}">Mở đơn</a>',
            url
        )

    # ==================================================
    # LẤY THÁNG BÁO CÁO
    # ==================================================

    def _selected_month(self, request):

        """Hàm hỗ trợ selected month, phục vụ xử lý nội bộ cho module."""
        today = date.today()

        try:

            year = int(
                request.GET.get("year", today.year)
            )

            month = int(
                request.GET.get("month", today.month)
            )

            return date(
                year,
                month,
                1
            )

        except (TypeError, ValueError):

            return date(
                today.year,
                today.month,
                1
            )

    # ==================================================
    # LỌC BOOKING THEO THÁNG
    # ==================================================

    def get_queryset(self, request):

        """View get queryset, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
        queryset = (
            super()
            .get_queryset(request)
            .select_related(
                "customer",
                "room"
            )
        )

        month_start = self._selected_month(request)

        month_end = date(
            month_start.year + (month_start.month == 12),
            1 if month_start.month == 12 else month_start.month + 1,
            1,
        )

        if (
            request.GET.get("month")
            or request.GET.get("year")
        ):

            queryset = queryset.filter(
                check_in__gte=month_start,
                check_in__lt=month_end,
            )

        return queryset

    # ==================================================
    # THỐNG KÊ BOOKING TRÊN ADMIN
    # ==================================================

    def changelist_view(
        self,
        request,
        extra_context=None
    ):

        """View changelist view, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
        month_start = self._selected_month(request)

        month_end = date(
            month_start.year + (month_start.month == 12),
            1 if month_start.month == 12 else month_start.month + 1,
            1,
        )

        month_bookings = Booking.objects.filter(
            check_in__gte=month_start,
            check_in__lt=month_end,
        )

        context = {
            "report_month": month_start,

            "report_total": month_bookings.count(),

            "report_revenue": (
                month_bookings.exclude(
                    status=Booking.Status.CANCELLED
                ).aggregate(
                    total=Sum("total_price")
                )["total"]
                or 0
            ),

            "report_pending": month_bookings.filter(
                status=Booking.Status.PENDING
            ).count(),

            "report_confirmed": month_bookings.filter(
                status=Booking.Status.CONFIRMED
            ).count(),

            "report_cancelled": month_bookings.filter(
                status=Booking.Status.CANCELLED
            ).count(),

            "report_month_end": month_end,
        }

        if extra_context:
            context.update(extra_context)

        return super().changelist_view(
            request,
            extra_context=context,
        )

    # ==================================================
    # DUYỆT ĐƠN HÀNG LOẠT
    # ==================================================

    @admin.action(
        description="Duyệt các đơn đã chọn"
    )
    def approve_selected_bookings(
        self,
        request: HttpRequest,
        queryset
    ):

        """View approve selected bookings, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
        approved = 0
        skipped = 0

        with transaction.atomic():

            booking_ids = queryset.filter(
                status=Booking.Status.PENDING
            ).values_list(
                "pk",
                flat=True
            )

            for booking_id in booking_ids:

                booking = (
                    Booking.objects.select_for_update()
                    .get(pk=booking_id)
                )

                room = (
                    Room.objects.select_for_update()
                    .filter(
                        room_type__name=booking.room_type,
                        status=Room.Status.AVAILABLE,
                    )
                    .exclude(
                        bookings__status__in=(
                            Booking.Status.PENDING,
                            Booking.Status.CONFIRMED,
                        ),
                        bookings__check_in__lt=booking.check_out,
                        bookings__check_out__gt=booking.check_in,
                    )
                    .distinct()
                    .first()
                )

                if room is None:

                    skipped += 1
                    continue

                booking.status = Booking.Status.CONFIRMED
                booking.room = room

                booking.save(
                    update_fields=(
                        "status",
                        "room",
                        "updated_at"
                    )
                )

                ActivityLog.objects.create(
                    action=(
                        f"Admin duyệt đơn "
                        f"{booking.booking_code}, "
                        f"gán phòng {room.number}"
                    ),
                    actor=request.user,
                    level=ActivityLog.Level.SUCCESS,
                )

                approved += 1

        # ==================================================
        # THÔNG BÁO KẾT QUẢ DUYỆT
        # ==================================================

        if approved:

            self.message_user(
                request,
                (
                    f"Đã duyệt {approved} đơn "
                    "và gán phòng thành công."
                ),
                messages.SUCCESS,
            )

        if skipped:

            self.message_user(
                request,
                (
                    f"Có {skipped} đơn chưa duyệt "
                    "vì không còn phòng phù hợp."
                ),
                messages.WARNING,
            )


# ============================================================
# QUẢN LÝ YÊU CẦU TƯ VẤN
# ============================================================

@admin.register(RoomReview)
class RoomReviewAdmin(admin.ModelAdmin):
    """Lớp RoomReviewAdmin, dùng để cấu hình và xử lý nghiệp vụ liên quan."""
    list_display = ("room_type", "customer", "booking", "rating", "updated_at")
    list_filter = ("rating", "room_type")
    search_fields = (
        "customer__full_name",
        "customer__email",
        "booking__booking_code",
        "comment",
    )
    readonly_fields = ("created_at", "updated_at")


@admin.register(ConsultationRequest)
class ConsultationRequestAdmin(admin.ModelAdmin):

    """Lớp ConsultationRequestAdmin, dùng để cấu hình và xử lý nghiệp vụ liên quan."""
    list_display = (
        "full_name",
        "phone_number",
        "preferred_room",
        "status",
        "created_at",
    )

    list_filter = (
        "status",
    )

    search_fields = (
        "full_name",
        "phone_number",
    )