"""Read-only, deterministic full-table checksums and catalog snapshots."""

import hashlib
import json

from psycopg2 import sql


def database_fingerprint(connection):
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"
        )
        tables = [r[0] for r in cursor.fetchall()]
        data = {}
        for table in tables:
            cursor.execute(
                sql.SQL("SELECT row_to_json(t)::text FROM {} t").format(sql.Identifier(table))
            )
            # JSONB key order is not relied upon. Sort records, retain duplicates.
            rows = sorted(
                json.dumps(
                    json.loads(r[0]), sort_keys=True, ensure_ascii=False, separators=(",", ":")
                )
                for r in cursor.fetchall()
            )
            data[table] = {
                "rows": len(rows),
                "sha256": hashlib.sha256("\n".join(rows).encode()).hexdigest(),
            }
        cursor.execute("""SELECT table_name, column_name, data_type, is_nullable, column_default,
                           is_generated, generation_expression, character_maximum_length,
                           numeric_precision, numeric_scale, datetime_precision,
                           is_identity, identity_generation, collation_name
                           FROM information_schema.columns WHERE table_schema='public'
                           ORDER BY table_name, ordinal_position""")
        columns = cursor.fetchall()
        cursor.execute("""SELECT c.relname, con.conname, pg_get_constraintdef(con.oid)
                           FROM pg_constraint con JOIN pg_class c ON c.oid=con.conrelid
                           JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public'
                           ORDER BY c.relname, con.conname""")
        constraints = cursor.fetchall()
    snapshot = {"tables": data, "columns": columns, "constraints": constraints}
    snapshot["sha256"] = hashlib.sha256(
        json.dumps(
            snapshot, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str
        ).encode()
    ).hexdigest()
    return snapshot
