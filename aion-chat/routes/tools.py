"""
工具集 HTTP 接口
"""

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from capabilities import tool_registry

router = APIRouter()


class TogglePayload(BaseModel):
    enabled: bool


class CallPayload(BaseModel):
    name: str
    arguments: dict = {}


@router.get("/api/tools")
async def list_tools(group: Optional[str] = None, enabled_only: bool = False):
    return {"tools": tool_registry.list_all(enabled_only=enabled_only, group=group)}


@router.post("/api/tools/{name:path}/toggle")
async def toggle(name: str, payload: TogglePayload):
    tool_registry.toggle(name, payload.enabled)
    return {"ok": True, "name": name, "enabled": payload.enabled}


@router.post("/api/tools/call")
async def call_tool(payload: CallPayload):
    try:
        result = await tool_registry.call(payload.name, payload.arguments)
        return {"ok": True, "result": result}
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except KeyError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        raise HTTPException(500, f"call failed: {e}")
