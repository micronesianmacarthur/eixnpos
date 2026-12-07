import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Widget",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("name", models.CharField(max_length=50)),
            ],
        ),
        migrations.CreateModel(
            name="WidgetAuditEntry",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "at",
                    models.DateTimeField(
                        default=django.utils.timezone.now, help_text="When it happened, UTC."
                    ),
                ),
                (
                    "action",
                    models.CharField(
                        help_text="Stable snake_case verb: created, updated, archived, posted, …",
                        max_length=64,
                    ),
                ),
                (
                    "field",
                    models.CharField(
                        help_text="The changed field; null for row-level actions.",
                        max_length=100,
                        null=True,
                    ),
                ),
                (
                    "old_value",
                    models.TextField(
                        help_text="The value before the change, as text; null when absent.",
                        null=True,
                    ),
                ),
                (
                    "new_value",
                    models.TextField(
                        help_text="The value after the change, as text; null when cleared.",
                        null=True,
                    ),
                ),
                (
                    "reason",
                    models.CharField(
                        help_text="Required by the service where the PRD demands a reason.",
                        max_length=500,
                        null=True,
                    ),
                ),
                (
                    "actor",
                    models.ForeignKey(
                        help_text="The signed-in account that performed the action.",
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "subject",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="audit_entries",
                        to="audit_test.widget",
                    ),
                ),
            ],
            options={
                "abstract": False,
            },
        ),
    ]
