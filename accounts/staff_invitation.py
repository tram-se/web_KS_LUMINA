from django.conf import settings
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.core.mail import EmailMultiAlternatives
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.crypto import get_random_string
from django.utils.html import format_html
from django.utils.http import (
    base36_to_int,
    urlsafe_base64_encode,
)

from accounts.models import User


# ============================================================
# TOKEN XÁC NHẬN EMAIL STAFF
# ============================================================

class StaffInvitationTokenGenerator(PasswordResetTokenGenerator):

    def _make_hash_value(self, user, timestamp):
        return (
            f"{user.pk}"
            f"{user.password}"
            f"{timestamp}"
            f"{user.email}"
            f"{user.email_verified}"
            f"{user.is_active}"
            f"{user.invitation_sent_at}"
        )

    def check_token(self, user, token):

        # Kiểm tra token có hợp lệ không
        if not super().check_token(user, token):
            return False

        try:
            timestamp = base36_to_int(
                token.split("-")[0]
            )

        except (TypeError, ValueError, IndexError):
            return False

        # Tính thời gian tồn tại của token
        age = self._num_seconds(self._now()) - timestamp

        # Mặc định liên kết có hiệu lực 24 giờ
        timeout = getattr(
            settings,
            "STAFF_INVITATION_TIMEOUT",
            86400,
        )

        return 0 <= age <= timeout


staff_invitation_token = StaffInvitationTokenGenerator()


# ============================================================
# GỬI EMAIL MỜI NHÂN VIÊN
# ============================================================

def send_staff_invitation(
    request,
    user,
    initial_password=None,
):

    # ========================================================
    # 1. KIỂM TRA TÀI KHOẢN
    # ========================================================

    if user.role != User.Role.STAFF:
        raise ValueError(
            "Chỉ gửi lời mời cho tài khoản Staff."
        )

    if user.email_verified or user.is_active:
        raise ValueError(
            "Tài khoản Staff đã được kích hoạt."
        )

    if not user.email:
        raise ValueError(
            "Nhân viên chưa có địa chỉ email."
        )

    reset_password = initial_password is None
    previous_password = user.password
    if reset_password:
        initial_password = get_random_string(16)
        user.set_password(initial_password)

    # ========================================================
    # 2. GHI NHẬN THỜI GIAN TẠO LỜI MỜI
    # ========================================================

    previous_invitation_sent_at = user.invitation_sent_at
    user.invitation_sent_at = timezone.now()

    update_fields = ["invitation_sent_at"]
    if reset_password:
        update_fields.append("password")
    user.save(update_fields=update_fields)

    # ========================================================
    # 3. TẠO TOKEN XÁC NHẬN
    # ========================================================

    uid = urlsafe_base64_encode(
        force_bytes(user.pk)
    )

    token = staff_invitation_token.make_token(user)

    # ========================================================
    # 4. TẠO LIÊN KẾT XÁC NHẬN
    # ========================================================

    activation_url = request.build_absolute_uri(
        reverse(
            "staff-activate",
            kwargs={
                "uidb64": uid,
                "token": token,
            },
        )
    )

    # ========================================================
    # 5. THÔNG TIN ĐĂNG NHẬP
    # ========================================================

    username = user.username
    password_display = initial_password

    staff_name = (
        user.full_name
        or user.username
    )

    account_information = (
        f"Tên đăng nhập: {username}\n"
        f"Mật khẩu: {password_display}\n"
    )

    # ========================================================
    # 6. TIÊU ĐỀ EMAIL
    # ========================================================

    subject = (
        "Lumina Hotel - Thông tin tài khoản nhân viên"
    )

    # ========================================================
    # 7. EMAIL DẠNG VĂN BẢN
    # ========================================================

    text_message = (
        f"Xin chào {staff_name},\n\n"

        "Quản trị viên Lumina Hotel đã tạo "
        "tài khoản nhân viên cho bạn.\n\n"

        "THÔNG TIN ĐĂNG NHẬP\n"
        "------------------------------\n"

        f"{account_information}\n"

        "Vui lòng nhấn vào liên kết dưới đây "
        "để xác nhận đã nhận tài khoản:\n\n"

        f"{activation_url}\n\n"

        "Sau khi xác nhận, tài khoản nhân viên "
        "sẽ được kích hoạt và bạn có thể đăng nhập.\n\n"

        "Liên kết có hiệu lực trong 24 giờ.\n\n"

        "Vui lòng bảo mật thông tin đăng nhập "
        "và đổi mật khẩu sau khi đăng nhập.\n\n"

        "Trân trọng,\n"
        "Lumina Hotel"
    )

    # ========================================================
    # 8. EMAIL HTML - GIAO DIỆN LUMINA HOTEL
    # ========================================================

    html_message = format_html(
        """
        <div style="
            margin:0;
            padding:35px 15px;
            background:#f4f6f5;
            font-family:Arial,Helvetica,sans-serif;
        ">

            <table
                role="presentation"
                align="center"
                width="100%"
                cellpadding="0"
                cellspacing="0"
                style="
                    max-width:560px;
                    background:#ffffff;
                    border-collapse:collapse;
                    border:1px solid #e5e9e8;
                "
            >

                <!-- HEADER -->

                <tr>
                    <td style="
                        padding:40px 25px;
                        text-align:center;
                        background:#193c4b;
                    ">

                        <h1 style="
                            margin:0;
                            color:#ffffff;
                            font-family:Georgia,serif;
                            font-size:30px;
                            font-weight:normal;
                            letter-spacing:3px;
                        ">
                            LUMINA HOTEL
                        </h1>

                        <p style="
                            margin:12px 0 0;
                            color:#d9bd88;
                            font-size:11px;
                            letter-spacing:2px;
                        ">
                            STAFF ACCOUNT INVITATION
                        </p>

                    </td>
                </tr>

                <!-- NỘI DUNG EMAIL -->

                <tr>
                    <td style="padding:35px 32px;">

                        <h2 style="
                            margin:0 0 24px;
                            color:#193c4b;
                            font-family:Georgia,serif;
                            font-size:24px;
                            font-weight:normal;
                        ">
                            Xác nhận tài khoản nhân viên
                        </h2>

                        <p style="
                            color:#475569;
                            font-size:14px;
                            line-height:1.8;
                        ">
                            Xin chào <strong>{}</strong>,
                        </p>

                        <p style="
                            color:#475569;
                            font-size:14px;
                            line-height:1.8;
                        ">
                            Quản trị viên Lumina Hotel đã tạo
                            tài khoản nhân viên cho bạn.

                            Dưới đây là thông tin đăng nhập
                            được Admin cấp:
                        </p>

                        <!-- THÔNG TIN TÀI KHOẢN -->

                        <table
                            role="presentation"
                            width="100%"
                            cellpadding="12"
                            cellspacing="0"
                            style="
                                margin:24px 0;
                                background:#f5f8f7;
                                border:1px solid #e3e9e7;
                                border-collapse:collapse;
                            "
                        >

                            <tr>
                                <td style="
                                    color:#64748b;
                                    font-size:13px;
                                    width:40%;
                                    border-bottom:1px solid #e3e9e7;
                                ">
                                    Tên đăng nhập
                                </td>

                                <td style="
                                    color:#193c4b;
                                    font-size:15px;
                                    font-weight:bold;
                                    border-bottom:1px solid #e3e9e7;
                                ">
                                    {}
                                </td>
                            </tr>

                            <tr>
                                <td style="
                                    color:#64748b;
                                    font-size:13px;
                                ">
                                    Mật khẩu
                                </td>

                                <td style="
                                    color:#193c4b;
                                    font-size:15px;
                                    font-weight:bold;
                                    overflow-wrap:anywhere;
                                ">
                                    {}
                                </td>
                            </tr>

                        </table>

                        <p style="
                            color:#475569;
                            font-size:14px;
                            line-height:1.8;
                        ">
                            Vui lòng nhấn vào nút bên dưới
                            để xác nhận bạn đã nhận được
                            tài khoản nhân viên.
                        </p>

                        <!-- NÚT XÁC NHẬN -->

                        <table
                            role="presentation"
                            align="center"
                            cellpadding="0"
                            cellspacing="0"
                            style="margin:30px auto;"
                        >

                            <tr>
                                <td
                                    align="center"
                                    bgcolor="#193c4b"
                                    style="
                                        border-radius:5px;
                                    "
                                >

                                    <a
                                        href="{}"
                                        target="_blank"
                                        style="
                                            display:inline-block;
                                            padding:16px 30px;
                                            background:#193c4b;
                                            color:#ffffff;
                                            font-size:13px;
                                            font-weight:bold;
                                            text-decoration:none;
                                            letter-spacing:1px;
                                            border-radius:5px;
                                        "
                                    >
                                        XÁC NHẬN TÀI KHOẢN
                                    </a>

                                </td>
                            </tr>

                        </table>

                        <!-- THÔNG BÁO -->

                        <div style="
                            padding:15px;
                            background:#fffaf0;
                            border-left:3px solid #d9bd88;
                            margin-top:20px;
                        ">

                            <p style="
                                margin:0;
                                color:#795d30;
                                font-size:12px;
                                line-height:1.8;
                            ">
                                Liên kết xác nhận có hiệu lực
                                trong 24 giờ.

                                Sau khi xác nhận thành công,
                                tài khoản của bạn sẽ được kích hoạt.
                            </p>

                        </div>

                        <p style="
                            margin-top:25px;
                            color:#64748b;
                            font-size:12px;
                            line-height:1.8;
                        ">
                            Vì lý do bảo mật, vui lòng không
                            chia sẻ thông tin đăng nhập với
                            người khác và đổi mật khẩu sau
                            lần đăng nhập đầu tiên.
                        </p>

                        <p style="
                            margin-top:30px;
                            color:#475569;
                            font-size:13px;
                            line-height:1.8;
                        ">
                            Trân trọng,<br>
                            <strong>Lumina Hotel</strong>
                        </p>

                    </td>
                </tr>

                <!-- FOOTER -->

                <tr>
                    <td style="
                        padding:22px;
                        text-align:center;
                        background:#f5f8f7;
                        border-top:1px solid #e3e9e7;
                    ">

                        <p style="
                            margin:0;
                            color:#64748b;
                            font-size:11px;
                            line-height:1.7;
                        ">
                            LUMINA HOTEL<br>
                            Hệ thống quản lý khách sạn
                        </p>

                        <p style="
                            margin:8px 0 0;
                            color:#94a3b8;
                            font-size:10px;
                        ">
                            Đây là email được gửi tự động.
                            Vui lòng không trả lời email này.
                        </p>

                    </td>
                </tr>

            </table>

        </div>
        """,
        staff_name,
        username,
        password_display,
        activation_url,
    )

    # ========================================================
    # 9. TẠO EMAIL
    # ========================================================

    email = EmailMultiAlternatives(
        subject=subject,
        body=text_message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[user.email],
    )

    # Đính kèm nội dung HTML
    email.attach_alternative(
        html_message,
        "text/html",
    )

    # ========================================================
    # 10. GỬI EMAIL QUA GMAIL SMTP
    # ========================================================

    try:
        result = email.send(fail_silently=False)
    except Exception:
        user.invitation_sent_at = previous_invitation_sent_at
        user.password = previous_password
        user.save(update_fields=["invitation_sent_at", "password"])
        raise

    if result != 1:
        user.invitation_sent_at = previous_invitation_sent_at
        if reset_password:
            user.password = previous_password
        update_fields = ["invitation_sent_at"]
        if reset_password:
            update_fields.append("password")
        user.save(update_fields=update_fields)
        raise RuntimeError(
            "Máy chủ SMTP chưa xác nhận gửi email."
        )

    return result