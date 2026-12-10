"""解析器测试：这是整个 loop 最容易出错的地方，覆盖所有见过的脏输出。"""

from miniagent.parser import coerce_args, parse


def test_parse_final():
    p = parse("Thought: 不需要工具\nFinal Answer: 北京今天晴，26℃。")
    assert p.kind == "final"
    assert p.final == "北京今天晴，26℃。"
    assert "不需要工具" in p.thought


def test_parse_action_with_json():
    p = parse('Thought: 要算一下\nAction: calculator\nAction Input: {"expression": "12*37"}')
    assert p.kind == "tool"
    assert p.tool_name == "calculator"
    assert p.tool_args == {"expression": "12*37"}


def test_parse_json_in_code_fence():
    text = 'Thought: 查询\nAction: weather\nAction Input:\n```json\n{"city": "成都"}\n```'
    p = parse(text)
    assert p.kind == "tool"
    assert p.tool_args == {"city": "成都"}


def test_parse_json_with_trailing_chatter():
    text = 'Thought: 查\nAction: weather\nAction Input: {"city": "北京"} 顺便看看明天'
    p = parse(text)
    assert p.kind == "tool"
    assert p.tool_args == {"city": "北京"}
    assert p.note == "trimmed_trailing_text"


def test_parse_bare_string_input():
    p = parse("Thought: 查天气\nAction: weather\nAction Input: 上海")
    assert p.kind == "tool"
    assert p.tool_args == {"__raw__": "上海"}
    assert p.note == "bare_string"


def test_parse_multiline_final_answer():
    p = parse("Thought: 好了\nFinal Answer: 第一行\n第二行\n第三行")
    assert p.kind == "final"
    assert "第二行" in p.final and "第三行" in p.final


def test_parse_invalid_when_no_marker():
    p = parse("我觉得北京今天天气不错。")
    assert p.kind == "invalid"
    assert p.note == "no_action_no_final"


def test_parse_empty():
    assert parse("").kind == "invalid"
    assert parse(None).kind == "invalid"


def test_action_wins_over_observation_leak():
    text = 'Thought: 继续\nAction: todo\nAction Input: {"action": "list"}\nObservation: 这是模型自己编的'
    p = parse(text)
    assert p.kind == "tool"
    assert p.tool_args == {"action": "list"}


def test_coerce_bare_string_into_single_required_param():
    p = parse("Thought: 查\nAction: weather\nAction Input: 广州")
    args = coerce_args(p, {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]})
    assert args == {"city": "广州"}


def test_coerce_leaves_multi_param_alone():
    p = parse('Thought: 加\nAction: todo\nAction Input: {"action": "add"}')
    args = coerce_args(p, {"type": "object", "properties": {"action": {}, "title": {}}, "required": ["action"]})
    assert args == {"action": "add"}


# ---- 以下是实测真实模型时见过的非标准写法：早先版本全部解析失败 ----

def test_parse_call_style_action():
    """模型常写 weather(city="北京")，把参数塞在括号里。"""
    p = parse('Thought: 查天气\nAction: weather(city="北京")')
    assert p.kind == "tool"
    assert p.tool_name == "weather"
    assert p.tool_args == {"city": "北京"}


def test_parse_call_style_with_numbers_and_bool():
    p = parse('Action: search(query="session 隔离", top_k=2)')
    assert p.tool_args == {"query": "session 隔离", "top_k": 2}


def test_parse_json_right_after_tool_name():
    """Action: weather {"city": "北京"} —— 没有 Action Input 这一行。"""
    p = parse('Thought: 查\nAction: weather {"city": "北京"}')
    assert p.kind == "tool"
    assert p.tool_name == "weather"
    assert p.tool_args == {"city": "北京"}


def test_parse_backticked_tool_name():
    p = parse('Thought: 查\nAction: `weather`\nAction Input: {"city": "上海"}')
    assert p.kind == "tool"
    assert p.tool_name == "weather"
    assert p.tool_args == {"city": "上海"}


# ---- 只有标签、没有内容的 Final Answer：曾导致用户收到空白回复 ----

def test_empty_final_answer_is_invalid_not_final():
    p = parse("Thought: 好了\nFinal Answer:")
    assert p.kind == "invalid"
    assert p.note == "empty_final"


def test_whitespace_only_final_answer_is_invalid():
    p = parse("Thought: 好了\nFinal Answer:   \n\n")
    assert p.kind == "invalid"
    assert p.note == "empty_final"
