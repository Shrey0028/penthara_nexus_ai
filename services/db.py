"""Database abstraction layer supporting SQLite and Supabase Postgres."""
from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import uuid
from abc import ABC, abstractmethod
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from config import DB_BADGES, AppConfig, load_config
from services.errors import (
    ConflictError,
    DatabaseUnavailable,
    NotFound,
    ValidationError,
)

SCHEMA_SQLITE_PATH = Path(__file__).resolve().parent.parent / "database" / "schema_sqlite.sql"

TABLE_COLUMNS: dict[str, set[str]] = {
    "projects": {
        "id",
        "name",
        "client_name",
        "description",
        "business_objective",
        "requirements",
        "status",
        "approval_status",
        "approval_reason",
        "approved_by_role",
        "approved_at",
        "start_date",
        "target_date",
        "created_at",
        "updated_at",
    },
    "milestones": {
        "id",
        "project_id",
        "name",
        "description",
        "due_date",
        "status",
        "customer_visible",
        "created_at",
        "updated_at",
    },
    "tasks": {
        "id",
        "project_id",
        "milestone_id",
        "title",
        "description",
        "workstream",
        "owner_role",
        "priority",
        "status",
        "progress",
        "estimated_effort",
        "effort_unit",
        "start_date",
        "due_date",
        "acceptance_criteria",
        "customer_visible",
        "blocker_text",
        "blocker_at",
        "blocker_resolved_at",
        "sprint_name",
        "created_at",
        "updated_at",
    },
    "task_dependencies": {
        "id",
        "task_id",
        "depends_on_task_id",
    },
    "project_updates": {
        "id",
        "project_id",
        "author_role",
        "kind",
        "text",
        "visibility",
        "created_at",
    },
    "project_risks": {
        "id",
        "project_id",
        "task_id",
        "milestone_id",
        "title",
        "severity",
        "rule_code",
        "evidence",
        "mitigation",
        "status",
        "created_at",
        "updated_at",
    },
    "activity_logs": {
        "id",
        "project_id",
        "actor_role",
        "action",
        "entity_type",
        "entity_id",
        "details",
        "created_at",
    },
}

JSON_COLUMNS: dict[str, set[str]] = {
    "projects": {"requirements"},
    "tasks": {"acceptance_criteria"},
    "activity_logs": {"details"},
}

BOOL_COLUMNS: dict[str, set[str]] = {
    "milestones": {"customer_visible"},
    "tasks": {"customer_visible"},
}

DATE_COLUMNS: dict[str, set[str]] = {
    "projects": {"start_date", "target_date"},
    "milestones": {"due_date"},
    "tasks": {"start_date", "due_date"},
}

TIMESTAMP_COLUMNS: dict[str, set[str]] = {
    "projects": {"approved_at", "created_at", "updated_at"},
    "milestones": {"created_at", "updated_at"},
    "tasks": {"blocker_at", "blocker_resolved_at", "created_at", "updated_at"},
    "project_updates": {"created_at"},
    "project_risks": {"created_at", "updated_at"},
    "activity_logs": {"created_at"},
}


def new_uuid() -> str:
    return str(uuid.uuid4())


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def utc_today_iso() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _validate_table(table: str) -> None:
    if table not in TABLE_COLUMNS:
        raise ValidationError(f"Unknown table: {table}")


def _validate_columns(table: str, cols: list[str] | set[str]) -> None:
    _validate_table(table)
    allowed = TABLE_COLUMNS[table]
    for col in cols:
        if col not in allowed:
            raise ValidationError(f"Unknown column '{col}' for table '{table}'")


def _normalize_date_val(val: Any) -> str | None:
    if val is None or val == "":
        return None
    if isinstance(val, datetime):
        return val.date().isoformat()
    if isinstance(val, date):
        return val.isoformat()
    if isinstance(val, str):
        return date.fromisoformat(val[:10]).isoformat()
    raise ValidationError(f"Invalid date value: {val!r}")


def _normalize_timestamp_val(val: Any) -> str | None:
    if val is None or val == "":
        return None
    if isinstance(val, datetime):
        dt = val if val.tzinfo else val.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    if isinstance(val, str):
        s = val.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    raise ValidationError(f"Invalid timestamp value: {val!r}")


def _serialize_row(table: str, row: dict[str, Any], *, sqlite_mode: bool) -> dict[str, Any]:
    _validate_columns(table, list(row.keys()))
    out: dict[str, Any] = {}
    json_cols = JSON_COLUMNS.get(table, set())
    bool_cols = BOOL_COLUMNS.get(table, set())
    date_cols = DATE_COLUMNS.get(table, set())
    ts_cols = TIMESTAMP_COLUMNS.get(table, set())

    for k, v in row.items():
        if k in json_cols:
            if sqlite_mode:
                out[k] = v if isinstance(v, str) else json.dumps(v if v is not None else ({} if k != "acceptance_criteria" else []))
            else:
                if isinstance(v, str):
                    out[k] = json.loads(v)
                else:
                    out[k] = v if v is not None else ({} if k != "acceptance_criteria" else [])
        elif k in bool_cols:
            b = bool(v)
            out[k] = (1 if b else 0) if sqlite_mode else b
        elif k in date_cols:
            out[k] = _normalize_date_val(v)
        elif k in ts_cols:
            out[k] = _normalize_timestamp_val(v)
        else:
            out[k] = v
    return out


def _deserialize_row(table: str, row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    out: dict[str, Any] = {}
    json_cols = JSON_COLUMNS.get(table, set())
    bool_cols = BOOL_COLUMNS.get(table, set())
    date_cols = DATE_COLUMNS.get(table, set())
    ts_cols = TIMESTAMP_COLUMNS.get(table, set())

    for k, v in row.items():
        if k in json_cols:
            if isinstance(v, str):
                out[k] = json.loads(v) if v else ({} if k != "acceptance_criteria" else [])
            elif v is None:
                out[k] = {} if k != "acceptance_criteria" else []
            else:
                out[k] = v
        elif k in bool_cols:
            out[k] = bool(v)
        elif k in date_cols:
            out[k] = _normalize_date_val(v)
        elif k in ts_cols:
            out[k] = _normalize_timestamp_val(v)
        else:
            out[k] = v
    return out


def _parse_order_by(table: str, order_by: str | None) -> tuple[str, bool] | None:
    if not order_by:
        return None
    s = order_by.strip()
    desc = False
    if s.startswith("-"):
        desc = True
        col = s[1:].strip()
    else:
        parts = s.split()
        col = parts[0]
        if len(parts) > 1 and parts[1].lower() == "desc":
            desc = True
    _validate_columns(table, [col])
    return col, desc


class Repository(ABC):
    @abstractmethod
    def insert(self, table: str, row: dict[str, Any]) -> dict[str, Any]:
        ...

    @abstractmethod
    def insert_many(self, table: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        ...

    @abstractmethod
    def get(self, table: str, id: str) -> dict[str, Any] | None:
        ...

    @abstractmethod
    def select(
        self,
        table: str,
        where: dict[str, Any] | None = None,
        order_by: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        ...

    @abstractmethod
    def update(self, table: str, id: str, changes: dict[str, Any]) -> dict[str, Any]:
        ...

    @abstractmethod
    def delete(self, table: str, where: dict[str, Any]) -> int:
        ...

    @abstractmethod
    def count(self, table: str, where: dict[str, Any] | None = None) -> int:
        ...


class SqliteRepo(Repository):
    def __init__(self, db_path: str = ":memory:") -> None:
        self.db_path = db_path
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        if db_path == ":memory:":
            self._conn = sqlite3.connect(":memory:", check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA foreign_keys = ON;")
        self.init_schema()

    def _get_conn(self) -> tuple[sqlite3.Connection, bool]:
        if self._conn is not None:
            self._conn.execute("PRAGMA foreign_keys = ON;")
            return self._conn, False
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn, True

    def init_schema(self) -> None:
        sql = SCHEMA_SQLITE_PATH.read_text(encoding="utf-8")
        with self._lock:
            conn, should_close = self._get_conn()
            try:
                conn.executescript(sql)
                conn.execute("PRAGMA foreign_keys = ON;")
                conn.commit()
            finally:
                if should_close:
                    conn.close()

    def _map_sqlite_error(self, exc: sqlite3.Error) -> NexusErrorType:
        msg = str(exc)
        low = msg.lower()
        if "unique constraint failed" in low or "primary key" in low:
            return ConflictError(msg)
        if (
            "foreign key constraint failed" in low
            or "check constraint failed" in low
            or "not null constraint failed" in low
            or "constraint failed" in low
        ):
            return ValidationError(msg)
        if "unable to open database" in low or "database is locked" in low:
            return DatabaseUnavailable(msg)
        return ValidationError(msg)

    def _build_where(self, table: str, where: dict[str, Any] | None) -> tuple[str, list[Any], bool]:
        if not where:
            return "", [], False
        _validate_columns(table, list(where.keys()))
        clauses: list[str] = []
        params: list[Any] = []
        bool_cols = BOOL_COLUMNS.get(table, set())
        for col, cond in where.items():
            if isinstance(cond, tuple) and len(cond) == 2 and cond[0] == "in":
                vals = list(cond[1])
                if not vals:
                    return "", [], True
                placeholders = ", ".join("?" for _ in vals)
                clauses.append(f"{col} IN ({placeholders})")
                for v in vals:
                    params.append((1 if bool(v) else 0) if col in bool_cols else v)
            elif cond is None:
                clauses.append(f"{col} IS NULL")
            else:
                clauses.append(f"{col} = ?")
                params.append((1 if bool(cond) else 0) if col in bool_cols else cond)
        return " WHERE " + " AND ".join(clauses), params, False

    def insert(self, table: str, row: dict[str, Any]) -> dict[str, Any]:
        data = _serialize_row(table, row, sqlite_mode=True)
        cols = list(data.keys())
        placeholders = ", ".join("?" for _ in cols)
        sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({placeholders})"
        with self._lock:
            conn, should_close = self._get_conn()
            try:
                conn.execute(sql, [data[c] for c in cols])
                conn.commit()
            except sqlite3.Error as exc:
                conn.rollback()
                raise self._map_sqlite_error(exc) from exc
            finally:
                if should_close:
                    conn.close()
        created = self.get(table, str(data["id"]))
        if created is None:
            raise NotFound(f"Inserted row not found in {table}")
        return created

    def insert_many(self, table: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not rows:
            return []
        serialized = [_serialize_row(table, r, sqlite_mode=True) for r in rows]
        cols = list(serialized[0].keys())
        for item in serialized:
            if list(item.keys()) != cols:
                # Align column order across rows
                item_cols = set(item.keys())
                if item_cols != set(cols):
                    raise ValidationError("All rows in insert_many must have identical columns.")
        placeholders = ", ".join("?" for _ in cols)
        sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({placeholders})"
        values = [[r[c] for c in cols] for r in serialized]
        with self._lock:
            conn, should_close = self._get_conn()
            try:
                conn.executemany(sql, values)
                conn.commit()
            except sqlite3.Error as exc:
                conn.rollback()
                raise self._map_sqlite_error(exc) from exc
            finally:
                if should_close:
                    conn.close()
        ids = [str(r["id"]) for r in serialized]
        fetched = self.select(table, where={"id": ("in", ids)})
        by_id = {str(r["id"]): r for r in fetched}
        return [by_id[i] for i in ids if i in by_id]

    def get(self, table: str, id: str) -> dict[str, Any] | None:
        _validate_table(table)
        sql = f"SELECT * FROM {table} WHERE id = ? LIMIT 1"
        with self._lock:
            conn, should_close = self._get_conn()
            try:
                cur = conn.execute(sql, [id])
                row = cur.fetchone()
                return _deserialize_row(table, dict(row)) if row else None
            except sqlite3.Error as exc:
                raise self._map_sqlite_error(exc) from exc
            finally:
                if should_close:
                    conn.close()

    def select(
        self,
        table: str,
        where: dict[str, Any] | None = None,
        order_by: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        _validate_table(table)
        where_sql, params, empty_match = self._build_where(table, where)
        if empty_match:
            return []
        sql = f"SELECT * FROM {table}{where_sql}"
        parsed_order = _parse_order_by(table, order_by)
        if parsed_order:
            col, desc = parsed_order
            sql += f" ORDER BY {col} {'DESC' if desc else 'ASC'}"
        if limit is not None:
            if not isinstance(limit, int) or limit < 0:
                raise ValidationError("limit must be a non-negative integer")
            sql += f" LIMIT {limit}"
        with self._lock:
            conn, should_close = self._get_conn()
            try:
                cur = conn.execute(sql, params)
                return [_deserialize_row(table, dict(r)) for r in cur.fetchall() if r is not None]  # type: ignore[misc]
            except sqlite3.Error as exc:
                raise self._map_sqlite_error(exc) from exc
            finally:
                if should_close:
                    conn.close()

    def update(self, table: str, id: str, changes: dict[str, Any]) -> dict[str, Any]:
        if not changes:
            existing = self.get(table, id)
            if existing is None:
                raise NotFound(f"{table} row '{id}' not found")
            return existing
        data = _serialize_row(table, changes, sqlite_mode=True)
        cols = list(data.keys())
        set_clause = ", ".join(f"{c} = ?" for c in cols)
        sql = f"UPDATE {table} SET {set_clause} WHERE id = ?"
        params = [data[c] for c in cols] + [id]
        with self._lock:
            conn, should_close = self._get_conn()
            try:
                cur = conn.execute(sql, params)
                if cur.rowcount == 0:
                    conn.rollback()
                    raise NotFound(f"{table} row '{id}' not found")
                conn.commit()
            except sqlite3.Error as exc:
                conn.rollback()
                raise self._map_sqlite_error(exc) from exc
            finally:
                if should_close:
                    conn.close()
        updated = self.get(table, id)
        if updated is None:
            raise NotFound(f"{table} row '{id}' not found")
        return updated

    def delete(self, table: str, where: dict[str, Any]) -> int:
        _validate_table(table)
        if not where:
            raise ValidationError("delete requires a non-empty where clause")
        where_sql, params, empty_match = self._build_where(table, where)
        if empty_match:
            return 0
        sql = f"DELETE FROM {table}{where_sql}"
        with self._lock:
            conn, should_close = self._get_conn()
            try:
                cur = conn.execute(sql, params)
                conn.commit()
                return cur.rowcount
            except sqlite3.Error as exc:
                conn.rollback()
                raise self._map_sqlite_error(exc) from exc
            finally:
                if should_close:
                    conn.close()

    def count(self, table: str, where: dict[str, Any] | None = None) -> int:
        _validate_table(table)
        where_sql, params, empty_match = self._build_where(table, where)
        if empty_match:
            return 0
        sql = f"SELECT COUNT(*) AS cnt FROM {table}{where_sql}"
        with self._lock:
            conn, should_close = self._get_conn()
            try:
                cur = conn.execute(sql, params)
                row = cur.fetchone()
                return int(row["cnt"]) if row else 0
            except sqlite3.Error as exc:
                raise self._map_sqlite_error(exc) from exc
            finally:
                if should_close:
                    conn.close()


NexusErrorType = ConflictError | ValidationError | DatabaseUnavailable


class SupabaseRepo(Repository):
    def __init__(self, url: str, key: str, client: Any = None) -> None:
        self.url = url
        self.key = key
        if client is not None:
            self.client = client
        else:
            try:
                from supabase import create_client

                self.client = create_client(url, key)
            except Exception as exc:
                raise DatabaseUnavailable(f"Could not initialize Supabase client: {exc}") from exc

    def health_check(self) -> bool:
        try:
            self.client.table("projects").select("id").limit(1).execute()
            return True
        except Exception as exc:
            raise DatabaseUnavailable(f"Supabase health check failed: {exc}") from exc

    def _map_supabase_error(self, exc: Exception) -> Exception:
        msg = str(exc)
        low = msg.lower()
        code = getattr(exc, "code", None)
        if code == "23505" or "duplicate key" in low or "unique" in low:
            return ConflictError(msg)
        if code in {"23503", "23514", "23502", "22P02"} or (
            "foreign key" in low or "check constraint" in low or "violates" in low
        ):
            return ValidationError(msg)
        return DatabaseUnavailable(msg)

    def _apply_where(self, query: Any, table: str, where: dict[str, Any] | None) -> tuple[Any, bool]:
        if not where:
            return query, False
        _validate_columns(table, list(where.keys()))
        for col, cond in where.items():
            if isinstance(cond, tuple) and len(cond) == 2 and cond[0] == "in":
                vals = list(cond[1])
                if not vals:
                    return query, True
                query = query.in_(col, vals)
            elif cond is None:
                query = query.is_(col, "null")
            else:
                query = query.eq(col, cond)
        return query, False

    def insert(self, table: str, row: dict[str, Any]) -> dict[str, Any]:
        data = _serialize_row(table, row, sqlite_mode=False)
        try:
            res = self.client.table(table).insert(data).execute()
            rows = res.data or []
            if rows:
                return _deserialize_row(table, rows[0])  # type: ignore[return-value]
            fetched = self.get(table, str(data["id"]))
            if fetched is None:
                raise NotFound(f"Inserted row not found in {table}")
            return fetched
        except (ConflictError, ValidationError, NotFound, DatabaseUnavailable):
            raise
        except Exception as exc:
            raise self._map_supabase_error(exc) from exc

    def insert_many(self, table: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not rows:
            return []
        payload = [_serialize_row(table, r, sqlite_mode=False) for r in rows]
        try:
            res = self.client.table(table).insert(payload).execute()
            return [_deserialize_row(table, r) for r in (res.data or []) if r is not None]  # type: ignore[misc]
        except Exception as exc:
            raise self._map_supabase_error(exc) from exc

    def get(self, table: str, id: str) -> dict[str, Any] | None:
        _validate_table(table)
        try:
            res = self.client.table(table).select("*").eq("id", id).limit(1).execute()
            rows = res.data or []
            return _deserialize_row(table, rows[0]) if rows else None
        except Exception as exc:
            raise self._map_supabase_error(exc) from exc

    def select(
        self,
        table: str,
        where: dict[str, Any] | None = None,
        order_by: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        _validate_table(table)
        try:
            q = self.client.table(table).select("*")
            q, empty_match = self._apply_where(q, table, where)
            if empty_match:
                return []
            parsed_order = _parse_order_by(table, order_by)
            if parsed_order:
                col, desc = parsed_order
                q = q.order(col, desc=desc)
            if limit is not None:
                q = q.limit(limit)
            res = q.execute()
            return [_deserialize_row(table, r) for r in (res.data or []) if r is not None]  # type: ignore[misc]
        except ValidationError:
            raise
        except Exception as exc:
            raise self._map_supabase_error(exc) from exc

    def update(self, table: str, id: str, changes: dict[str, Any]) -> dict[str, Any]:
        if not changes:
            existing = self.get(table, id)
            if existing is None:
                raise NotFound(f"{table} row '{id}' not found")
            return existing
        data = _serialize_row(table, changes, sqlite_mode=False)
        try:
            res = self.client.table(table).update(data).eq("id", id).execute()
            rows = res.data or []
            if not rows:
                raise NotFound(f"{table} row '{id}' not found")
            return _deserialize_row(table, rows[0])  # type: ignore[return-value]
        except (NotFound, ValidationError, ConflictError, DatabaseUnavailable):
            raise
        except Exception as exc:
            raise self._map_supabase_error(exc) from exc

    def delete(self, table: str, where: dict[str, Any]) -> int:
        _validate_table(table)
        if not where:
            raise ValidationError("delete requires a non-empty where clause")
        try:
            q = self.client.table(table).delete()
            q, empty_match = self._apply_where(q, table, where)
            if empty_match:
                return 0
            res = q.execute()
            return len(res.data or [])
        except ValidationError:
            raise
        except Exception as exc:
            raise self._map_supabase_error(exc) from exc

    def count(self, table: str, where: dict[str, Any] | None = None) -> int:
        _validate_table(table)
        try:
            q = self.client.table(table).select("id", count="exact")
            q, empty_match = self._apply_where(q, table, where)
            if empty_match:
                return 0
            res = q.execute()
            if getattr(res, "count", None) is not None:
                return int(res.count)
            return len(res.data or [])
        except ValidationError:
            raise
        except Exception as exc:
            raise self._map_supabase_error(exc) from exc


class UnavailableRepo(Repository):
    """Repository used when Supabase is configured but unreachable."""

    def insert(self, table: str, row: dict[str, Any]) -> dict[str, Any]:
        raise DatabaseUnavailable(DB_BADGES["unavailable"])

    def insert_many(self, table: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        raise DatabaseUnavailable(DB_BADGES["unavailable"])

    def get(self, table: str, id: str) -> dict[str, Any] | None:
        return None

    def select(
        self,
        table: str,
        where: dict[str, Any] | None = None,
        order_by: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        return []

    def update(self, table: str, id: str, changes: dict[str, Any]) -> dict[str, Any]:
        raise DatabaseUnavailable(DB_BADGES["unavailable"])

    def delete(self, table: str, where: dict[str, Any]) -> int:
        raise DatabaseUnavailable(DB_BADGES["unavailable"])

    def count(self, table: str, where: dict[str, Any] | None = None) -> int:
        return 0


_repo_override: Repository | None = None
_temp_repo_instance: SqliteRepo | None = None
_current_db_mode: str = "sqlite_local"


def set_repo_override(repo: Repository | None, mode: str | None = None) -> None:
    """Test helper to inject an explicit Repository (e.g., SqliteRepo(':memory:'))."""
    global _repo_override, _current_db_mode
    _repo_override = repo
    if mode is not None:
        _current_db_mode = mode


def reset_temp_repo() -> None:
    global _temp_repo_instance
    _temp_repo_instance = None


def resolve_db_state(
    *,
    use_temp_demo: bool = False,
    cfg: AppConfig | None = None,
    supabase_factory: Any = None,
    auto_seed: bool = True,
) -> tuple[Repository, str, str]:
    """Determine active repository, mode key, and sidebar badge text."""
    global _temp_repo_instance, _current_db_mode

    if _repo_override is not None:
        return _repo_override, _current_db_mode, DB_BADGES.get(_current_db_mode, DB_BADGES["sqlite_local"])

    config = cfg or load_config()
    if config.supabase_configured:
        try:
            sb_repo = (
                supabase_factory(config.supabase_url, config.supabase_key)
                if supabase_factory is not None
                else SupabaseRepo(config.supabase_url or "", config.supabase_key or "")
            )
            sb_repo.health_check()
            _current_db_mode = "supabase"
            return sb_repo, "supabase", DB_BADGES["supabase"]
        except Exception:
            if use_temp_demo:
                if _temp_repo_instance is None:
                    tmp_file = tempfile.NamedTemporaryFile(prefix="nexus_temp_", suffix=".db", delete=False)
                    tmp_file.close()
                    _temp_repo_instance = SqliteRepo(tmp_file.name)
                    if auto_seed:
                        from database.seed import seed_database

                        seed_database(_temp_repo_instance)
                _current_db_mode = "sqlite_temp"
                return _temp_repo_instance, "sqlite_temp", DB_BADGES["sqlite_temp"]
            _current_db_mode = "unavailable"
            return UnavailableRepo(), "unavailable", DB_BADGES["unavailable"]

    local_repo = SqliteRepo(config.sqlite_path)
    if auto_seed and local_repo.count("projects") == 0:
        from database.seed import seed_database

        seed_database(local_repo)
    _current_db_mode = "sqlite_local"
    return local_repo, "sqlite_local", DB_BADGES["sqlite_local"]


def get_repo(*, use_temp_demo: bool = False) -> Repository:
    """Return active Repository according to current configuration."""
    import sys

    if not use_temp_demo and "streamlit" in sys.modules:
        try:
            import streamlit as st

            if hasattr(st, "runtime") and st.runtime.exists():
                use_temp_demo = bool(st.session_state.get("use_temp_demo", False))
        except Exception:
            pass
    repo, _, _ = resolve_db_state(use_temp_demo=use_temp_demo)
    return repo
