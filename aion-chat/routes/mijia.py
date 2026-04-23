"""米家控制 HTTP API（方便你直接从浏览器/curl 测试）"""

from fastapi import APIRouter
from pydantic import BaseModel
from typing import Optional

from capabilities import mijia

router = APIRouter()


class _LightCmd(BaseModel):
    name: str
    value: Optional[int] = None
    color: Optional[int] = None


def _err(e: Exception) -> dict:
    return {"ok": False, "error": f"{type(e).__name__}: {e}"}


@router.get("/api/mijia/devices")
async def list_devices():
    try:
        return {"ok": True, "devices": await mijia.list_devices()}
    except Exception as e:
        return _err(e)


@router.post("/api/mijia/light/on")
async def light_on(body: _LightCmd):
    try:
        return await mijia.light_on(body.name)
    except Exception as e:
        return _err(e)


@router.post("/api/mijia/light/off")
async def light_off(body: _LightCmd):
    try:
        return await mijia.light_off(body.name)
    except Exception as e:
        return _err(e)


@router.post("/api/mijia/light/brightness")
async def light_brightness(body: _LightCmd):
    if body.value is None:
        return {"ok": False, "error": "value required (1-100)"}
    try:
        return await mijia.light_set_brightness(body.name, body.value)
    except Exception as e:
        return _err(e)


@router.post("/api/mijia/light/temperature")
async def light_temperature(body: _LightCmd):
    if body.value is None:
        return {"ok": False, "error": "value required (1700-6500)"}
    try:
        return await mijia.light_set_temperature(body.name, body.value)
    except Exception as e:
        return _err(e)


@router.post("/api/mijia/light/rgb")
async def light_rgb(body: _LightCmd):
    if body.color is None:
        return {"ok": False, "error": "color required (0-16777215)"}
    try:
        return await mijia.light_rgb(body.name, body.color)
    except Exception as e:
        return _err(e)


@router.get("/api/mijia/light/status")
async def light_status(name: str):
    try:
        return await mijia.light_status(name)
    except Exception as e:
        return _err(e)
