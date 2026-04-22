"""
情绪系统 HTTP 接口
"""

from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel

from ember import mood as mood_mod

router = APIRouter()


class CheckInPayload(BaseModel):
    text: str


class SetMoodPayload(BaseModel):
    mood: str
    intensity: float
    event: Optional[str] = ""


@router.get("/api/mood/state")
async def get_state():
    return mood_mod.get_state()


@router.post("/api/mood/check_in")
async def check_in(payload: CheckInPayload):
    result = await mood_mod.check_in(payload.text)
    return result


@router.post("/api/mood/set")
async def set_mood(payload: SetMoodPayload):
    await mood_mod.set_mood(payload.mood, payload.intensity, payload.event or "")
    return {"ok": True, "state": mood_mod.get_state()}


@router.get("/api/mood/decisions")
async def get_decisions(limit: int = 20):
    """小抽屉：返回阿燃最近做出的潜意识/心跳决策（从 ember.decisions 拉）。"""
    try:
        from ember.decisions import recent_decisions
        return {"decisions": recent_decisions(limit=limit)}
    except Exception:
        return {"decisions": []}
