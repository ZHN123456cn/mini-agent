from __future__ import annotations

from pathlib import Path

from .base import Tool, ToolContext, ToolResult, ToolSpec
from .registry import ToolRegistry
from .calculator import CalculatorTool
from .read_docs import ReadDocsTool
from .search import SearchTool
from .todo import TodoFacts, TodoStore, TodoTool
from .weather import WeatherTool

__all__ = [
    "Tool",
    "ToolContext",
    "ToolRegistry",
    "ToolResult",
    "ToolSpec",
    "TodoStore",
    "TodoFacts",
    "TodoTool",
    "CalculatorTool",
    "WeatherTool",
    "SearchTool",
    "ReadDocsTool",
    "build_default_registry",
]


def build_default_registry(data_dir: Path, docs_dir: Path | None = None) -> tuple[ToolRegistry, TodoStore]:
    """装配默认工具集：calculator / todo / weather / search / read_docs。

    docs_dir 缺省时按 runs/data → 上两级 → docs 推断（即项目根下的 docs/）。
    """
    store = TodoStore(data_dir)
    docs_dir = Path(docs_dir) if docs_dir is not None else Path(data_dir).parent.parent / "docs"
    registry = ToolRegistry()
    for tool in (CalculatorTool(), TodoTool(store), WeatherTool(), SearchTool(), ReadDocsTool(docs_dir)):
        registry.register(tool)
    return registry, store
