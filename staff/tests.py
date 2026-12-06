import json
import tempfile
from io import BytesIO
from datetime import date, datetime, time, timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from accounts.models import Booking, BookingRoom, User
from admin_panel.models import Room, RoomPrice, RoomType


class StaffWalkInBookingTests(TestCase):
    def setUp(self):
        self.media_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.media_dir.cleanup)
        media_settings = override_settings(MEDIA_ROOT=self.media_dir.name)
        media_settings.enable()
        self.addCleanup(media_settings.disable)

        self.staff = User.objects.create_user(
            username="frontdesk",
            email="frontdesk@example.com",
            password="staff-password",
            full_name="Front Desk",
            phone_number="0900000001",
            role=User.Role.STAFF,
        )
        session = self.client.session
        session["staff_user_id"] = self.staff.pk
        session.save()

        self.room_type = RoomType.objects.create(
            name="Deluxe",
            code="DLX",
            listing_status=RoomType.ListingStatus.PUBLISHED,
        )
        self.room = Room.objects.create(
            number="101",
            room_type=self.room_type,
            status=Room.Status.AVAILABLE,
        )
        RoomPrice.objects.create(
            room_type=self.room_type,
            price=1500000,
            valid_from=date.today(),
        )

    def booking_data(self):
        check_in = date.today()
        return {
            "guest_full_name": "Walk-in Guest",
            "guest_phone": "0912345678",
            "guest_email": "",
            "guest_id_number": "012345678901",
            "id_card_front_image": self.make_id_image("cccd-mat-truoc.png"),
            "id_card_back_image": self.make_id_image("cccd-mat-sau.png"),
            "check_in": check_in.isoformat(),
            "check_out": (check_in + timedelta(days=1)).isoformat(),
            "check_in_time": time(14, 0).strftime("%H:%M"),
            "check_out_time": time(12, 0).strftime("%H:%M"),
            "room": str(self.room.pk),
            "guest_count": "2",
            "guest_2_full_name": "Second Guest",
            "guest_2_phone": "0912345679",
            "guest_2_id_number": "012345678902",
            "notes": "",
        }

    @staticmethod
    def make_id_image(filename):
        image_buffer = BytesIO()
        Image.new("RGB", (4, 4), color="white").save(image_buffer, format="PNG")
        return SimpleUploadedFile(
            filename,
            image_buffer.getvalue(),
            content_type="image/png",
        )

    def test_staff_can_create_walkin_booking_for_available_room(self):
        response = self.client.post(
            reverse("staff-walkin-booking"),
            self.booking_data(),
        )

        self.assertEqual(response.status_code, 302)
        booking = Booking.objects.get()
        self.assertRedirects(
            response,
            reverse("staff-booking-detail", kwargs={"booking_id": booking.pk}),
        )
        self.assertEqual(booking.customer.role, User.Role.CUSTOMER)
        self.assertFalse(booking.customer.has_usable_password())
        self.assertEqual(booking.room, self.room)
        self.assertEqual(booking.room_quantity, 1)
        self.assertEqual(booking.total_price, 1500000)
        self.assertEqual(booking.status, Booking.Status.PENDING)
        self.assertTrue(booking.id_card_front_image.name)
        self.assertTrue(booking.id_card_back_image.name)
        self.assertTrue(booking.id_card_front_image.storage.exists(booking.id_card_front_image.name))
        self.assertTrue(booking.id_card_back_image.storage.exists(booking.id_card_back_image.name))
        self.assertEqual(self.room.booking_assignments.get().booking, booking)
        self.room.refresh_from_db()
        self.assertEqual(self.room.status, Room.Status.DEPOSIT)
        qr_response = self.client.get(
            reverse("staff-booking-payment-qr", kwargs={"booking_id": booking.pk})
        )
        self.assertEqual(qr_response.status_code, 200)
        self.assertEqual(qr_response["Content-Type"], "image/png")

    def test_walkin_booking_requires_both_id_card_images(self):
        data = self.booking_data()
        data.pop("id_card_back_image")

        response = self.client.post(reverse("staff-walkin-booking"), data)

        self.assertEqual(response.status_code, 200)
        self.assertFalse(Booking.objects.exists())
        self.assertIn("id_card_back_image", response.context["form"].errors)

    def test_scanning_walkin_payment_qr_auto_confirms_and_checks_in_today(self):
        create_response = self.client.post(
            reverse("staff-walkin-booking"),
            self.booking_data(),
        )
        self.assertEqual(create_response.status_code, 302)
        booking = Booking.objects.get()
        scan_response = self.client.get(
            reverse(
                "payment-qr-scan",
                kwargs={"token": booking.qr_token},
            )
        )
        self.assertEqual(scan_response.status_code, 200)
        self.assertContains(scan_response, "Booking đã được xác nhận")
        self.assertNotContains(scan_response, "Tôi đã chuyển khoản")
        booking.refresh_from_db()
        self.assertEqual(booking.payment_status, Booking.PaymentStatus.PAID)
        self.assertEqual(booking.status, Booking.Status.CHECKED_IN)
        self.assertIsNotNone(booking.actual_check_in_at)
        self.room.refresh_from_db()
        self.assertEqual(self.room.status, Room.Status.OCCUPIED)

    def create_booking_for_date(self, booking_code, created_on):
        booking = Booking.objects.create(
            customer=self.staff,
            booking_code=booking_code,
            room_type=self.room_type.name,
            check_in=created_on,
            check_out=created_on + timedelta(days=1),
            room=self.room,
        )
        Booking.objects.filter(pk=booking.pk).update(
            created_at=datetime.combine(created_on, time(12, 0))
        )
        return booking

    def test_booking_list_defaults_to_bookings_created_today(self):
        today = date.today()
        today_booking = self.create_booking_for_date("BK-TODAY", today)
        yesterday_booking = self.create_booking_for_date(
            "BK-YESTERDAY", today - timedelta(days=1)
        )

        response = self.client.get(reverse("staff-bookings"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            list(response.context["bookings"]),
            [today_booking],
        )
        self.assertNotIn(
            yesterday_booking,
            response.context["bookings"],
        )

    def test_booking_list_can_filter_a_week_or_month(self):
        today = date.today()
        week_start = today - timedelta(days=today.weekday())
        this_week_booking = self.create_booking_for_date(
            "BK-THIS-WEEK", today
        )
        last_week_booking = self.create_booking_for_date(
            "BK-LAST-WEEK", week_start - timedelta(days=1)
        )

        week_response = self.client.get(
            reverse("staff-bookings"),
            {"period": "week", "date": today.isoformat()},
        )
        self.assertEqual(
            list(week_response.context["bookings"]),
            [this_week_booking],
        )
        self.assertNotIn(
            last_week_booking,
            week_response.context["bookings"],
        )

        month_start = today.replace(day=1)
        previous_month_day = month_start - timedelta(days=1)
        this_month_booking = self.create_booking_for_date(
            "BK-THIS-MONTH", month_start
        )
        previous_month_booking = self.create_booking_for_date(
            "BK-PREVIOUS-MONTH", previous_month_day
        )
        month_response = self.client.get(
            reverse("staff-bookings"),
            {"period": "month", "date": today.isoformat()},
        )

        self.assertEqual(
            {booking.pk for booking in month_response.context["bookings"]},
            {this_week_booking.pk, this_month_booking.pk},
        )
        self.assertNotIn(
            previous_month_booking,
            month_response.context["bookings"],
        )

    def test_scanning_future_walkin_payment_qr_leaves_checkin_for_staff(self):
        check_in = date.today() + timedelta(days=2)
        data = self.booking_data()
        data["check_in"] = check_in.isoformat()
        data["check_out"] = (check_in + timedelta(days=1)).isoformat()
        create_response = self.client.post(
            reverse("staff-walkin-booking"),
            data,
        )
        self.assertEqual(create_response.status_code, 302)
        booking = Booking.objects.get()

        response = self.client.get(
            reverse("payment-qr-scan", kwargs={"token": booking.qr_token})
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Nhân viên sẽ check-in khi đến ngày nhận phòng")
        booking.refresh_from_db()
        self.assertEqual(booking.check_in, check_in)
        self.assertEqual(booking.payment_status, Booking.PaymentStatus.PAID)
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)
        self.assertIsNone(booking.actual_check_in_at)
        self.room.refresh_from_db()
        self.assertEqual(self.room.status, Room.Status.BOOKED)
        early_checkin_response = self.client.post(
            reverse("staff-booking-detail", kwargs={"booking_id": booking.pk}),
            {
                "status": Booking.Status.CHECKED_IN,
                "room": str(self.room.pk),
                "notes": "",
            },
        )
        self.assertEqual(early_checkin_response.status_code, 302)
        booking.refresh_from_db()
        self.assertEqual(
            booking.status,
            Booking.Status.CONFIRMED,
            f"check_in={booking.check_in}, today={date.today()}, redirect={early_checkin_response.url}",
        )
        self.assertIsNone(booking.actual_check_in_at)

    def test_staff_can_manually_check_in_confirmed_walkin_on_checkin_day(self):
        check_in = date.today() + timedelta(days=2)
        data = self.booking_data()
        data["check_in"] = check_in.isoformat()
        data["check_out"] = (check_in + timedelta(days=1)).isoformat()
        create_response = self.client.post(
            reverse("staff-walkin-booking"),
            data,
        )
        self.assertEqual(create_response.status_code, 302)
        booking = Booking.objects.get()
        self.client.get(
            reverse("payment-qr-scan", kwargs={"token": booking.qr_token})
        )
        booking.refresh_from_db()
        booking.check_in = date.today()
        booking.check_out = date.today() + timedelta(days=1)
        booking.save(update_fields=("check_in", "check_out"))

        response = self.client.post(
            reverse("staff-booking-detail", kwargs={"booking_id": booking.pk}),
            {
                "status": Booking.Status.CHECKED_IN,
                "room": str(self.room.pk),
                "notes": "",
            },
        )

        self.assertEqual(response.status_code, 302)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CHECKED_IN)
        self.assertIsNotNone(booking.actual_check_in_at)
        self.room.refresh_from_db()
        self.assertEqual(self.room.status, Room.Status.OCCUPIED)

    def test_confirming_regular_booking_does_not_auto_check_in(self):
        customer = User.objects.create_user(
            username="regular-customer",
            email="regular@example.com",
            password="customer-password",
            full_name="Regular Guest",
            phone_number="0900000002",
        )
        booking = Booking.objects.create(
            customer=customer,
            booking_code="BK-REGULAR",
            room_type=self.room_type.name,
            check_in=date.today(),
            check_out=date.today() + timedelta(days=1),
            total_price=1500000,
            room=self.room,
        )

        scan_response = self.client.get(
            reverse("payment-qr-scan", kwargs={"token": booking.qr_token})
        )
        self.assertNotContains(scan_response, "Tôi đã chuyển khoản")
        booking.refresh_from_db()
        self.assertEqual(booking.payment_status, Booking.PaymentStatus.UNPAID)
        self.assertEqual(booking.status, Booking.Status.PENDING)

        response = self.client.post(
            reverse(
                "payment-confirmation-api",
                kwargs={"token": booking.qr_token},
            ),
            data=json.dumps({"confirm": True}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)
        self.assertIsNone(booking.actual_check_in_at)
        self.room.refresh_from_db()
        self.assertEqual(self.room.status, Room.Status.BOOKED)

    def test_staff_cannot_book_a_room_with_an_overlapping_booking(self):
        existing_customer = User.objects.create_user(
            username="existing",
            email="existing@example.com",
            password="customer-password",
            full_name="Existing Guest",
            phone_number="0900000002",
        )
        check_in = date.today()
        existing_booking = Booking.objects.create(
            customer=existing_customer,
            booking_code="BK-EXISTING",
            room_type=self.room_type.name,
            check_in=check_in,
            check_out=check_in + timedelta(days=1),
            total_price=1500000,
            room=self.room,
        )
        BookingRoom.objects.create(booking=existing_booking, room=self.room)

        response = self.client.post(
            reverse("staff-walkin-booking"),
            self.booking_data(),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Booking.objects.count(), 1)

    def test_walkin_page_lists_available_room_numbers_by_type(self):
        Room.objects.create(
            number="102",
            room_type=self.room_type,
            status=Room.Status.AVAILABLE,
        )
        check_in = date.today()
        response = self.client.get(
            reverse("staff-walkin-booking"),
            {
                "check_in": check_in.isoformat(),
                "check_out": (check_in + timedelta(days=1)).isoformat(),
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "2 phòng còn trống")
        self.assertContains(response, "Deluxe (2 phòng)")
        self.assertContains(response, "Phòng 101")
        self.assertContains(response, "Phòng 102")

    def test_walkin_booking_saves_additional_guest_details(self):
        data = self.booking_data()
        data["guest_count"] = "2"
        data["guest_2_full_name"] = "Khách phụ"
        data["guest_2_phone"] = "0987654321"
        data["guest_2_id_number"] = "987654321012"

        response = self.client.post(reverse("staff-walkin-booking"), data)

        self.assertEqual(response.status_code, 302)
        booking = Booking.objects.get()
        additional_guest = booking.guests.get(guest_number=2)
        self.assertEqual(additional_guest.full_name, "Khách phụ")
        self.assertEqual(additional_guest.phone, "0987654321")
        self.assertEqual(additional_guest.id_number, "987654321012")

    def test_staff_can_edit_unpaid_booking_guest_details(self):
        create_response = self.client.post(
            reverse("staff-walkin-booking"),
            self.booking_data(),
        )
        self.assertEqual(create_response.status_code, 302)
        booking = Booking.objects.get()

        edit_data = self.booking_data()
        edit_data["guest_full_name"] = "Khách đã chỉnh"
        edit_data["guest_phone"] = "0987654321"
        edit_data["guest_id_number"] = "987654321012"
        edit_data["guest_count"] = "2"
        edit_data["guest_2_full_name"] = "Khách phụ 2"
        edit_data["guest_2_phone"] = "0965432187"
        edit_data["guest_2_id_number"] = "654321987012"

        response = self.client.post(
            reverse("staff-booking-edit", kwargs={"booking_id": booking.pk}),
            edit_data,
        )

        self.assertEqual(response.status_code, 302)
        booking.refresh_from_db()
        self.assertEqual(booking.guest_full_name, "Khách đã chỉnh")
        self.assertEqual(booking.guest_count, 2)
        self.assertEqual(
            booking.guests.get(guest_number=2).full_name,
            "Khách phụ 2",
        )
