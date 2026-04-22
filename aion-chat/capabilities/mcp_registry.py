"""
MCP 服务器注册表
  data/mcp_servers.json 持久化
  启动时 reload_all() 并发拉每台的工具列表缓存在内存
  支持热重载：修改 json 后 API 调 reload 刷新
"""

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, Optional

from config import DATA_DIR

from . import mcp_client

log = logging.getLogger("mcp_registry")

REGISTRY_PATH = DATA_DIR / "mcp_servers.json"

DEFAULT_CONFIG = {"servers": []}


class _Registry:
    def __init__(self):
        self._servers: list[dict] = []
        # server_name -> list[tool dict]
        self._tools: dict[str, list[dict]] = {}
        self._load_lock = asyncio.Lock()

    # ── 配置文件读写 ──────────────────────────────
    def load_config(self) -> dict:
        if not REGISTRY_PATH.exists():
            self.save_config(DEFAULT_CONFIG)
            return dict(DEFAULT_CONFIG)
        try:
            return json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
        except Exception as e:
            log.warning("mcp_servers.json 读取失败: %s", e)
            return dict(DEFAULT_CONFIG)

    def save_config(self, cfg: dict):
        REGISTRY_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    # ── 核心：并发连接所有 enabled 服务器，拉工具列表 ──
    async def reload_all(self) -> dict:
        async with self._load_lock:
            cfg = self.load_config()
            servers = [s for s in cfg.get("servers", []) if s.get("enabled", True)]
            self._servers = cfg.get("servers", [])
            self._tools.clear()

            if not servers:
                log.info("[mcp] no enabled servers")
                return {"loaded": 0, "tools": 0}

            async def _fetch(s: dict):
                name = s.get("name", "")
                try:
                    tools = await mcp_client.list_tools(
                        transport=s.get("transport", "streamable_http"),
                        url=s["url"],
                        headers=s.get("headers"),
                    )
                    self._tools[name] = tools
                    log.info("[mcp] %s loaded %d tools", name, len(tools))
                except Exception as e:
                    log.warning("[mcp] %s connect failed: %s", name, e)
                    self._tools[name] = []

            await asyncio.gather(*(_fetch(s) for s in servers), return_exceptions=True)
            total = sum(len(v) for v in self._tools.values())
            log.info("[mcp] reload done: %d servers, %d tools", len(self._tools), total)
            return {"loaded": len(self._tools), "tools": total}

    # ── 查询 ──────────────────────────────────────
    def list_servers(self) -> list[dict]:
        return list(self._servers)

    def list_tools(self, server_name: Optional[str] = None) -> list[dict]:
        """返回 [{server, name, description, input_schema}]"""
        out = []
        for sname, tools in self._tools.items():
            if server_name and sname != server_name:
                continue
            for t in tools:
                out.append({
                    "server": sname,
                    "name": t["name"],
                    "full_name": f"{sname}.{t['name']}",
                    "description": t.get("description", ""),
                    "input_schema": t.get("input_schema", {}),
                })
        return out

    def get_server(self, name: str) -> Optional[dict]:
        for s in self._servers:
            if s.get("name") == name:
                return s
        return None

    # ── 写操作 ────────────────────────────────────
    def upsert_server(self, server: dict):
        cfg = self.load_config()
        servers = cfg.get("servers", [])
        for i, s in enumerate(servers):
            if s.get("name") == server.get("name"):
                servers[i] = server
                break
        else:
            servers.append(server)
        cfg["servers"] = servers
        self.save_config(cfg)

    def remove_server(self, name: str) -> bool:
        cfg = self.load_config()
        before = len(cfg.get("servers", []))
        cfg["servers"] = [s for s in cfg.get("servers", []) if s.get("name") != name]
        after = len(cfg["servers"])
        self.save_config(cfg)
        return before != after

    # ── 工具调用转发 ──────────────────────────────
    async def call_tool(self, full_name: str, arguments: dict) -> Any:
        """full_name 形如 'ombre-brain.ember_search_memory'"""
        if "." not in full_name:
            raise ValueError(f"tool full_name must be 'server.tool', got: {full_name}")
        server_name, tool_name = full_name.split(".", 1)
        server = self.get_server(server_name)
        if not server:
            raise KeyError(f"server not found: {server_name}")
        return await mcp_client.call_tool(
            transport=server.get("transport", "streamable_http"),
            url=server["url"],
            tool_name=tool_name,
            arguments=arguments,
            headers=server.get("headers"),
        )


registry = _Registry()
