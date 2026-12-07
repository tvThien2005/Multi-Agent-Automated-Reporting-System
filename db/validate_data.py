"""Assert A/B SQL checks and C planted-insight thresholds after seeding."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import psycopg2  # noqa: E402
from dotenv import dotenv_values  # noqa: E402
from db.measure_data import measure, insight_assertions  # noqa: E402


def validate(connection):
    with connection.cursor() as cursor:
        cursor.execute((ROOT / "db/checks/03_validate_data.sql").read_text(encoding="utf-8"))
        checks = [
            {
                "name": n,
                "value": float(v) if v is not None else None,
                "passed": v is not None and low <= v <= high,
            }
            for n, v, low, high in cursor.fetchall()
        ]
    truth, _ = measure(connection)
    checks += [
        {"name": "C_" + key, "passed": value} for key, value in insight_assertions(truth).items()
    ]
    return checks


def main():
    env = dotenv_values(ROOT / ".env")
    with psycopg2.connect(
        host=env.get("POSTGRES_HOST", "localhost"),
        port=env.get("POSTGRES_PORT", "5432"),
        dbname=env.get("POSTGRES_DB", "E-commerce"),
        user=env.get("POSTGRES_USER", "vietreport_reader"),
        password=env.get("POSTGRES_PASSWORD"),
    ) as connection:
        connection.set_session(readonly=True, isolation_level="REPEATABLE READ")
        checks = validate(connection)
    print(json.dumps(checks, indent=2, ensure_ascii=False))
    return int(any(not c["passed"] for c in checks))


if __name__ == "__main__":
    raise SystemExit(main())
