"""
跨设备感知层 HTTP 接口
POST /api/telemetry       外部设备推送状态
GET  /api/telemetry/latest 调试查当前快照
"""

import logging
from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel

from capabilities import telemetry
from config import SETTINGS

log = logging.getLogger("routes.telemetry")

router = APIRouter()

MAX_BODY_BYTES = 4096


class TelemetryPayload(BaseModel):
    device: str
    activity: Optional[str] = None
    battery: Optional[float] = None
    timestamp: Optional[float] = None
    foreground: Optional[bool] = None
    locked: Optional[bool] = None
    network: Optional[str] = None
    location_hint: Optional[str] = None


@router.post("/api/telemetry")
async def post_telemetry(
    request: Request,
    x_telemetry_token: Optional[str] = Header(default=None),
):
    # 大小限制
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        raise HTTPException(413, f"payload too large (>{MAX_BODY_BYTES} bytes)")

    # 可选 token 校验
    expected = SETTINGS.get("telemetry_token") if isinstance(SETTINGS, dict) else None
    if expected:
        if x_telemetry_token != expected:
            raise HTTPException(401, "invalid telemetry token")

    # 解析 + 校验
    try:
        payload = TelemetryPayload.model_validate_json(raw)
    except Exception as e:
        raise HTTPException(422, f"invalid payload: {e}")

    stored = await telemetry.update(payload.model_dump(exclude_none=True))
    return {"ok": True, "received_at": stored.get("received_at")}


@router.get("/api/telemetry/latest")
async def get_latest():
    return {
        "snapshot": telemetry.get_latest(),
        "age_seconds": telemetry.age_seconds(),
        "quiet_required": telemetry.is_quiet_required(),
        "prompt_line": telemetry.format_for_prompt(),
    }
