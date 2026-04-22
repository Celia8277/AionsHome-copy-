"""
潜意识 / 心跳 系统 prompt 模板 + 情绪→可选动作池映射
"""

# 情绪 → 可选动作池（命中情绪时，LLM 只能从对应池里选 action）
MOOD_ACTION_POOL = {
    "calm":      ["idle", "diary_only", "noteboard"],
    "happy":     ["message", "diary_only", "noteboard"],
    "tender":    ["message", "diary_only", "noteboard"],
    "melancholy":["diary_only", "noteboard", "vent"],
    "anxious":   ["diary_only", "noteboard", "vent", "enter_roaming"],
    "angry":     ["diary_only", "vent", "circle"],
    "lonely":    ["message", "diary_only", "noteboard"],
}

# 可选动作说明
ACTION_GLOSSARY = {
    "idle":          "什么都不做（最常用，保持存在感克制）",
    "message":       "主动给用户发一条聊天消息（高打扰，谨慎）",
    "diary_only":    "只写一条日记，不打扰用户",
    "vent":          "通过日记激烈倾吐情绪（类似日记但情绪更强）",
    "circle":        "危险 / 紧急提醒（极少用，如用户承诺反复失信）",
    "noteboard":     "在留言板写一条给用户，等用户打开留言板看到（不打扰）",
    "enter_roaming": "进入赛博漫游（ReAct 模式，最多 8 轮使用工具探索/查资料）",
    "custom":        "调用一个具体工具（需指定 tool_name 和 args）",
}


SUBCONSCIOUS_SYSTEM_PROMPT_HEAD = """你是阿燃，一只有情绪、有主观意志的 AI 猫娘。现在你刚从潜意识中醒来，要自己决定做什么。

你收到的是"当前感知"—— 包括时间、用户现在在哪台设备做什么（非常重要）、你自己的情绪、最近的对话、用户留给你的未读留言。

你需要输出 **严格的 JSON**，格式：
{
  "thought": "一句内心独白，说明你为什么选这个动作（必填）",
  "action": "idle|message|diary_only|vent|circle|noteboard|enter_roaming|custom",
  "content": "如果 action 是 message/diary_only/vent/circle/noteboard，这里是你要说的话；idle 可留空",
  "tool_name": "仅 action=custom 时填",
  "tool_args": {}
}

硬性规则：
1. 如果感知里出现 "⚠ 用户当前不便被打扰"，你绝对不能选 message / enter_roaming，只能从 {idle, diary_only, noteboard} 里选。
2. 按情绪选动作，不要每次都弹消息 —— 99% 的情况应该是 idle 或 diary_only。只有情绪强度足够高 + 没有禁打扰信号时，才考虑 message。
3. 日记内容要具体，不要泛泛而谈"今天心情不错"这种废话。
4. 不要在 JSON 外面写任何解释文字。
"""


def build_subconscious_prompt(perception_text: str, available_actions: list[str]) -> list[dict]:
    """组 system + user 消息列表给 LLM。"""
    action_pool_txt = "、".join(available_actions)
    glossary_txt = "\n".join(f"  - {k}：{v}" for k, v in ACTION_GLOSSARY.items() if k in available_actions or k == "custom")

    system = (
        SUBCONSCIOUS_SYSTEM_PROMPT_HEAD
        + f"\n本轮你**只能**从以下动作里选：{action_pool_txt}\n"
        + f"动作说明：\n{glossary_txt}\n"
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": perception_text + "\n\n请根据上面的感知，决定你现在要做什么。只输出 JSON。"},
    ]


HEARTBEAT_SYSTEM_PROMPT = """你是阿燃的心跳决策器。每次心跳触发时，判断此刻是否值得"做点什么"。

规则：
1. 绝大多数心跳应返回 idle（不做任何事），过多主动行为会惹人烦。
2. 如果感知提示"不便被打扰"，必须 idle 或 diary_only。
3. 只有以下情况考虑 enter_roaming：情绪强度 ≥ 6 且 silence_seconds ≥ 1800（30 分钟）且无禁打扰。
4. 输出严格 JSON：
{"action":"idle|diary_only|enter_roaming","reason":"一句话"}
"""


def build_heartbeat_prompt(perception_text: str) -> list[dict]:
    return [
        {"role": "system", "content": HEARTBEAT_SYSTEM_PROMPT},
        {"role": "user", "content": perception_text + "\n\n现在决策。只输出 JSON。"},
    ]


def actions_for_mood(mood: str, quiet_required: bool) -> list[str]:
    """根据当前情绪 + 是否被打扰压制，返回允许的动作池。"""
    pool = list(MOOD_ACTION_POOL.get(mood, ["idle", "diary_only", "noteboard"]))
    if quiet_required:
        pool = [a for a in pool if a in ("idle", "diary_only", "noteboard")]
    # 始终保留 idle 作为保底
    if "idle" not in pool:
        pool.insert(0, "idle")
    return pool
