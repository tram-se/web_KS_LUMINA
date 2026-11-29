from django.urls import path

from .views.bulk_actions import admin_bulk_approve
from .views.dashboard import admin_home
from .views.reports import admin_booking_report

urlpatterns = [
    path("admin-panel/", admin_home, name="admin-home"),
    path(
        "admin-panel/bao-cao-dat-phong/",
        admin_booking_report,
        name="admin-booking-report",
    ),
    path(
        "admin-panel/duyet-don-hang-loat/",
        admin_bulk_approve,
        name="admin-bulk-approve",
    ),
]
