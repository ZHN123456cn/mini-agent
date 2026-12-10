"""Session 测试：隔离、落盘、重启续聊、文件名安全。"""

from miniagent.session import SessionStore, safe_name


def test_two_windows_are_isolated(make_agent, runs_dir):
    w1, _ = make_agent(
        [
            'Thought: 记\nAction: todo\nAction Input: {"action": "add", "title": "查天气"}',
            "Thought: 好\nFinal Answer: 窗口 1 已记下。",
        ],
        runs_dir,
        session_id="w1",
    )
    w1.run("查天气记待办")

    w2, _ = make_agent(
        [
            'Thought: 看看\nAction: todo\nAction Input: {"action": "list"}',
            "Thought: 空的\nFinal Answer: 这里没有待办。",
        ],
        runs_dir,
        session_id="w2",
    )
    result = w2.run("写周报记待办")

    assert "没有待办" in w2.session.messages[-2]["content"]
    assert "查天气" not in result.answer
    # 两个窗口各自一个文件
    assert (runs_dir / "sessions" / "alice" / "w1.jsonl").exists()
    assert (runs_dir / "sessions" / "alice" / "w2.jsonl").exists()


def test_resume_after_restart(make_agent, runs_dir):
    first, _ = make_agent(["Thought: 好\nFinal Answer: 第一轮回答"], runs_dir, session_id="w1")
    first.run("第一句话")

    # 模拟进程重启：重新装配，同一个 session_id
    second, llm = make_agent(["Thought: 我记得\nFinal Answer: 第二轮回答"], runs_dir, session_id="w1")
    assert len(second.session.messages) == 2
    joined = "\n".join(m["content"] for m in second.session.messages)
    assert "第一句话" in joined and "第一轮回答" in joined

    second.run("第二句话")
    assert len(llm.calls) == 1
    assert "第一句话" in "\n".join(m["content"] for m in llm.calls[0])


def test_users_do_not_share_files(make_agent, runs_dir):
    make_agent(["Thought: 好\nFinal Answer: A"], runs_dir, user="alice", session_id="w1")[0].run("hi")
    bob, _ = make_agent(["Thought: 好\nFinal Answer: B"], runs_dir, user="bob", session_id="w1")
    assert bob.session.messages == []
    bob.run("hi")
    assert (runs_dir / "sessions" / "bob" / "w1.jsonl").exists()


def test_safe_name_blocks_path_traversal():
    assert safe_name("../../etc/passwd") == "etc_passwd"
    assert safe_name("w1") == "w1"
    assert safe_name("") == "default"


def test_safe_name_keeps_chinese_and_does_not_collapse():
    """中文 session 名必须各自成文件，不能都塌成 default。"""
    assert safe_name("窗口一") == "窗口一"
    assert safe_name("窗口一") != safe_name("窗口二")
    # 仍然挡住非法字符
    assert "/" not in safe_name("a/b") and "\\" not in safe_name("a\\b")


def test_chinese_session_names_do_not_share_file(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    store.append(store.open("alice", "窗口一"), "user", "来自窗口一")
    store.append(store.open("alice", "窗口二"), "user", "来自窗口二")

    files = sorted(p.name for p in (tmp_path / "sessions" / "alice").glob("*.jsonl"))
    assert files == ["窗口一.jsonl", "窗口二.jsonl"]
    assert store.open("alice", "窗口二").messages[0]["content"] == "来自窗口二"


def test_session_name_with_dot_does_not_share_file(tmp_path):
    """回归：Path.with_suffix 会把 session 名最后一个点之后的部分当扩展名替换掉，
    于是 "w1.v2" 和 "w1.v3" 都变成 "w1.jsonl"，两个窗口互相串台。
    """
    store = SessionStore(tmp_path / "sessions")
    store.append(store.open("alice", "w1.v2"), "user", "来自 w1.v2")
    store.append(store.open("alice", "w1.v3"), "user", "来自 w1.v3")

    files = sorted(p.name for p in (tmp_path / "sessions" / "alice").glob("*.jsonl"))
    assert files == ["w1.v2.jsonl", "w1.v3.jsonl"]
    assert store.open("alice", "w1.v2").messages[0]["content"] == "来自 w1.v2"
    assert store.open("alice", "w1.v3").messages[0]["content"] == "来自 w1.v3"


def test_list_sessions(tmp_path):
    store = SessionStore(tmp_path / "sessions")
    store.append(store.open("alice", "w1"), "user", "a")
    store.append(store.open("alice", "w2"), "user", "b")
    assert store.list_sessions("alice") == ["w1", "w2"]
