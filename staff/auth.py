from django.contrib import messages
from django.contrib.auth import authenticate
from django.contrib.auth.forms import AuthenticationForm

from django.db import transaction

from django.shortcuts import redirect, render

from django.utils import timezone
from django.utils.encoding import force_str
from django.utils.http import urlsafe_base64_decode

from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_http_methods

from accounts.models import User

from accounts.staff_invitation import staff_invitation_token


# ============================================================
# ĐĂNG NHẬP NHÂN VIÊN
# ============================================================

@never_cache
@ensure_csrf_cookie
def staff_login(request):

    form = AuthenticationForm(
        request,
        data=request.POST or None
    )

    if request.method == "POST" and form.is_valid():

        user = authenticate(
            request,
            username=form.cleaned_data["username"],
            password=form.cleaned_data["password"],
        )

        # Kiểm tra tài khoản thuộc khu vực Staff
        if (
            user
            and user.role == User.Role.STAFF
            and user.is_active
        ):

            # Kiểm tra nhân viên đã xác nhận email chưa
            if not user.email_verified:

                form.add_error(
                    None,
                    (
                        "Tài khoản của bạn chưa xác nhận email. "
                        "Vui lòng kiểm tra email mời từ Lumina Hotel."
                    )
                )

            else:

                request.session.cycle_key()

                request.session["staff_user_id"] = user.pk

                messages.success(
                    request,
                    "Đăng nhập khu vực Staff thành công."
                )

                return redirect("staff-home")

        else:

            form.add_error(
                None,
                (
                    "Tài khoản hoặc mật khẩu không hợp lệ, "
                    "hoặc tài khoản chưa được kích hoạt."
                )
            )

    return render(
        request,
        "accounts/dang_nhap.html",
        {
            "form": form,
            "login_area": "Staff",
        },
    )


# ============================================================
# KHÓA CHỨC NĂNG TỰ ĐĂNG KÝ STAFF
# Chỉ Admin mới được tạo tài khoản nhân viên
# ============================================================

@never_cache
def staff_register(request):

    messages.warning(
        request,
        (
            "Nhân viên không thể tự đăng ký tài khoản. "
            "Vui lòng liên hệ Quản trị viên Lumina Hotel "
            "để được cấp tài khoản và gửi email kích hoạt."
        )
    )

    return redirect("staff-login")


# ============================================================
# XÁC NHẬN EMAIL NHÂN VIÊN
# ============================================================

@never_cache
@require_http_methods(["GET", "POST"])
@ensure_csrf_cookie
def staff_activate(request, uidb64, token):

    # ----------------------------------------------------
    # Lấy tài khoản từ mã định danh trong email
    # ----------------------------------------------------

    try:

        uid = force_str(
            urlsafe_base64_decode(uidb64)
        )

        user = User.objects.get(
            pk=uid
        )

    except (
        TypeError,
        ValueError,
        OverflowError,
        User.DoesNotExist,
    ):

        user = None

    # ----------------------------------------------------
    # Kiểm tra liên kết xác nhận
    # ----------------------------------------------------

    valid_link = (
        user is not None
        and user.role == User.Role.STAFF
        and not user.is_active
        and not user.email_verified
        and user.invitation_sent_at is not None
        and staff_invitation_token.check_token(
            user,
            token
        )
    )

    if not valid_link:

        return render(
            request,
            "accounts/kich_hoat_staff.html",
            {
                "valid_link": False,
            },
        )

    # ----------------------------------------------------
    # Nhân viên bấm nút xác nhận
    # ----------------------------------------------------

    if request.method == "POST":

        with transaction.atomic():

            locked_user = (
                User.objects.select_for_update()
                .get(pk=user.pk)
            )

            # Kiểm tra lại để tránh xác nhận hai lần
            token_still_valid = (
                locked_user.role == User.Role.STAFF
                and not locked_user.is_active
                and not locked_user.email_verified
                and staff_invitation_token.check_token(
                    locked_user,
                    token
                )
            )

            if not token_still_valid:

                messages.error(
                    request,
                    (
                        "Liên kết xác nhận đã hết hạn "
                        "hoặc đã được sử dụng."
                    )
                )

                return redirect("staff-login")

            # --------------------------------------------
            # Ghi nhận đã xác nhận email
            # --------------------------------------------

            locked_user.email_verified = True

            # Lưu ngày giờ nhân viên bấm xác nhận
            locked_user.email_verified_at = timezone.now()

            # Kích hoạt tài khoản
            locked_user.is_active = True

            locked_user.save(
                update_fields=[
                    "email_verified",
                    "email_verified_at",
                    "is_active",
                ]
            )

        messages.success(
            request,
            (
                "Xác nhận email thành công! "
                "Tài khoản nhân viên đã được kích hoạt. "
                "Bạn có thể đăng nhập bằng tên đăng nhập "
                "và mật khẩu Admin đã cấp."
            )
        )

        return redirect("staff-login")

    # ----------------------------------------------------
    # GET: Hiển thị trang có nút xác nhận
    # Chưa ghi nhận thời gian tại bước này
    # ----------------------------------------------------

    return render(
        request,
        "accounts/kich_hoat_staff.html",
        {
            "valid_link": True,
            "staff_user": user,
        },
    )


# ============================================================
# ĐĂNG XUẤT NHÂN VIÊN
# ============================================================

@never_cache
def staff_logout(request):

    if request.method == "POST":

        # Xóa session nhân viên
        request.session.pop(
            "staff_user_id",
            None
        )

        messages.success(
            request,
            "Bạn đã đăng xuất khỏi khu vực Staff."
        )

        return redirect("staff-login")

    return render(
        request,
        "accounts/dang_xuat.html",
        {
            "logout_area": "Staff",
            "cancel_url": "/staff/",
        },
    )