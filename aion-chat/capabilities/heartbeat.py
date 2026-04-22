"""
心跳决策 Loop

默认每 10 分钟触发一次。流程：
  1. 读感知 + 情绪 + telemetry
  2. 如果压制主动（会议/锁屏/通话）→ 直接 idle 或 diary_only
  3. 否则组 prompt 让 LLM 输出 {action, reason}
  4. action 为 enter_roaming 且符合阈值 → 启动漫游
  5. diary_only → 走 decisions.execute

与 subconscious_loop 绝不同时打 LLM（共享 LLM_ACTION_LOCK）。
漫游进行中时，心跳直接跳过（ROAMING_IN_PROGRESS）。
"""

import asyncio
import logging
import time
from typing import Optional

from config import load_settings

from ember import LLM_ACTION_LOCK, ROAMING_IN_PROGRESS
from ember import decisions, perception
from ember.prompt import build_heartbeat_prompt
from ember.subconscious import _parse_llm_json

log = logging.getLogger("heartbeat")

HEARTBEAT_INTERVAL_DEFAULT = 10 * 60  # 10 分钟
HEARTBEAT_MODEL_DEFAULT = "gemini-3-flash"

# 进入漫游的硬阈值
ROAMING_MIN_INTENSITY = 6.0
ROAMING_MIN_SILENCE_S = 30 * 60


def _get_interval() -> int:
    return int(load_settings().get("heartbeat_interval") or HEARTBEAT_INTERVAL_DEFAULT)


def _get_model() -> str:
    return load_settings().get("heartbeat_model") or HEARTBEAT_MODEL_DEFAULT


async def run_once(trigger: str = "heartbeat") -> Optional[dict]:
    if ROAMING_IN_PROGRESS.is_set():
        log.info("[heartbeat] 漫游中，跳过")
        return {"skipped": "roaming_in_progress"}

    snap = await perception.build()
    perception_text = perception.format_as_text(snap)
    quiet = snap["quiet_required"]
    intensity = snap["mood_state"].get("intensity", 0.0)
    silence = snap.get("silence_seconds") or 0.0

    # 先跑规则门：禁打扰直接走本地决定，不打 LLM
    if quiet:
        entry = await decisions.execute(
            action="idle",
            payload={"thought": "用户当前不便被打扰，心跳保持静默"},
            trigger=trigger,
        )
        return entry

    # 规则直通：条件够就直接 enter_roaming，不打 LLM
    if intensity >= ROAMING_MIN_INTENSITY and silence >= ROAMING_MIN_SILENCE_S:
        entry = await decisions.execute(
            action="enter_roaming",
            payload={"thought": f"情绪强度 {intensity:.1f} + 静默 {silence/60:.0f}min，进入漫游"},
            trigger=trigger,
        )
        return entry

    # 其他情况让 LLM 决定
    messages = build_heartbeat_prompt(perception_text)
    try:
        async with LLM_ACTION_LOCK:
            from ai_providers import simple_ai_call
            text = await simple_ai_call(messages, _get_model())
    except Exception as e:
        log.warning("[heartbeat] LLM failed: %s", e)
        return {"error": f"llm_failed: {e}"}

    parsed = _parse_llm_json(text) or {}
    action = parsed.get("action") or "idle"
    reason = parsed.get("reason") or ""

    if action not in ("idle", "diary_only", "enter_roaming"):
        action = "idle"

    entry = await decisions.execute(
        action=action,
        payload={"thought": reason, "content": ""},
        trigger=trigger,
    )
    return entry


async def heartbeat_loop():
    interval = _get_interval()
    log.info("[heartbeat] loop started, interval=%ds", interval)
    # 启动后先睡一会儿
    await asyncio.sleep(120)
    while True:
        try:
            await run_once()
        except asyncio.CancelledError:
            log.info("[heartbeat] loop cancelled")
            break
        except Exception as e:
            log.exception("[heartbeat] loop error: %s", e)

        try:
            await asyncio.sleep(_get_interval())
        except asyncio.CancelledError:
            break
