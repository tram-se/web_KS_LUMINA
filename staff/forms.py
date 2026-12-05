from datetime import date, time

from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.core.validators import RegexValidator
from django.db.models import Q
from django.utils import timezone
from PIL import Image, UnidentifiedImageError

from accounts.models import Booking, ConsultationRequest, User
from accounts.views.common import _available_rooms
from admin_panel.models import Amenity, Room, RoomType, Villa


class StaffRegistrationForm(UserCreationForm):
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
        base_username = self.cleaned_data["email"].split("@", 1)[0][:140] or "staff"
        username = base_username
        suffix = 1
        while User.objects.filter(username=username).exists():
            suffix += 1
            username = f"{base_username}{suffix}"
        user.username = username
        user.role = User.Role.STAFF
        if commit:
            user.save()
        return user


class BookingEditForm(forms.ModelForm):
    room = forms.ModelChoiceField(
        label="Phòng",
        queryset=Room.objects.none(),
    )

    class Meta:
        model = Booking
        fields = (
            "guest_full_name",
            "guest_phone",
            "guest_id_number",
            "check_in",
            "check_in_time",
            "check_out",
            "check_out_time",
            "guest_count",
            "room",
            "notes",
        )
        labels = {
            "guest_full_name": "Họ và tên khách đại diện",
            "guest_phone": "Số điện thoại khách đại diện",
            "guest_id_number": "Số CCCD / CMND khách đại diện",
            "check_in": "Ngày nhận phòng",
            "check_in_time": "Giờ nhận phòng",
            "check_out": "Ngày trả phòng",
            "check_out_time": "Giờ trả phòng",
            "guest_count": "Tổng số khách",
            "notes": "Ghi chú",
        }
        widgets = {
            "check_in": forms.DateInput(attrs={"type": "date"}),
            "check_in_time": forms.TimeInput(attrs={"type": "time"}),
            "check_out": forms.DateInput(attrs={"type": "date"}),
            "check_out_time": forms.TimeInput(attrs={"type": "time"}),
            "notes": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        booking = self.instance

        check_in = (
            self.data.get("check_in")
            if self.is_bound
            else booking.check_in
        )
        check_out = (
            self.data.get("check_out")
            if self.is_bound
            else booking.check_out
        )
        if isinstance(check_in, str):
            try:
                check_in = date.fromisoformat(check_in)
            except ValueError:
                check_in = booking.check_in
        if isinstance(check_out, str):
            try:
                check_out = date.fromisoformat(check_out)
            except ValueError:
                check_out = booking.check_out

        room_queryset = _available_rooms(check_in, check_out).filter(
            room_type__name=booking.room_type
        )
        if booking.room:
            room_queryset = room_queryset | Room.objects.filter(pk=booking.room.pk)
        self.fields["room"].queryset = room_queryset.distinct().order_by("number")

        guest_count = (
            int(self.data.get("guest_count"))
            if self.is_bound and str(self.data.get("guest_count", "")).isdigit()
            else booking.guest_count
        )
        guest_count = max(1, min(int(guest_count or 1), 20))
        existing_guests = {
            guest.guest_number: guest
            for guest in booking.guests.exclude(guest_number=1)
        }
        for number in range(2, guest_count + 1):
            guest = existing_guests.get(number)
            self.fields[f"guest_{number}_full_name"] = forms.CharField(
                label=f"Họ và tên khách thứ {number}",
                max_length=150,
                initial=guest.full_name if guest else "",
                required=True,
            )
            self.fields[f"guest_{number}_phone"] = forms.CharField(
                label=f"Số điện thoại khách thứ {number}",
                max_length=10,
                validators=[
                    RegexValidator(
                        regex=r"^0[0-9]{9}$",
                        message="Số điện thoại phải bắt đầu bằng số 0 và có đúng 10 chữ số.",
                    )
                ],
                initial=guest.phone if guest else "",
                required=True,
            )
            self.fields[f"guest_{number}_id_number"] = forms.CharField(
                label=f"Số CCCD / CMND khách thứ {number}",
                max_length=20,
                initial=guest.id_number if guest else "",
                required=True,
            )

    def clean(self):
        cleaned_data = super().clean()
        check_in = cleaned_data.get("check_in")
        check_out = cleaned_data.get("check_out")
        room = cleaned_data.get("room")
        guest_count = cleaned_data.get("guest_count")
        if check_in and check_out and check_out <= check_in:
            self.add_error("check_out", "Ngày trả phòng phải sau ngày nhận phòng.")
        if check_in and check_out and room:
            if not _available_rooms(check_in, check_out).filter(pk=room.pk).exists():
                if not (
                    self.instance.room_id == room.pk
                    and not Booking.objects.filter(
                        ~Q(pk=self.instance.pk),
                        room=room,
                        check_in__lt=check_out,
                        check_out__gt=check_in,
                    ).exclude(
                        status__in=(
                            Booking.Status.CANCELLED,
                            Booking.Status.CHECKED_OUT,
                        )
                    ).exists()
                ):
                    self.add_error(
                        "room",
                        "Phòng này không còn trống trong thời gian đã chọn.",
                    )
        if room and guest_count and guest_count > room.room_type.max_guests:
            self.add_error(
                "guest_count",
                f"Hạng phòng này tối đa {room.room_type.max_guests} khách.",
            )
        return cleaned_data


class BookingStatusForm(forms.ModelForm):
    room = forms.ModelChoiceField(
        label="Số phòng cụ thể", queryset=Room.objects.all(), required=False
    )

    class Meta:
        model = Booking
        fields = ("status", "room", "notes")
        labels = {
            "status": "Trạng thái đơn",
            "room": "Số phòng cụ thể",
            "notes": "Ghi chú xử lý",
        }
        widgets = {"notes": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        booking = self.instance

        room_queryset = Room.objects.filter(
            room_type__name=booking.room_type,
            status__in=[
                Room.Status.AVAILABLE,
                Room.Status.DEPOSIT,
                Room.Status.BOOKED,
            ],
        )

        # Luôn giữ phòng đã được tự động gán cho booking
        if booking.room:
            room_queryset = room_queryset | Room.objects.filter(pk=booking.room.pk)

        if booking.check_in and booking.check_out:
            conflicting_booking = Q(
                bookings__status__in=(
                    Booking.Status.PENDING,
                    Booking.Status.CONFIRMED,
                ),
                bookings__check_in__lt=booking.check_out,
                bookings__check_out__gt=booking.check_in,
            ) | Q(
                booking_assignments__booking__status__in=(
                    Booking.Status.PENDING,
                    Booking.Status.CONFIRMED,
                ),
                booking_assignments__booking__check_in__lt=booking.check_out,
                booking_assignments__booking__check_out__gt=booking.check_in,
            )
            conflicting_booking &= ~Q(bookings__pk=booking.pk)
            conflicting_booking &= ~Q(booking_assignments__booking__pk=booking.pk)

            room_queryset = room_queryset.exclude(conflicting_booking)

        self.fields["room"].queryset = room_queryset.distinct()

    def clean(self):
        cleaned_data = super().clean()

        return cleaned_data


class WalkInBookingForm(forms.Form):
    guest_full_name = forms.CharField(label="Họ và tên khách", max_length=150)
    guest_phone = forms.CharField(
        label="Số điện thoại",
        max_length=10,
        validators=[
            RegexValidator(
                regex=r"^0[0-9]{9}$",
                message="Số điện thoại phải bắt đầu bằng số 0 và có đúng 10 chữ số.",
            )
        ],
    )
    guest_email = forms.EmailField(
        label="Email (không bắt buộc)",
        required=False,
    )
    guest_id_number = forms.CharField(label="Số CCCD / CMND", max_length=20)
    id_card_front_image = forms.FileField(
        label="Ảnh CCCD mặt trước",
        widget=forms.FileInput(attrs={"accept": "image/*", "capture": "environment"}),
        help_text="Chọn ảnh rõ nét, tối đa 10MB.",
    )
    id_card_back_image = forms.FileField(
        label="Ảnh CCCD mặt sau",
        widget=forms.FileInput(attrs={"accept": "image/*", "capture": "environment"}),
        help_text="Chọn ảnh rõ nét, tối đa 10MB.",
    )
    check_in = forms.DateField(widget=forms.HiddenInput)
    check_out = forms.DateField(widget=forms.HiddenInput)
    check_in_time = forms.TimeField(
        label="Giờ nhận phòng",
        widget=forms.TimeInput(attrs={"type": "time"}),
    )
    check_out_time = forms.TimeField(
        label="Giờ trả phòng",
        widget=forms.TimeInput(attrs={"type": "time"}),
        initial=time(12, 0),
    )
    room = forms.ModelChoiceField(label="Phòng còn trống", queryset=Room.objects.none())
    guest_count = forms.IntegerField(label="Số khách", min_value=1, initial=1)
    notes = forms.CharField(
        label="Ghi chú",
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        check_in = self._date_value("check_in")
        check_out = self._date_value("check_out")
        if check_in:
            self.fields["check_in_time"].label = (
                f"Giờ nhận phòng — ngày {check_in.strftime('%d/%m/%Y')}"
            )
            self.fields["check_in_time"].help_text = (
                f"Ngày nhận phòng: {check_in.strftime('%d/%m/%Y')}"
            )
        if check_out:
            self.fields["check_out_time"].label = (
                f"Giờ trả phòng — ngày {check_out.strftime('%d/%m/%Y')}"
            )
            self.fields["check_out_time"].help_text = (
                f"Ngày trả phòng: {check_out.strftime('%d/%m/%Y')}"
            )
        guest_count = self._guest_count_value()
        for number in range(2, guest_count + 1):
            self.fields[f"guest_{number}_full_name"] = forms.CharField(
                label=f"Họ và tên khách thứ {number}",
                max_length=150,
            )
            self.fields[f"guest_{number}_phone"] = forms.CharField(
                label=f"Số điện thoại khách thứ {number}",
                max_length=10,
                validators=[
                    RegexValidator(
                        regex=r"^0[0-9]{9}$",
                        message="Số điện thoại phải bắt đầu bằng số 0 và có đúng 10 chữ số.",
                    )
                ],
            )
            self.fields[f"guest_{number}_id_number"] = forms.CharField(
                label=f"Số CCCD / CMND khách thứ {number}",
                max_length=20,
            )
        if check_in and check_out and check_out > check_in:
            self.fields["room"].queryset = _available_rooms(
                check_in, check_out
            ).order_by("number")

    def _guest_count_value(self):
        raw_value = (
            self.data.get("guest_count")
            if self.is_bound
            else self.initial.get("guest_count", 1)
        )
        try:
            return max(1, min(int(raw_value), 20))
        except (TypeError, ValueError):
            return 1

    def _date_value(self, field_name):
        raw_value = (
            self.data.get(field_name)
            if self.is_bound
            else self.initial.get(field_name)
        )
        if isinstance(raw_value, date):
            return raw_value
        try:
            return date.fromisoformat(raw_value)
        except (TypeError, ValueError):
            return None

    def clean(self):
        cleaned_data = super().clean()
        check_in = cleaned_data.get("check_in")
        check_out = cleaned_data.get("check_out")
        room = cleaned_data.get("room")
        guest_count = cleaned_data.get("guest_count")

        now = timezone.now()
        if timezone.is_aware(now):
            now = timezone.localtime(now)
        if check_in and check_in < now.date():
            self.add_error("check_in", "Ngày nhận phòng không được ở quá khứ.")
        if check_in and check_out and check_out <= check_in:
            self.add_error("check_out", "Ngày trả phòng phải sau ngày nhận phòng.")
        if room and guest_count and guest_count > room.room_type.max_guests:
            self.add_error(
                "guest_count",
                f"Hạng phòng này tối đa {room.room_type.max_guests} khách.",
            )

        guest_email = cleaned_data.get("guest_email", "").strip().lower()
        if guest_email:
            cleaned_data["guest_email"] = guest_email

        for field_name in ("id_card_front_image", "id_card_back_image"):
            image = cleaned_data.get(field_name)
            if not image:
                continue
            if image.size > 10 * 1024 * 1024:
                self.add_error(field_name, "Ảnh CCCD không được vượt quá 10MB.")
                continue
            try:
                with Image.open(image) as uploaded_image:
                    uploaded_image.verify()
            except (UnidentifiedImageError, OSError, ValueError):
                self.add_error(field_name, "Tệp được chọn phải là ảnh hợp lệ.")
            image.seek(0)
        return cleaned_data


class RefundProofForm(forms.Form):
    refund_proof = forms.FileField(
        label="Ảnh chứng từ chuyển khoản hoàn tiền",
        widget=forms.ClearableFileInput(attrs={"accept": "image/*", "capture": "environment"}),
    )

    def clean_refund_proof(self):
        proof = self.cleaned_data["refund_proof"]
        if proof.size > 10 * 1024 * 1024:
            raise forms.ValidationError("Ảnh chứng từ không được vượt quá 10MB.")
        try:
            with Image.open(proof) as image:
                image.verify()
        except (UnidentifiedImageError, OSError, ValueError):
            raise forms.ValidationError("Chứng từ phải là một file ảnh hợp lệ.")
        proof.seek(0)
        return proof


class CustomerUpdateForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ("full_name", "email", "phone_number", "is_active")
        labels = {
            "full_name": "Họ và tên",
            "email": "Email",
            "phone_number": "Số điện thoại",
            "is_active": "Tài khoản đang hoạt động",
        }


class ConsultationStatusForm(forms.ModelForm):
    class Meta:
        model = ConsultationRequest
        fields = ("status", "staff_note")
        labels = {"status": "Trạng thái tư vấn", "staff_note": "Ghi chú tư vấn"}
        widgets = {"staff_note": forms.Textarea(attrs={"rows": 4})}


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleImageField(forms.FileField):
    def clean(self, data, initial=None):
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


class RoomListingForm(forms.ModelForm):
    price = forms.DecimalField(
        label="Giá phòng (nghìn VND)", min_value=0, max_digits=12, decimal_places=0
    )
    price_unit = forms.ChoiceField(
        label="Đơn vị giá",
        choices=(("NIGHT", "Theo đêm"), ("HOUR", "Theo giờ")),
    )
    quantity = forms.IntegerField(label="Số lượng phòng", min_value=1, max_value=100)
    room_prefix = forms.CharField(
        label="Tiền tố số phòng", max_length=12, initial="LUM"
    )
    floor = forms.IntegerField(label="Tầng", min_value=1, initial=1)
    images = MultipleImageField(
        label="Hình ảnh phòng",
        required=False,
        widget=MultipleFileInput(attrs={"multiple": True, "accept": "image/*"}),
    )

    class Meta:
        model = RoomType
        fields = ("name", "code", "description", "max_guests", "area_sqm", "amenities")
        labels = {
            "name": "Hạng phòng",
            "code": "Mã loại phòng",
            "description": "Mô tả chi tiết",
            "max_guests": "Số khách tối đa",
            "area_sqm": "Diện tích (m²)",
            "amenities": "Tiện ích",
        }
        widgets = {"description": forms.Textarea(attrs={"rows": 5})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["amenities"].queryset = Amenity.objects.filter(is_active=True)

    def clean_images(self):
        images = self.cleaned_data.get("images", [])
        for image in images:
            if image.size > 20 * 1024 * 1024:
                raise forms.ValidationError("Mỗi hình ảnh không được vượt quá 20MB.")
        return images

    def clean_room_prefix(self):
        prefix = self.cleaned_data["room_prefix"].strip().upper()
        quantity = self.cleaned_data.get("quantity", 0)
        from admin_panel.models import Room

        numbers = [f"{prefix}-{number:02d}" for number in range(1, quantity + 1)]
        if Room.objects.filter(number__in=numbers).exists():
            raise forms.ValidationError(
                "Tiền tố này đã được dùng cho số phòng hiện có."
            )
        return prefix


class RoomListingEditForm(RoomListingForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        room_type = self.instance
        rooms = room_type.rooms.order_by("number")
        self.fields["quantity"].initial = rooms.count()
        self.fields["floor"].initial = rooms.first().floor if rooms.exists() else 1
        first_number = rooms.first().number if rooms.exists() else "LUM-01"
        self.fields["room_prefix"].initial = first_number.rsplit("-", 1)[0]
        price = room_type.prices.filter(is_active=True).first()
        if price:
            self.fields["price"].initial = price.price / 1000
            self.fields["price_unit"].initial = price.unit

    def clean_room_prefix(self):
        prefix = self.cleaned_data["room_prefix"].strip().upper()
        quantity = self.cleaned_data.get("quantity", 0)
        from admin_panel.models import Room

        numbers = [f"{prefix}-{number:02d}" for number in range(1, quantity + 1)]
        existing = Room.objects.filter(number__in=numbers).exclude(
            room_type=self.instance
        )
        if existing.exists():
            raise forms.ValidationError("Tiền tố này đã được dùng cho số phòng khác.")
        return prefix


class VillaListingForm(forms.ModelForm):
    images = MultipleImageField(
        label="Hình ảnh villa",
        required=False,
        widget=MultipleFileInput(attrs={"multiple": True, "accept": "image/*"}),
    )

    class Meta:
        model = Villa
        fields = (
            "name", "code", "description", "area_sqm", "price", "room_count",
            "double_room_count", "single_room_count", "max_guests",
            "double_room_max_guests", "single_room_max_guests", "amenities",
            "is_active",
        )
        widgets = {"description": forms.Textarea(attrs={"rows": 5})}

    def clean_images(self):
        images = self.cleaned_data.get("images", [])
        for image in images:
            if image.size > 20 * 1024 * 1024:
                raise forms.ValidationError("Mỗi hình ảnh không được vượt quá 20MB.")
        return images
