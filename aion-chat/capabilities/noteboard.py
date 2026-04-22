"""
双向留言板：你 ↔ 阿燃，已读/未读独立

author='user'  → 默认 read_by_user=1, read_by_ember=0
author='ember' → 默认 read_by_ember=1, read_by_user=0

存表 noteboard（SQLite，chat.db 同库）。
通过 ws.manager 实时广播 board_new / board_read，前端红点徽章用。
"""

import logging
import time
from typing import Literal, Optional

import aiosqlite

from database import get_db
from ws import manager

log = logging.getLogger("noteboard")

Viewer = Literal["user", "ember"]
Author = Literal["user", "ember"]


async def init_table():
    async with get_db() as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS noteboard (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                author TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at REAL NOT NULL,
                read_by_user INTEGER DEFAULT 0,
                read_by_ember INTEGER DEFAULT 0
            )
        """)
        await db.execute("CREATE INDEX IF NOT EXISTS idx_noteboard_created ON noteboard(created_at DESC)")
        await db.commit()


async def post(author: Author, content: str) -> dict:
    now = time.time()
    read_user = 1 if author == "user" else 0
    read_ember = 1 if author == "ember" else 0
    async with get_db() as db:
        cur = await db.execute(
            "INSERT INTO noteboard (author, content, created_at, read_by_user, read_by_ember) "
            "VALUES (?, ?, ?, ?, ?)",
            (author, content, now, read_user, read_ember),
        )
        await db.commit()
        msg_id = cur.lastrowid
    entry = {
        "id": msg_id,
        "author": author,
        "content": content,
        "created_at": now,
        "read_by_user": bool(read_user),
        "read_by_ember": bool(read_ember),
    }
    log.info("[noteboard] post by %s: %s", author, content[:40])
    try:
        await manager.broadcast({"type": "board_new", "entry": entry})
    except Exception as e:
        log.warning("[noteboard] broadcast failed: %s", e)
    return entry


def _viewer_column(viewer: Viewer) -> str:
    return "read_by_user" if viewer == "user" else "read_by_ember"


async def list_entries(
    viewer: Viewer,
    unread_only: bool = False,
    limit: int = 200,
) -> list[dict]:
    col = _viewer_column(viewer)
    sql = f"SELECT id, author, content, created_at, read_by_user, read_by_ember FROM noteboard"
    if unread_only:
        sql += f" WHERE {col}=0"
    sql += " ORDER BY created_at DESC LIMIT ?"
    async with get_db() as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(sql, (limit,))
        rows = await cur.fetchall()
    return [
        {
            "id": r["id"],
            "author": r["author"],
            "content": r["content"],
            "created_at": r["created_at"],
            "read_by_user": bool(r["read_by_user"]),
            "read_by_ember": bool(r["read_by_ember"]),
            "unread": not bool(r[col]),
        }
        for r in rows
    ]


async def unread_count(viewer: Viewer) -> int:
    col = _viewer_column(viewer)
    async with get_db() as db:
        cur = await db.execute(f"SELECT COUNT(*) FROM noteboard WHERE {col}=0")
        row = await cur.fetchone()
    return int(row[0]) if row else 0


async def mark_read(viewer: Viewer, ids: Optional[list[int]] = None) -> int:
    col = _viewer_column(viewer)
    async with get_db() as db:
        if ids:
            placeholders = ",".join("?" * len(ids))
            cur = await db.execute(
                f"UPDATE noteboard SET {col}=1 WHERE {col}=0 AND id IN ({placeholders})",
                ids,
            )
        else:
            cur = await db.execute(f"UPDATE noteboard SET {col}=1 WHERE {col}=0")
        await db.commit()
        affected = cur.rowcount or 0
    log.info("[noteboard] mark_read viewer=%s affected=%d", viewer, affected)
    try:
        await manager.broadcast({"type": "board_read", "viewer": viewer, "ids": ids or "all"})
    except Exception:
        pass
    return affected


async def consume_for_ember() -> list[dict]:
    """
    阿燃醒来时消费未读：返回列表 + 同步 mark_read(ember, all)。
    用于 subconscious / heartbeat loop 把用户留言纳入感知。
    """
    entries = await list_entries("ember", unread_only=True, limit=50)
    if entries:
        await mark_read("ember", ids=[e["id"] for e in entries])
    return entries
