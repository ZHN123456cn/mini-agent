"""Context 装配与压缩。

四层结构（为什么这么分见 README「context 的取舍」）：

  [固定层] 角色指令 + 工具 Schema —— 每轮都一样，可命中前缀缓存
  [事实层] 待办清单、用户身份 —— 结构化，**永不被压缩**
  [摘要层] 早期对话的滚动摘要 —— 压缩的产物
  [原文层] 最近 K 轮完整消息 —— 保真，追问靠它
"""

from __future__ import annotations

import json
from typing import Protocol


class FactProvider(Protocol):
    """事实层的数据来源。

    事实层永不被压缩，所以这里只放"精确状态"（待办、用户偏好、硬约束），
    不要放对话历史。任何实现了 facts(session) -> list[str] 的对象都能插进来，
    context 不认识具体是什么。
    """

    def facts(self, session) -> list[str]: ...

SYSTEM_PROMPT = """你是一个最小可用的 ReAct 智能体。你必须通过工具获取信息，不要凭空编造。

【输出格式】每次回复只允许两种形态之一，不要输出别的结构：

形态一（需要调用工具）：
Thought: 你的推理过程
Action: 工具名
Action Input: {"参数名": "参数值"}

形态二（可以回答用户）：
Thought: 你的推理过程
Final Answer: 给用户的完整回答

【硬性规则】
1. 一次只输出一个 Action 或一个 Final Answer，不要同时给两个。
2. Action Input 必须是合法 JSON 对象，键名严格对照工具 Schema。
3. 你会收到 Observation: 开头的内容，那是工具真实返回，不要自己编造 Observation。
4. 信息足够时立刻给出 Final Answer，不要为了调用工具而调用工具。
5. 工具报错时读懂错误原因再决定：修正参数重试，或换个路子。
6. Final Answer 用中文，直接回答用户，不要复述 Thought。
7. 只陈述 Observation 里真实存在的事实。不要脑补工具没返回的信息
   （例如待办是刚新增的，就不要说"它原本就在清单里"），也不要向用户解释工具调用机制。"""

SUMMARY_PROMPT = """你在压缩一段较早的对话。把下面的对话压成不超过 200 字的事实摘要。

必须保留：
- 用户的目标与约束
- 已经办成的事（含关键数值、结论）
- 尚未解决的问题

不要保留：寒暄、重复内容、思考过程。
直接输出摘要正文，不要加“摘要：”之类的前缀。"""


def estimate_tokens(text: str) -> int:
    """粗略 token 估算：中文按字，其它按 4 字符 1 token。够用且不引第三方库。"""
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    return int(cjk + (len(text) - cjk) / 4)


class ContextBuilder:
    def __init__(
        self,
        registry,
        fact_providers: list | None = None,
        budget: int = 4000,
        keep_recent_turns: int = 6,
        store=None,
    ) -> None:
        self.registry = registry
        self.fact_providers = list(fact_providers or [])
        self.budget = budget
        self.keep_recent_turns = keep_recent_turns
        self.store = store

    def estimate(self, messages: list[dict]) -> int:
        return sum(estimate_tokens(m.get("content", "")) for m in messages)

    def _facts_block(self, session) -> str:
        lines = ["【当前事实（这部分始终有效，以它为准）】", f"用户标识：{session.user_id}"]
        for provider in self.fact_providers:
            lines.extend(provider.facts(session))
        return "\n".join(lines)

    def _system_message(self, session) -> str:
        parts = [
            SYSTEM_PROMPT,
            "【可用工具】（严格按此 Schema 传参）",
            self.registry.to_prompt_block(),
            self._facts_block(session),
        ]
        if session.summary:
            parts.append("【早前对话摘要】\n" + session.summary)
        return "\n\n".join(parts)

    def _recent_messages(self, session) -> list[dict]:
        limit = self.keep_recent_turns * 2
        history = session.transcript()
        if len(history) <= limit:
            picked = history
        else:
            picked = history[-limit:]
        # 不要把工具结果和它的调用拆开：首条若是 Observation，往前多带一条
        while picked and picked[0]["role"] == "user" and picked[0]["content"].startswith("Observation:"):
            idx = len(history) - len(picked) - 1
            if idx < 0:
                break
            picked = [history[idx]] + picked
        return picked

    def build(self, session) -> list[dict]:
        messages = [{"role": "system", "content": self._system_message(session)}]
        messages.extend(self._recent_messages(session))
        return messages

    def _full_estimate(self, session) -> int:
        """把完整历史 + system 一起估算。

        不能用 build() 的结果：build 只装配最近 K 轮，历史再长它也不变，
        拿它当触发条件，压缩就永远不会触发。
        """
        messages = [{"role": "system", "content": self._system_message(session)}]
        messages.extend(session.transcript())
        return self.estimate(messages)

    def maybe_compress(self, session, llm) -> bool:
        """超过预算 80% 就把较早的历史压成摘要。事实层不在 messages 里，天然不会被压掉。"""
        before_total = self._full_estimate(session)
        if before_total <= self.budget * 0.8:
            return False

        keep = self.keep_recent_turns * 2
        if len(session.messages) <= keep + 4:
            return False

        head, tail = session.messages[:-keep], session.messages[-keep:]
        rendered = []
        for msg in head:
            content = msg.get("content", "")
            if len(content) > 500:
                content = content[:500] + "…"
            rendered.append(f"{msg['role']}: {content}")
        body = "\n".join(rendered)
        if session.summary:
            body = f"已有摘要：{session.summary}\n\n新增对话：\n{body}"

        try:
            summary = llm.complete(
                [
                    {"role": "system", "content": SUMMARY_PROMPT},
                    {"role": "user", "content": body},
                ]
            ).strip()
        except Exception:
            return False

        if not summary:
            return False

        # 先试算收益：固定层（system + 工具 Schema）本身可能就超预算，
        # 这种时候压缩换不回空间，反而多出一段摘要——必须回滚。
        old_messages, old_summary = session.messages, session.summary
        session.messages, session.summary = tail, summary
        if self._full_estimate(session) >= before_total:
            session.messages, session.summary = old_messages, old_summary
            return False

        if self.store is not None:
            self.store.replace_messages(session, tail)
        return True

    def debug_dump(self, session) -> str:
        """把装配结果打出来，方便排查"模型为什么看不到某条历史"。"""
        messages = self.build(session)
        return json.dumps(
            {
                "layers": {
                    "system_tokens": estimate_tokens(messages[0]["content"]),
                    "history_messages": len(messages) - 1,
                    "summary": bool(session.summary),
                },
                "total_tokens": self.estimate(messages),
                "budget": self.budget,
            },
            ensure_ascii=False,
            indent=2,
        )
