from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0038_booking_is_walk_in"),
    ]

    operations = [
        migrations.AddField(
            model_name="booking",
            name="refund_qr_image",
            field=models.ImageField(
                blank=True,
                null=True,
                upload_to="refund-qr/",
                verbose_name="Mã QR nhận tiền hoàn",
            ),
        ),
    ]
