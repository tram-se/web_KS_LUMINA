from django.db import migrations


def merge_chat_rooms_per_room(apps, schema_editor):
    Booking = apps.get_model("accounts", "Booking")
    ChatRoom = apps.get_model("accounts", "ChatRoom")
    ChatMessage = apps.get_model("accounts", "ChatMessage")

    room_ids = (
        Booking.objects.filter(room_id__isnull=False)
        .values_list("room_id", flat=True)
        .distinct()
    )
    for room_id in room_ids:
        chat_rooms = list(
            ChatRoom.objects.filter(booking__room_id=room_id)
            .select_related("booking")
            .order_by("id")
        )
        if len(chat_rooms) < 2:
            continue

        primary = chat_rooms[0]
        latest_booking = max(
            (room.booking for room in chat_rooms if room.booking is not None),
            key=lambda booking: booking.created_at,
            default=None,
        )
        for duplicate in chat_rooms[1:]:
            ChatMessage.objects.filter(room_id=duplicate.pk).update(
                room_id=primary.pk
            )
            duplicate.booking_id = None
            duplicate.save(update_fields=("booking",))
            duplicate.delete()

        if latest_booking is not None:
            primary.booking_id = latest_booking.pk
            primary.customer_id = latest_booking.customer_id
            primary.customer_name = (
                latest_booking.customer.full_name or latest_booking.customer.username
            )
            primary.customer_phone = latest_booking.customer.phone_number or "Chưa có"
            primary.save(
                update_fields=(
                    "booking",
                    "customer",
                    "customer_name",
                    "customer_phone",
                )
            )


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0033_booking_actual_check_in_at_and_more"),
    ]

    operations = [
        migrations.RunPython(merge_chat_rooms_per_room, migrations.RunPython.noop),
    ]
