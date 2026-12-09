from __future__ import annotations

from pathlib import Path

from .base import Tool, ToolContext, ToolResult, ToolSpec
from .registry import ToolRegistry
from .calculator import CalculatorTool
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
    "build_default_registry",
]


def build_default_registry(data_dir: Path) -> tuple[ToolRegistry, TodoStore]:
    """装配默认工具集：calculator / todo / weather / search（≥3 个，含必需的 todo）。"""
    store = TodoStore(data_dir)
    registry = ToolRegistry()
    for tool in (CalculatorTool(), TodoTool(store), WeatherTool(), SearchTool()):
        registry.register(tool)
    return registry, store
