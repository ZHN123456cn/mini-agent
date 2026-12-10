"""LLM 输出解析：把一段自由文本拆成 思考 / 工具调用 / 最终答案 三态。

协议是文本 ReAct，不依赖任何 provider 的结构化字段：

    Thought: 我需要先算一下
    Action: calculator
    Action Input: {"expression": "12*37"}

    Thought: 算完了
    Final Answer: 12*37 = 444

解析必须容错：模型经常包 ```json 代码块、Action Input 写成裸字符串、
在 JSON 后面跟一句废话。这些都在这里被吃掉，不要让它污染 runtime。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

_THOUGHT_RE = re.compile(r"^[ \t>*]*Thought[ \t]*[:：][ \t]*(.*)$", re.M | re.I)
_ACTION_RE = re.compile(r"^[ \t>*]*Action[ \t]*[:：][ \t]*([A-Za-z_][\w\-]*)[ \t]*$", re.M | re.I)
# 宽松版：允许反引号/引号包裹，允许工具名后面直接跟 (args) 或 {json}
_ACTION_LOOSE_RE = re.compile(
    r"^[ \t>*]*Action[ \t]*[:：][ \t]*[`\"']?([A-Za-z_][\w\-]*)[`\"']?[ \t]*(.*)$", re.M | re.I
)
# 注意：Action Input 必须排在 Action 之后判断，正则里排除 "Action Input" 自身
_INPUT_RE = re.compile(r"^[ \t>*]*Action[ \t]*Input[ \t]*[:：][ \t]*(.*)$", re.M | re.I)
_FINAL_RE = re.compile(r"^[ \t>*]*Final[ \t]*Answer[ \t]*[:：][ \t]*(.*)$", re.M | re.I)
_OBSERVATION_RE = re.compile(r"^[ \t>*]*Observation[ \t]*[:：]", re.M | re.I)
# 解析 weather(city="北京") 这种函数调用式参数
_PAIR_RE = re.compile(r"""(\w+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^,)]+))""")


@dataclass
class Parsed:
    kind: str  # "final" | "tool" | "invalid"
    thought: str = ""
    tool_name: str = ""
    tool_args: dict = field(default_factory=dict)
    final: str = ""
    raw: str = ""
    note: str = ""  # 解析过程中的降级说明，写进 trace


def _strip_fence(text: str) -> str:
    """去掉 ```json ... ``` 围栏。"""
    text = text.strip()
    m = re.match(r"^```[a-zA-Z]*\s*\n?(.*?)\n?```$", text, re.S)
    return m.group(1).strip() if m else text


def _parse_args(raw: str) -> tuple[dict, str]:
    """把 Action Input 的原文解析成 dict。返回 (args, note)。"""
    text = _strip_fence(raw)
    if not text:
        return {}, "empty_action_input"

    # 1) 标准情况：整段就是 JSON
    try:
        value = json.loads(text)
        if isinstance(value, dict):
            return value, ""
        return {"__value__": value}, "non_dict_json"
    except json.JSONDecodeError:
        pass

    # 2) 模型在 JSON 后面补了一句人话：截取第一个 { 到最后一个 }
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            value = json.loads(text[start : end + 1])
            if isinstance(value, dict):
                return value, "trimmed_trailing_text"
        except json.JSONDecodeError:
            pass

    # 3) 裸字符串（Action Input: 北京）
    bare = text.strip().strip('"').strip("'")
    if bare and "\n" not in bare:
        return {"__raw__": bare}, "bare_string"
    return {"__raw__": text}, "unparsed"


def _parse_paren_args(text: str) -> tuple[dict, str]:
    """解析 weather(city="北京", top_k=3) 这种函数调用式参数。"""
    body = text.strip()
    if body.startswith("(") and body.endswith(")"):
        body = body[1:-1]
    args: dict = {}
    for m in _PAIR_RE.finditer(body):
        key = m.group(1)
        val = m.group(2) if m.group(2) is not None else (
            m.group(3) if m.group(3) is not None else m.group(4)
        )
        val = (val or "").strip()
        if val.lower() in ("true", "false"):
            args[key] = val.lower() == "true"
        elif val.lower() in ("none", "null"):
            args[key] = None
        else:
            try:
                args[key] = int(val)
            except ValueError:
                try:
                    args[key] = float(val)
                except ValueError:
                    args[key] = val
    return (args, "paren_args") if args else ({}, "unparsed")


def _extract_thought(text: str) -> str:
    m = _THOUGHT_RE.search(text)
    if not m:
        return ""
    # Thought 可能跨行，取到下一个标记为止
    start = m.start(1)
    rest = text[start:]
    stop = len(rest)
    for pattern in (_ACTION_RE, _ACTION_LOOSE_RE, _INPUT_RE, _FINAL_RE):
        mm = pattern.search(rest[len(m.group(1)) :])
        if mm:
            stop = min(stop, len(m.group(1)) + mm.start())
    return rest[:stop].strip()


def parse(text: str) -> Parsed:
    """把模型输出解析成三态之一。"""
    if not isinstance(text, str) or not text.strip():
        return Parsed(kind="invalid", raw=text or "", note="empty_output")

    action_m = _ACTION_RE.search(text)
    final_m = _FINAL_RE.search(text)
    # 严格式没命中时退到宽松式：模型很爱写 Action: weather(city="北京")
    loose_m = None if action_m else _ACTION_LOOSE_RE.search(text)
    action_start = action_m.start() if action_m else (loose_m.start() if loose_m else None)

    # 两个标记都在时，谁在前谁作数（模型偶尔会先写答案再补一个多余 Action）
    if final_m and (action_start is None or final_m.start() < action_start):
        # 用 start(1) 而不是 end()：Final Answer 后面可能直接换行接多行正文
        answer = text[final_m.start(1) :]
        obs = _OBSERVATION_RE.search(answer)
        if obs:
            answer = answer[: obs.start()]
        answer = answer.strip()
        if not answer:
            # 只有 "Final Answer:" 标签、后面一个字都没有。这不是可用答案：
            # 判成 invalid，让 runtime 走「纠正提示 → 仍失败则降级」，
            # 而不是返回 ok=True + 空字符串，让用户看到一行空白。
            return Parsed(
                kind="invalid",
                thought=_extract_thought(text),
                raw=text,
                note="empty_final",
            )
        return Parsed(
            kind="final",
            thought=_extract_thought(text),
            final=answer,
            raw=text,
        )

    if action_m or loose_m:
        if action_m:
            tool_name = action_m.group(1).strip()
            after = action_m.end()
            inline = ""
        else:
            tool_name = loose_m.group(1).strip()
            after = loose_m.end()
            inline = (loose_m.group(2) or "").strip()

        input_m = _INPUT_RE.search(text, after)
        raw_args = ""
        note = ""
        if input_m:
            raw_args = text[input_m.start(1) :]
            obs = _OBSERVATION_RE.search(raw_args)
            if obs:
                raw_args = raw_args[: obs.start()]
        elif inline:
            # 参数直接跟在工具名后面：weather(city="北京") 或 weather {"city":"北京"}
            raw_args = inline
            note = "inline_args"

        if raw_args.lstrip().startswith("("):
            args, paren_note = _parse_paren_args(raw_args)
            note = note or paren_note
        else:
            args, json_note = _parse_args(raw_args)
            note = note or json_note
        return Parsed(
            kind="tool",
            thought=_extract_thought(text),
            tool_name=tool_name,
            tool_args=args,
            raw=text,
            note=note,
        )

    return Parsed(kind="invalid", thought=_extract_thought(text), raw=text, note="no_action_no_final")


def coerce_args(parsed: Parsed, schema: dict) -> dict:
    """把解析器的兜底结构对上工具的 schema。

    - {"__raw__": str} 且工具只有一个必填参数 → 塞给那个参数
    - {"__value__": x} 同理
    其它情况原样返回，交给校验器报错。
    """
    args = dict(parsed.tool_args)
    special = None
    if set(args) == {"__raw__"}:
        special = args["__raw__"]
    elif set(args) == {"__value__"}:
        special = args["__value__"]
    if special is None:
        return args

    props = (schema or {}).get("properties", {}) or {}
    required = (schema or {}).get("required", []) or []
    candidates = required or list(props.keys())
    if len(candidates) == 1:
        return {candidates[0]: special}
    return args
