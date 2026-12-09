"""calculator：安全四则运算。

不用 eval，走 ast 白名单求值，避免提示注入把表达式变成任意代码执行。
"""

from __future__ import annotations

import ast
import operator

from .base import Tool, ToolSpec

_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARYOPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def safe_eval(expression: str) -> float:
    tree = ast.parse(expression, mode="eval")

    def _eval(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
            return _BINOPS[type(node.op)](_eval(node.left), _eval(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARYOPS:
            return _UNARYOPS[type(node.op)](_eval(node.operand))
        raise ValueError(f"不支持的表达式节点: {type(node).__name__}")

    return _eval(tree.body)


class CalculatorTool(Tool):
    spec = ToolSpec(
        name="calculator",
        description="计算算术表达式。支持 + - * / // % ** 和括号。只接受数字与运算符，不能带变量。",
        parameters={
            "type": "object",
            "properties": {
                "expression": {
                    "type": "string",
                    "description": "要计算的表达式，例如 (12+8)*3 或 2**10",
                }
            },
            "required": ["expression"],
        },
    )

    def run(self, ctx, args) -> str:
        expr = str(args["expression"]).strip()
        if len(expr) > 200:
            raise ValueError("表达式过长")
        value = safe_eval(expr)
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        return f"{expr} = {value}"
