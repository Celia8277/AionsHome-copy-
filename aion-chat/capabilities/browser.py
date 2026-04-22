"""
无头浏览器（Playwright）

设计要点：
  - 单例 Browser 实例，首次使用时冷启，空闲 30 分钟回收
  - 每个工具调用独立 context，不共享 cookie/storage；避免状态泄漏与互相干扰
  - try/finally 强制关 page + context，即使异常也不泄漏
  - 最大并发 context 数 = 3（信号量）
  - URL 黑名单（支付、银行）
  - 单次请求超时 30s，页面字节上限 500KB
  - 截图保存到 data/screenshots/roaming_<timestamp>.png

缺 playwright 时模块降级为不可用，工具抛 BrowserUnavailableError。
"""

import asyncio
import base64
import logging
import re
import time
from pathlib import Path
from typing import Optional

from config import SCREENSHOTS_DIR

log = logging.getLogger("browser")

try:
    from playwright.async_api import async_playwright, Browser as PWBrowser, BrowserContext
    PLAYWRIGHT_AVAILABLE = True
except Exception as e:
    log.warning("playwright 不可用：%s", e)
    PLAYWRIGHT_AVAILABLE = False
    PWBrowser = None  # type: ignore
    BrowserContext = None  # type: ignore


class BrowserUnavailableError(RuntimeError):
    pass


class BrowserBlockedURLError(PermissionError):
    pass


URL_BLACKLIST_PATTERNS = [
    r"(alipay|taobao/(order|pay)|jd\.com/order|weixin\.qq\.com/pay)",
    r"(icbc|abchina|ccb|boc|cmbchina|bankofchina)\.com",
    r"(paypal|stripe)\.com",
]

MAX_CONCURRENT_CONTEXTS = 3
IDLE_SHUTDOWN_SECONDS = 30 * 60  # 30 min
PAGE_TIMEOUT_MS = 30_000
MAX_CONTENT_BYTES = 500_000


def _is_blocked(url: str) -> bool:
    u = url.lower()
    return any(re.search(p, u) for p in URL_BLACKLIST_PATTERNS)


class _BrowserManager:
    def __init__(self):
        self._pw = None
        self._browser: Optional[PWBrowser] = None
        self._sem = asyncio.Semaphore(MAX_CONCURRENT_CONTEXTS)
        self._start_lock = asyncio.Lock()
        self._last_used: float = 0.0
        self._idle_task: Optional[asyncio.Task] = None

    async def _ensure_started(self):
        if self._browser is not None:
            return
        async with self._start_lock:
            if self._browser is not None:
                return
            if not PLAYWRIGHT_AVAILABLE:
                raise BrowserUnavailableError("playwright 未安装，请 pip install playwright && playwright install chromium")
            log.info("[browser] cold start chromium")
            self._pw = await async_playwright().start()
            self._browser = await self._pw.chromium.launch(headless=True)
            if not self._idle_task:
                self._idle_task = asyncio.create_task(self._idle_monitor())

    async def _idle_monitor(self):
        while True:
            try:
                await asyncio.sleep(60)
                if self._browser and self._last_used and time.time() - self._last_used > IDLE_SHUTDOWN_SECONDS:
                    log.info("[browser] idle 超时，回收")
                    await self.shutdown()
                    return
            except asyncio.CancelledError:
                return
            except Exception as e:
                log.warning("[browser] idle monitor: %s", e)

    async def new_context(self) -> "BrowserContext":
        await self._ensure_started()
        self._last_used = time.time()
        return await self._browser.new_context()

    async def shutdown(self):
        if self._idle_task:
            self._idle_task.cancel()
            self._idle_task = None
        if self._browser:
            try:
                await self._browser.close()
            except Exception:
                pass
            self._browser = None
        if self._pw:
            try:
                await self._pw.stop()
            except Exception:
                pass
            self._pw = None
        log.info("[browser] shutdown done")


browser_mgr = _BrowserManager()


# ── 工具函数：都走 try/finally，并发受信号量限制 ──

async def _open_and_close(action):
    """包装：semaphore + context 生命周期 + 清理。`action(page) -> Any`。"""
    async with browser_mgr._sem:
        context = await browser_mgr.new_context()
        page = None
        try:
            page = await context.new_page()
            return await action(page)
        finally:
            if page is not None:
                try:
                    if not page.is_closed():
                        await page.close()
                except Exception:
                    pass
            try:
                await context.close()
            except Exception:
                pass


def _check_url(url: str):
    if _is_blocked(url):
        raise BrowserBlockedURLError(f"URL 在黑名单内，拒绝访问：{url}")


async def goto(url: str) -> dict:
    """打开 URL，返回 body 文本（截断到 500KB）。"""
    _check_url(url)

    async def _work(page):
        await page.goto(url, timeout=PAGE_TIMEOUT_MS, wait_until="domcontentloaded")
        text = await page.inner_text("body")
        truncated = False
        if len(text.encode("utf-8")) > MAX_CONTENT_BYTES:
            text = text.encode("utf-8")[:MAX_CONTENT_BYTES].decode("utf-8", errors="ignore")
            truncated = True
        return {"url": url, "title": await page.title(), "text": text, "truncated": truncated}

    return await _open_and_close(_work)


async def extract(url: str, selector: str) -> dict:
    """打开 URL，按 CSS selector 抽文本。"""
    _check_url(url)

    async def _work(page):
        await page.goto(url, timeout=PAGE_TIMEOUT_MS, wait_until="domcontentloaded")
        elements = await page.query_selector_all(selector)
        texts = []
        for el in elements[:50]:
            try:
                texts.append((await el.inner_text()).strip())
            except Exception:
                pass
        return {"url": url, "selector": selector, "matches": texts}

    return await _open_and_close(_work)


async def screenshot(url: str) -> dict:
    """打开 URL 截图，保存到 data/screenshots/ 并返回相对路径。"""
    _check_url(url)

    async def _work(page):
        await page.goto(url, timeout=PAGE_TIMEOUT_MS, wait_until="domcontentloaded")
        fname = f"browser_{int(time.time())}.png"
        fpath = SCREENSHOTS_DIR / fname
        await page.screenshot(path=str(fpath), full_page=False)
        return {"url": url, "path": str(fpath), "filename": fname}

    return await _open_and_close(_work)


# ── 注册到 tool_registry ──

def _register_browser_tools():
    from . import tool_registry

    @tool_registry.register_tool(
        name="browser.goto",
        description="用无头浏览器打开 URL，返回 body 文本（截断 500KB）。禁止访问支付/银行类 URL。",
        input_schema={
            "type": "object",
            "properties": {"url": {"type": "string"}},
            "required": ["url"],
        },
        group="research",
    )
    async def _goto(url: str):
        return await goto(url)

    @tool_registry.register_tool(
        name="browser.extract",
        description="用无头浏览器打开 URL 并按 CSS selector 抽文本，返回匹配元素列表。",
        input_schema={
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "selector": {"type": "string", "description": "CSS selector"},
            },
            "required": ["url", "selector"],
        },
        group="research",
    )
    async def _extract(url: str, selector: str):
        return await extract(url, selector)

    @tool_registry.register_tool(
        name="browser.screenshot",
        description="用无头浏览器截图 URL，保存到 data/screenshots/ 并返回路径。",
        input_schema={
            "type": "object",
            "properties": {"url": {"type": "string"}},
            "required": ["url"],
        },
        group="research",
    )
    async def _screenshot(url: str):
        return await screenshot(url)


_register_browser_tools()
