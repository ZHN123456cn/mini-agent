"""命令行入口：纯对话，不带任何 / 命令。退出用 Ctrl+C 或 Ctrl+D。"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from .config import PROJECT_ROOT, load_config
from .context import ContextBuilder
from .llm import OpenAICompatLLM
from .runtime import AgentRuntime
from .session import SessionStore
from .tools import TodoFacts, build_default_registry
from .tools.base import ToolContext
from .trace import Tracer

DIM = "\033[90m"
BOLD = "\033[1m"
RESET = "\033[0m"


def _supports_color() -> bool:
    return sys.stdout.isatty()


def build_runtime(
    user_id: str,
    session_id: str,
    runs_dir: Path | None = None,
    max_turns: int = 8,
    budget: int = 4000,
    keep_recent: int = 6,
    trace: bool = True,
    llm=None,
) -> AgentRuntime:
    """把各个零件装配起来。测试里直接传 mock 的 llm 就能跑。"""
    cfg = load_config(require_key=llm is None)
    runs_dir = Path(runs_dir or cfg.runs_dir)
    data_dir = runs_dir / "data"

    registry, todo_store = build_default_registry(data_dir, docs_dir=runs_dir.parent / "docs")
    store = SessionStore(runs_dir / "sessions")
    session = store.open(user_id, session_id)

    context = ContextBuilder(
        registry=registry,
        fact_providers=[TodoFacts(todo_store)],
        budget=budget or cfg.context_budget,
        keep_recent_turns=keep_recent,
        store=store,
    )
    tracer = Tracer(runs_dir / "traces" / f"{session.session_id}.jsonl", session.session_id) if trace else Tracer(None)
    client = llm or OpenAICompatLLM(
        base_url=cfg.base_url,
        api_key=cfg.api_key,
        model=cfg.model,
        temperature=cfg.temperature,
    )
    return AgentRuntime(
        llm=client,
        registry=registry,
        context=context,
        store=store,
        session=session,
        tracer=tracer,
        tool_ctx=ToolContext(session_id=session.session_id, user_id=user_id, data_dir=data_dir),
        max_turns=max_turns or cfg.max_turns,
    )


def main(argv: list[str] | None = None) -> int:
    # Windows 终端/管道默认 cp936，中文输出会乱码甚至抛 UnicodeEncodeError
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass

    parser = argparse.ArgumentParser(prog="miniagent", description="最小可用 Agent（ReAct + 工具）")
    parser.add_argument("--user", default="alice", help="用户标识，默认 alice")
    parser.add_argument("--session", default=None, help="窗口/session 名，如 w1、w2；不填则新建")
    parser.add_argument("--max-turns", type=int, default=8, help="单轮最多工具调用次数")
    parser.add_argument("--budget", type=int, default=4000, help="context token 预算")
    parser.add_argument("--no-trace", action="store_true", help="不写 trace 文件")
    parser.add_argument("--list-sessions", action="store_true", help="列出该用户已有的 session")
    parser.add_argument("--show-context", action="store_true", help="每轮打印 context 装配统计")
    args = parser.parse_args(argv)

    session_id = args.session or time.strftime("s%m%d-%H%M%S")

    if args.list_sessions:
        store = SessionStore(Path(load_config(require_key=False).runs_dir) / "sessions")
        ids = store.list_sessions(args.user)
        print(f"用户 {args.user} 的 session：{', '.join(ids) if ids else '（无）'}")
        return 0

    runtime = build_runtime(
        user_id=args.user,
        session_id=session_id,
        max_turns=args.max_turns,
        budget=args.budget,
        trace=not args.no_trace,
    )

    color = _supports_color()
    dim = DIM if color else ""
    bold = BOLD if color else ""
    reset = RESET if color else ""

    print(f"{dim}session: {runtime.session.session_id}  用户: {args.user}  历史消息: {len(runtime.session.messages)}{reset}")
    print(f"{dim}输入内容开始对话，Ctrl+C / Ctrl+D 退出{reset}")

    while True:
        try:
            user_input = input(f"\n{bold}你 > {reset}")
        except (EOFError, KeyboardInterrupt):
            print(f"\n{dim}再见{reset}")
            return 0

        if not user_input.strip():
            continue

        result = runtime.run(user_input)

        for step in result.steps[:-1]:
            thought = step.get("thought") or ""
            if thought:
                print(f"{dim}  · {thought[:200]}{reset}")
        if result.steps:
            last = result.steps[-1]
            if last.get("thought"):
                print(f"{dim}  · {last['thought'][:200]}{reset}")

        if args.show_context:
            print(f"{dim}{runtime.context.debug_dump(runtime.session)}{reset}")
        if result.truncated:
            print(f"{dim}  （已触发轮次上限）{reset}")
        if not result.ok:
            print(f"\n{bold}系统 > {reset}{result.answer}  {dim}[{result.error}]{reset}")
            continue
        print(f"\n{bold}Agent > {reset}{result.answer}")


if __name__ == "__main__":
    raise SystemExit(main())
