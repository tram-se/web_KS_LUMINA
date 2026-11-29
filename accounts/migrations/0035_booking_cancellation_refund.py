from django.db import migrations, models
import django.db.models.deletion


def copy_paid_amount(apps, schema_editor):
    Booking = apps.get_model("accounts", "Booking")
    Booking.objects.filter(payment_status="PAID").update(
        paid_amount=models.F("total_price")
    )


class Migration(migrations.Migration):
    dependencies = [("accounts", "0034_merge_chat_rooms_per_room")]

    operations = [
        migrations.AddField(
            model_name="booking",
            name="cancelled_at",
            field=models.DateTimeField(blank=True, null=True, verbose_name="Thời điểm hủy"),
        ),
        migrations.AddField(
            model_name="booking",
            name="cancellation_reason",
            field=models.TextField(blank=True, verbose_name="Lý do hủy"),
        ),
        migrations.AddField(
            model_name="booking",
            name="cancelled_by",
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name="cancelled_bookings", to="accounts.user",
                verbose_name="Người thực hiện hủy",
            ),
        ),
        migrations.AddField(
            model_name="booking",
            name="paid_amount",
            field=models.DecimalField(decimal_places=0, default=0, max_digits=12, verbose_name="Số tiền đã thanh toán thực tế"),
        ),
        migrations.AddField(
            model_name="booking",
            name="refund_amount",
            field=models.DecimalField(decimal_places=0, default=0, max_digits=12, verbose_name="Số tiền cần hoàn"),
        ),
        migrations.AddField(
            model_name="booking",
            name="refund_rate",
            field=models.DecimalField(decimal_places=2, default=0, max_digits=5, verbose_name="Tỷ lệ hoàn tiền (%)"),
        ),
        migrations.AddField(
            model_name="booking",
            name="refund_status",
            field=models.CharField(
                choices=[("NONE", "Không được hoàn tiền"), ("PENDING", "Chờ hoàn tiền"), ("REFUNDED", "Đã hoàn tiền")],
                default="NONE", max_length=20, verbose_name="Trạng thái hoàn tiền",
            ),
        ),
        migrations.AddField(
            model_name="booking",
            name="refunded_at",
            field=models.DateTimeField(blank=True, null=True, verbose_name="Thời điểm hoàn tiền"),
        ),
        migrations.AddField(
            model_name="booking",
            name="refunded_by",
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name="refunded_bookings", to="accounts.user",
                verbose_name="Nhân viên xác nhận hoàn",
            ),
        ),
        migrations.RunPython(copy_paid_amount, migrations.RunPython.noop),
    ]
