"""工具基类。每个工具自报三件事：名称、描述、参数 JSON Schema。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict  # JSON Schema（type/object）


@dataclass
class ToolContext:
    """工具执行时能看到的环境。todo 靠它区分用户与会话。"""

    session_id: str
    user_id: str
    data_dir: Path


@dataclass
class ToolResult:
    ok: bool
    output: str
    # 失败分类，供 trace 统计用（不要靠输出字符串前缀去猜）：
    # unknown_tool / invalid_args / tool_crashed / ""（成功时为空）
    error_kind: str = ""


class Tool:
    spec: ToolSpec

    def run(self, ctx: ToolContext, args: dict) -> str:  # pragma: no cover - 抽象
        raise NotImplementedError
