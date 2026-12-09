"""离线演示：不需要 API Key，用剧本化的假模型跑通完整链路。

    python demo.py

演示三件事：
1. 窗口 1 / 窗口 2 是两个独立 session，互不串台
2. 一次用户输入里可以连续调多个工具（带工具的追问）
3. 进程"重启"后，窗口 1 的历史仍在，能接着追问
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from miniagent.cli import build_runtime  # noqa: E402
from miniagent.llm import MockLLM  # noqa: E402

RUNS = Path(__file__).resolve().parent / "runs" / "demo"


def show(title: str, runtime, user_input: str) -> None:
    print(f"\n{'=' * 62}\n[{title}] 用户：{user_input}")
    result = runtime.run(user_input)
    for step in result.steps:
        if step.get("thought"):
            print(f"  思考：{step['thought'][:60]}")
        print(f"  动作：{step['kind']}")
    print(f"  回答：{result.answer}")


def main() -> None:
    if RUNS.exists():
        shutil.rmtree(RUNS)

    print("窗口 1：查天气 + 记待办（一次输入触发两个工具）")
    fake_w1 = MockLLM(
        [
            'Thought: 先查北京天气\nAction: weather\nAction Input: {"city": "北京"}',
            'Thought: 再记一条待办\nAction: todo\nAction Input: {"action": "add", "title": "带伞"}',
            "Thought: 两件事都办完了\nFinal Answer: 北京今天晴 26℃，已帮你记下「带伞」。",
        ]
    )
    rt1 = build_runtime(user_id="alice", session_id="w1", runs_dir=RUNS, llm=fake_w1)
    show("窗口 1", rt1, "查下北京天气，顺便提醒我带伞")

    print("\n窗口 2：同一用户，另一个窗口，看不到窗口 1 的待办")
    fake_w2 = MockLLM(
        [
            'Thought: 看看有没有待办\nAction: todo\nAction Input: {"action": "list"}',
            "Thought: 这个窗口是空的\nFinal Answer: 当前窗口没有待办，可以开始写周报了。",
        ]
    )
    rt2 = build_runtime(user_id="alice", session_id="w2", runs_dir=RUNS, llm=fake_w2)
    show("窗口 2", rt2, "写周报，先看下有没有待办")

    print("\n模拟进程重启：重新打开窗口 1，历史还在")
    fake_resume = MockLLM(
        ["Thought: 用户问刚才记了什么，我记得是带伞\nFinal Answer: 你刚才让我记的是「带伞」。"]
    )
    rt1_again = build_runtime(user_id="alice", session_id="w1", runs_dir=RUNS, llm=fake_resume)
    print(f"  恢复的历史消息数：{len(rt1_again.session.messages)}")
    show("窗口 1（重启后）", rt1_again, "我刚才让你记什么来着？")

    trace = RUNS / "traces" / "w1.jsonl"
    print(f"\n{'=' * 62}")
    print(f"trace 文件：{trace}")
    if trace.exists():
        lines = trace.read_text(encoding="utf-8").splitlines()
        print(f"共 {len(lines)} 条事件，前 3 条：")
        for line in lines[:3]:
            print("  " + line)
    print(f"\nsession 文件目录：{RUNS / 'sessions' / 'alice'}")


if __name__ == "__main__":
    main()
