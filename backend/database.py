from __future__ import annotations

import logging
import os
from threading import Lock
from typing import Any


class DatabaseUnavailable(RuntimeError):
    """Raised when a configured PostgreSQL query cannot be completed."""


_pool: Any = None
_pool_lock = Lock()
logger = logging.getLogger(__name__)


def _get_pool():
    global _pool
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise DatabaseUnavailable("未設定 DATABASE_URL。")
    if not database_url.startswith(("postgresql://", "postgres://")):
        raise DatabaseUnavailable(
            "DATABASE_URL 必須使用 postgresql:// 或 postgres:// 連線字串。"
        )

    with _pool_lock:
        if _pool is None:
            try:
                from psycopg_pool import ConnectionPool
            except ImportError as exc:
                raise DatabaseUnavailable(
                    "PostgreSQL 連線套件未安裝，請部署 psycopg[binary,pool]。"
                ) from exc
            _pool = ConnectionPool(
                conninfo=database_url,
                min_size=1,
                max_size=5,
                timeout=5,
                open=False,
            )
        if not _pool.closed:
            return _pool
        _pool.open(wait=False)
        return _pool


def query_one(sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
    try:
        import psycopg
        from psycopg.rows import dict_row
        from psycopg_pool import PoolTimeout
    except ImportError as exc:
        raise DatabaseUnavailable(
            "PostgreSQL 連線套件未安裝，請部署 psycopg[binary,pool]。"
        ) from exc
    pool = _get_pool()
    try:
        with pool.connection(timeout=5) as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(sql, params)
                return cursor.fetchone()
    except (psycopg.Error, PoolTimeout) as exc:
        logger.exception("PostgreSQL query failed")
        raise DatabaseUnavailable(
            "PostgreSQL 查詢失敗，請檢查連線與資料庫狀態。"
        ) from exc


def query_all(sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    try:
        import psycopg
        from psycopg.rows import dict_row
        from psycopg_pool import PoolTimeout
    except ImportError as exc:
        raise DatabaseUnavailable(
            "PostgreSQL 連線套件未安裝，請部署 psycopg[binary,pool]。"
        ) from exc
    pool = _get_pool()
    try:
        with pool.connection(timeout=5) as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(sql, params)
                return list(cursor.fetchall())
    except (psycopg.Error, PoolTimeout) as exc:
        logger.exception("PostgreSQL query failed")
        raise DatabaseUnavailable(
            "PostgreSQL 查詢失敗，請檢查連線與資料庫狀態。"
        ) from exc
