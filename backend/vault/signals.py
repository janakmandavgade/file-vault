"""After every migrate, give the runtime role (DB_APP_ROLE) access to the
tables. Migrations run as the owner role; the app role only reads/writes rows
and is subject to row-level security."""
import logging

from django.conf import settings
from django.db import connection
from django.db.models.signals import post_migrate
from django.dispatch import receiver

logger = logging.getLogger(__name__)

SCHEMAS = ('public', 'catalog', 'chunkstore')


@receiver(post_migrate)
def grant_app_role(sender, **kwargs):
    if sender.name != 'vault' or connection.vendor != 'postgresql':
        return
    role = settings.DB_APP_ROLE
    with connection.cursor() as cursor:
        cursor.execute('SELECT 1 FROM pg_roles WHERE rolname = %s', [role])
        if cursor.fetchone() is None:
            logger.info('Role %s does not exist; skipping grants', role)
            return
        cursor.execute('SELECT current_user')
        if cursor.fetchone()[0] == role:
            return
        quoted = connection.ops.quote_name(role)
        for schema in SCHEMAS:
            cursor.execute(f'GRANT USAGE ON SCHEMA {schema} TO {quoted}')
            cursor.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {schema} TO {quoted}')
            cursor.execute(f'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA {schema} TO {quoted}')
        cursor.execute(f'GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA catalog TO {quoted}')
