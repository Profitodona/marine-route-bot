from contextlib import contextmanager
from dataclasses import asdict, replace
import json
from pathlib import Path
import sqlite3

from .model import RouteError, RouteSpec


class Storage:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS workspaces (
                    owner INTEGER PRIMARY KEY,
                    draft TEXT,
                    logo BLOB
                );
                CREATE TABLE IF NOT EXISTS routes (
                    id INTEGER PRIMARY KEY,
                    owner INTEGER NOT NULL,
                    name_key TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    UNIQUE(owner, name_key)
                );
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _read(payload: str) -> RouteSpec:
        body = json.loads(payload)
        for field in ("codes", "directions", "terminals"):
            if field in body:
                body[field] = tuple(body[field])
        return RouteSpec(**body)

    def draft(self, owner: int) -> RouteSpec:
        with self.connect() as db:
            row = db.execute("SELECT draft FROM workspaces WHERE owner = ?", (owner,)).fetchone()
        if row and row[0]:
            return self._read(row[0])
        raise RouteError("Отправьте список портов или откройте сохранённый маршрут через /open.")

    def set_draft(self, owner: int, spec: RouteSpec):
        with self.connect() as db:
            db.execute("""INSERT INTO workspaces (owner, draft) VALUES (?, ?)
                          ON CONFLICT(owner) DO UPDATE SET draft = excluded.draft""",
                       (owner, json.dumps(asdict(spec), ensure_ascii=False)))

    def logo(self, owner: int) -> bytes | None:
        with self.connect() as db:
            row = db.execute("SELECT logo FROM workspaces WHERE owner = ?", (owner,)).fetchone()
        return row[0] if row else None

    def set_logo(self, owner: int, logo: bytes | None):
        with self.connect() as db:
            db.execute("""INSERT INTO workspaces (owner, logo) VALUES (?, ?)
                          ON CONFLICT(owner) DO UPDATE SET logo = excluded.logo""", (owner, logo))

    def save(self, owner: int, name: str) -> int:
        name = " ".join(name.split())
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT draft FROM workspaces WHERE owner = ?", (owner,)).fetchone()
            if not row or not row[0]:
                raise RouteError("Сначала создайте или откройте маршрут.")
            spec = replace(self._read(row[0]), name=name)
            sql = """INSERT INTO routes (owner, name_key, payload) VALUES (?, ?, ?)
                     ON CONFLICT(owner, name_key) DO UPDATE SET payload = excluded.payload RETURNING id"""
            payload = json.dumps(asdict(spec), ensure_ascii=False)
            route_id = db.execute(sql, (owner, name.casefold(), payload)).fetchone()[0]
            db.execute("UPDATE workspaces SET draft = ? WHERE owner = ?", (payload, owner))
        return route_id

    def get(self, owner: int, route_id: int) -> RouteSpec:
        with self.connect() as db:
            row = db.execute("SELECT payload FROM routes WHERE owner = ? AND id = ?",
                             (owner, route_id)).fetchone()
        if not row:
            raise RouteError(f"Маршрут №{route_id} не найден.")
        return self._read(row[0])

    def list_routes(self, owner: int, page: int = 1) -> list[tuple[int, RouteSpec]]:
        with self.connect() as db:
            rows = db.execute("""SELECT id, payload FROM routes WHERE owner = ?
                                 ORDER BY id DESC LIMIT 20 OFFSET ?""", (owner, 20 * (page - 1)))
            return [(route_id, self._read(payload)) for route_id, payload in rows]

    def delete(self, owner: int, route_id: int):
        with self.connect() as db:
            result = db.execute("DELETE FROM routes WHERE owner = ? AND id = ?", (owner, route_id))
            if not result.rowcount:
                raise RouteError(f"Маршрут №{route_id} не найден.")
