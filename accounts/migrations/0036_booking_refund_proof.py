from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0035_booking_cancellation_refund")]

    operations = [
        migrations.AddField(
            model_name="booking",
            name="refund_proof",
            field=models.ImageField(
                blank=True,
                null=True,
                upload_to="refund-proofs/",
                verbose_name="Ảnh chứng từ hoàn tiền",
            ),
        ),
    ]
