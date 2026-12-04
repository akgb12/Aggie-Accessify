from django.db import migrations
from django.db.models import Sum


def count_spend_so_far(apps, schema_editor):
    # The key has already paid for every run made before spending was kept in one place
    KeyBudget = apps.get_model("accounts", "KeyBudget")
    Run = apps.get_model("projects", "Run")
    spent = Run.objects.aggregate(total=Sum("cost_usd"))["total"] or 0
    KeyBudget.objects.update_or_create(pk=1, defaults={"spent_usd": spent})


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0003_admin_dashboard"),
        ("projects", "0007_file_version_edits"),
    ]

    operations = [migrations.RunPython(count_spend_so_far, migrations.RunPython.noop)]
