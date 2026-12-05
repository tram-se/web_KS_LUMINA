from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0037_remove_booking_momo_order_id_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="booking",
            name="is_walk_in",
            field=models.BooleanField(
                default=False,
                verbose_name="Đặt trực tiếp tại quầy",
            ),
        ),
    ]
