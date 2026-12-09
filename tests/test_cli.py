"""CLI 入口测试：不需要真实 API，验证参数解析与退出路径不崩。

交互式 REPL 不好端到端测，但「空输入跳过」「EOF 退出」「列 session」这几条
是最容易被改坏的边角，值得钉住。
"""

from __future__ import annotations

import io
from types import SimpleNamespace

import pytest

import miniagent.cli as cli


@pytest.fixture
def fake_cfg(tmp_path):
    """把 runs_dir 指到 tmp_path，避免测试写进真实 runs/。"""
    return SimpleNamespace(
        runs_dir=tmp_path,
        base_url="http://localhost:1",
        api_key="test-key",
        model="test-model",
        temperature=0.2,
        context_budget=4000,
        max_turns=8,
    )


def _patch(monkeypatch, cfg):
    monkeypatch.setattr(cli, "load_config", lambda require_key=True: cfg)


def test_cli_eof_exits_zero(monkeypatch, fake_cfg, capsys):
    _patch(monkeypatch, fake_cfg)

    def fake_input(_prompt=""):
        raise EOFError

    monkeypatch.setattr("builtins.input", fake_input)
    assert cli.main(["--user", "alice", "--session", "w1", "--no-trace"]) == 0
    assert "再见" in capsys.readouterr().out


def test_cli_skips_blank_input_then_eof(monkeypatch, fake_cfg, capsys):
    """空输入不该进入 loop，也不该产生 session 消息。"""
    _patch(monkeypatch, fake_cfg)

    answers = iter(["", "   "])

    def fake_input(_prompt=""):
        try:
            return next(answers)
        except StopIteration:
            raise EOFError

    monkeypatch.setattr("builtins.input", fake_input)
    assert cli.main(["--user", "alice", "--session", "w1", "--no-trace"]) == 0

    from miniagent.session import SessionStore

    session = SessionStore(fake_cfg.runs_dir / "sessions").open("alice", "w1")
    assert session.messages == []


def test_cli_list_sessions(monkeypatch, fake_cfg, capsys):
    _patch(monkeypatch, fake_cfg)
    from miniagent.session import SessionStore

    store = SessionStore(fake_cfg.runs_dir / "sessions")
    store.append(store.open("alice", "w1"), "user", "你好")

    assert cli.main(["--user", "alice", "--list-sessions"]) == 0
    assert "w1" in capsys.readouterr().out


def test_cli_list_sessions_empty(monkeypatch, fake_cfg, capsys):
    _patch(monkeypatch, fake_cfg)
    assert cli.main(["--user", "nobody", "--list-sessions"]) == 0
    assert "（无）" in capsys.readouterr().out


def test_cli_prints_history_count_on_start(monkeypatch, fake_cfg, capsys):
    _patch(monkeypatch, fake_cfg)
    from miniagent.session import SessionStore

    store = SessionStore(fake_cfg.runs_dir / "sessions")
    store.append(store.open("alice", "w1"), "user", "旧消息")

    def fake_input(_prompt=""):
        raise EOFError

    monkeypatch.setattr("builtins.input", fake_input)
    cli.main(["--user", "alice", "--session", "w1", "--no-trace"])
    out = capsys.readouterr().out
    assert "历史消息: 1" in out
