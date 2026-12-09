"""结构化 trace：一次会话一个 JSONL 文件，每行一个事件。

对应题目「工具调用 trace 或执行日志」——不是 print 调试，而是可回放、可统计的结构化记录。

字段语义（曾经踩过坑）：早期版本只有一个 `turn` 字段，在 `user_input` 事件里表示
「会话第几次用户输入」，在循环事件里表示「本次输入内的第几圈」，两种含义撞名，
读日志时会把第二轮误看成回到第一圈。现在拆成两个字段：

    session_turn  会话累计第几次用户输入（同一次 run 内所有事件相同，用来分组）
    loop_turn     本次输入内的第几圈模型调用（1..max_turns；非循环事件为 None）

事件类型：
    user_input   收到用户输入
    compress     触发了 context 压缩
    thought      模型返回 + 解析结果（含 latency / token 估算）
    action       决定调用某个工具（含校验后的参数）
    observation  工具返回（含结构化 ok）
    tool_error   工具失败（含 error_kind：unknown_tool / invalid_args / tool_crashed）
    parse_error  模型输出不符合协议
    turn_limit   达到轮次上限，强制收尾
    error        LLM 层失败
    final        给出最终答案
    run_end      本次 run 结束（成功或失败都会写，用来切分统计）
"""

from __future__ import annotations

import json
import time
from pathlib import Path


class Tracer:
    def __init__(self, path: Path | None = None, session_id: str = "") -> None:
        self.path = Path(path) if path else None
        self.session_id = session_id
        self.step = 0
        self.session_turn = 0
        self.enabled = self.path is not None
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.touch(exist_ok=True)

    def begin_run(self, session_turn: int) -> None:
        """每次 run 开始时调用，之后所有事件都带上这个会话轮次。"""
        self.session_turn = session_turn

    def log(self, event: str, **payload) -> None:
        if not self.enabled:
            return
        self.step += 1
        record = {
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "session_id": self.session_id,
            "session_turn": self.session_turn,
            "loop_turn": payload.pop("loop_turn", None),
            "step": self.step,
            "event": event,
            **payload,
        }
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")

    def events(self) -> list[dict]:
        if not self.path or not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return out


class NullTracer(Tracer):
    def __init__(self) -> None:  # 不写盘
        self.path = None
        self.session_id = ""
        self.step = 0
        self.session_turn = 0
        self.enabled = False
