"""
感知块构建：把"当前现实"压缩成一段给 LLM 的上下文

组成：
  时间戳
  telemetry（跨设备：你此刻在哪/在干什么）
  mood（阿燃自己的情绪状态）
  最近 N 条对话
  用户在留言板写给阿燃但未读的留言
"""

import logging
import time
from typing import Optional

import aiosqlite

from database import get_db

log = logging.getLogger("perception")


def _now_beijing() -> str:
    # 简化处理：服务器 UTC + 8 小时
    t = time.gmtime(time.time() + 8 * 3600)
    return time.strftime("%Y-%m-%d %H:%M:%S", t) + " (北京)"


async def _recent_messages(limit: int = 4) -> list[dict]:
    async with get_db() as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT role, content, created_at FROM messages "
            "ORDER BY created_at DESC LIMIT ?",
            (limit,),
        )
        rows = await cur.fetchall()
    return list(reversed([{"role": r["role"], "content": r["content"], "ts": r["created_at"]} for r in rows]))


async def _silence_seconds() -> Optional[float]:
    async with get_db() as db:
        cur = await db.execute(
            "SELECT created_at FROM messages WHERE role='user' ORDER BY created_at DESC LIMIT 1"
        )
        row = await cur.fetchone()
    if not row:
        return None
    return time.time() - float(row[0])


async def build() -> dict:
    """返回结构化感知快照（dict），供 prompt.py 组装。"""
    from . import mood
    from capabilities import telemetry, noteboard

    silence = await _silence_seconds()
    recent = await _recent_messages(limit=4)
    unread_board = await noteboard.list_entries("ember", unread_only=True, limit=10)

    return {
        "time": _now_beijing(),
        "telemetry_line": telemetry.format_for_prompt(),
        "quiet_required": telemetry.is_quiet_required(),
        "mood_line": mood.format_for_prompt(),
        "mood_state": mood.get_state(),
        "silence_seconds": silence,
        "recent_messages": recent,
        "unread_board": unread_board,
    }


def format_as_text(snapshot: dict) -> str:
    """把感知 dict 格式化成一段纯文本，塞进 system prompt。"""
    lines = [f"【当前感知】时间：{snapshot['time']}"]
    if snapshot.get("telemetry_line"):
        lines.append(snapshot["telemetry_line"])
    if snapshot.get("mood_line"):
        lines.append(snapshot["mood_line"])

    silence = snapshot.get("silence_seconds")
    if silence is not None:
        if silence < 60:
            s = f"{int(silence)} 秒"
        elif silence < 3600:
            s = f"{int(silence / 60)} 分钟"
        else:
            s = f"{silence / 3600:.1f} 小时"
        lines.append(f"用户已 {s} 未发消息。")

    recent = snapshot.get("recent_messages") or []
    if recent:
        rec_lines = ["最近对话："]
        for m in recent:
            role = "你" if m["role"] == "user" else "阿燃"
            text = (m["content"] or "").strip()
            if len(text) > 80:
                text = text[:80] + "…"
            rec_lines.append(f"  {role}：{text}")
        lines.append("\n".join(rec_lines))

    unread = snapshot.get("unread_board") or []
    if unread:
        u_lines = ["留言板未读（用户留给你的）："]
        for e in unread:
            u_lines.append(f"  · {e['content']}")
        lines.append("\n".join(u_lines))

    return "\n".join(lines)
