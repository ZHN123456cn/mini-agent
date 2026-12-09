"""Agent Runtime：题目 Step1-4 的那个循环。

    Step1 接收用户输入        → run(user_text)
    Step2 判断直接回复还是调工具 → parser.parse(raw) 得到 final / tool
    Step3 调用工具            → registry.dispatch(...)
    Step4 判断继续还是返回     → 有 Observation 就再进一圈，有 Final 就退出

职责边界：runtime 只管"控制流"，不知道任何具体工具，也不碰 HTTP 细节。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from .context import ContextBuilder, estimate_tokens
from .llm import LLM, LLMError
from .parser import coerce_args, parse
from .session import Session, SessionStore
from .tools.base import ToolContext
from .tools.registry import ToolRegistry
from .trace import Tracer

CORRECTION_HINT = (
    "Observation: 格式错误。请只输出下列两种格式之一：\n"
    "Thought: ... / Action: 工具名 / Action Input: {...}\n"
    "或 Thought: ... / Final Answer: ..."
)

FORCE_FINAL_HINT = (
    "Observation: 已达到本轮工具调用上限。禁止再调用工具，"
    "请基于已有信息立刻输出 Thought 与 Final Answer。"
)


@dataclass
class RunResult:
    ok: bool
    answer: str
    turns: int = 0
    truncated: bool = False
    degraded: bool = False
    error: str = ""
    steps: list[dict] = field(default_factory=list)


class AgentRuntime:
    def __init__(
        self,
        llm: LLM,
        registry: ToolRegistry,
        context: ContextBuilder,
        store: SessionStore,
        session: Session,
        tracer: Tracer | None = None,
        tool_ctx: ToolContext | None = None,
        max_turns: int = 8,
    ) -> None:
        self.llm = llm
        self.registry = registry
        self.context = context
        self.store = store
        self.session = session
        self.tracer = tracer or Tracer(None)
        self.tool_ctx = tool_ctx or ToolContext(
            session_id=session.session_id, user_id=session.user_id, data_dir=store.root
        )
        self.max_turns = max_turns

    # ---------- 对外 ----------

    def run(self, user_text: str) -> RunResult:
        user_text = (user_text or "").strip()
        if not user_text:
            return RunResult(ok=False, answer="", error="empty_input")

        self.session.turn_count += 1
        self.tracer.begin_run(self.session.turn_count)
        started = time.time()
        self.store.append(self.session, "user", user_text)
        self.tracer.log("user_input", text=user_text, chars=len(user_text))

        if self.context.maybe_compress(self.session, self.llm):
            self.tracer.log(
                "compress",
                summary_chars=len(self.session.summary),
                kept_messages=len(self.session.messages),
            )

        result = self._loop()
        self.store.save_meta(self.session)
        # 成功和失败都写 run_end：否则异常路径没有结束标记，无法按 run 聚合统计
        self.tracer.log(
            "run_end",
            ok=result.ok,
            turns=result.turns,
            degraded=result.degraded,
            truncated=result.truncated,
            error=result.error,
            answer_chars=len(result.answer),
            duration_ms=int((time.time() - started) * 1000),
        )
        return result

    # ---------- Step2-4 ----------

    def _loop(self) -> RunResult:
        steps: list[dict] = []
        invalid_streak = 0

        for turn in range(1, self.max_turns + 1):
            messages = self.context.build(self.session)
            started = time.time()
            try:
                raw = self.llm.complete(messages)
            except LLMError as exc:
                self.tracer.log("error", loop_turn=turn, where="llm", message=str(exc))
                return RunResult(
                    ok=False,
                    answer="抱歉，模型服务暂时不可用，这次请求没有完成。可以稍后重试，会话记录已保留。",
                    turns=turn - 1,
                    error=str(exc),
                    steps=steps,
                )
            latency_ms = int((time.time() - started) * 1000)

            parsed = parse(raw)
            self.tracer.log(
                "thought",
                loop_turn=turn,
                kind=parsed.kind,
                thought=parsed.thought,
                latency_ms=latency_ms,
                prompt_tokens=self.context.estimate(messages),
                output_tokens=estimate_tokens(raw),
                note=parsed.note,
            )
            steps.append({"turn": turn, "kind": parsed.kind, "raw": raw, "thought": parsed.thought})

            # Step2 分支一：可以回答了
            if parsed.kind == "final":
                self.store.append(self.session, "assistant", raw)
                self.tracer.log("final", loop_turn=turn, answer_chars=len(parsed.final))
                return RunResult(ok=True, answer=parsed.final, turns=turn, steps=steps)

            # Step2 分支二：要调工具 → Step3
            if parsed.kind == "tool":
                invalid_streak = 0
                result = self._call_tool(parsed, turn)
                self.store.append(self.session, "assistant", raw)
                self.store.append(self.session, "user", f"Observation: {result.output}")
                continue

            # 解析失败：给一次纠正机会，仍不行就降级当答案
            invalid_streak += 1
            self.store.append(self.session, "assistant", raw)
            self.tracer.log("parse_error", loop_turn=turn, raw=raw[:500], streak=invalid_streak)
            if invalid_streak >= 2:
                self.store.save_meta(self.session)
                return RunResult(
                    ok=True,
                    answer=(parsed.final or raw).strip() or "（模型没有返回有效内容）",
                    turns=turn,
                    degraded=True,
                    error="parse_degraded",
                    steps=steps,
                )
            self.store.append(self.session, "user", CORRECTION_HINT)

        # 轮次耗尽：强制收尾，而不是把异常抛给用户
        return self._force_final(steps)

    def _call_tool(self, parsed, turn: int):
        """查表 → 参数对齐 Schema → 记录 action → 执行 → 记录结果。"""
        tool = self.registry.get(parsed.tool_name)
        schema = tool.spec.parameters if tool is not None else {}
        args = coerce_args(parsed, schema)
        self.tracer.log("action", loop_turn=turn, tool=parsed.tool_name, args=args, raw_args=parsed.tool_args)
        result = self.registry.dispatch(parsed.tool_name, args, self.tool_ctx)
        self.tracer.log(
            "observation",
            loop_turn=turn,
            tool=parsed.tool_name,
            output=result.output[:800],
            ok=result.ok,  # 结构化字段，不再用「错误：」字符串前缀嗅探
        )
        if not result.ok:
            # 工具失败单独记一条，带分类，便于统计「哪类失败最多」
            self.tracer.log(
                "tool_error",
                loop_turn=turn,
                tool=parsed.tool_name,
                error_kind=result.error_kind,
                message=result.output[:300],
            )
        return result

    def _force_final(self, steps: list[dict]) -> RunResult:
        self.store.append(self.session, "user", FORCE_FINAL_HINT)
        self.tracer.log("turn_limit", loop_turn=self.max_turns, limit=self.max_turns)
        try:
            raw = self.llm.complete(self.context.build(self.session))
        except LLMError as exc:
            self.tracer.log("error", loop_turn=self.max_turns, where="force_final", message=str(exc))
            return RunResult(
                ok=False,
                answer=f"已达到最大工具调用轮次（{self.max_turns}），且收尾请求失败：{exc}",
                turns=self.max_turns,
                truncated=True,
                error=str(exc),
                steps=steps,
            )
        parsed = parse(raw)
        self.store.append(self.session, "assistant", raw)
        # 模型仍坚持输出工具格式时，不要把裸的 ReAct 文本丢给用户
        if parsed.kind == "final" and parsed.final.strip():
            answer = parsed.final.strip()
            forced_note = f"\n\n（提示：本轮已达 {self.max_turns} 次工具调用的轮次上限，结论可能不完整）"
        else:
            answer = (
                f"这个问题需要的步骤超过了单轮上限（{self.max_turns} 次工具调用），"
                "我没能在限定步数内收尾。可以把它拆成几个小问题，或者再问我一次让我接着做。"
            )
            forced_note = ""
        self.tracer.log(
            "final", loop_turn=self.max_turns, answer_chars=len(answer),
            forced=True, forced_kind=parsed.kind,
        )
        return RunResult(
            ok=True,
            answer=f"{answer}{forced_note}",
            turns=self.max_turns,
            truncated=True,
            steps=steps,
        )
