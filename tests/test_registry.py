"""注册中心测试：注册、Schema 生成、参数校验、异常兜底。"""

import json

import pytest

from miniagent.tools import build_default_registry
from miniagent.tools.base import Tool, ToolContext, ToolSpec
from miniagent.tools.registry import ToolRegistry, validate_args


@pytest.fixture
def ctx(tmp_path):
    return ToolContext(session_id="w1", user_id="alice", data_dir=tmp_path)


class _Echo(Tool):
    spec = ToolSpec(
        name="echo",
        description="回显",
        parameters={
            "type": "object",
            "properties": {"text": {"type": "string"}, "times": {"type": "integer"}},
            "required": ["text"],
        },
    )

    def run(self, ctx, args):
        return str(args["text"]) * int(args.get("times", 1))


class _Boom(Tool):
    spec = ToolSpec(name="boom", description="必炸", parameters={"type": "object", "properties": {}})

    def run(self, ctx, args):
        raise RuntimeError("炸了")


def test_register_and_list():
    reg = ToolRegistry()
    reg.register(_Echo())
    assert reg.names() == ["echo"]
    assert reg.get("echo") is not None


def test_duplicate_name_rejected():
    reg = ToolRegistry()
    reg.register(_Echo())
    with pytest.raises(ValueError):
        reg.register(_Echo())


def test_prompt_block_contains_schema():
    reg = ToolRegistry()
    reg.register(_Echo())
    block = reg.to_prompt_block()
    payload = json.loads(block)
    assert payload[0]["name"] == "echo"
    assert payload[0]["parameters"]["required"] == ["text"]


def test_validate_required():
    ok, err = validate_args({}, {"type": "object", "properties": {"text": {}}, "required": ["text"]})
    assert not ok and "text" in err


def test_validate_type():
    schema = {"type": "object", "properties": {"times": {"type": "integer"}}}
    ok, err = validate_args({"times": "3"}, schema)
    assert not ok and "integer" in err
    ok, _ = validate_args({"times": 3}, schema)
    assert ok


def test_validate_rejects_bool_as_integer():
    schema = {"type": "object", "properties": {"times": {"type": "integer"}}}
    ok, _ = validate_args({"times": True}, schema)
    assert not ok


def test_validate_enum():
    schema = {"type": "object", "properties": {"action": {"type": "string", "enum": ["add", "list"]}}}
    ok, _ = validate_args({"action": "delete"}, schema)
    assert not ok


def test_dispatch_unknown_tool(ctx):
    reg = ToolRegistry()
    reg.register(_Echo())
    result = reg.dispatch("nope", {}, ctx)
    assert not result.ok
    assert "不存在" in result.output
    assert "echo" in result.output


def test_dispatch_bad_args_returns_message(ctx):
    reg = ToolRegistry()
    reg.register(_Echo())
    result = reg.dispatch("echo", {}, ctx)
    assert not result.ok
    assert "参数不合法" in result.output


def test_dispatch_catches_tool_exception(ctx):
    reg = ToolRegistry()
    reg.register(_Boom())
    result = reg.dispatch("boom", {}, ctx)
    assert not result.ok
    assert "执行失败" in result.output and "炸了" in result.output


def test_dispatch_happy_path(ctx):
    reg = ToolRegistry()
    reg.register(_Echo())
    result = reg.dispatch("echo", {"text": "ab", "times": 2}, ctx)
    assert result.ok and result.output == "abab"


def test_default_registry_has_required_tools(tmp_path):
    reg, store = build_default_registry(tmp_path)
    names = reg.names()
    assert "todo" in names  # 题目硬性要求
    assert len(names) >= 3
    assert {"calculator", "weather", "search"}.issubset(set(names))


# ---- 校验器的其余类型分支（覆盖率补完）----


@pytest.mark.parametrize(
    "schema_type,good,bad",
    [
        ("number", 1.5, "1.5"),
        ("boolean", True, "true"),
        ("array", [1, 2], "1,2"),
        ("object", {"a": 1}, "a=1"),
    ],
)
def test_validate_other_types(schema_type, good, bad):
    schema = {"type": "object", "properties": {"v": {"type": schema_type}}}
    assert validate_args({"v": good}, schema)[0] is True
    ok, err = validate_args({"v": bad}, schema)
    assert ok is False and schema_type in err


def test_validate_rejects_bool_as_number():
    """Python 里 True 是 int 的子类，JSON Schema 的 number/integer 不该接受布尔。"""
    schema = {"type": "object", "properties": {"v": {"type": "number"}}}
    assert validate_args({"v": True}, schema)[0] is False


def test_validate_union_type_accepts_any_listed():
    schema = {"type": "object", "properties": {"v": {"type": ["string", "integer"]}}}
    assert validate_args({"v": "x"}, schema)[0] is True
    assert validate_args({"v": 3}, schema)[0] is True
    assert validate_args({"v": 3.5}, schema)[0] is False


def test_validate_unknown_type_is_permissive():
    """Schema 里出现校验器不认识的类型（如 "file"），不应误杀合法调用。"""
    schema = {"type": "object", "properties": {"v": {"type": "file"}}}
    assert validate_args({"v": b"bytes"}, schema)[0] is True


def test_validate_property_without_type_is_permissive():
    schema = {"type": "object", "properties": {"v": {}}}
    assert validate_args({"v": object()}, schema)[0] is True


def test_validate_allows_undeclared_extra_args():
    """模型偶尔多塞一个没声明的参数，交给工具自己忽略，不该在校验层炸掉。"""
    schema = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}
    assert validate_args({"text": "hi", "extra": 123}, schema)[0] is True


def test_validate_rejects_non_dict_args():
    ok, err = validate_args(["not", "a", "dict"], {"type": "object"})
    assert ok is False and "对象" in err


def test_register_rejects_illegal_identifier():
    class _Bad(Tool):
        spec = ToolSpec(name="bad-name", description="名字带横线", parameters={"type": "object"})

        def run(self, ctx, args):
            return ""

    reg = ToolRegistry()
    with pytest.raises(ValueError, match="标识符"):
        reg.register(_Bad())


def test_dispatch_sets_error_kind(ctx):
    reg = ToolRegistry()
    reg.register(_Echo())
    reg.register(_Boom())

    assert reg.dispatch("nope", {}, ctx).error_kind == "unknown_tool"
    assert reg.dispatch("echo", {}, ctx).error_kind == "invalid_args"
    assert reg.dispatch("boom", {}, ctx).error_kind == "tool_crashed"
    assert reg.dispatch("echo", {"text": "a"}, ctx).error_kind == ""
