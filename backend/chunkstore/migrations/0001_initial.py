from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True
    dependencies = []

    operations = [
        migrations.RunSQL('CREATE SCHEMA IF NOT EXISTS chunkstore', 'DROP SCHEMA IF EXISTS chunkstore CASCADE'),
        migrations.CreateModel(
            name='Chunk',
            fields=[
                ('hash', models.CharField(max_length=64, primary_key=True, serialize=False)),
                ('size', models.IntegerField()),
                ('stored_size', models.IntegerField()),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('last_ref_at', models.DateTimeField(auto_now_add=True, db_index=True)),
            ],
            options={'db_table': 'chunkstore"."chunk'},
        ),
    ]
