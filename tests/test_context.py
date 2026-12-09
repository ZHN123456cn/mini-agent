"""Context 测试：四层装配、预算、压缩，以及「压缩后事实不能丢」。"""

import json

from miniagent.context import ContextBuilder, estimate_tokens
from miniagent.llm import MockLLM
from miniagent.session import SessionStore
from miniagent.tools import TodoFacts, build_default_registry
from miniagent.tools.base import ToolContext


def _builder(runs_dir, budget=4000, keep=6):
    registry, store = build_default_registry(runs_dir / "data")
    session_store = SessionStore(runs_dir / "sessions")
    ctx = ContextBuilder(
        registry=registry,
        fact_providers=[TodoFacts(store)],
        budget=budget,
        keep_recent_turns=keep,
        store=session_store,
    )
    return ctx, session_store, registry, store


def test_system_message_has_tool_schema_and_facts(runs_dir):
    ctx, store, registry, todo_store = _builder(runs_dir)
    session = store.open("alice", "w1")
    store.append(session, "user", "帮我记一下买咖啡")
    todo_store.add("alice", "买咖啡", "w1")

    messages = ctx.build(session)
    system = messages[0]["content"]
    assert messages[0]["role"] == "system"
    assert '"name": "calculator"' in system
    assert "本会话待办" in system
    assert "买咖啡" in system
    assert "Action Input" in system  # 格式说明在


def test_history_is_trimmed_to_recent_turns(runs_dir):
    ctx, store, _, _ = _builder(runs_dir, keep=2)
    session = store.open("alice", "w1")
    for i in range(10):
        store.append(session, "user", f"第{i}句")
        store.append(session, "assistant", f"第{i}答")

    messages = ctx.build(session)
    assert len(messages) == 1 + 4  # system + keep*2
    assert "第9句" in messages[-1]["content"] or "第9答" in messages[-1]["content"]


def test_recent_window_keeps_observation_paired(runs_dir):
    ctx, store, _, _ = _builder(runs_dir, keep=1)
    session = store.open("alice", "w1")
    store.append(session, "user", "旧问题")
    store.append(session, "assistant", "Action: weather")
    store.append(session, "user", "Observation: 晴")
    store.append(session, "assistant", "Final Answer: 晴")

    messages = ctx.build(session)
    history = messages[1:]
    # 不能以孤立的 Observation 开头
    assert not history[0]["content"].startswith("Observation:")


def test_compress_triggers_and_keeps_facts(runs_dir):
    ctx, store, registry, todo_store = _builder(runs_dir, budget=120, keep=2)
    session = store.open("alice", "w1")
    todo_store.add("alice", "买咖啡", "w1")

    for i in range(12):
        store.append(session, "user", f"这是第{i}句很长很长的话，用来把 token 预算顶爆。" * 3)
        store.append(session, "assistant", f"第{i}轮的回答同样很长很长。" * 3)

    before = len(session.messages)
    llm = MockLLM(["用户在准备周五的复盘，已确认待办买咖啡，尚未解决预算问题。"])
    compressed = ctx.maybe_compress(session, llm)

    assert compressed is True
    assert session.summary.startswith("用户在准备")
    assert len(session.messages) < before
    assert len(session.messages) == 4  # keep * 2

    # 关键：事实层不在 messages 里，压缩后依然完整出现在 system 中
    system = ctx.build(session)[0]["content"]
    assert "买咖啡" in system
    assert "早前对话摘要" in system

    # 被裁掉的历史要留档，方便复盘
    archive = runs_dir / "sessions" / "alice" / "w1.archive.jsonl"
    assert archive.exists() and archive.read_text(encoding="utf-8").strip()


def test_compress_skipped_when_under_budget(runs_dir):
    ctx, store, _, _ = _builder(runs_dir, budget=4000)
    session = store.open("alice", "w1")
    store.append(session, "user", "短消息")
    llm = MockLLM([])
    assert ctx.maybe_compress(session, llm) is False
    assert llm.calls == []


def test_compress_aborts_when_summary_fails(runs_dir):
    ctx, store, _, _ = _builder(runs_dir, budget=100, keep=2)
    session = store.open("alice", "w1")
    for i in range(12):
        store.append(session, "user", "很长的话" * 40)
        store.append(session, "assistant", "很长的回答" * 40)

    before = list(session.messages)
    llm = MockLLM([])  # 摘要调用会失败
    assert ctx.maybe_compress(session, llm) is False
    assert session.messages == before  # 失败不破坏原状态
    assert session.summary == ""


def test_compress_triggers_on_default_budget_with_long_history(runs_dir):
    """回归：触发条件必须看全量历史。

    早先用 estimate(build()) 判断，而 build() 只装配最近 K 轮，
    历史再长这个值也不变，默认 budget=4000 下压缩永远不会触发。
    """
    ctx, store, _, _ = _builder(runs_dir, budget=4000, keep=3)
    session = store.open("alice", "w1")
    for i in range(15):
        store.append(session, "user", "很长的业务背景描述" * 30)
        store.append(session, "assistant", "很长的回答" * 30)

    assert ctx._full_estimate(session) > 3200  # 确实超了 80% 阈值
    assert ctx.maybe_compress(session, MockLLM(["早期对话摘要"])) is True
    assert session.summary == "早期对话摘要"


def test_compress_aborts_when_no_saving(runs_dir):
    """摘要比裁掉的内容还长时，压缩没有收益，必须回滚而不是让 context 变大。"""
    ctx, store, _, _ = _builder(runs_dir, budget=1000, keep=4)
    session = store.open("alice", "w1")
    for i in range(7):
        store.append(session, "user", f"第{i}句")
        store.append(session, "assistant", f"第{i}答")

    before = list(session.messages)
    assert ctx.maybe_compress(session, MockLLM(["摘要很长" * 150])) is False
    assert session.messages == before
    assert session.summary == ""


def test_custom_fact_provider_is_pluggable(runs_dir):
    """context 只认 facts() 这个约定，不认识 todo——任意事实源都能插进来。"""

    class Prefs:
        def facts(self, session):
            return ["用户偏好：回答不超过三句"]

    registry, _ = build_default_registry(runs_dir / "data")
    ctx = ContextBuilder(registry=registry, fact_providers=[Prefs()])
    session = SessionStore(runs_dir / "sessions").open("alice", "w1")

    system = ctx.build(session)[0]["content"]
    assert "用户偏好：回答不超过三句" in system
    assert "本会话待办" not in system  # 没插 todo provider 就不该出现


def test_no_fact_provider_does_not_crash(runs_dir):
    registry, _ = build_default_registry(runs_dir / "data")
    ctx = ContextBuilder(registry=registry)
    session = SessionStore(runs_dir / "sessions").open("alice", "w1")
    system = ctx.build(session)[0]["content"]
    assert "当前事实" in system and "用户标识：alice" in system


def test_estimate_tokens_reasonable():
    assert estimate_tokens("") == 0
    assert 0 < estimate_tokens("你好世界") <= 6
    assert estimate_tokens("hello world") < estimate_tokens("你好世界你好世界")


def test_debug_dump_is_json(runs_dir):
    ctx, store, _, _ = _builder(runs_dir)
    session = store.open("alice", "w1")
    data = json.loads(ctx.debug_dump(session))
    assert data["budget"] == 4000
    assert "system_tokens" in data["layers"]
