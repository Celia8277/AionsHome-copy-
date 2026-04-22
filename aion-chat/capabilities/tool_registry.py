"""
工具集注册表：本地工具 + MCP 工具 统一入口

本地工具通过 @register_tool(name=..., group=..., description=..., input_schema=...) 装饰器注册。
MCP 工具从 mcp_registry 实时拉取，full_name 形如 "ombre-brain.ember_search_memory"。

配置文件 data/tools.json：
  {
    "disabled": ["email.send", ...],   # 明确禁用的工具（黑名单）
    "groups": {                          # 工具分组映射（可选）
      "email.send": "work",
      "browser.goto": "research"
    }
  }
"""

import asyncio
import json
import logging
from typing import Any, Callable, Optional

from config import DATA_DIR

from . import mcp_registry as mcp_reg

log = logging.getLogger("tool_registry")

TOOLS_CONFIG_PATH = DATA_DIR / "tools.json"

DEFAULT_CONFIG = {"disabled": [], "groups": {}}


_LOCAL_TOOLS: dict[str, dict] = {}  # name -> { fn, description, input_schema, group }


def register_tool(
    name: str,
    description: str = "",
    input_schema: Optional[dict] = None,
    group: str = "general",
):
    """装饰器：注册一个本地工具。调用处：tool_registry.call('email.send', {...})"""
    def deco(fn: Callable):
        _LOCAL_TOOLS[name] = {
            "fn": fn,
            "description": description or (fn.__doc__ or "").strip().splitlines()[0] if fn.__doc__ else "",
            "input_schema": input_schema or {"type": "object", "properties": {}},
            "group": group,
        }
        return fn
    return deco


def _load_config() -> dict:
    if not TOOLS_CONFIG_PATH.exists():
        _save_config(DEFAULT_CONFIG)
        return dict(DEFAULT_CONFIG)
    try:
        data = json.loads(TOOLS_CONFIG_PATH.read_text(encoding="utf-8"))
        out = dict(DEFAULT_CONFIG)
        out.update(data)
        return out
    except Exception as e:
        log.warning("tools.json 读取失败: %s", e)
        return dict(DEFAULT_CONFIG)


def _save_config(cfg: dict):
    TOOLS_CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def is_enabled(name: str) -> bool:
    cfg = _load_config()
    return name not in cfg.get("disabled", [])


def toggle(name: str, enabled: bool):
    cfg = _load_config()
    disabled = set(cfg.get("disabled", []))
    if enabled:
        disabled.discard(name)
    else:
        disabled.add(name)
    cfg["disabled"] = sorted(disabled)
    _save_config(cfg)


def list_all(enabled_only: bool = False, group: Optional[str] = None) -> list[dict]:
    """聚合本地工具 + MCP 工具，返回统一格式列表。"""
    cfg = _load_config()
    disabled_set = set(cfg.get("disabled", []))
    group_map = cfg.get("groups", {})
    out: list[dict] = []

    # 本地工具
    for name, t in _LOCAL_TOOLS.items():
        en = name not in disabled_set
        if enabled_only and not en:
            continue
        g = group_map.get(name, t.get("group", "general"))
        if group and g != group:
            continue
        out.append({
            "name": name,
            "type": "local",
            "description": t["description"],
            "input_schema": t["input_schema"],
            "group": g,
            "enabled": en,
        })

    # MCP 工具
    for t in mcp_reg.registry.list_tools():
        name = t["full_name"]
        en = name not in disabled_set
        if enabled_only and not en:
            continue
        g = group_map.get(name, "mcp")
        if group and g != group:
            continue
        out.append({
            "name": name,
            "type": "mcp",
            "server": t["server"],
            "description": t["description"],
            "input_schema": t["input_schema"],
            "group": g,
            "enabled": en,
        })

    return out


def get_tool_schemas_for_llm(enabled_only: bool = True, group: Optional[str] = None) -> list[dict]:
    """生成 OpenAI / Claude function-calling 格式（简化版 JSON Schema 包装）。"""
    items = list_all(enabled_only=enabled_only, group=group)
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"].replace(".", "__"),  # 有些模型不允许点
                "description": t["description"],
                "parameters": t["input_schema"],
            },
            "_original_name": t["name"],
        }
        for t in items
    ]


async def call(name: str, arguments: dict) -> Any:
    """统一调用入口。检查启用状态，路由到本地 or MCP。"""
    if not is_enabled(name):
        raise PermissionError(f"tool disabled: {name}")

    if name in _LOCAL_TOOLS:
        fn = _LOCAL_TOOLS[name]["fn"]
        result = fn(**arguments) if arguments else fn()
        if asyncio.iscoroutine(result):
            result = await result
        return result

    # MCP 工具
    if "." in name:
        return await mcp_reg.registry.call_tool(name, arguments)

    raise KeyError(f"tool not found: {name}")


# ── 预注册的本地工具 ──────────────────────────────
# 延迟 import 避免循环依赖；在模块末尾注册。

def _register_builtins():
    from . import email_tool, noteboard

    @register_tool(
        name="email.send",
        description="发送邮件。需要配置 SMTP。",
        input_schema={
            "type": "object",
            "properties": {
                "to": {"type": "string", "description": "收件人邮箱"},
                "subject": {"type": "string"},
                "body": {"type": "string"},
                "html": {"type": "boolean", "default": False},
            },
            "required": ["to", "subject", "body"],
        },
        group="work",
    )
    async def _email_send(to: str, subject: str, body: str, html: bool = False):
        return await email_tool.send(to=to, subject=subject, body=body, html=html)

    @register_tool(
        name="noteboard.post",
        description="在留言板写一条留给用户的话（不会主动打扰，用户下次打开留言板看到）。",
        input_schema={
            "type": "object",
            "properties": {
                "content": {"type": "string", "description": "留言内容"},
            },
            "required": ["content"],
        },
        group="board",
    )
    async def _board_post(content: str):
        return await noteboard.post("ember", content)


_register_builtins()
