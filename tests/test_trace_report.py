"""trace_report 的 CLI 与 Tracer 本体：报告器不能只在“有数据”的时候才对。

理由：报告器是排查入口，如果它自己崩了，日志再多也白搭。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import miniagent.trace_report as tr
from miniagent.trace import NullTracer, Tracer

EVENTS = [
    {"ts": "2026-12-09 10:00:00", "session_id": "w1", "session_turn": 1, "loop_turn": None,
     "step": 1, "event": "user_input", "text": "北京天气", "chars": 4},
    {"ts": "2026-12-09 10:00:01", "session_id": "w1", "session_turn": 1, "loop_turn": 1,
     "step": 2, "event": "thought", "kind": "tool", "thought": "查天气",
     "latency_ms": 120, "prompt_tokens": 900, "output_tokens": 20},
    {"ts": "2026-12-09 10:00:01", "session_id": "w1", "session_turn": 1, "loop_turn": 1,
     "step": 3, "event": "action", "tool": "weather", "args": {"city": "北京"}},
    {"ts": "2026-12-09 10:00:02", "session_id": "w1", "session_turn": 1, "loop_turn": 1,
     "step": 4, "event": "observation", "tool": "weather", "output": "晴 26℃", "ok": True},
    {"ts": "2026-12-09 10:00:02", "session_id": "w1", "session_turn": 1, "loop_turn": 2,
     "step": 5, "event": "thought", "kind": "final", "thought": "可以答了",
     "latency_ms": 100, "prompt_tokens": 950, "output_tokens": 10},
    {"ts": "2026-12-09 10:00:02", "session_id": "w1", "session_turn": 1, "loop_turn": 2,
     "step": 6, "event": "final", "answer_chars": 12},
    {"ts": "2026-12-09 10:00:02", "session_id": "w1", "session_turn": 1, "loop_turn": None,
     "step": 7, "event": "run_end", "ok": True, "turns": 2, "duration_ms": 1500},
]


def _write_trace(tmp_path, name="w1", events=EVENTS):
    d = tmp_path / "traces"
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{name}.jsonl"
    path.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\n", encoding="utf-8")
    return path


def _patch_config(monkeypatch, tmp_path):
    monkeypatch.setattr(tr, "load_config", lambda require_key=False: SimpleNamespace(runs_dir=tmp_path))


def test_main_prints_timeline_and_summary(tmp_path, monkeypatch, capsys):
    _write_trace(tmp_path)
    _patch_config(monkeypatch, tmp_path)

    assert tr.main(["--session", "w1"]) == 0
    out = capsys.readouterr().out
    assert "user_input" in out
    assert "weather" in out
    assert "对话次数   1" in out
    assert "平均耗时   1500 ms" in out
    assert "run_end" in out


def test_main_verbose_shows_more(tmp_path, monkeypatch, capsys):
    _write_trace(tmp_path)
    _patch_config(monkeypatch, tmp_path)
    tr.main(["--session", "w1", "--verbose"])
    assert "查天气" in capsys.readouterr().out


def test_main_missing_trace_returns_1(tmp_path, monkeypatch, capsys):
    (tmp_path / "traces").mkdir()
    _patch_config(monkeypatch, tmp_path)
    assert tr.main(["--session", "nope"]) == 1
    assert "没有找到 trace" in capsys.readouterr().out


def test_main_list(tmp_path, monkeypatch, capsys):
    _write_trace(tmp_path, "w1")
    _write_trace(tmp_path, "w2", EVENTS[:2])
    _patch_config(monkeypatch, tmp_path)

    assert tr.main(["--list"]) == 0
    out = capsys.readouterr().out
    assert "w1" in out and "w2" in out and "7 条事件" in out


def test_main_list_empty(tmp_path, monkeypatch, capsys):
    _patch_config(monkeypatch, tmp_path)
    assert tr.main(["--list"]) == 0
    assert "没有 trace 文件" in capsys.readouterr().out


def test_load_events_skips_corrupted_lines(tmp_path):
    path = _write_trace(tmp_path)
    with path.open("a", encoding="utf-8") as fh:
        fh.write('{"event": "broken"\n')  # 半行
        fh.write("\n")                    # 空行
    events = tr.load_events(path)
    assert len(events) == len(EVENTS)  # 坏行不算，好行全在


def test_load_events_missing_file_returns_empty(tmp_path):
    assert tr.load_events(tmp_path / "nope.jsonl") == []


def test_render_covers_error_events(tmp_path):
    """error / tool_error / compress / turn_limit / parse_error 都要有可读输出。"""
    events = [
        {"event": "parse_error", "session_turn": 1, "loop_turn": 1, "raw": "我乱说的", "streak": 1},
        {"event": "tool_error", "session_turn": 1, "loop_turn": 1, "tool": "nope",
         "error_kind": "unknown_tool", "message": "不存在"},
        {"event": "compress", "session_turn": 2, "summary_chars": 120, "kept_messages": 6},
        {"event": "turn_limit", "session_turn": 2, "loop_turn": 8, "limit": 8},
        {"event": "error", "session_turn": 3, "loop_turn": 1, "where": "llm", "message": "超时"},
        {"event": "final", "session_turn": 3, "loop_turn": 8, "answer_chars": 30, "forced": True},
    ]
    text = tr.render_timeline(events)
    for token in ("parse_error", "unknown_tool", "摘要 120", "上限 8", "llm", "强制收尾"):
        assert token in text


def test_render_unknown_event_does_not_crash():
    """未来新增事件类型，旧版本报告器不能直接崩。"""
    text = tr.render_timeline([{"event": "brand_new", "session_turn": 1, "foo": "bar"}])
    assert "brand_new" in text


def test_tracer_events_roundtrip_and_null_tracer(tmp_path):
    t = Tracer(tmp_path / "t.jsonl", "w1")
    t.begin_run(1)
    t.log("user_input", text="hi")
    t.log("thought", loop_turn=1, kind="final")

    events = t.events()
    assert [e["event"] for e in events] == ["user_input", "thought"]
    assert events[0]["session_turn"] == 1
    assert events[1]["loop_turn"] == 1

    null = NullTracer()
    null.begin_run(9)
    null.log("user_input", text="不写盘")
    assert null.events() == []  # 没路径，不崩、不返回内容


def test_tracer_events_skips_bad_lines(tmp_path):
    path = tmp_path / "t.jsonl"
    t = Tracer(path, "w1")
    t.log("user_input", text="好行")
    with path.open("a", encoding="utf-8") as fh:
        fh.write("{半行\n")
    assert len(t.events()) == 1
