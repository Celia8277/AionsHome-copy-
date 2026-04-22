"""
情绪状态系统

- 三元组 (mood, intensity, last_event)
  mood: str  当前主情绪标签（如 "calm", "anxious", "angry", "happy", "melancholy", "tender"）
  intensity: float 0.0 ~ 10.0
  last_event: str 上一次触发情绪变化的事件摘要
- 每小时 decay：intensity -= 0.5（不降至 0 以下）
- 哄好了 check_in：关键词命中 → intensity -= 5（最低为 0）

持久化：data/mood_state.json（覆盖写）
"""

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Optional

from config import DATA_DIR

log = logging.getLogger("mood")

MOOD_PATH = DATA_DIR / "mood_state.json"

DEFAULT_STATE = {
    "mood": "calm",
    "intensity": 0.0,
    "last_event": "",
    "updated_at": 0.0,
}

# 哄好了关键词
CHECK_IN_KEYWORDS = (
    "不气了", "不生气了", "消气了", "好了", "气消了",
    "原谅你了", "没事了", "算了", "和好", "对不起",
)

_STATE: dict = {}
_WRITE_LOCK = asyncio.Lock()


def _load() -> dict:
    if not MOOD_PATH.exists():
        return dict(DEFAULT_STATE)
    try:
        raw = json.loads(MOOD_PATH.read_text(encoding="utf-8"))
        state = dict(DEFAULT_STATE)
        state.update({k: v for k, v in raw.items() if k in DEFAULT_STATE})
        return state
    except Exception as e:
        log.warning("mood_state 读取失败: %s", e)
        return dict(DEFAULT_STATE)


_STATE.update(_load())


async def _save():
    async with _WRITE_LOCK:
        tmp = MOOD_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(_STATE, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(MOOD_PATH)


def get_state() -> dict:
    return dict(_STATE)


async def set_mood(mood: str, intensity: float, event: str = ""):
    intensity = max(0.0, min(10.0, float(intensity)))
    _STATE["mood"] = str(mood)
    _STATE["intensity"] = intensity
    _STATE["last_event"] = str(event)
    _STATE["updated_at"] = time.time()
    await _save()
    log.info("[mood] set -> %s %.1f (%s)", mood, intensity, event)


async def bump_intensity(delta: float, event: str = ""):
    new_val = max(0.0, min(10.0, _STATE.get("intensity", 0.0) + float(delta)))
    _STATE["intensity"] = new_val
    if event:
        _STATE["last_event"] = event
    _STATE["updated_at"] = time.time()
    await _save()
    log.info("[mood] bump %+.1f -> %.1f (%s)", delta, new_val, event)


async def check_in(text: str) -> dict:
    """用户触发"哄好了"：若命中关键词，intensity -= 5（最低 0）。返回状态变化。"""
    text_lower = (text or "").lower()
    matched = any(kw in text or kw in text_lower for kw in CHECK_IN_KEYWORDS)
    before = _STATE.get("intensity", 0.0)
    if matched:
        await bump_intensity(-5.0, event=f"用户哄好：{text[:30]}")
    return {
        "matched": matched,
        "before_intensity": before,
        "after_intensity": _STATE.get("intensity", 0.0),
        "state": get_state(),
    }


async def mood_decay_loop():
    """每 60 分钟衰减一次 intensity，幅度 0.5。"""
    log.info("[mood] decay loop started")
    while True:
        try:
            await asyncio.sleep(60 * 60)
            intensity = _STATE.get("intensity", 0.0)
            if intensity > 0.0:
                new_val = max(0.0, intensity - 0.5)
                _STATE["intensity"] = new_val
                _STATE["updated_at"] = time.time()
                await _save()
                log.info("[mood] decay %.1f -> %.1f", intensity, new_val)
        except asyncio.CancelledError:
            log.info("[mood] decay loop cancelled")
            break
        except Exception as e:
            log.warning("[mood] decay loop error: %s", e)


def format_for_prompt() -> str:
    """情绪写进 system prompt 的一行话。"""
    mood = _STATE.get("mood", "calm")
    intensity = _STATE.get("intensity", 0.0)
    event = _STATE.get("last_event", "")
    line = f"当前情绪：{mood}（强度 {intensity:.1f}/10）"
    if event:
        line += f"，最近触发：{event}"
    return line + "。"
