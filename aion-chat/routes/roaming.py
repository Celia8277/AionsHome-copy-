"""
漫游模式 HTTP 接口
"""

import asyncio

from fastapi import APIRouter, HTTPException

from capabilities import roaming

router = APIRouter()


@router.post("/api/roaming/start")
async def start():
    if roaming.ROAMING_IN_PROGRESS.is_set():
        raise HTTPException(409, "a roaming session is already running")
    # 后台 task，立即返回
    asyncio.create_task(roaming.start(trigger="manual"))
    return {"ok": True, "message": "roaming session started in background"}


@router.get("/api/roaming/status")
async def get_status():
    return roaming.status()


@router.get("/api/roaming/history")
async def get_history(limit: int = 20):
    return {"history": roaming.history(limit=limit)}
