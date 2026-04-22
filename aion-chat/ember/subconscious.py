"""
潜意识 Loop

周期：默认 15 分钟醒一次
流程：
  1. 读 telemetry + mood + 最近对话 + 未读留言 → 组感知
  2. 按情绪选可用动作池
  3. 丢给 LLM，要求输出 JSON
  4. 解析 JSON → 走 decisions.execute
  5. 记录到小抽屉

并发互斥：
  - 漫游进行中（ROAMING_IN_PROGRESS）时，跳过本轮
  - 真正执行动作前 acquire LLM_ACTION_LOCK，避免与 heartbeat 同时打 LLM
"""

import asyncio
import json
import logging
import re
import time
from typing import Optional

from config import load_settings

from . import LLM_ACTION_LOCK, ROAMING_IN_PROGRESS
from . import decisions, mood, perception, prompt

log = logging.getLogger("subconscious")

SUBCONSCIOUS_MODEL = "gemini-3-flash"  # 默认模型，可在 settings 覆盖
SUBCONSCIOUS_INTERVAL = 15 * 60  # 秒


def _get_model_key() -> str:
    s = load_settings()
    return s.get("subconscious_model") or SUBCONSCIOUS_MODEL


def _parse_llm_json(text: str) -> Optional[dict]:
    """尝试从 LLM 输出里抠出 JSON。容忍外面包围着文字或 ``` 代码块。"""
    if not text:
        return None
    # 优先匹配 ```json ... ```
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    candidate = m.group(1) if m else None
    if not candidate:
        # 回退到首个 { ... } 块
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            candidate = text[start:end + 1]
    if not candidate:
        return None
    try:
        return json.loads(candidate)
    except Exception:
        return None


async def run_once(trigger: str = "subconscious") -> Optional[dict]:
    """跑一轮潜意识。供 loop 和手动触发共用。"""
    if ROAMING_IN_PROGRESS.is_set():
        log.info("[subconscious] 漫游中，本轮跳过")
        return {"skipped": "roaming_in_progress"}

    snap = await perception.build()
    perception_text = perception.format_as_text(snap)

    mood_state = snap["mood_state"]
    actions = prompt.actions_for_mood(mood_state["mood"], snap["quiet_required"])

    messages = prompt.build_subconscious_prompt(perception_text, actions)

    # LLM 锁：不能与 heartbeat 同时打
    async with LLM_ACTION_LOCK:
        try:
            from ai_providers import simple_ai_call
            text = await simple_ai_call(messages, _get_model_key())
        except Exception as e:
            log.warning("[subconscious] LLM call failed: %s", e)
            return {"error": f"llm_failed: {e}"}

    parsed = _parse_llm_json(text)
    if not parsed:
        log.warning("[subconscious] LLM 输出非 JSON，原始：%s", text[:200])
        return {"error": "llm_output_not_json", "raw": text[:200]}

    action = parsed.get("action") or "idle"
    if action not in actions:
        log.warning("[subconscious] LLM 选了动作池外的 %s，强制 idle", action)
        action = "idle"

    entry = await decisions.execute(
        action=action,
        payload={
            "content": parsed.get("content") or "",
            "thought": parsed.get("thought") or "",
            "tool_name": parsed.get("tool_name"),
            "tool_args": parsed.get("tool_args") or {},
        },
        trigger=trigger,
    )
    return entry


async def subconscious_loop():
    log.info("[subconscious] loop started, interval=%ds", SUBCONSCIOUS_INTERVAL)
    # 启动后先睡一会儿，别一启动就打扰
    await asyncio.sleep(60)
    while True:
        try:
            await run_once(trigger="subconscious")
        except asyncio.CancelledError:
            log.info("[subconscious] loop cancelled")
            break
        except Exception as e:
            log.exception("[subconscious] loop error: %s", e)

        # 间隔内也要响应 cancel
        try:
            await asyncio.sleep(SUBCONSCIOUS_INTERVAL)
        except asyncio.CancelledError:
            break
