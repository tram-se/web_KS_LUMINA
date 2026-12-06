from datetime import date
from functools import lru_cache
import re

import cv2
import numpy as np
import zxingcpp
from django import forms
from django.contrib.auth import authenticate
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from PIL import Image, ImageOps, UnidentifiedImageError
from rapidocr import RapidOCR

from admin_panel.models import RoomType, Villa

from .models import RoomReview, User, VillaBooking, VillaReview


class VillaBookingForm(forms.ModelForm):
    class Meta:
        model = VillaBooking
        fields = (
            "check_in", "check_in_time", "check_out", "check_out_time",
            "guest_count", "double_room_count", "single_room_count", "notes",
        )
        widgets = {
            "check_in": forms.DateInput(attrs={"type": "date"}),
            "check_in_time": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
            "check_out": forms.DateInput(attrs={"type": "date"}),
            "check_out_time": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
            "notes": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, villa=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.villa = villa
        if villa:
            self.fields["double_room_count"].widget.attrs["max"] = villa.double_room_count
            self.fields["single_room_count"].widget.attrs["max"] = villa.single_room_count

    def clean(self):
        cleaned = super().clean()
        villa = self.villa
        if not villa:
            return cleaned
        if cleaned.get("check_out") and cleaned.get("check_in") and cleaned["check_out"] <= cleaned["check_in"]:
            self.add_error("check_out", "Ngày trả phòng phải sau ngày nhận phòng.")
        guests = cleaned.get("guest_count") or 0
        capacity = (
            (cleaned.get("double_room_count") or 0) * villa.double_room_max_guests
            + (cleaned.get("single_room_count") or 0) * villa.single_room_max_guests
        )
        if capacity < guests:
            self.add_error("guest_count", f"Số phòng đã chọn chỉ đáp ứng tối đa {capacity} khách.")
        if not cleaned.get("double_room_count") and not cleaned.get("single_room_count"):
            self.add_error(None, "Vui lòng chọn ít nhất một phòng.")
        if (
            (cleaned.get("double_room_count") or 0) > villa.double_room_count
            or (cleaned.get("single_room_count") or 0) > villa.single_room_count
        ):
            self.add_error(None, "Số phòng đã chọn vượt quá cấu hình của Villa.")
        return cleaned


class VillaReviewForm(forms.ModelForm):
    class Meta:
        model = VillaReview
        fields = ("rating", "comment")
        widgets = {
            "rating": forms.RadioSelect(
                choices=[(i, f"{i} sao") for i in range(1, 6)]
            )
        }


class CustomerRegistrationForm(UserCreationForm):
    class Meta:
        model = User
        fields = ("full_name", "email", "phone_number")
        labels = {
            "full_name": "Họ và tên",
            "email": "Email",
            "phone_number": "Số điện thoại",
        }

    def clean_email(self):
        email = self.cleaned_data["email"].lower().strip()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("Email này đã được sử dụng.")
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        email = self.cleaned_data["email"]
        base_username = email.split("@", 1)[0][:140] or "customer"
        username = base_username
        suffix = 1
        while User.objects.filter(username=username).exists():
            suffix += 1
            username = f"{base_username}{suffix}"
        user.username = username
        user.role = User.Role.CUSTOMER
        if commit:
            user.save()
        return user


class CustomerProfileForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ("full_name", "email", "phone_number")
        labels = {
            "full_name": "Họ và tên",
            "email": "Email",
            "phone_number": "Số điện thoại",
        }


class RoomReviewForm(forms.ModelForm):
    class Meta:
        model = RoomReview
        fields = ("rating", "comment")
        labels = {
            "rating": "Đánh giá",
            "comment": "Bình luận",
        }
        widgets = {
            "rating": forms.RadioSelect(
                choices=[(value, f"{value} sao") for value in range(1, 6)]
            ),
            "comment": forms.Textarea(
                attrs={"rows": 4, "placeholder": "Chia sẻ trải nghiệm của bạn..."}
            ),
        }


class CustomerLoginForm(AuthenticationForm):
    username = forms.EmailField(label="Email")

    def clean(self):
        # Kiểm tra ngày tìm kiếm để không nhận ngày quá khứ hoặc trả trước nhận.
        cleaned_data = super(AuthenticationForm, self).clean()
        email = cleaned_data.get("username")
        password = cleaned_data.get("password")
        if email and password:
            account = User.objects.filter(email__iexact=email).first()
            self.user_cache = authenticate(
                self.request,
                username=account.username if account else email,
                password=password,
            )
            if self.user_cache is None:
                raise forms.ValidationError(
                    "Email hoặc mật khẩu không chính xác.",
                    code="invalid_login",
                )
            self.confirm_login_allowed(self.user_cache)
        return cleaned_data


class RoomSearchForm(forms.Form):
    # Bộ lọc tìm phòng trên trang Customer; dữ liệu được gửi qua query string.
    check_in = forms.DateField(
        label="Ngày nhận phòng",
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    check_out = forms.DateField(
        label="Ngày trả phòng",
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    room_quantity = forms.IntegerField(
        label="Số lượng phòng",
        required=False,
        initial=1,
        min_value=1,
        max_value=20,
        widget=forms.NumberInput(attrs={"min": 1, "max": 20}),
    )
    room_type = forms.ModelChoiceField(
        label="Loại phòng",
        required=False,
        queryset=RoomType.objects.filter(is_active=True),
        empty_label="Tất cả loại phòng",
    )
    guests = forms.IntegerField(label="Số khách", required=False, min_value=1)
    max_price = forms.DecimalField(
        label="Giá tối đa/đêm",
        required=False,
        min_value=0,
        max_digits=12,
        decimal_places=0,
    )

    def clean(self):
        # Kiểm tra ngày đặt và bắt buộc xác minh CCCD trước khi tạo Booking.
        cleaned_data = super().clean()
        check_in = cleaned_data.get("check_in")
        check_out = cleaned_data.get("check_out")
        if check_in and check_in < date.today() and (
            not self.booking or check_in != self.booking.check_in
        ):
            self.add_error("check_in", "Ngày nhận phòng không được ở quá khứ.")
        if check_in and check_out and check_out <= check_in:
            self.add_error("check_out", "Ngày trả phòng phải sau ngày nhận phòng.")
        return cleaned_data

class BookingRequestForm(forms.Form):
    # Form đặt phòng và thông tin khách/CCCD dùng trước khi tạo Booking.
    guest_full_name = forms.CharField(label="Họ và tên", max_length=150)
    guest_phone = forms.CharField(label="Số điện thoại", max_length=20)
    guest_id_number = forms.CharField(label="Số CCCD / CMND", max_length=20)
    id_card_front_image = forms.FileField(
        label="Ảnh CCCD mặt trước",
        required=False,
        help_text="Chấp nhận mọi định dạng ảnh mà hệ thống đọc được, không giới hạn dung lượng.",
    )
    id_card_back_image = forms.FileField(
        label="Ảnh CCCD mặt sau",
        required=False,
        help_text="Tải ảnh mặt sau CCCD để lễ tân đối chiếu.",
    )
    check_in_time = forms.TimeField(
        label="Giờ nhận phòng",
        widget=forms.TimeInput(attrs={"type": "time"}),
        initial="14:00",
    )
    check_in = forms.DateField(
        label="Ngày nhận phòng",
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    check_out = forms.DateField(
        label="Ngày trả phòng",
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    check_out_time = forms.TimeField(
        label="Giờ trả phòng",
        widget=forms.TimeInput(attrs={"type": "time"}),
        initial="12:00",
    )
    guest_count = forms.IntegerField(
        label="Số khách", min_value=1, max_value=100, initial=1
    )
    room_quantity = forms.IntegerField(
        label="Số lượng phòng",
        min_value=1,
        max_value=20,
        initial=1,
        widget=forms.NumberInput(attrs={"min": 1, "max": 20}),
    )
    notes = forms.CharField(
        label="Ghi chú cho khách sạn",
        required=False,
        widget=forms.Textarea(attrs={"rows": 4}),
    )

    def __init__(self, *args, customer=None, booking=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.booking = booking

        if booking:
            self.initial.update(
                {
                    "guest_full_name": booking.guest_full_name,
                    "guest_phone": booking.guest_phone,
                    "guest_id_number": booking.guest_id_number,
                    "check_in_time": booking.check_in_time,
                    "check_in": booking.check_in,
                    "check_out": booking.check_out,
                    "check_out_time": booking.check_out_time,
                    "guest_count": booking.guest_count,
                    "room_quantity": booking.room_quantity,
                    "notes": booking.notes,
                }
            )
        elif customer:
            self.fields["guest_full_name"].initial = customer.full_name
            self.fields["guest_phone"].initial = customer.phone_number

        guest_count = booking.guest_count if booking else 1

        if self.is_bound:
            try:
                guest_count = int(self.data.get("guest_count", 1))
            except (TypeError, ValueError):
                guest_count = 1

        # Giới hạn an toàn khi tạo trường nhập động
        guest_count = max(1, min(guest_count, 100))

        existing_guests = (
            {guest.guest_number: guest for guest in booking.guests.all()}
            if booking
            else {}
        )
        for number in range(2, guest_count + 1):
            self.fields[f"guest_{number}_full_name"] = forms.CharField(
                label=f"Khách {number} - Họ và tên",
                max_length=150,
            )

            self.fields[f"guest_{number}_phone"] = forms.CharField(
                label=f"Khách {number} - Số điện thoại",
                max_length=20,
            )

            self.fields[f"guest_{number}_id_number"] = forms.CharField(
                label=f"Khách {number} - Số CCCD",
                max_length=20,
            )

            self.fields[f"guest_{number}_id_card_front"] = forms.FileField(
                label=f"Khách {number} - Ảnh CCCD mặt trước",
                required=False,
            )

            self.fields[f"guest_{number}_id_card_back"] = forms.FileField(
                label=f"Khách {number} - Ảnh CCCD mặt sau",
                required=False,
            )
            if number in existing_guests:
                guest = existing_guests[number]
                self.initial.update(
                    {
                        f"guest_{number}_full_name": guest.full_name,
                        f"guest_{number}_phone": guest.phone,
                        f"guest_{number}_id_number": guest.id_number,
                    }
                )

        if booking:
            self.fields["room_quantity"].disabled = True
            self.fields["room_quantity"].help_text = (
                "Liên hệ khách sạn nếu cần thay đổi số lượng phòng."
            )

    def clean(self):
        cleaned_data = super().clean()
        check_in = cleaned_data.get("check_in")
        check_out = cleaned_data.get("check_out")
        if check_in and check_in < date.today():
            self.add_error("check_in", "Ngày nhận phòng không được ở quá khứ.")
        if check_in and check_out and check_out <= check_in:
            self.add_error("check_out", "Ngày trả phòng phải sau ngày nhận phòng.")
        if not self.booking and not cleaned_data.get("id_card_front_image"):
            self.add_error("id_card_front_image", "Vui lòng chọn ảnh CCCD mặt trước.")
        if not self.booking and not cleaned_data.get("id_card_back_image"):
            self.add_error("id_card_back_image", "Vui lòng chọn ảnh CCCD mặt sau.")
        if self.booking:
            if (
                cleaned_data.get("guest_id_number") != self.booking.guest_id_number
                and not cleaned_data.get("id_card_front_image")
            ):
                self.add_error(
                    "id_card_front_image",
                    "Vui lòng tải ảnh CCCD mặt trước mới khi đổi số CCCD.",
                )
            existing_guests = {
                guest.guest_number: guest for guest in self.booking.guests.all()
            }
            guest_count = cleaned_data.get("guest_count") or 1
            for number in range(2, guest_count + 1):
                guest = existing_guests.get(number)
                if (
                    guest
                    and cleaned_data.get(f"guest_{number}_id_number")
                    != guest.id_number
                    and not cleaned_data.get(f"guest_{number}_id_card_front")
                ):
                    self.add_error(
                        f"guest_{number}_id_card_front",
                        "Vui lòng tải ảnh CCCD mặt trước mới khi đổi số CCCD.",
                    )
        image_fields = [
            field_name
            for field_name in self.fields
            if field_name.endswith(("id_card_front_image", "id_card_back_image"))
            or "_id_card_front" in field_name
            or "_id_card_back" in field_name
        ]
        for field_name in image_fields:
            image = self.cleaned_data.get(field_name)
            if not image:
                continue
            try:
                with Image.open(image) as decoded_image:
                    decoded_image.verify()
            except (UnidentifiedImageError, OSError, ValueError):
                self.add_error(field_name, "Ảnh CCCD không hợp lệ.")
            image.seek(0)

        front_image = self.cleaned_data.get("id_card_front_image")
        id_number = re.sub(r"\D", "", cleaned_data.get("guest_id_number", ""))
        if front_image and id_number and not self.errors.get("id_card_front_image"):
            # Đọc QR CCCD bằng nhiều biến thể ảnh để tăng khả năng nhận diện.
            qr_data = ""
            try:
                front_image.seek(0)
                with Image.open(front_image) as uploaded_image:
                    corrected_image = ImageOps.exif_transpose(uploaded_image).convert(
                        "RGB"
                    )
                    decoded_image = cv2.cvtColor(
                        np.asarray(corrected_image), cv2.COLOR_RGB2BGR
                    )
                detector = cv2.QRCodeDetector()
                image_variants = [decoded_image]
                height, width = decoded_image.shape[:2]
                if max(height, width) < 2400:
                    image_variants.append(
                        cv2.resize(
                            decoded_image,
                            None,
                            fx=2,
                            fy=2,
                            interpolation=cv2.INTER_CUBIC,
                        )
                    )
                for image_variant in image_variants:
                    gray_image = cv2.cvtColor(image_variant, cv2.COLOR_BGR2GRAY)
                    threshold_image = cv2.adaptiveThreshold(
                        gray_image,
                        255,
                        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                        cv2.THRESH_BINARY,
                        31,
                        5,
                    )
                    for candidate in (image_variant, gray_image, threshold_image):
                        try:
                            barcodes = zxingcpp.read_barcodes(candidate)
                        except Exception:
                            barcodes = []
                        if barcodes:
                            qr_data = barcodes[0].text
                        if qr_data:
                            break
                        qr_data, _, _ = detector.detectAndDecode(candidate)
                        if qr_data:
                            break
                    if qr_data:
                        break
            except (OSError, ValueError, cv2.error):
                qr_data = ""
            qr_numbers = re.findall(r"(?<!\d)\d{12}(?!\d)", qr_data or "")
            # Chỉ chấp nhận booking khi số CCCD trong QR trùng dữ liệu khách nhập.
            if not qr_numbers:
                self.add_error(
                    "id_card_front_image",
                    "Không tìm thấy mã QR CCCD hợp lệ trong ảnh mặt trước.",
                )
            elif qr_numbers[0] != id_number:
                self.add_error(
                    "id_card_front_image",
                    "Mã QR không khớp với số CCCD đã nhập.",
                )
            front_image.seek(0)
        return cleaned_data


class PaymentProofForm(forms.Form):
    payment_reference = forms.CharField(
        label="Mã giao dịch",
        max_length=100,
        required=False,
        help_text="Có thể bỏ trống nếu biên lai không hiển thị mã giao dịch.",
        widget=forms.TextInput(
            attrs={"placeholder": "Mã giao dịch (nếu có)"}
        ),
    )
    payment_proof = forms.FileField(
        label="Ảnh biên lai chuyển khoản",
        help_text="Ảnh phải hiển thị đúng nội dung chuyển khoản của booking.",
        widget=forms.ClearableFileInput(
            attrs={"accept": "image/*", "capture": "environment"}
        ),
    )

    def __init__(self, *args, expected_booking_code="", **kwargs):
        super().__init__(*args, **kwargs)
        self.expected_booking_code = expected_booking_code
        if expected_booking_code:
            self.fields["payment_proof"].help_text = (
                "Ảnh phải hiển thị đúng nội dung chuyển khoản "
                f"{expected_booking_code}."
            )

    def clean_payment_proof(self):
        proof = self.cleaned_data["payment_proof"]
        if proof.size > 10 * 1024 * 1024:
            raise forms.ValidationError("Ảnh biên lai không được vượt quá 10MB.")
        try:
            with Image.open(proof) as image:
                image.verify()
        except (UnidentifiedImageError, OSError, ValueError):
            raise forms.ValidationError("Biên lai phải là một file ảnh hợp lệ.")
        proof.seek(0)

        try:
            recognized_text = _read_payment_proof_text(proof)
        except (OSError, RuntimeError, ValueError, cv2.error) as exc:
            proof.seek(0)
            raise forms.ValidationError(
                "Không đọc được mã chuyển khoản trong ảnh. "
                "Vui lòng tải lại ảnh rõ nội dung chuyển khoản."
            ) from exc
        proof.seek(0)

        expected_code = re.sub(
            r"[^A-Z0-9]", "", self.expected_booking_code.upper()
        )
        recognized_code = re.sub(r"[^A-Z0-9]", "", recognized_text.upper())
        if not expected_code or expected_code not in recognized_code:
            raise forms.ValidationError(
                "Ảnh không khớp mã thanh toán "
                f"{self.expected_booking_code}. Vui lòng kiểm tra nội dung "
                "chuyển khoản và tải lại ảnh đúng."
            )
        return proof


class RefundQrForm(forms.Form):
    refund_qr_image = forms.ImageField(
        label="Ảnh mã QR nhận tiền hoàn",
        required=False,
        widget=forms.ClearableFileInput(
            attrs={"accept": "image/*", "capture": "environment"}
        ),
    )

    def __init__(self, *args, required=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["refund_qr_image"].required = required

    def clean_refund_qr_image(self):
        image = self.cleaned_data.get("refund_qr_image")
        if image and image.size > 10 * 1024 * 1024:
            raise forms.ValidationError("Ảnh mã QR không được vượt quá 10MB.")
        return image


@lru_cache(maxsize=1)
def _payment_ocr_engine():
    return RapidOCR()


def _read_payment_proof_text(proof):
    image = cv2.imdecode(
        np.frombuffer(proof.read(), dtype=np.uint8),
        cv2.IMREAD_COLOR,
    )
    if image is None:
        raise ValueError("Payment proof could not be decoded as an image.")

    max_dimension = 1280
    height, width = image.shape[:2]
    largest_dimension = max(height, width)
    if largest_dimension > max_dimension:
        scale = max_dimension / largest_dimension
        image = cv2.resize(
            image,
            (round(width * scale), round(height * scale)),
            interpolation=cv2.INTER_AREA,
        )

    result = _payment_ocr_engine()(image)
    if result is None or not result.txts:
        return ""
    return " ".join(result.txts)


class PaymentReferenceForm(forms.Form):
    payment_reference = forms.CharField(
        label="Mã giao dịch ngân hàng",
        max_length=100,
        help_text="Nhập mã giao dịch sau khi chuyển khoản thành công.",
    )
