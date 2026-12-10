"""Row-level security on the catalog. The runtime role sees only rows of the
user set per request in `app.user_id` (vault.middleware.RLSContextMiddleware).
The owner role (migrations, maintenance worker) is the table owner and is not
subject to these policies."""
from django.db import migrations

OWNED = ('folder', 'file', 'upload_session')

FORWARD = ['''
CREATE OR REPLACE FUNCTION catalog.current_user_id() RETURNS bigint
LANGUAGE sql STABLE AS $$ SELECT NULLIF(current_setting('app.user_id', true), '')::bigint $$
''']
for table in OWNED:
    FORWARD += [
        f'ALTER TABLE catalog.{table} ENABLE ROW LEVEL SECURITY',
        f'CREATE POLICY owner_isolation ON catalog.{table} '
        f'USING (owner_id = catalog.current_user_id()) WITH CHECK (owner_id = catalog.current_user_id())',
    ]
FORWARD += [
    'ALTER TABLE catalog.file_chunk ENABLE ROW LEVEL SECURITY',
    'CREATE POLICY owner_isolation ON catalog.file_chunk '
    'USING (EXISTS (SELECT 1 FROM catalog.file f WHERE f.id = file_id)) '
    'WITH CHECK (EXISTS (SELECT 1 FROM catalog.file f WHERE f.id = file_id))',
    'ALTER TABLE catalog.upload_session_chunk ENABLE ROW LEVEL SECURITY',
    'CREATE POLICY owner_isolation ON catalog.upload_session_chunk '
    'USING (EXISTS (SELECT 1 FROM catalog.upload_session s WHERE s.id = session_id)) '
    'WITH CHECK (EXISTS (SELECT 1 FROM catalog.upload_session s WHERE s.id = session_id))',
]

BACKWARD = []
for table in OWNED + ('file_chunk', 'upload_session_chunk'):
    BACKWARD += [
        f'DROP POLICY IF EXISTS owner_isolation ON catalog.{table}',
        f'ALTER TABLE catalog.{table} DISABLE ROW LEVEL SECURITY',
    ]
BACKWARD.append('DROP FUNCTION IF EXISTS catalog.current_user_id()')


class Migration(migrations.Migration):
    dependencies = [('vault', '0002_initial')]

    operations = [migrations.RunSQL(FORWARD, BACKWARD)]
