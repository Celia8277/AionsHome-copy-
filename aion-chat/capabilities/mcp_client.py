"""
通用 MCP 客户端

支持传输层：streamable_http（优先）/ sse
每次 call_tool 临时建立 session —— 无状态、简单、稳定。
显式设置 Accept: application/json, text/event-stream 兜底，避免 HTTP 406。

缺 mcp SDK 时整个模块降级为"不可用"，call_tool 抛 MCPUnavailableError。
"""

import logging
from typing import Any, Optional

log = logging.getLogger("mcp_client")

try:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    from mcp.client.sse import sse_client
    MCP_AVAILABLE = True
except Exception as e:  # ImportError 或子模块缺失
    log.warning("mcp SDK 不可用，MCP 工具将被禁用：%s", e)
    MCP_AVAILABLE = False
    ClientSession = None  # type: ignore
    streamablehttp_client = None  # type: ignore
    sse_client = None  # type: ignore


class MCPUnavailableError(RuntimeError):
    pass


class MCPTransportError(RuntimeError):
    pass


REQUIRED_ACCEPT = "application/json, text/event-stream"


def _ensure_accept_header(headers: Optional[dict]) -> dict:
    h = dict(headers or {})
    # 避免覆盖用户自己设的 Accept；缺失时塞入符合 MCP StreamableHTTP 协议的默认值
    if not any(k.lower() == "accept" for k in h.keys()):
        h["Accept"] = REQUIRED_ACCEPT
    return h


async def _open_session(transport: str, url: str, headers: Optional[dict]):
    """返回 (async context manager stack, session) —— 调用方用 async with 管理生命周期。"""
    if not MCP_AVAILABLE:
        raise MCPUnavailableError("mcp SDK 未安装，请 pip install mcp")

    safe_headers = _ensure_accept_header(headers)

    if transport == "streamable_http":
        return streamablehttp_client(url, headers=safe_headers)
    if transport == "sse":
        return sse_client(url, headers=safe_headers)
    raise MCPTransportError(f"unsupported transport: {transport}")


async def list_tools(transport: str, url: str, headers: Optional[dict] = None) -> list[dict]:
    """连到一个 MCP 服务器，返回它暴露的工具列表。"""
    if not MCP_AVAILABLE:
        raise MCPUnavailableError("mcp SDK 未安装")

    if transport == "streamable_http":
        async with streamablehttp_client(url, headers=_ensure_accept_header(headers)) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                resp = await session.list_tools()
                return [_tool_to_dict(t) for t in resp.tools]
    elif transport == "sse":
        async with sse_client(url, headers=_ensure_accept_header(headers)) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                resp = await session.list_tools()
                return [_tool_to_dict(t) for t in resp.tools]
    else:
        raise MCPTransportError(f"unsupported transport: {transport}")


async def call_tool(
    transport: str,
    url: str,
    tool_name: str,
    arguments: dict,
    headers: Optional[dict] = None,
) -> Any:
    """调用远端 MCP 工具，返回 result.content 原样。"""
    if not MCP_AVAILABLE:
        raise MCPUnavailableError("mcp SDK 未安装")

    if transport == "streamable_http":
        async with streamablehttp_client(url, headers=_ensure_accept_header(headers)) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(tool_name, arguments=arguments)
                return _result_to_text(result)
    elif transport == "sse":
        async with sse_client(url, headers=_ensure_accept_header(headers)) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(tool_name, arguments=arguments)
                return _result_to_text(result)
    else:
        raise MCPTransportError(f"unsupported transport: {transport}")


def _tool_to_dict(tool) -> dict:
    return {
        "name": getattr(tool, "name", ""),
        "description": getattr(tool, "description", "") or "",
        "input_schema": getattr(tool, "inputSchema", None) or {},
    }


def _result_to_text(result) -> Any:
    """尝试把 call_tool 返回解析成 Python 原生值（文本/JSON/列表）。"""
    content = getattr(result, "content", None)
    if content is None:
        return None
    # content 是 TextContent / ImageContent 列表
    parts = []
    for c in content:
        t = getattr(c, "text", None)
        if t is not None:
            parts.append(t)
    if len(parts) == 1:
        return parts[0]
    return parts or content
