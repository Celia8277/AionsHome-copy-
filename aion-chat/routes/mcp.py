"""
MCP 服务器注册 / 列表 / 调用 路由
"""

from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from capabilities.mcp_registry import registry
from capabilities import mcp_client

router = APIRouter()


class ServerUpsert(BaseModel):
    name: str
    transport: str = "streamable_http"
    url: str
    headers: Optional[dict] = None
    enabled: bool = True


class CallToolPayload(BaseModel):
    full_name: str
    arguments: dict = {}


@router.get("/api/mcp/servers")
async def list_servers():
    return {"servers": registry.list_servers()}


@router.post("/api/mcp/servers")
async def upsert_server(payload: ServerUpsert):
    if payload.transport not in ("streamable_http", "sse"):
        raise HTTPException(400, f"unsupported transport: {payload.transport}")
    registry.upsert_server(payload.model_dump())
    return {"ok": True}


@router.delete("/api/mcp/servers/{name}")
async def remove_server(name: str):
    ok = registry.remove_server(name)
    if not ok:
        raise HTTPException(404, f"server not found: {name}")
    return {"ok": True}


@router.post("/api/mcp/reload")
async def reload():
    result = await registry.reload_all()
    return result


@router.get("/api/mcp/tools")
async def list_tools(server: Optional[str] = None):
    return {"tools": registry.list_tools(server_name=server)}


@router.post("/api/mcp/test/{name}")
async def test_connect(name: str):
    """测试连接指定服务器，返回工具列表。"""
    s = registry.get_server(name)
    if not s:
        raise HTTPException(404, "server not found")
    try:
        tools = await mcp_client.list_tools(
            transport=s.get("transport", "streamable_http"),
            url=s["url"],
            headers=s.get("headers"),
        )
        return {"ok": True, "tools": tools}
    except Exception as e:
        raise HTTPException(500, f"connect failed: {e}")


@router.post("/api/mcp/call")
async def call_tool(payload: CallToolPayload):
    try:
        result = await registry.call_tool(payload.full_name, payload.arguments)
        return {"ok": True, "result": result}
    except KeyError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        raise HTTPException(500, f"call failed: {e}")
