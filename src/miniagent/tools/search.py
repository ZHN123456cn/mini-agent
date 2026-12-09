"""search：模拟检索（题目明确允许 mock）。"""

from __future__ import annotations

from .base import Tool, ToolSpec

_DOCS = [
    {
        "title": "ReAct: Synergizing Reasoning and Acting",
        "body": "把推理与行动交错进行：Thought 产生推理，Action 触发工具，Observation 回填结果。",
        "tags": ["agent", "react", "推理", "工具"],
    },
    {
        "title": "Function Calling 的局限",
        "body": "结构化工具调用依赖 provider 支持，跨模型迁移时 schema 与并行调用能力不一致。",
        "tags": ["function calling", "工具", "协议"],
    },
    {
        "title": "上下文压缩策略",
        "body": "常见做法是保留最近若干轮原文，把更早的对话滚动摘要，并把结构化事实单独注入。",
        "tags": ["context", "压缩", "记忆"],
    },
    {
        "title": "Session 隔离",
        "body": "多窗口会话应各自持久化，按 session_id 分文件或分表，避免状态互相污染。",
        "tags": ["session", "隔离", "持久化"],
    },
]


class SearchTool(Tool):
    spec = ToolSpec(
        name="search",
        description="检索内部知识库（模拟数据），返回最相关的若干条片段。",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "检索关键词"},
                "top_k": {"type": "integer", "description": "返回条数，默认 2"},
            },
            "required": ["query"],
        },
    )

    def run(self, ctx, args) -> str:
        query = str(args["query"]).strip()
        # 注意别写 args.get("top_k", 2) or 2 —— 0 会被当成"未传"
        raw_top_k = args.get("top_k", 2)
        try:
            top_k = int(raw_top_k)
        except (TypeError, ValueError):
            top_k = 2
        top_k = max(1, min(top_k, 5))
        if not query:
            raise ValueError("query 不能为空")

        terms = [t for t in query.replace("，", " ").split() if t]
        scored = []
        for doc in _DOCS:
            haystack = doc["title"] + doc["body"] + " ".join(doc["tags"])
            score = sum(1 for t in terms if t.lower() in haystack.lower())
            if score:
                scored.append((score, doc))

        if not scored:
            return f"没有检索到与「{query}」相关的内容。"
        scored.sort(key=lambda x: -x[0])
        lines = [f"{i + 1}. {doc['title']}：{doc['body']}" for i, (_, doc) in enumerate(scored[:top_k])]
        return "\n".join(lines)
