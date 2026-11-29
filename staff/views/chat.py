from datetime import date, timedelta
import json

# pyrefly: ignore [missing-import]
from django.contrib import messages

# pyrefly: ignore [missing-import]
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from accounts.decorators import staff_required
from accounts.chatbot import generate_bot_response, parse_intent
from accounts.models import (
    Booking,
    ChatMessage,
    ChatRoom,
    CheckInRequest,
    ConsultationRequest,
    Notification,
    User,
    VillaBooking,
)
from admin_panel.models import Room, RoomImage, RoomPrice, RoomType

from ..forms import (
    BookingStatusForm,
    ConsultationStatusForm,
    CustomerUpdateForm,
    RoomListingEditForm,
    RoomListingForm,
)
from accounts.services import mark_booking_paid

from django.db.models import Count, Q
from django.views.decorators.http import require_GET
# Trang tổng quan Staff – thống kê booking, check-in, tư vấn, khách hàng và booking gần đây

from .common import *

@csrf_exempt
def send_customer_chat(request):
    """View send customer chat, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    if request.method == "POST":
        try:
            data = json.loads(request.body)
            text = data.get("message", "").strip()
            if not text:
                return JsonResponse(
                    {"status": "error", "message": "Nội dung rỗng"}, status=400
                )

            user = _get_current_customer(request)
            booking_id = data.get("booking_id")
            booking = (
                user.bookings.exclude(status=Booking.Status.CANCELLED)
                .filter(pk=booking_id).first()
                if user and booking_id
                else None
            )
            villa_booking = (
                VillaBooking.objects.filter(
                    pk=booking_id,
                    customer=user,
                ).exclude(status=VillaBooking.Status.CANCELLED).first()
                if user and booking_id and booking is None
                else None
            )
            if booking_id and booking is None and villa_booking is None:
                return JsonResponse(
                    {"status": "error", "message": "Đơn đặt phòng không hợp lệ."},
                    status=403,
                )
            room = _get_or_create_customer_room(
                request,
                booking=booking,
                booking_id=booking_id,
            )
            if room is None:
                return JsonResponse(
                    {"status": "error", "message": "Bạn cần có đơn đặt phòng hợp lệ để chat."},
                    status=403,
                )

            # Tạo tin nhắn khách hàng và cập nhật thời gian phòng
            msg = ChatMessage.objects.create(
                room=room, sender=user, is_from_customer=True, message=text
            )
            room.updated_at = timezone.now()
            room.save()

            intent = parse_intent(text)
            if intent == "handoff_staff":
                room.mode = ChatRoom.Mode.STAFF
                reply_text = (
                    "Dạ, Lumina đã chuyển tin nhắn của bạn đến nhân viên. "
                    "Vui lòng chờ một lát để được phản hồi. "
                    "Nếu cần gấp, vui lòng gọi 07754169690 để được trả lời nhanh nhất."
                )
            elif intent == "fallback":
                room.mode = ChatRoom.Mode.STAFF
                reply_text = (
                    "Dạ, câu hỏi này cần nhân viên hỗ trợ thêm. Vui lòng chờ một lát, "
                    "nhân viên sẽ trả lời trong chat. Nếu cần gấp, vui lòng gọi "
                    "07754169690 để được trả lời nhanh nhất."
                )
            else:
                reply_text, _ = generate_bot_response(room, text)

            ChatMessage.objects.create(
                room=room,
                sender=None,
                is_from_customer=False,
                message=reply_text,
            )
            room.updated_at = timezone.now()
            room.save(update_fields=("mode", "updated_at"))

            # Fetch tất cả tin nhắn trong room để trả về ngay cho client
            messages = ChatMessage.objects.filter(room=room).order_by("created_at")
            msg_data = []
            for m in messages:
                msg_data.append(
                    {
                        "id": m.id,
                        "message": m.message,
                        "is_from_customer": m.is_from_customer,
                        "created_at": m.created_at.strftime("%H:%M %d/%m/%Y"),
                        "time_short": m.created_at.strftime("%H:%M %d/%m/%Y"),
                    }
                )

            return JsonResponse(
                {
                    "status": "ok",
                    "room_id": room.id,
                    "room_mode": room.mode,
                    "room_title": room.conversation_title,
                    "messages": msg_data,
                }
            )
        except Exception as e:
            return JsonResponse({"status": "error", "message": str(e)}, status=500)

    return JsonResponse(
        {"status": "error", "message": "Method not allowed"}, status=405
    )


# Trả về danh sách tin nhắn hiện tại của khách hàng cho widget chat.

def get_customer_chat_messages(request):
    """
    API cho widget phía Khách hàng lấy danh sách tin nhắn hiện tại
    """
    room = _get_or_create_customer_room(request)
    if room is None:
        return JsonResponse(
            {"status": "error", "message": "Bạn cần có đơn đặt phòng hợp lệ để chat."},
            status=403,
        )

    messages = ChatMessage.objects.filter(room=room).order_by("created_at")
    msg_data = []
    for m in messages:
        msg_data.append(
            {
                "id": m.id,
                "message": m.message,
                "is_from_customer": m.is_from_customer,
                "created_at": m.created_at.strftime("%H:%M %d/%m/%Y"),
                "time_short": m.created_at.strftime("%H:%M %d/%m/%Y"),
            }
        )

    return JsonResponse(
        {
            "status": "ok",
            "room_id": room.id,
            "room_mode": room.mode,
            "room_title": room.conversation_title,
            "messages": msg_data,
        }
    )


# Hiển thị phòng chat và xử lý tin nhắn trả lời của nhân viên.

# ============================================================
# DANH SÁCH CHAT - NHÂN VIÊN
# ============================================================

@staff_required
def staff_consultations(request, room_id=None):

    """View staff consultations, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    rooms = (
        ChatRoom.objects.filter(
            messages__isnull=False
        )
        .annotate(
            unread_count=Count(
                "messages",
                filter=Q(
                    messages__is_from_customer=True,
                    messages__is_read=False,
                ),
                distinct=True,
            )
        )
        .distinct()
        .order_by("-updated_at")
    )

    active_room = None
    messages_list = []

    if room_id:
        active_room = get_object_or_404(
            ChatRoom,
            pk=room_id,
        )

    # Xử lý yêu cầu POST
    if request.method == "POST" and active_room:

        action = request.POST.get("action", "")

        # Chuyển chế độ Chatbot / Nhân viên
        if action == "toggle_mode":

            new_mode = request.POST.get("mode", "")

            if new_mode in [
                ChatRoom.Mode.BOT,
                ChatRoom.Mode.STAFF,
            ]:

                active_room.mode = new_mode
                active_room.updated_at = timezone.now()

                active_room.save(
                    update_fields=["mode", "updated_at"]
                )

                if request.headers.get(
                    "x-requested-with"
                ) == "XMLHttpRequest":

                    return JsonResponse({
                        "status": "ok",
                        "mode": active_room.mode,
                    })

                return redirect(
                    "staff-consultations-detail",
                    room_id=active_room.pk,
                )

        # Nhân viên gửi tin nhắn
        reply_text = request.POST.get(
            "message", ""
        ).strip()

        if reply_text:

            staff_user = _get_current_staff(request)

            ChatMessage.objects.create(
                room=active_room,
                sender=staff_user,
                is_from_customer=False,
                message=reply_text,
            )

            active_room.mode = ChatRoom.Mode.STAFF
            active_room.updated_at = timezone.now()

            active_room.save(
                update_fields=["mode", "updated_at"]
            )

            if request.headers.get(
                "x-requested-with"
            ) == "XMLHttpRequest":

                return JsonResponse({
                    "status": "ok",
                })

            return redirect(
                "staff-consultations-detail",
                room_id=active_room.pk,
            )

    # Nhân viên mở hội thoại để đọc
    if active_room:

        ChatMessage.objects.filter(
            room=active_room,
            is_from_customer=True,
            is_read=False,
        ).update(
            is_read=True
        )

        messages_list = (
            ChatMessage.objects.filter(
                room=active_room
            )
            .select_related("sender")
            .order_by("created_at", "id")
        )

    return render(
        request,
        "staff/tu_van_khach_hang.html",
        {
            "rooms": rooms,
            "active_room": active_room,
            "messages": messages_list,
        },
    )


# ============================================================
# API LẤY TIN NHẮN THEO PHÒNG CHAT
# ============================================================

@staff_required
@require_GET
def api_get_room_messages(request, room_id):

    """View api get room messages, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    room = get_object_or_404(
        ChatRoom,
        pk=room_id,
    )

    # Nhân viên đang xem cuộc trò chuyện
    # nên đánh dấu các tin khách gửi là đã đọc.
    ChatMessage.objects.filter(
        room=room,
        is_from_customer=True,
        is_read=False,
    ).update(
        is_read=True
    )

    chat_messages = (
        ChatMessage.objects.filter(room=room)
        .select_related("sender")
        .order_by("created_at", "id")
    )

    msg_data = []

    for msg in chat_messages:

        if msg.is_from_customer:

            sender_name = room.display_name

        elif msg.sender:

            sender_name = (
                getattr(msg.sender, "full_name", "")
                or msg.sender.get_full_name()
                or msg.sender.username
            )

        else:

            sender_name = (
                "Lumina Chatbot 🤖"
                if room.mode == ChatRoom.Mode.BOT
                else "Nhân viên"
            )

        msg_data.append({
            "id": msg.id,
            "message": msg.message,
            "is_from_customer": msg.is_from_customer,
            "sender_name": sender_name,
            "created_at": msg.created_at.strftime(
                "%H:%M %d/%m/%Y"
            ),
        })

    return JsonResponse({
        "status": "ok",
        "room_id": room.pk,
        "room_mode": room.mode,
        "customer_name": room.display_name,
        "customer_phone": room.display_phone,
        "messages": msg_data,
    })


# ============================================================
# API ĐẾM TIN NHẮN CHƯA ĐỌC - GIỐNG ZALO
# ============================================================

@staff_required
@require_GET
def api_staff_unread_messages(request):

    """View api staff unread messages, tiếp nhận request, xử lý dữ liệu và trả response cho giao diện."""
    rooms = (
        ChatRoom.objects.filter(
            messages__isnull=False
        )
        .annotate(
            unread_count=Count(
                "messages",
                filter=Q(
                    messages__is_from_customer=True,
                    messages__is_read=False,
                ),
                distinct=True,
            )
        )
        .distinct()
        .order_by("-updated_at")
    )

    room_data = []

    for room in rooms:

        room_data.append({
            "room_id": room.pk,
            "name": room.display_name,
            "mode": room.mode,
            "updated_at": (
                room.updated_at.strftime("%H:%M %d/%m")
                if room.updated_at
                else ""
            ),
            "unread_count": room.unread_count,
        })

    return JsonResponse({
        "status": "ok",
        "total_unread": sum(
            room["unread_count"]
            for room in room_data
        ),
        "rooms": room_data,
    })

# Trả về tin nhắn của một phòng chat cho giao diện nhân viên.

@staff_required
def api_get_room_messages(request, room_id):
    """
    API cho màn hình Nhân viên tự động fetch tin nhắn mới theo room_id
    """
    room = get_object_or_404(ChatRoom, id=room_id)
    messages = ChatMessage.objects.filter(room=room).order_by("created_at")

    msg_data = []
    for m in messages:
        sender_name = ""
        if m.is_from_customer:
            sender_name = room.display_name
        else:
            if m.sender:
                sender_name = (
                    getattr(m.sender, "full_name", "")
                    or m.sender.get_full_name()
                    or m.sender.username
                )
            else:
                sender_name = (
                    "Lumina Chatbot 🤖"
                    if room.mode == ChatRoom.Mode.BOT
                    else "Nhân viên"
                )

        msg_data.append(
            {
                "id": m.id,
                "message": m.message,
                "is_from_customer": m.is_from_customer,
                "sender_name": sender_name,
                "created_at": m.created_at.strftime("%H:%M %d/%m/%Y"),
            }
        )

    return JsonResponse(
        {
            "status": "ok",
            "room_id": room.id,
            "room_mode": room.mode,
            "customer_name": room.display_name,
            "customer_phone": room.display_phone,
            "messages": msg_data,
        }
    )
