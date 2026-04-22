"""
Ember 能力子包
从 ember-gateway/main_v25.py 拆出来的潜意识 / 情绪 / 感知 / 决策能力。

全局并发控制：
  LLM_ACTION_LOCK   —— subconscious 与 heartbeat 写动作时的互斥锁
  ROAMING_IN_PROGRESS —— 漫游进行中标志，subconscious 见此则让位
"""

import asyncio

LLM_ACTION_LOCK: asyncio.Lock = asyncio.Lock()
ROAMING_IN_PROGRESS: asyncio.Event = asyncio.Event()
