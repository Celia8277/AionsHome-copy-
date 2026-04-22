"""
决策执行器 + 决策历史（小抽屉）

动作池：
  idle / diary_only / vent / circle / message / noteboard / enter_roaming / custom

所有动作执行前都过一遍 share gate（telemetry.is_quiet_required）：
  - 被打扰压制时：message / enter_roaming 被降级为 noteboard / diary_only
"""

import collections
import logging
import time
import uuid
from typing import Any, Optional

log = logging.getLogger("decisions")

# 最近决策记录（供 /api/mood/decisions "小抽屉"展示）
_RECENT: collections.deque = collections.deque(maxlen=50)


def _record(decision: dict):
    entry = dict(decision)
    entry["id"] = uuid.uuid4().hex[:8]
    entry["ts"] = time.time()
    _RECENT.append(entry)
    return entry


def recent_decisions(limit: int = 20) -> list[dict]:
    return list(_RECENT)[-limit:][::-1]


async def execute(action: str, payload: dict, trigger: str = "subconscious") -> dict:
    """
    执行一个动作，返回 {ok, action, result, fallback?}。
    payload 字段视 action 而定：
      message / diary_only / vent / circle / noteboard → {"content": "..."}
      custom → {"tool_name": "...", "tool_args": {}}
      enter_roaming → 无
    """
    from capabilities import telemetry, noteboard, tool_registry

    # ── Share gate：被打扰压制时降级 ──
    original_action = action
    fallback = None
    if telemetry.is_quiet_required():
        if action in ("message", "enter_roaming"):
            fallback = f"{action} → noteboard（用户不便被打扰）"
            action = "noteboard"

    content = (payload or {}).get("content", "")
    thought = (payload or {}).get("thought", "")

    result: Any = None
    ok = True
    error: Optional[str] = None

    try:
        if action == "idle":
            result = {"idle": True}

        elif action == "diary_only" or action == "vent":
            # 通过 MCP diary 工具落盘。如果没 MCP，回退到日志
            try:
                diary_result = await tool_registry.call(
                    "ember-diary.ember_write_memory",
                    {"content": content or thought or "（空日记）", "type": "diary"},
                )
                result = {"diary": diary_result}
            except Exception as e:
                log.warning("diary 落盘失败，回退到本地日志：%s", e)
                result = {"diary_fallback_log": content or thought}

        elif action == "circle":
            # 危险告警：同时落日记 + 写留言板
            try:
                await tool_registry.call(
                    "ember-diary.ember_write_memory",
                    {"content": f"[CIRCLE 告警] {content}", "type": "circle"},
                )
            except Exception:
                pass
            await noteboard.post("ember", f"⚠ {content}")
            result = {"circle": True}

        elif action == "message":
            # 通过 WebSocket 向前端推一条 assistant 消息
            from ws import manager
            await manager.broadcast({
                "type": "ember_proactive",
                "content": content,
                "thought": thought,
                "trigger": trigger,
                "ts": time.time(),
            })
            result = {"broadcast": "ember_proactive"}

        elif action == "noteboard":
            entry = await noteboard.post("ember", content or thought or "（无内容）")
            result = {"board_entry_id": entry["id"]}

        elif action == "enter_roaming":
            # 懒 import 避免循环依赖
            from capabilities import roaming
            result = await roaming.start(trigger=trigger)

        elif action == "custom":
            tool_name = (payload or {}).get("tool_name")
            tool_args = (payload or {}).get("tool_args") or {}
            if not tool_name:
                raise ValueError("custom action 需要 tool_name")
            result = await tool_registry.call(tool_name, tool_args)

        else:
            raise ValueError(f"unknown action: {action}")

    except Exception as e:
        ok = False
        error = str(e)
        log.exception("[decisions] action=%s failed", action)

    entry = _record({
        "trigger": trigger,
        "action": original_action,
        "executed_action": action,
        "fallback": fallback,
        "thought": thought,
        "content": content[:200] if content else "",
        "result": result,
        "ok": ok,
        "error": error,
    })
    return entry
