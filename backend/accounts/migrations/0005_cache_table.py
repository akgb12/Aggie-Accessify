from django.core.management import call_command
from django.db import migrations


def make_cache_table(apps, schema_editor):
    # The table sign-in limits are counted in (settings.CACHES); does nothing if it is there
    call_command("createcachetable", database=schema_editor.connection.alias, verbosity=0)


class Migration(migrations.Migration):
    dependencies = [("accounts", "0004_key_spend_so_far")]

    operations = [migrations.RunPython(make_cache_table, migrations.RunPython.noop)]
