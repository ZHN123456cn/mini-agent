"""Runtime 主循环测试：Step1-4 的每个分支都要被覆盖，且全程不联网。"""

import json

from miniagent.llm import MockLLM

WEATHER_CALL = 'Thought: 需要查天气\nAction: weather\nAction Input: {"city": "北京"}'
FINISH = "Thought: 信息够了\nFinal Answer: 北京今天晴，26℃。"


def test_direct_answer_without_tool(make_agent, runs_dir):
    runtime, llm = make_agent(["Thought: 不需要工具\nFinal Answer: 你好！"], runs_dir)
    result = runtime.run("你好")
    assert result.ok and result.answer == "你好！"
    assert result.turns == 1
    assert len(llm.calls) == 1


def test_single_tool_then_answer(make_agent, runs_dir):
    runtime, llm = make_agent([WEATHER_CALL, FINISH], runs_dir)
    result = runtime.run("北京天气怎么样")
    assert result.ok
    assert result.turns == 2
    assert "晴" in result.answer
    # Step3 的证据：第二轮请求里带着上一轮的工具结果
    assert llm.calls[1][-1]["content"].startswith("Observation:")


def test_multiple_tools_in_one_turn(make_agent, runs_dir):
    """带工具的追问：一次用户输入里连着调两个工具。"""
    scripts = [
        WEATHER_CALL,
        'Thought: 再记个待办\nAction: todo\nAction Input: {"action": "add", "title": "带伞"}',
        "Thought: 都办完了\nFinal Answer: 北京晴，26℃，已记下带伞。",
    ]
    runtime, llm = make_agent(scripts, runs_dir)
    result = runtime.run("查下北京天气，顺便提醒我带伞")
    assert result.ok and result.turns == 3
    assert "带伞" in result.answer
    observations = [m["content"] for m in llm.calls[-1] if m["content"].startswith("Observation:")]
    assert len(observations) == 2


def test_followup_remembers_previous_turn(make_agent, runs_dir):
    """跨轮追问：第二轮要能看到第一轮记下的待办。"""
    runtime, llm = make_agent(
        [
            'Thought: 记下\nAction: todo\nAction Input: {"action": "add", "title": "买咖啡"}',
            "Thought: 好\nFinal Answer: 已记下买咖啡。",
            'Thought: 查一下\nAction: todo\nAction Input: {"action": "list"}',
            "Thought: 查到了\nFinal Answer: 你记的是买咖啡。",
        ],
        runs_dir,
    )
    runtime.run("帮我记一下买咖啡")
    result = runtime.run("我刚才记了什么？")
    assert result.ok
    assert "买咖啡" in result.answer
    # 第二次 run 的第一次模型调用里应包含第一轮的历史
    third_call = llm.calls[2]
    joined = "\n".join(m["content"] for m in third_call)
    assert "买咖啡" in joined


def test_unknown_tool_self_heals(make_agent, runs_dir):
    scripts = [
        'Thought: 试试\nAction: nope\nAction Input: {}',
        "Thought: 这个工具不存在，直接回答\nFinal Answer: 换了个方式。",
    ]
    runtime, llm = make_agent(scripts, runs_dir)
    result = runtime.run("随便试试")
    assert result.ok and result.answer == "换了个方式。"
    assert "不存在" in llm.calls[1][-1]["content"]


def test_invalid_args_self_heals(make_agent, runs_dir):
    scripts = [
        "Thought: 算一下\nAction: calculator\nAction Input: {}",
        "Thought: 参数错了\nFinal Answer: 我没法算。",
    ]
    runtime, llm = make_agent(scripts, runs_dir)
    result = runtime.run("算一下")
    assert result.ok
    assert "参数不合法" in llm.calls[1][-1]["content"]


def test_tool_exception_does_not_crash(make_agent, runs_dir):
    scripts = [
        'Thought: 算\nAction: calculator\nAction Input: {"expression": "1+"}',
        "Thought: 表达式有问题\nFinal Answer: 这个表达式不合法。",
    ]
    runtime, llm = make_agent(scripts, runs_dir)
    result = runtime.run("帮我算 1+")
    assert result.ok
    assert "执行失败" in llm.calls[1][-1]["content"]


def test_max_turns_truncates_gracefully(make_agent, runs_dir):
    scripts = [WEATHER_CALL, WEATHER_CALL, "Thought: 收尾\nFinal Answer: 阶段性结论。"]
    runtime, llm = make_agent(scripts, runs_dir, max_turns=2)
    result = runtime.run("一直查天气")
    assert result.ok
    assert result.truncated is True
    assert result.turns == 2
    assert "轮次上限" in result.answer
    # 收尾那一次调用里必须出现"禁止再调用工具"的提示
    assert "禁止再调用工具" in llm.calls[-1][-1]["content"]


def test_parse_failure_degrades_after_two_tries(make_agent, runs_dir):
    runtime, llm = make_agent(["我偏不按格式说", "我还是不按格式"], runs_dir)
    result = runtime.run("你好")
    assert result.ok
    assert result.degraded is True
    assert result.answer == "我还是不按格式"
    # 两次之间应当插入一条纠正提示
    assert "格式错误" in llm.calls[1][-1]["content"]


def test_llm_failure_returns_friendly_error(make_agent, runs_dir):
    runtime, _ = make_agent([], runs_dir)
    result = runtime.run("你好")
    assert result.ok is False
    assert "模型服务暂时不可用" in result.answer
    assert result.error


def test_empty_input_rejected(make_agent, runs_dir):
    runtime, llm = make_agent([], runs_dir)
    result = runtime.run("   ")
    assert result.ok is False
    assert result.error == "empty_input"
    assert llm.calls == []


def test_trace_file_written(make_agent, runs_dir):
    runtime, _ = make_agent([WEATHER_CALL, FINISH], runs_dir)
    runtime.run("北京天气")
    trace_path = runs_dir / "traces" / "w1.jsonl"
    assert trace_path.exists()
    events = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    kinds = {e["event"] for e in events}
    assert {"user_input", "thought", "action", "observation", "final"}.issubset(kinds)
    action = next(e for e in events if e["event"] == "action")
    assert action["tool"] == "weather"
    assert action["args"] == {"city": "北京"}


def test_empty_final_answer_falls_back_to_correction(make_agent, runs_dir):
    """回归：曾出现 ok=True + answer="" —— 用户屏幕上只有一行空白。

    根因：模型只输出 "Final Answer:" 标签、后面一个字都没有，parser 仍判成
    final，runtime 直接把它当成功答案返回。现在应判成 invalid，走纠正路径。
    """
    scripts = [
        "Thought: 好了\nFinal Answer:",
        "Thought: 补上内容\nFinal Answer: 这是补充后的答案。",
    ]
    runtime, llm = make_agent(scripts, runs_dir)
    result = runtime.run("你好")

    assert result.ok
    assert result.answer.strip(), "空 Final Answer 不能变成空回答"
    assert result.answer == "这是补充后的答案。"
    # 第一轮被判成格式错误，第二次请求里必须带纠正提示
    assert "格式错误" in llm.calls[1][-1]["content"]
