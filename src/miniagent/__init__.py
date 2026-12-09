"""miniagent：从零实现的最小可用 Agent。

组成：
- llm.py      仅做 HTTP 传输，返回原始文本
- parser.py   自研 ReAct 三态解析（思考 / 工具调用 / 最终答案）
- tools/      工具注册、Schema 校验、分发执行
- session.py  多窗口隔离 + JSONL 落盘
- context.py  四层上下文装配 + 基础压缩
- runtime.py  Step1-4 主循环
- trace.py    结构化执行日志
"""

from .context import ContextBuilder, estimate_tokens
from .llm import LLMError, MockLLM, OpenAICompatLLM
from .parser import Parsed, parse
from .runtime import AgentRuntime, RunResult
from .session import Session, SessionStore
from .tools import ToolContext, ToolRegistry, build_default_registry
from .trace import Tracer

__version__ = "0.1.0"

__all__ = [
    "AgentRuntime",
    "RunResult",
    "ContextBuilder",
    "Session",
    "SessionStore",
    "ToolRegistry",
    "ToolContext",
    "build_default_registry",
    "Tracer",
    "parse",
    "Parsed",
    "estimate_tokens",
    "OpenAICompatLLM",
    "MockLLM",
    "LLMError",
]
