from django.contrib.postgres.operations import TrigramExtension
from django.db import migrations


class Migration(migrations.Migration):
    initial = True
    dependencies = []

    operations = [
        migrations.RunSQL('CREATE SCHEMA IF NOT EXISTS catalog', 'DROP SCHEMA IF EXISTS catalog CASCADE'),
        TrigramExtension(),
    ]
