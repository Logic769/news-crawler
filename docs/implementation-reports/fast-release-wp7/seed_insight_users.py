"""Create synthetic users in an isolated insight DB (passwords via stdin, never logged)."""

from __future__ import annotations

import json
import sys

from app import auth, db
from app.settings import load_settings


def main() -> int:
    users = json.loads(sys.stdin.read() or "[]")
    settings = load_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    db.init_db(settings.db_path)
    conn = db.connect(settings.db_path)
    created: list[str] = []
    existing: list[str] = []
    try:
        for item in users:
            username = str(item["username"])
            row = conn.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
            if row is not None:
                existing.append(username)
                continue
            auth.create_user(
                conn,
                username=username,
                password=str(item["password"]),
                display_name=str(item.get("display_name", username)),
                department=str(item.get("department", "Validation")),
                role=str(item.get("role", "user")),
                must_change_password=False,
            )
            created.append(username)
        conn.commit()
    finally:
        conn.close()
    print(json.dumps({"ok": True, "created": created, "existing": existing}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
