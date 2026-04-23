"""
米家（小米）智能设备控制 —— 通过小米云 API（api.io.mi.com）

优势：不要求本地局域网，从 VPS 也能控制家里的设备。
限制：仅支持"云端可达"的小米账号。

配置（data/settings.json）：
  xiaomi_user     账号（手机号/邮箱）
  xiaomi_pass     密码
  xiaomi_country  服务器区域（默认 'cn'）

阿燃可用工具：
  mijia.list_devices          列账号下所有设备
  mijia.light_on              开灯
  mijia.light_off             关灯
  mijia.light_set_brightness  调亮度 1-100
  mijia.light_set_temperature 调色温 1700K-6500K
  mijia.light_rgb             调 RGB 颜色
  mijia.light_status          查当前状态

当前灯型规格按"米家床头灯 2" (yeelink.light.bslamp2) 写。如果换别的灯
型号，调整 _LIGHT_SPEC 里的 (siid, piid) 即可。
"""

import asyncio
import logging
from typing import Optional

from config import SETTINGS

log = logging.getLogger("mijia")

# 米家床头灯 2 (yeelink.light.bslamp2) 的 MIOT 映射
# 如果接入别的灯，按设备的 miot-spec 文档改
_LIGHT_SPEC = {
    "on":         (2, 1),   # bool
    "brightness": (2, 2),   # 1-100
    "color_temp": (2, 3),   # 1700-6500 K
    "color":      (2, 4),   # 24-bit RGB int
}


class _MiJiaClient:
    def __init__(self):
        self._mc = None
        self._devices: Optional[list[dict]] = None  # name->did cache

    def _get_cfg(self):
        user = (SETTINGS.get("xiaomi_user") or "").strip()
        pwd = (SETTINGS.get("xiaomi_pass") or "").strip()
        country = (SETTINGS.get("xiaomi_country") or "cn").strip()
        if not (user and pwd):
            raise RuntimeError("xiaomi_user / xiaomi_pass 未在 settings 里配置")
        return user, pwd, country

    def _ensure_login(self):
        if self._mc is not None:
            return
        try:
            from micloud import MiCloud
        except ImportError as e:
            raise RuntimeError(f"micloud 未安装：{e}。pip install micloud")
        user, pwd, _ = self._get_cfg()
        mc = MiCloud(user, pwd)
        if not mc.login():
            raise RuntimeError("米家登录失败（账号/密码不对，或小米暂时拒绝了请求）")
        self._mc = mc
        log.info("[mijia] 米家登录成功 user=%s", user)

    def _country(self) -> str:
        return self._get_cfg()[2]

    def invalidate(self):
        """登录失败或 token 过期后重置"""
        self._mc = None
        self._devices = None

    # ── 设备列表 ────────────────────────────────
    def list_devices(self) -> list[dict]:
        self._ensure_login()
        raw = self._mc.get_devices(country=self._country()) or []
        self._devices = raw
        return [
            {
                "name": d.get("name"),
                "model": d.get("model"),
                "did": d.get("did"),
                "online": bool(d.get("isOnline")),
            }
            for d in raw
        ]

    def _resolve_did(self, name: str) -> str:
        if self._devices is None:
            self.list_devices()
        devs = self._devices or []
        for d in devs:
            if d.get("name") == name:
                return d.get("did")
        # 模糊匹配兜底
        for d in devs:
            if name and name in (d.get("name") or ""):
                return d.get("did")
        raise KeyError(f"没找到名叫 '{name}' 的米家设备。先调 mijia.list_devices 看看")

    # ── MIOT 读写 ────────────────────────────────
    def _call_miot(self, did: str, method: str, params: list) -> dict:
        self._ensure_login()
        try:
            return self._mc.request_miot_api(
                country=self._country(),
                did=did,
                method=method,
                params=params,
            )
        except Exception:
            # token 可能过期，重置一次下次重登
            self.invalidate()
            raise

    def set_prop(self, name: str, key: str, value) -> dict:
        did = self._resolve_did(name)
        siid, piid = _LIGHT_SPEC[key]
        resp = self._call_miot(did, "set_properties", [
            {"did": did, "siid": siid, "piid": piid, "value": value}
        ])
        return {"ok": True, "name": name, key: value, "response": resp}

    def get_prop(self, name: str, key: str):
        did = self._resolve_did(name)
        siid, piid = _LIGHT_SPEC[key]
        resp = self._call_miot(did, "get_properties", [
            {"did": did, "siid": siid, "piid": piid}
        ])
        items = (resp or {}).get("result") or []
        return items[0].get("value") if items else None


_client = _MiJiaClient()


# ── 公共 async 函数（方便外部 / 路由层调用） ─────────
async def list_devices() -> list[dict]:
    return await asyncio.to_thread(_client.list_devices)


async def light_on(name: str) -> dict:
    return await asyncio.to_thread(_client.set_prop, name, "on", True)


async def light_off(name: str) -> dict:
    return await asyncio.to_thread(_client.set_prop, name, "on", False)


async def light_set_brightness(name: str, value: int) -> dict:
    value = max(1, min(100, int(value)))
    return await asyncio.to_thread(_client.set_prop, name, "brightness", value)


async def light_set_temperature(name: str, value: int) -> dict:
    value = max(1700, min(6500, int(value)))
    return await asyncio.to_thread(_client.set_prop, name, "color_temp", value)


async def light_rgb(name: str, color: int) -> dict:
    """color: 24-bit 整数，例如 0xFF0000 (红) / 0x00FF00 (绿) / 0x0000FF (蓝)"""
    color = max(0, min(0xFFFFFF, int(color)))
    return await asyncio.to_thread(_client.set_prop, name, "color", color)


async def light_status(name: str) -> dict:
    def _sync():
        return {
            "name":       name,
            "on":         _client.get_prop(name, "on"),
            "brightness": _client.get_prop(name, "brightness"),
            "color_temp": _client.get_prop(name, "color_temp"),
        }
    return await asyncio.to_thread(_sync)


# ── 注册到 tool_registry ───────────────────────
def _register_mijia_tools():
    from . import tool_registry

    @tool_registry.register_tool(
        name="mijia.list_devices",
        description="列出米家账号下所有设备（查设备名和在线状态）",
        input_schema={"type": "object", "properties": {}},
        group="home",
    )
    async def _t_list():
        return await list_devices()

    @tool_registry.register_tool(
        name="mijia.light_on",
        description="打开指定米家灯",
        input_schema={
            "type": "object",
            "properties": {"name": {"type": "string", "description": "米家 App 里的灯名字，如 '米家床头灯2'"}},
            "required": ["name"],
        },
        group="home",
    )
    async def _t_on(name: str):
        return await light_on(name)

    @tool_registry.register_tool(
        name="mijia.light_off",
        description="关闭指定米家灯",
        input_schema={
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
        group="home",
    )
    async def _t_off(name: str):
        return await light_off(name)

    @tool_registry.register_tool(
        name="mijia.light_set_brightness",
        description="设置米家灯亮度（1-100，数字越大越亮）",
        input_schema={
            "type": "object",
            "properties": {
                "name":  {"type": "string"},
                "value": {"type": "integer", "minimum": 1, "maximum": 100},
            },
            "required": ["name", "value"],
        },
        group="home",
    )
    async def _t_bri(name: str, value: int):
        return await light_set_brightness(name, value)

    @tool_registry.register_tool(
        name="mijia.light_set_temperature",
        description="设置米家灯色温（K，1700 最暖 ~ 6500 最冷白）",
        input_schema={
            "type": "object",
            "properties": {
                "name":  {"type": "string"},
                "value": {"type": "integer", "minimum": 1700, "maximum": 6500},
            },
            "required": ["name", "value"],
        },
        group="home",
    )
    async def _t_temp(name: str, value: int):
        return await light_set_temperature(name, value)

    @tool_registry.register_tool(
        name="mijia.light_rgb",
        description="设置米家彩灯的 RGB 颜色。color 是 24 位整数：红=16711680(0xFF0000)，绿=65280(0x00FF00)，蓝=255(0x0000FF)，紫=8388736",
        input_schema={
            "type": "object",
            "properties": {
                "name":  {"type": "string"},
                "color": {"type": "integer", "minimum": 0, "maximum": 16777215},
            },
            "required": ["name", "color"],
        },
        group="home",
    )
    async def _t_rgb(name: str, color: int):
        return await light_rgb(name, color)

    @tool_registry.register_tool(
        name="mijia.light_status",
        description="查询米家灯当前状态（开关/亮度/色温）",
        input_schema={
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
        group="home",
    )
    async def _t_stat(name: str):
        return await light_status(name)


_register_mijia_tools()
