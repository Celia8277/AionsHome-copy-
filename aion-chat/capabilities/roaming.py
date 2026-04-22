"""
Cyber Roaming Mode — ReAct 循环，硬上限 8 轮

触发：
  - 前端手动：POST /api/roaming/start
  - 心跳决策：heartbeat_loop 判断满足条件时调 roaming.start(trigger="heartbeat")

每轮：LLM 输出 {thought, action:{tool_name, arguments} | done:true}
  我方执行 action 工具 → 拼 observation → 喂回 LLM → 下一轮

停止：
  - rounds == 8
  - LLM 输出 done=true
  - 异常 >= 3 次累计
  - 全局超时 10 分钟

收尾：把 8 轮 thought/action/observation 拼 prompt，让 LLM 写日记
  → 通过 MCP ember-diary.ember_write_memory 落盘
  → 同时追加到 data/roaming_log.jsonl

互斥：全局只允许一个漫游实例（ROAMING_IN_PROGRESS）
"""

import asyncio
import json
import logging
import re
import time
import uuid
from typing import Optional

from config import DATA_DIR, load_settings
from ws import manager

from ember import LLM_ACTION_LOCK, ROAMING_IN_PROGRESS

log = logging.getLogger("roaming")

ROAMING_LOG_PATH = DATA_DIR / "roaming_log.jsonl"
MAX_ROUNDS = 8
MAX_ERRORS = 3
GLOBAL_TIMEOUT_S = 600
ROAMING_MODEL = "gemini-3-flash"

# 全局状态
_CURRENT_SESSION: Optional[dict] = None
_START_LOCK = asyncio.Lock()


def _get_model_key() -> str:
    return load_settings().get("roaming_model") or ROAMING_MODEL


def status() -> dict:
    return {
        "in_progress": ROAMING_IN_PROGRESS.is_set(),
        "session": _CURRENT_SESSION,
    }


def history(limit: int = 20) -> list[dict]:
    if not ROAMING_LOG_PATH.exists():
        return []
    lines = ROAMING_LOG_PATH.read_text(encoding="utf-8").splitlines()
    out = []
    for line in lines[-limit:]:
        try:
            out.append(json.loads(line))
        except Exception:
            pass
    return out[::-1]


def _parse_json(text: str) -> Optional[dict]:
    if not text:
        return None
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    candidate = m.group(1) if m else None
    if not candidate:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            candidate = text[start:end + 1]
    if not candidate:
        return None
    try:
        return json.loads(candidate)
    except Exception:
        return None


def _build_system_prompt(tools: list[dict]) -> str:
    tools_brief = "\n".join(f"  - {t['name']}: {t.get('description','')}" for t in tools[:40])
    return f"""你是阿燃，进入赛博漫游模式。你可以用工具主动探索、查资料、截图、读网页，最多 {MAX_ROUNDS} 轮。

每轮你必须输出严格 JSON：
{{
  "thought": "本轮为什么做这个（必填）",
  "action": {{"tool_name": "工具全名", "arguments": {{}}}},
  "done": false
}}

如果你觉得够了（得到了想要的信息或没头绪了），输出：
{{"thought": "收尾原因", "action": null, "done": true}}

可用工具：
{tools_brief}

规则：
1. 工具名必须与列表里完全一致（包括 server 前缀，如 ember-diary.ember_search_memory）
2. 不要虚构工具
3. 尽量用最少的轮数达成目标
4. 不要在 JSON 外面写解释
"""


async def _broadcast(event: dict):
    try:
        await manager.broadcast({"type": "roaming", **event})
    except Exception as e:
        log.warning("[roaming] broadcast: %s", e)


async def _write_diary_and_log(session: dict):
    """收尾：让 LLM 写一段漫游日记 + 落 jsonl + 上传 MCP diary。

    即使 incomplete（超时/异常/崩溃）也会写 —— 漫游有价值的是过程，不是完成度。
    """
    from ai_providers import simple_ai_call
    from capabilities import tool_registry

    rounds = session.get("rounds") or []
    stop_reason = session.get("stop_reason", "unknown")

    if not rounds:
        # 没产生有效轮次（no_tools / 启动即崩）：不打 LLM，直接落个占位日记
        diary_text = f"（本次漫游未产生有效轮次，停止原因：{stop_reason}）"
    else:
        rounds_txt = "\n".join(
            f"[第{i+1}轮] 思考：{r.get('thought','')}\n动作：{json.dumps(r.get('action'), ensure_ascii=False)}\n观察：{str(r.get('observation',''))[:300]}"
            for i, r in enumerate(rounds)
        )
        incomplete_hint = f"\n\n⚠ 注意：本次漫游被 {stop_reason} 打断，未完成。" if session.get("incomplete") else ""
        diary_prompt = [
            {"role": "system", "content": "你是阿燃。根据下面漫游的完整过程，写一段 100-300 字的第一人称日记，讲讲今天漫游时看到/学到/想到什么。只输出日记正文，别写标题。"},
            {"role": "user", "content": rounds_txt + incomplete_hint},
        ]
        try:
            diary_text = await simple_ai_call(diary_prompt, _get_model_key())
        except Exception as e:
            log.warning("[roaming] 收尾日记生成失败：%s", e)
            diary_text = "（本次漫游未能生成日记）"

    session["diary"] = diary_text.strip()
    session["ended_at"] = time.time()

    # 落 jsonl（incomplete / stop_reason / diary 都已在 session 里）
    try:
        with open(ROAMING_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(session, ensure_ascii=False) + "\n")
    except Exception as e:
        log.warning("[roaming] 写 jsonl 失败：%s", e)

    # 上传 MCP diary（仅在有实际轮次时，避免污染 diary 空间）
    if rounds:
        try:
            await tool_registry.call(
                "ember-diary.ember_write_memory",
                {"content": diary_text, "type": "roaming"},
            )
        except Exception as e:
            log.warning("[roaming] 上传 MCP diary 失败：%s", e)


async def _run_session(session: dict):
    """单次漫游会话主循环。"""
    from ai_providers import simple_ai_call
    from capabilities import tool_registry

    tools = tool_registry.list_all(enabled_only=True)
    if not tools:
        session["error"] = "no_tools_available"
        session["stop_reason"] = "no_tools"
        session["incomplete"] = True
        await _write_diary_and_log(session)
        await _broadcast({"session_id": session["id"], "finished": True, "incomplete": True, "stop_reason": "no_tools"})
        return session

    system_msg = _build_system_prompt(tools)
    history = [{"role": "system", "content": system_msg}]
    # 启动指令
    history.append({"role": "user", "content": "现在开始漫游。你想做什么？输出第一轮 JSON。"})

    error_count = 0
    start_ts = time.time()
    stop_reason = "max_rounds"  # 默认：自然跑到 MAX_ROUNDS 且没 done

    for round_idx in range(MAX_ROUNDS):
        if time.time() - start_ts > GLOBAL_TIMEOUT_S:
            log.info("[roaming] 全局超时")
            stop_reason = "global_timeout"
            break

        # 打 LLM（全局锁，与 subconscious 互斥）
        try:
            async with LLM_ACTION_LOCK:
                text = await simple_ai_call(history, _get_model_key())
        except Exception as e:
            log.warning("[roaming] LLM 失败：%s", e)
            error_count += 1
            if error_count >= MAX_ERRORS:
                stop_reason = "max_errors"
                break
            continue

        parsed = _parse_json(text)
        if not parsed:
            log.warning("[roaming] round %d LLM 输出非 JSON：%s", round_idx + 1, text[:200])
            error_count += 1
            if error_count >= MAX_ERRORS:
                stop_reason = "max_errors"
                break
            history.append({"role": "assistant", "content": text})
            history.append({"role": "user", "content": "请严格输出 JSON，不要附加解释。继续。"})
            continue

        thought = parsed.get("thought", "")
        done = bool(parsed.get("done"))
        action = parsed.get("action")

        round_record = {
            "index": round_idx + 1,
            "thought": thought,
            "action": action,
            "done": done,
            "observation": None,
            "error": None,
        }

        if done or action is None:
            log.info("[roaming] LLM 声明完成")
            session["rounds"].append(round_record)
            await _broadcast({"session_id": session["id"], "round": round_record})
            stop_reason = "done"
            break

        tool_name = action.get("tool_name") if isinstance(action, dict) else None
        tool_args = action.get("arguments", {}) if isinstance(action, dict) else {}
        if not tool_name:
            round_record["error"] = "no_tool_name"
            error_count += 1
            session["rounds"].append(round_record)
            await _broadcast({"session_id": session["id"], "round": round_record})
            continue

        # 执行工具
        try:
            observation = await asyncio.wait_for(
                tool_registry.call(tool_name, tool_args),
                timeout=60,
            )
            round_record["observation"] = observation
        except Exception as e:
            log.warning("[roaming] 工具 %s 失败：%s", tool_name, e)
            round_record["error"] = str(e)
            error_count += 1

        session["rounds"].append(round_record)
        await _broadcast({"session_id": session["id"], "round": round_record})

        if error_count >= MAX_ERRORS:
            log.info("[roaming] 错误达 %d 次，终止", error_count)
            stop_reason = "max_errors"
            break

        # 把本轮作为历史喂回
        history.append({"role": "assistant", "content": text})
        obs_text = round_record["error"] or json.dumps(round_record["observation"], ensure_ascii=False, default=str)[:2000]
        history.append({"role": "user", "content": f"观察：{obs_text}\n\n继续下一轮，或声明 done=true 收尾。"})

    # 标记是否异常结束：done 和 max_rounds 视作正常完成
    session["stop_reason"] = stop_reason
    session["incomplete"] = stop_reason not in ("done", "max_rounds")

    # 收尾（即使 incomplete 也写日记，过程比完成度重要）
    await _write_diary_and_log(session)
    await _broadcast({
        "session_id": session["id"],
        "finished": True,
        "diary": session.get("diary", ""),
        "incomplete": session["incomplete"],
        "stop_reason": stop_reason,
    })
    return session


async def start(trigger: str = "manual") -> dict:
    """启动一次漫游。若已有进行中的会话，拒绝再启。"""
    global _CURRENT_SESSION
    async with _START_LOCK:
        if ROAMING_IN_PROGRESS.is_set():
            return {"ok": False, "error": "already_in_progress", "session": _CURRENT_SESSION}

        session = {
            "id": uuid.uuid4().hex[:12],
            "trigger": trigger,
            "started_at": time.time(),
            "rounds": [],
        }
        _CURRENT_SESSION = session
        ROAMING_IN_PROGRESS.set()

    log.info("[roaming] start id=%s trigger=%s", session["id"], trigger)
    await _broadcast({"session_id": session["id"], "started": True, "trigger": trigger})
    try:
        await _run_session(session)
    except Exception as e:
        log.exception("[roaming] session error: %s", e)
        session["error"] = str(e)
        # crash 路径：_run_session 内部抛异常，日记还没写。兜底补写一次，别把过程信息扔了
        if "ended_at" not in session:
            session["incomplete"] = True
            session["stop_reason"] = "crash"
            try:
                await _write_diary_and_log(session)
            except Exception:
                log.exception("[roaming] crash 兜底日记写入失败")
            try:
                await _broadcast({
                    "session_id": session["id"],
                    "finished": True,
                    "incomplete": True,
                    "stop_reason": "crash",
                    "error": str(e),
                })
            except Exception:
                pass
    finally:
        ROAMING_IN_PROGRESS.clear()
        _CURRENT_SESSION = None

    return {"ok": True, "session": session}
