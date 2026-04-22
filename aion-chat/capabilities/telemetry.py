"""
跨设备感知层（Telemetry Perception）

外部设备（手机/PC/平板）通过 POST /api/telemetry 推送"你现在在干什么"的状态，
潜意识 / 心跳 / 漫游 三个 loop 唤醒 LLM 前都会读这份快照注入 system prompt，
避免在你开会或锁屏时做打扰行为。

文件：data/latest_telemetry.json（覆盖写，只保存最新一帧）
内存缓存：_CURRENT
"""

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Optional

from config import DATA_DIR

log = logging.getLogger("telemetry")

TELEMETRY_PATH = DATA_DIR / "latest_telemetry.json"

_CURRENT: dict = {}
_WRITE_LOCK = asyncio.Lock()

# 压制主动行为的关键词（命中则只允许 diary_only / noteboard.post）
QUIET_ACTIVITY_KEYWORDS = ("会议", "开会", "电话", "通话", "meeting", "call", "演讲", "答辩")


def _load_from_disk() -> dict:
    if not TELEMETRY_PATH.exists():
        return {}
    try:
        return json.loads(TELEMETRY_PATH.read_text(encoding="utf-8"))
    except Exception as e:
        log.warning("telemetry 读取失败: %s", e)
        return {}


# 启动时从磁盘恢复最新快照
_CURRENT.update(_load_from_disk())


async def update(snapshot: dict) -> dict:
    """写入新的感知快照：原子落盘 + 更新内存缓存。返回最终存储的 dict（含 received_at）。"""
    data = dict(snapshot)
    data["received_at"] = time.time()
    async with _WRITE_LOCK:
        tmp = TELEMETRY_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(TELEMETRY_PATH)
        _CURRENT.clear()
        _CURRENT.update(data)
    log.info("telemetry 更新 device=%s activity=%s", data.get("device"), data.get("activity"))
    return data


def get_latest() -> dict:
    """返回最新感知快照；无数据返回空 dict。"""
    return dict(_CURRENT)


def age_seconds() -> Optional[float]:
    """距上次推送过了多少秒；无数据返回 None。"""
    if not _CURRENT:
        return None
    ts = _CURRENT.get("received_at") or _CURRENT.get("timestamp")
    if ts is None:
        return None
    return time.time() - float(ts)


def is_quiet_required() -> bool:
    """判断当前是否应该压制主动打扰行为（会议/通话/锁屏）。"""
    snap = _CURRENT
    if not snap:
        return False
    if snap.get("locked") is True:
        return True
    activity = str(snap.get("activity", "")).lower()
    for kw in QUIET_ACTIVITY_KEYWORDS:
        if kw.lower() in activity:
            return True
    return False


def format_for_prompt() -> str:
    """格式化成人话塞 system prompt。无数据时返回空串。"""
    snap = _CURRENT
    if not snap:
        return ""

    parts = []
    device = snap.get("device")
    if device:
        parts.append(f"{device}")
    foreground = snap.get("foreground")
    if foreground is True:
        parts.append("前台")
    elif foreground is False:
        parts.append("后台")
    activity = snap.get("activity")
    if activity:
        parts.append(f"使用「{activity}」")
    if snap.get("locked") is True:
        parts.append("屏幕已锁")
    battery = snap.get("battery")
    if battery is not None:
        try:
            parts.append(f"电量 {int(battery)}%")
        except Exception:
            pass
    network = snap.get("network")
    if network:
        parts.append(str(network))
    location_hint = snap.get("location_hint")
    if location_hint:
        mapping = {"home": "在家", "outside": "在外", "unknown": "位置未知"}
        parts.append(mapping.get(str(location_hint), str(location_hint)))

    body = "用户当前：" + "，".join(parts)

    age = age_seconds()
    if age is None:
        suffix = ""
    elif age < 60:
        suffix = f"（{int(age)} 秒前推送）"
    elif age < 3600:
        suffix = f"（{int(age / 60)} 分钟前推送）"
    else:
        suffix = f"（{int(age / 3600)} 小时前推送，数据可能过期）"

    line = body + suffix + "。"
    if is_quiet_required():
        line += " ⚠ 用户当前不便被打扰，禁止主动弹消息/进入漫游，只能写日记或留言板。"
    return line
