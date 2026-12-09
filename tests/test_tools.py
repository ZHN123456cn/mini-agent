"""工具本身的行为测试（含 calculator 的注入防护）。"""

import pytest

from miniagent.tools.base import ToolContext
from miniagent.tools.calculator import CalculatorTool
from miniagent.tools.search import SearchTool
from miniagent.tools.todo import TodoStore, TodoTool
from miniagent.tools.weather import WeatherTool


@pytest.fixture
def ctx(tmp_path):
    return ToolContext(session_id="w1", user_id="alice", data_dir=tmp_path)


@pytest.fixture
def ctx_w2(tmp_path):
    return ToolContext(session_id="w2", user_id="alice", data_dir=tmp_path)


def test_calculator_basic():
    out = CalculatorTool().run(None, {"expression": "(12+8)*3"})
    assert out == "(12+8)*3 = 60"


def test_calculator_float_and_power():
    assert "0.5" in CalculatorTool().run(None, {"expression": "1/2"})
    assert "1024" in CalculatorTool().run(None, {"expression": "2**10"})


@pytest.mark.parametrize(
    "evil",
    ["__import__('os').system('dir')", "open('x')", "a+1", "1;2"],
)
def test_calculator_rejects_code_injection(evil):
    with pytest.raises((ValueError, SyntaxError)):
        CalculatorTool().run(None, {"expression": evil})


def test_todo_add_list_complete(ctx, tmp_path):
    store = TodoStore(tmp_path)
    tool = TodoTool(store)

    out = tool.run(ctx, {"action": "add", "title": "买咖啡"})
    assert "t1" in out and "买咖啡" in out

    out = tool.run(ctx, {"action": "list"})
    assert "买咖啡" in out and "[ ]" in out

    out = tool.run(ctx, {"action": "complete", "id": "t1"})
    assert "已完成" in out

    out = tool.run(ctx, {"action": "list"})
    assert "[x]" in out


def test_todo_isolated_between_sessions(ctx, ctx_w2, tmp_path):
    store = TodoStore(tmp_path)
    tool = TodoTool(store)

    tool.run(ctx, {"action": "add", "title": "查天气"})
    out_w2 = tool.run(ctx_w2, {"action": "list"})
    assert "没有待办" in out_w2

    # 但数据是挂在用户身上的，换会话仍能在列表接口里查到
    assert len(store.list("alice")) == 1
    assert store.list("alice", session_id="w2") == []


def test_todo_add_without_title_fails(ctx, tmp_path):
    with pytest.raises(ValueError):
        TodoTool(TodoStore(tmp_path)).run(ctx, {"action": "add"})


def test_weather_known_city(ctx):
    out = WeatherTool().run(ctx, {"city": "成都"})
    assert "成都" in out and "小雨" in out


def test_weather_unknown_city(ctx):
    out = WeatherTool().run(ctx, {"city": "火星"})
    assert "暂未收录" in out


def test_search_hit_and_miss(ctx):
    tool = SearchTool()
    assert "ReAct" in tool.run(ctx, {"query": "react 推理"})
    assert "没有检索到" in tool.run(ctx, {"query": "量子纠缠"})


def test_search_top_k(ctx):
    out = SearchTool().run(ctx, {"query": "session 隔离 持久化", "top_k": 1})
    assert out.count("\n") == 0


# ---- 以下是补充覆盖：之前只有主路径，边界分支没测 ----

def test_calculator_division_by_zero_propagates():
    """工具层直接抛，交给 registry.dispatch 兜成 Observation（见 test_registry）。"""
    with pytest.raises(ZeroDivisionError):
        CalculatorTool().run(None, {"expression": "1/0"})


def test_calculator_rejects_too_long_expression():
    with pytest.raises(ValueError):
        CalculatorTool().run(None, {"expression": "1+" * 200 + "1"})


def test_todo_only_open_filter(ctx, tmp_path):
    tool = TodoTool(TodoStore(tmp_path))
    tool.run(ctx, {"action": "add", "title": "写周报"})
    tool.run(ctx, {"action": "add", "title": "交报告"})
    tool.run(ctx, {"action": "complete", "id": "t1"})

    all_items = tool.run(ctx, {"action": "list"})
    open_items = tool.run(ctx, {"action": "list", "only_open": True})
    assert "写周报" in all_items and "交报告" in all_items
    assert "写周报" not in open_items and "交报告" in open_items


def test_todo_complete_missing_id(ctx, tmp_path):
    out = TodoTool(TodoStore(tmp_path)).run(ctx, {"action": "complete", "id": "t99"})
    assert "没有找到" in out


def test_todo_unknown_action(ctx, tmp_path):
    with pytest.raises(ValueError):
        TodoTool(TodoStore(tmp_path)).run(ctx, {"action": "delete_all"})


def test_todo_ids_do_not_repeat_after_complete(ctx, tmp_path):
    """编号取 max+1，删/完成过旧条目也不该复用 t1。"""
    tool = TodoTool(TodoStore(tmp_path))
    tool.run(ctx, {"action": "add", "title": "a"})
    tool.run(ctx, {"action": "add", "title": "b"})
    tool.run(ctx, {"action": "complete", "id": "t1"})
    out = tool.run(ctx, {"action": "add", "title": "c"})
    assert "t3" in out


def test_search_top_k_bounds(ctx):
    tool = SearchTool()
    # 0 / 负数 / 超大值都应被夹到 [1, 5]
    assert tool.run(ctx, {"query": "工具", "top_k": 0}).count("\n") == 0
    many = tool.run(ctx, {"query": "工具", "top_k": 99})
    assert 1 <= many.count("\n") + 1 <= 5


def test_weather_strips_city_suffix(ctx):
    assert "成都" in WeatherTool().run(ctx, {"city": "成都市"})


# ---------- read_docs ----------

def _docs_tool(tmp_path):
    """搭一个隔离的 docs 目录，不碰项目真实 docs/。"""
    from miniagent.tools.read_docs import ReadDocsTool

    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "guide.md").write_text("# 指南\n\n这是正文第一条。", encoding="utf-8")
    (docs / "note.txt").write_text("纯文本笔记", encoding="utf-8")
    (docs / ".env").write_text("LLM_API_KEY=sk-should-never-be-readable", encoding="utf-8")
    return ReadDocsTool(docs)


def test_read_docs_normal(ctx, tmp_path):
    out = _docs_tool(tmp_path).run(ctx, {"doc": "guide.md"})
    assert "这是正文第一条" in out
    assert out.startswith("【guide.md】")


def test_read_docs_auto_md_suffix(ctx, tmp_path):
    """模型常省略后缀，应自动补 .md 而不是报"找不到"。"""
    out = _docs_tool(tmp_path).run(ctx, {"doc": "guide"})
    assert "这是正文第一条" in out


def test_read_docs_txt_allowed(ctx, tmp_path):
    assert "纯文本笔记" in _docs_tool(tmp_path).run(ctx, {"doc": "note.txt"})


def test_read_docs_no_arg_lists_files(ctx, tmp_path):
    out = _docs_tool(tmp_path).run(ctx, {})
    assert "guide.md" in out and "note.txt" in out
    # .env 不在白名单里，绝不能出现在可用列表
    assert ".env" not in out


def test_read_docs_missing_returns_candidates(ctx, tmp_path):
    """读不到时应回可用列表帮模型自愈，而不是一句干巴巴的报错。"""
    out = _docs_tool(tmp_path).run(ctx, {"doc": "不存在.md"})
    assert "没有找到" in out
    assert "guide.md" in out


def test_read_docs_blocks_path_traversal(ctx, tmp_path):
    """../ 跳出 docs 目录后指向 .env：必须拒绝，且不能泄漏内容。

    注意：resolver 会先补 .md 再 resolve，所以这里显式写后缀。
    """
    # 在 docs 的上级放一个敏感文件，模拟真实 .env
    (tmp_path / "secret.md").write_text("TOP_SECRET", encoding="utf-8")
    out = _docs_tool(tmp_path).run(ctx, {"doc": "../secret.md"})
    assert "TOP_SECRET" not in out
    assert "没有找到" in out


def test_read_docs_blocks_absolute_path(ctx, tmp_path):
    target = tmp_path / "outside.md"
    target.write_text("ABSOLUTE_LEAK", encoding="utf-8")
    out = _docs_tool(tmp_path).run(ctx, {"doc": str(target)})
    assert "ABSOLUTE_LEAK" not in out


def test_read_docs_rejects_sensitive_suffix(ctx, tmp_path):
    """docs 里真放了 .env 也必须拒绝——后缀白名单是第二道闸。"""
    out = _docs_tool(tmp_path).run(ctx, {"doc": ".env"})
    assert "sk-should-never-be-readable" not in out
    assert "拒绝读取" in out


def test_read_docs_truncates(ctx, tmp_path):
    from miniagent.tools.read_docs import ReadDocsTool

    docs = tmp_path / "big"
    docs.mkdir()
    (docs / "long.md").write_text("字" * 5000, encoding="utf-8")
    out = ReadDocsTool(docs).run(ctx, {"doc": "long.md", "max_chars": 300})
    assert "已截断" in out
    assert len(out) < 800


def test_read_docs_missing_dir_does_not_crash(ctx, tmp_path):
    from miniagent.tools.read_docs import ReadDocsTool

    out = ReadDocsTool(tmp_path / "nowhere").run(ctx, {"doc": "x.md"})
    assert "没有找到" in out


# ---------- read_docs ----------

def _docs_tool(tmp_path):
    """搭一个隔离的 docs 目录，不碰项目真实 docs/。"""
    from miniagent.tools.read_docs import ReadDocsTool

    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "guide.md").write_text("# 指南\n\n这是正文第一条。", encoding="utf-8")
    (docs / "note.txt").write_text("纯文本笔记", encoding="utf-8")
    (docs / ".env").write_text("LLM_API_KEY=sk-should-never-be-readable", encoding="utf-8")
    return ReadDocsTool(docs)


def test_read_docs_normal(ctx, tmp_path):
    out = _docs_tool(tmp_path).run(ctx, {"doc": "guide.md"})
    assert "这是正文第一条" in out
    assert out.startswith("【guide.md】")


def test_read_docs_auto_md_suffix(ctx, tmp_path):
    """模型常省略后缀，应自动补 .md 而不是报"找不到"。"""
    out = _docs_tool(tmp_path).run(ctx, {"doc": "guide"})
    assert "这是正文第一条" in out


def test_read_docs_txt_allowed(ctx, tmp_path):
    assert "纯文本笔记" in _docs_tool(tmp_path).run(ctx, {"doc": "note.txt"})


def test_read_docs_no_arg_lists_files(ctx, tmp_path):
    out = _docs_tool(tmp_path).run(ctx, {})
    assert "guide.md" in out and "note.txt" in out
    # .env 不在白名单里，绝不能出现在可用列表
    assert ".env" not in out


def test_read_docs_missing_returns_candidates(ctx, tmp_path):
    """读不到时应回可用列表帮模型自愈，而不是一句干巴巴的报错。"""
    out = _docs_tool(tmp_path).run(ctx, {"doc": "不存在.md"})
    assert "没有找到" in out
    assert "guide.md" in out


def test_read_docs_blocks_path_traversal(ctx, tmp_path):
    """../ 跳出 docs 目录后指向 .env：必须拒绝，且不能泄漏内容。

    注意：resolver 会先补 .md 再 resolve，所以这里显式写后缀。
    """
    # 在 docs 的上级放一个敏感文件，模拟真实 .env
    (tmp_path / "secret.md").write_text("TOP_SECRET", encoding="utf-8")
    out = _docs_tool(tmp_path).run(ctx, {"doc": "../secret.md"})
    assert "TOP_SECRET" not in out
    assert "没有找到" in out


def test_read_docs_blocks_absolute_path(ctx, tmp_path):
    target = tmp_path / "outside.md"
    target.write_text("ABSOLUTE_LEAK", encoding="utf-8")
    out = _docs_tool(tmp_path).run(ctx, {"doc": str(target)})
    assert "ABSOLUTE_LEAK" not in out


def test_read_docs_rejects_sensitive_suffix(ctx, tmp_path):
    """docs 里真放了 .env 也必须拒绝——后缀白名单是第二道闸。"""
    out = _docs_tool(tmp_path).run(ctx, {"doc": ".env"})
    assert "sk-should-never-be-readable" not in out
    assert "拒绝读取" in out


def test_read_docs_truncates(ctx, tmp_path):
    from miniagent.tools.read_docs import ReadDocsTool

    docs = tmp_path / "big"
    docs.mkdir()
    (docs / "long.md").write_text("字" * 5000, encoding="utf-8")
    out = ReadDocsTool(docs).run(ctx, {"doc": "long.md", "max_chars": 300})
    assert "已截断" in out
    assert len(out) < 800


def test_read_docs_missing_dir_does_not_crash(ctx, tmp_path):
    from miniagent.tools.read_docs import ReadDocsTool

    out = ReadDocsTool(tmp_path / "nowhere").run(ctx, {"doc": "x.md"})
    assert "没有找到" in out
