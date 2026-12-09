"""工具注册中心：注册、生成 prompt 用的 Schema 清单、参数校验、分发执行。

这里是自己实现的「工具调用」全链路：模型只输出工具名和参数，剩下的
查表 → 校验 → 执行 → 结果字符串化 → 异常兜底 都在这里完成。
"""

from __future__ import annotations

import json

from .base import Tool, ToolContext, ToolResult

_TYPE_MAP = {
    "string": str,
    "number": (int, float),
    "integer": int,
    "boolean": bool,
    "array": list,
    "object": dict,
}


def _check_type(value, expected: str) -> bool:
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    py = _TYPE_MAP.get(expected)
    if py is None:
        return True
    return isinstance(value, py)


def validate_args(args: dict, schema: dict) -> tuple[bool, str]:
    """按 JSON Schema 的常用子集校验参数：required / type / enum。"""
    if not isinstance(args, dict):
        return False, f"参数必须是对象，收到 {type(args).__name__}"

    props = (schema or {}).get("properties", {}) or {}
    required = (schema or {}).get("required", []) or []

    missing = [k for k in required if k not in args or args[k] in (None, "")]
    if missing:
        return False, f"缺少必填参数: {', '.join(missing)}"

    for key, value in args.items():
        spec = props.get(key)
        if spec is None:
            continue  # 未声明的参数放行，交给工具自己兜
        expected = spec.get("type")
        if isinstance(expected, list):
            ok = any(_check_type(value, t) for t in expected)
        elif expected:
            ok = _check_type(value, expected)
        else:
            ok = True
        if not ok:
            return False, f"参数 {key} 类型应为 {expected}，收到 {type(value).__name__}"
        if "enum" in spec and value not in spec["enum"]:
            return False, f"参数 {key} 只能取 {spec['enum']}，收到 {value!r}"
    return True, ""


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        name = tool.spec.name
        if name in self._tools:
            raise ValueError(f"工具重名: {name}")
        if not name.isidentifier():
            raise ValueError(f"工具名必须是合法标识符: {name}")
        self._tools[name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return sorted(self._tools)

    def specs(self) -> list[dict]:
        return [
            {
                "name": t.spec.name,
                "description": t.spec.description,
                "parameters": t.spec.parameters,
            }
            for t in (self._tools[n] for n in self.names())
        ]

    def to_prompt_block(self) -> str:
        """工具清单以 JSON Schema 原文交给模型——不做任何关键词映射。"""
        return json.dumps(self.specs(), ensure_ascii=False, indent=2)

    def dispatch(self, name: str, args: dict, ctx: ToolContext) -> ToolResult:
        """执行工具。任何失败都转成可读字符串返回，绝不让 loop 崩掉。"""
        tool = self._tools.get(name)
        if tool is None:
            return ToolResult(
                ok=False,
                output=f"错误：不存在名为 {name!r} 的工具。可用工具：{', '.join(self.names())}",
                error_kind="unknown_tool",
            )

        ok, err = validate_args(args, tool.spec.parameters)
        if not ok:
            return ToolResult(
                ok=False,
                output=f"错误：{name} 参数不合法（{err}）。请检查参数 Schema 后重新调用。",
                error_kind="invalid_args",
            )

        try:
            output = tool.run(ctx, args)
        except Exception as exc:  # 工具内部崩溃不应中断整个会话
            return ToolResult(
                ok=False,
                output=f"错误：{name} 执行失败（{type(exc).__name__}: {exc}）",
                error_kind="tool_crashed",
            )
        return ToolResult(ok=True, output=str(output))
