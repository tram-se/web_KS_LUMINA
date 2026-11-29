from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import Booking, ChatRoom


@receiver(post_save, sender=Booking)
def create_booking_support_chat(sender, instance, created, **kwargs):
    if created:
        room = (
            ChatRoom.objects.filter(
                booking__room=instance.room,
            )
            .order_by("-updated_at")
            .first()
            if instance.room_id
            else None
        )
        if room is None:
            room = ChatRoom.objects.create(
                booking=instance,
                customer=instance.customer,
                customer_name=instance.customer.full_name or instance.customer.username,
                customer_phone=instance.customer.phone_number or "Chưa có",
                mode=ChatRoom.Mode.STAFF,
            )
        else:
            room.booking = instance
            room.customer = instance.customer
            room.customer_name = (
                instance.customer.full_name or instance.customer.username
            )
            room.customer_phone = instance.customer.phone_number or "Chưa có"
            room.mode = ChatRoom.Mode.STAFF
            room.save(
                update_fields=(
                    "booking",
                    "customer",
                    "customer_name",
                    "customer_phone",
                    "mode",
                    "updated_at",
                )
            )
