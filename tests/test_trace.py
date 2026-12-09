"""trace 的结构化契约：字段语义、失败分类、run 边界、报告统计。

这些测试存在的理由：trace 是给人排查用的，字段一旦歧义（曾经 `turn` 同时表示
会话轮次和循环圈数），读日志的人会被误导，比没有日志更糟。
"""

from __future__ import annotations

import json

from miniagent.llm import LLMError
from miniagent.trace_report import load_events, render_timeline, summarize


def _events(runs_dir, sid="w1"):
    path = runs_dir / "traces" / f"{sid}.jsonl"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def test_session_turn_and_loop_turn_are_separate(make_agent, runs_dir):
    """两次用户输入 → session_turn 递增；每次输入内 loop_turn 都从 1 重新数。"""
    runtime, _ = make_agent(
        [
            'Thought: 查\nAction: weather\nAction Input: {"city": "北京"}',
            "Final Answer: 晴",
            'Thought: 再查\nAction: weather\nAction Input: {"city": "上海"}',
            "Final Answer: 也晴",
        ],
        runs_dir,
    )
    runtime.run("北京天气")
    runtime.run("上海天气")

    events = _events(runs_dir)
    user_inputs = [e for e in events if e["event"] == "user_input"]
    assert [e["session_turn"] for e in user_inputs] == [1, 2]

    second = [e for e in events if e["session_turn"] == 2 and e["event"] == "thought"]
    assert [e["loop_turn"] for e in second] == [1, 2]
    # 不能出现旧版那种「turn」歧义字段
    assert all("turn" not in e for e in events)


def test_run_end_written_on_success_and_failure(make_agent, runs_dir):
    ok_runtime, _ = make_agent(["Final Answer: 好"], runs_dir)
    ok_runtime.run("问一句")

    def boom(_messages):
        raise LLMError("网络断了", retryable=True)

    fail_runtime, _ = make_agent(boom, runs_dir, session_id="w2")
    fail_runtime.run("会失败")

    ends = [e for e in _events(runs_dir, "w1") if e["event"] == "run_end"]
    assert len(ends) == 1 and ends[0]["ok"] is True

    fails = [e for e in _events(runs_dir, "w2") if e["event"] == "run_end"]
    assert len(fails) == 1
    assert fails[0]["ok"] is False
    assert "网络断了" in fails[0]["error"]
    assert fails[0]["duration_ms"] >= 0


def test_tool_error_is_classified(make_agent, runs_dir):
    runtime, _ = make_agent(
        [
            'Thought: 不存在的工具\nAction: nope\nAction Input: {}',
            'Thought: 参数错了\nAction: weather\nAction Input: {"city": 123}',
            'Thought: 除零\nAction: calculator\nAction Input: {"expression": "1/0"}',
            "Final Answer: 都不行",
        ],
        runs_dir,
    )
    runtime.run("测试三类工具失败")

    kinds = [e["error_kind"] for e in _events(runs_dir) if e["event"] == "tool_error"]
    assert kinds == ["unknown_tool", "invalid_args", "tool_crashed"]


def test_observation_ok_is_structured_not_string_sniffed(make_agent, runs_dir):
    """工具输出恰好以「错误：」开头，也不能被误判成失败。"""
    runtime, _ = make_agent(
        [
            'Thought: 检索\nAction: search\nAction Input: {"query": "错误：这是一段文档内容"}',
            "Final Answer: 好",
        ],
        runs_dir,
    )
    runtime.run("检索一下")

    events = _events(runs_dir)
    obs = [e for e in events if e["event"] == "observation"]
    assert len(obs) == 1
    assert obs[0]["ok"] is True
    assert not [e for e in events if e["event"] == "tool_error"]


def test_forced_final_does_not_leak_raw_react(make_agent, runs_dir):
    """轮次耗尽且模型仍输出工具格式时，用户看到的必须是人话，不是裸 ReAct。"""
    runtime, _ = make_agent(
        ['Thought: 还要算\nAction: calculator\nAction Input: {"expression": "1+1"}'] * 4,
        runs_dir,
        max_turns=2,
    )
    result = runtime.run("一直算")

    assert result.truncated is True
    assert "Action:" not in result.answer
    assert "Thought:" not in result.answer
    # 光断言「不含 Action」不够：模型只输出 tool 时 parsed.final 是空串，
    # 若代码无条件取 parsed.final 就会返回空答案。注意要剥掉结尾的提示语再判断——
    # 提示语里也有「上限」二字，拿整串断言会被它救过去。
    body = result.answer.split("（提示：")[0].strip()
    assert len(body) > 10, "强制收尾必须给出实质回答，不能只剩一句提示"

    forced = [e for e in _events(runs_dir) if e["event"] == "final" and e.get("forced")]
    assert forced and forced[0]["forced_kind"] == "tool"


def test_summarize_counts_runs_and_errors(make_agent, runs_dir):
    runtime, _ = make_agent(
        [
            'Thought: 试错\nAction: nope\nAction Input: {}',
            "Final Answer: 好",
            "Final Answer: 第二个回答",
        ],
        runs_dir,
    )
    runtime.run("第一轮")
    runtime.run("第二轮")

    text = summarize(load_events(runs_dir / "traces" / "w1.jsonl"))
    assert "对话次数   2" in text
    assert "工具失败   1 次" in text
    assert "unknown_tool" in text


def test_timeline_shows_both_turn_dimensions(make_agent, runs_dir):
    runtime, _ = make_agent(
        [
            'Thought: 查\nAction: weather\nAction Input: {"city": "北京"}',
            "Final Answer: 晴",
        ],
        runs_dir,
    )
    runtime.run("北京天气")

    timeline = render_timeline(load_events(runs_dir / "traces" / "w1.jsonl"))
    assert "[#1 圈1]" in timeline
    assert "[#1    ]" in timeline  # user_input / run_end 没有 loop_turn


def test_legacy_trace_without_loop_turn_still_renders():
    """旧版 trace 只有 turn 字段，报告不能崩。"""
    legacy = [
        {"ts": "2026-12-09 10:00:00", "session_id": "old", "turn": 1, "step": 1,
         "event": "user_input", "text": "老格式", "chars": 3},
        {"ts": "2026-12-09 10:00:01", "session_id": "old", "turn": 1, "step": 2,
         "event": "thought", "kind": "final", "thought": "直接答", "latency_ms": 100},
    ]
    text = render_timeline(legacy)
    assert "[#1" in text
    assert "user_input" in text


def test_corrupted_session_line_is_skipped(tmp_path):
    """session 文件里混进半行/缺字段的记录，重开时不能崩。"""
    from miniagent.session import SessionStore

    store = SessionStore(tmp_path / "sessions")
    store.append(store.open("alice", "w1"), "user", "第一句")
    log = tmp_path / "sessions" / "alice" / "w1.jsonl"
    with log.open("a", encoding="utf-8") as fh:
        fh.write('{"role": "assistant"')  # 半行
        fh.write("\n")
        fh.write('{"foo": "bar"}')  # 缺 role/content
        fh.write("\n")

    reopened = store.open("alice", "w1")
    assert len(reopened.messages) == 1
    assert reopened.messages[0]["content"] == "第一句"
