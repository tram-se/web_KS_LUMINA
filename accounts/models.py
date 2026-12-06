import uuid

from django.contrib.auth.models import AbstractUser, UserManager
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models


# ============================================================
# QUẢN LÝ TÀI KHOẢN
# ============================================================

class LuminaUserManager(UserManager):

    def create_superuser(
        self,
        username,
        email=None,
        password=None,
        **extra_fields
    ):

        extra_fields.setdefault(
            "role",
            User.Role.ADMIN
        )

        extra_fields.setdefault(
            "full_name",
            username
        )

        return super().create_superuser(
            username,
            email,
            password,
            **extra_fields
        )


# ============================================================
# MODEL USER - ADMIN / STAFF / CUSTOMER
# ============================================================

class User(AbstractUser):

    class Role(models.TextChoices):

        CUSTOMER = "CUSTOMER", "Customer"
        STAFF = "STAFF", "Staff"
        ADMIN = "ADMIN", "Admin"

    # --------------------------------------------------------
    # THÔNG TIN CÁ NHÂN
    # --------------------------------------------------------

    full_name = models.CharField(
        "Họ và tên",
        max_length=150
    )

    email = models.EmailField(
        "Email",
        unique=True
    )

    phone_number = models.CharField(
        "Số điện thoại",
        max_length=10,
        blank=False,
        validators=[
            RegexValidator(
                regex=r"^0[0-9]{9}$",
                message=(
                    "Số điện thoại phải bắt đầu bằng số 0 "
                    "và có đúng 10 chữ số."
                )
            )
        ]
    )

    role = models.CharField(
        max_length=20,
        choices=Role.choices,
        default=Role.CUSTOMER
    )

    # --------------------------------------------------------
    # TRẠNG THÁI TÀI KHOẢN
    # --------------------------------------------------------

    is_active = models.BooleanField(
        default=True
    )

    # --------------------------------------------------------
    # XÁC NHẬN EMAIL STAFF
    # --------------------------------------------------------

    email_verified = models.BooleanField(
        "Đã xác nhận email",
        default=False
    )

    email_verified_at = models.DateTimeField(
        "Ngày giờ xác nhận email",
        null=True,
        blank=True
    )

    invitation_sent_at = models.DateTimeField(
        "Ngày giờ gửi email mời",
        null=True,
        blank=True
    )

    # --------------------------------------------------------
    # NGÀY TẠO TÀI KHOẢN
    # --------------------------------------------------------

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    objects = LuminaUserManager()

    # --------------------------------------------------------
    # PHÂN QUYỀN
    # --------------------------------------------------------

    def save(self, *args, **kwargs):

        # Chỉ tài khoản Admin được vào Django Admin.
        # Staff sử dụng khu vực /staff/ riêng.
        self.is_staff = (
            self.role == self.Role.ADMIN
        )

        # Không cấp quyền Superuser cho Staff/Customer
        if self.role != self.Role.ADMIN:
            self.is_superuser = False

        # Đảm bảo cập nhật quyền khi lưu từng trường
        if kwargs.get("update_fields") is not None:

            kwargs["update_fields"] = set(
                kwargs["update_fields"]
            ) | {
                "is_staff",
                "is_superuser",
            }

        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.full_name} ({self.username})"


# ============================================================
# MODEL BOOKING
# ============================================================

class Booking(models.Model):

    class Status(models.TextChoices):

        PENDING = "PENDING", "Chờ xác nhận"
        CONFIRMED = "CONFIRMED", "Đã xác nhận"
        CHECKED_IN = "CHECKED_IN", "Đã check-in"
        CHECKED_OUT = "CHECKED_OUT", "Đã check-out"
        CANCELLED = "CANCELLED", "Đã hủy"

    class PaymentStatus(models.TextChoices):

        UNPAID = "UNPAID", "Chưa thanh toán"
        PENDING = "PENDING", "Chờ xác nhận thanh toán"
        PAID = "PAID", "Đã thanh toán"
        REJECTED = "REJECTED", "Thanh toán bị từ chối"

    class RefundStatus(models.TextChoices):
        NONE = "NONE", "Không được hoàn tiền"
        PENDING = "PENDING", "Chờ hoàn tiền"
        REFUNDED = "REFUNDED", "Đã hoàn tiền"

    # --------------------------------------------------------
    # KHÁCH HÀNG
    # --------------------------------------------------------

    customer = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="bookings"
    )

    guest_full_name = models.CharField(
        "Họ và tên khách",
        max_length=150,
        blank=True
    )

    guest_phone = models.CharField(
        "Số điện thoại khách",
        max_length=20,
        blank=True
    )

    guest_id_number = models.CharField(
        "CCCD/CMND",
        max_length=20,
        blank=True
    )

    # --------------------------------------------------------
    # ẢNH CCCD KHÁCH ĐẠI DIỆN
    # --------------------------------------------------------

    id_card_front_image = models.ImageField(
        "Ảnh CCCD mặt trước",
        upload_to="booking-id-cards/",
        blank=True,
        null=True
    )

    id_card_back_image = models.ImageField(
        "Ảnh CCCD mặt sau",
        upload_to="booking-id-cards/",
        blank=True,
        null=True
    )

    # --------------------------------------------------------
    # THÔNG TIN PHÒNG
    # --------------------------------------------------------

    room = models.ForeignKey(
        "admin_panel.Room",
        on_delete=models.PROTECT,
        related_name="bookings",
        null=True,
        blank=True,
        verbose_name="Phòng"
    )

    booking_code = models.CharField(
        max_length=20,
        unique=True
    )

    room_type = models.CharField(
        max_length=100
    )

    check_in = models.DateField()

    check_in_time = models.TimeField(
        default="14:00"
    )

    actual_check_in_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Thời điểm check-in thực tế",
    )

    check_out = models.DateField()

    check_out_time = models.TimeField(
        default="12:00"
    )

    actual_check_out_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Thời điểm check-out thực tế",
    )

    guest_count = models.PositiveSmallIntegerField(
        default=1
    )

    room_quantity = models.PositiveSmallIntegerField(
        "Số lượng phòng",
        default=1
    )

    total_price = models.DecimalField(
        max_digits=12,
        decimal_places=0,
        default=0
    )

    # --------------------------------------------------------
    # THANH TOÁN
    # --------------------------------------------------------

    payment_status = models.CharField(
        "Trạng thái thanh toán",
        max_length=20,
        choices=PaymentStatus.choices,
        default=PaymentStatus.UNPAID
    )

    payment_reference = models.CharField(
        "Mã giao dịch",
        max_length=100,
        blank=True
    )

    payment_proof = models.ImageField(
        "Ảnh biên lai thanh toán",
        upload_to="payment-proofs/",
        blank=True,
        null=True
    )

    paid_at = models.DateTimeField(
        "Thời điểm thanh toán",
        null=True,
        blank=True
    )

    paid_amount = models.DecimalField(
        "Số tiền đã thanh toán thực tế",
        max_digits=12,
        decimal_places=0,
        default=0,
    )

    # --------------------------------------------------------
    # TRẠNG THÁI BOOKING
    # --------------------------------------------------------

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING
    )

    is_walk_in = models.BooleanField(
        "Đặt trực tiếp tại quầy",
        default=False,
    )

    notes = models.TextField(
        blank=True
    )

    cancelled_at = models.DateTimeField("Thời điểm hủy", null=True, blank=True)
    cancellation_reason = models.TextField("Lý do hủy", blank=True)
    cancelled_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cancelled_bookings",
        verbose_name="Người thực hiện hủy",
    )
    refund_rate = models.DecimalField(
        "Tỷ lệ hoàn tiền (%)", max_digits=5, decimal_places=2, default=0
    )
    refund_amount = models.DecimalField(
        "Số tiền cần hoàn", max_digits=12, decimal_places=0, default=0
    )
    refund_qr_image = models.ImageField(
        "Mã QR nhận tiền hoàn",
        upload_to="refund-qr/",
        blank=True,
        null=True,
    )
    refund_status = models.CharField(
        "Trạng thái hoàn tiền",
        max_length=20,
        choices=RefundStatus.choices,
        default=RefundStatus.NONE,
    )
    refunded_at = models.DateTimeField("Thời điểm hoàn tiền", null=True, blank=True)
    refunded_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="refunded_bookings",
        verbose_name="Nhân viên xác nhận hoàn",
    )
    refund_proof = models.ImageField(
        "Ảnh chứng từ hoàn tiền",
        upload_to="refund-proofs/",
        blank=True,
        null=True,
    )

    # Mã QR nhận phòng
    qr_token = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    updated_at = models.DateTimeField(
        auto_now=True
    )

    class Meta:
        ordering = ("-created_at",)

    def __str__(self):
        return self.booking_code


# ============================================================
# MODEL KHÁCH PHÁT SINH / KHÁCH ĐI CÙNG
# ============================================================

class BookingGuest(models.Model):

    booking = models.ForeignKey(
        Booking,
        on_delete=models.CASCADE,
        related_name="guests",
        verbose_name="Đặt phòng"
    )

    guest_number = models.PositiveSmallIntegerField(
        "Khách thứ"
    )

    full_name = models.CharField(
        "Họ và tên",
        max_length=150
    )

    phone = models.CharField(
        "Số điện thoại",
        max_length=20
    )

    id_number = models.CharField(
        "Số CCCD/CMND",
        max_length=20
    )

    id_card_front = models.ImageField(
        "Ảnh CCCD mặt trước",
        upload_to="booking-id-cards/guests/",
        blank=True,
        null=True
    )

    id_card_back = models.ImageField(
        "Ảnh CCCD mặt sau",
        upload_to="booking-id-cards/guests/",
        blank=True,
        null=True
    )

    class Meta:

        ordering = ["guest_number"]

        constraints = [
            models.UniqueConstraint(
                fields=["booking", "guest_number"],
                name="unique_booking_guest_number"
            )
        ]

    def __str__(self):
        return f"Khách {self.guest_number}: {self.full_name}"


# ============================================================
# MODEL GÁN PHÒNG CHO BOOKING
# ============================================================

class BookingRoom(models.Model):

    booking = models.ForeignKey(
        Booking,
        on_delete=models.CASCADE,
        related_name="room_assignments"
    )

    room = models.ForeignKey(
        "admin_panel.Room",
        on_delete=models.PROTECT,
        related_name="booking_assignments"
    )

    class Meta:

        constraints = [
            models.UniqueConstraint(
                fields=("booking", "room"),
                name="unique_booking_room"
            )
        ]


class RoomReview(models.Model):
    booking = models.ForeignKey(
        Booking,
        on_delete=models.CASCADE,
        related_name="room_reviews",
        verbose_name="Đơn đặt phòng",
    )
    customer = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="room_reviews",
        verbose_name="Khách hàng",
    )
    room_type = models.ForeignKey(
        "admin_panel.RoomType",
        on_delete=models.PROTECT,
        related_name="reviews",
        verbose_name="Loại phòng",
    )
    room = models.ForeignKey(
        "admin_panel.Room",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="reviews",
        verbose_name="Phòng thực tế",
    )
    rating = models.PositiveSmallIntegerField(
        "Số sao",
        validators=[
            MinValueValidator(1),
            MaxValueValidator(5),
        ],
    )
    comment = models.TextField("Bình luận", max_length=2000)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=("booking", "room_type"),
                name="unique_room_review_per_booking_type",
            )
        ]
        verbose_name = "Đánh giá phòng"
        verbose_name_plural = "Đánh giá phòng"

    def __str__(self):
        return f"{self.room_type.name} - {self.rating}/5 - {self.customer}"


class VillaBooking(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Chờ xác nhận"
        CONFIRMED = "CONFIRMED", "Đã xác nhận"
        CHECKED_IN = "CHECKED_IN", "Đã check-in"
        CHECKED_OUT = "CHECKED_OUT", "Đã check-out"
        CANCELLED = "CANCELLED", "Đã hủy"

    class PaymentStatus(models.TextChoices):
        UNPAID = "UNPAID", "Chưa thanh toán"
        PENDING = "PENDING", "Chờ xác nhận"
        PAID = "PAID", "Đã thanh toán"
        REJECTED = "REJECTED", "Từ chối"

    customer = models.ForeignKey(User, on_delete=models.PROTECT, related_name="villa_bookings")
    villa = models.ForeignKey("admin_panel.Villa", on_delete=models.PROTECT, related_name="bookings")
    booking_code = models.CharField(max_length=20, unique=True)
    qr_token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    check_in = models.DateField()
    check_in_time = models.TimeField(default="14:00")
    check_out = models.DateField()
    check_out_time = models.TimeField(default="12:00")
    guest_count = models.PositiveSmallIntegerField()
    double_room_count = models.PositiveSmallIntegerField(default=0)
    single_room_count = models.PositiveSmallIntegerField(default=0)
    total_price = models.DecimalField(max_digits=12, decimal_places=0)
    payment_status = models.CharField(max_length=20, choices=PaymentStatus.choices, default=PaymentStatus.UNPAID)
    paid_at = models.DateTimeField(null=True, blank=True)
    payment_reference = models.CharField(max_length=100, blank=True)
    payment_proof = models.ImageField(upload_to="villa-payment-proofs/", blank=True, null=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self):
        return self.booking_code


class VillaReview(models.Model):
    booking = models.OneToOneField(VillaBooking, on_delete=models.CASCADE, related_name="review")
    customer = models.ForeignKey(User, on_delete=models.CASCADE, related_name="villa_reviews")
    villa = models.ForeignKey("admin_panel.Villa", on_delete=models.PROTECT, related_name="reviews")
    rating = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])
    comment = models.TextField(max_length=2000)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)


# ============================================================
# MODEL THÔNG BÁO
# ============================================================

class Notification(models.Model):

    recipient = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="notifications"
    )

    booking = models.ForeignKey(
        Booking,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="notifications"
    )

    title = models.CharField(
        max_length=150
    )

    message = models.TextField()

    is_read = models.BooleanField(
        default=False
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    class Meta:
        ordering = ("-created_at",)

    def __str__(self):
        return self.title


# ============================================================
# MODEL YÊU CẦU CHECK-IN QR
# ============================================================

class CheckInRequest(models.Model):

    class Status(models.TextChoices):

        PENDING = "PENDING", "Chờ staff xác nhận"
        APPROVED = "APPROVED", "Đã xác nhận check-in"
        REJECTED = "REJECTED", "Đã từ chối"

    booking = models.OneToOneField(
        Booking,
        on_delete=models.CASCADE,
        related_name="check_in_request"
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING
    )

    requested_at = models.DateTimeField(
        auto_now_add=True
    )

    reviewed_at = models.DateTimeField(
        null=True,
        blank=True
    )

    staff_note = models.TextField(
        blank=True
    )

    class Meta:
        ordering = ("-requested_at",)


# ============================================================
# MODEL YÊU CẦU TƯ VẤN
# ============================================================

class ConsultationRequest(models.Model):

    class Status(models.TextChoices):

        NEW = "NEW", "Mới"
        CONTACTED = "CONTACTED", "Đã liên hệ"
        CLOSED = "CLOSED", "Đã hoàn tất"

    full_name = models.CharField(
        max_length=150
    )

    phone_number = models.CharField(
        max_length=20
    )

    preferred_room = models.CharField(
        max_length=100,
        blank=True
    )

    message = models.TextField(
        blank=True
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.NEW
    )

    staff_note = models.TextField(
        blank=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    updated_at = models.DateTimeField(
        auto_now=True
    )

    class Meta:
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.full_name} - {self.phone_number}"


# ============================================================
# MODEL PHÒNG CHAT
# ============================================================

class ChatRoom(models.Model):

    class Mode(models.TextChoices):

        BOT = "BOT", "Chatbot tự động"
        STAFF = "STAFF", "Nhân viên hỗ trợ"

    customer = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="customer_rooms"
    )

    staff = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staff_rooms"
    )

    session_key = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        db_index=True
    )

    customer_name = models.CharField(
        max_length=255,
        default="Khách vãng lai",
        blank=True
    )

    customer_phone = models.CharField(
        max_length=50,
        default="Chưa có",
        blank=True
    )

    booking = models.OneToOneField(
        Booking,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="support_chat",
        verbose_name="Đơn đặt phòng",
    )

    mode = models.CharField(
        max_length=20,
        choices=Mode.choices,
        default=Mode.BOT
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        null=True,
        blank=True
    )

    updated_at = models.DateTimeField(
        auto_now=True,
        null=True,
        blank=True
    )

    # --------------------------------------------------------
    # TÊN HIỂN THỊ KHÁCH HÀNG
    # --------------------------------------------------------

    @property
    def display_name(self):

        if self.booking_id:
            return self.conversation_title

        if self.customer:

            full_name = self.customer.get_full_name()

            if full_name and full_name.strip():
                return full_name

            return self.customer.username

        return self.customer_name or "Khách vãng lai"

    @property
    def conversation_title(self):
        if not self.booking_id:
            return self.customer_name or "Lumina Support"
        assigned_numbers = list(
            self.booking.room_assignments.order_by("room__number").values_list(
                "room__number", flat=True
            )
        )
        if not assigned_numbers and self.booking.room_id:
            assigned_numbers = [self.booking.room.number]
        if assigned_numbers:
            return f"Hỗ trợ phòng {', '.join(assigned_numbers)}"
        return f"Hỗ trợ đơn đặt phòng {self.booking.booking_code}"

    # --------------------------------------------------------
    # SỐ ĐIỆN THOẠI HIỂN THỊ
    # --------------------------------------------------------

    @property
    def display_phone(self):

        if self.customer:

            if (
                hasattr(self.customer, "phone_number")
                and self.customer.phone_number
            ):
                return self.customer.phone_number

            elif (
                hasattr(self.customer, "profile")
                and hasattr(
                    self.customer.profile,
                    "phone_number"
                )
            ):
                return self.customer.profile.phone_number

        return self.customer_phone or "Chưa có"


# ============================================================
# MODEL TIN NHẮN CHAT
# ============================================================

class ChatMessage(models.Model):

    room = models.ForeignKey(
        ChatRoom,
        on_delete=models.CASCADE,
        related_name="messages"
    )

    sender = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    is_from_customer = models.BooleanField(
        default=True
    )

    message = models.TextField()

    is_read = models.BooleanField(
        default=False
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    class Meta:
        ordering = ["created_at"]

    def __str__(self):

        if self.sender:

            sender_name = (
                self.sender.get_full_name()
                or self.sender.username
            )

        else:
            sender_name = "Khách lẻ"

        return f"{sender_name}: {self.message[:30]}"


# ============================================================
# MODEL CÂU HỎI CHATBOT
# ============================================================

class ChatbotFAQ(models.Model):

    category = models.CharField(
        "Phân loại",
        max_length=50,
        default="GENERAL"
    )

    keywords = models.CharField(
        "Từ khóa nhận diện",
        max_length=255,
        help_text=(
            "Phân cách bằng dấu phẩy, "
            "ví dụ: deluxe, tiện ích, giá phòng"
        )
    )

    question = models.CharField(
        "Câu hỏi mẫu",
        max_length=255
    )

    answer = models.TextField()

    is_active = models.BooleanField(
        "Đang sử dụng",
        default=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    class Meta:

        ordering = ["category", "id"]

        verbose_name = "Hỏi đáp Chatbot (FAQ)"

        verbose_name_plural = "Hỏi đáp Chatbot (FAQ)"

    def __str__(self):
        return f"[{self.category}] {self.question}"