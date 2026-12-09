# mini-agent 运行时架构

## 一句话

单 Agent、文本 ReAct 协议、无框架。整个运行时是一个 `while` 循环，加上它周围的
四个协作者：解析器、工具注册表、上下文装配器、会话存储。

## 主循环

`runtime.AgentRuntime._loop()` 的每一圈做四件事：

1. 用 `context.build()` 装配消息列表，调模型拿回原始文本
2. `parser.parse()` 把文本判成三态之一：`final` / `tool` / `invalid`
3. `final` 直接返回；`tool` 走 `registry.dispatch()` 执行，把结果作为
   `Observation: ...` 的一条 user 消息回填，然后 `continue`
4. `invalid` 插一条格式纠正提示重试一次，两次都失败则降级

模型调用次数由 `max_turns` 限制（默认 8）。超限不抛异常，而是插一条"禁止再调工具"
的提示再要一次答案，并把结果标记为 `truncated=True`。

## 为什么用文本协议而不是原生 function calling

题面要求"实现 LLM 输出的解析逻辑，提取思考过程、工具调用或最终答案"。
原生 FC 里 thought 只是 `content`、工具调用是结构化的 `tool_calls` 字段，
不存在"解析"这个动作。文本 ReAct 才有真正的解析问题，也就才有容错可讲。

代价是模型不一定守格式——`parser.py` 因此有五类容错：代码围栏剥离、
JSON 后尾随文字截取、裸字符串兜底、非 dict JSON 包装、非标准 Action 写法
（函数调用式 / 行内 JSON / 反引号）。

## 模块职责

| 模块 | 职责 | 不知道什么 |
|---|---|---|
| `runtime.py` | 循环、轮次控制、异常出口 | 不知道有哪些工具 |
| `parser.py` | 文本 → 三态结构 | 不知道工具存在 |
| `tools/registry.py` | 查表、Schema 校验、异常兜底 | 不知道谁在调用它 |
| `tools/*.py` | 各自实现 | 互相不知道对方 |
| `context.py` | 消息装配、压缩 | 不知道具体工具（事实由 FactProvider 提供） |
| `session.py` | 落盘与恢复 | 不知道对话内容含义 |
| `trace.py` | 结构化日志 | 不参与决策 |

`runtime.py` 里对具体工具名的引用是 **0 次**。选哪个工具完全由模型读
system prompt 里的 JSON Schema 后自行决定，代码不做任何关键词路由。

## 数据落盘

```
runs/
├── sessions/<user>/<sid>.jsonl      完整消息流，一行一条
├── sessions/<user>/<sid>.meta.json  摘要、轮次计数
├── traces/<sid>.jsonl               执行事件，一行一条
└── data/todos.json                  结构化事实
```

`runs/` 整体在 `.gitignore` 里，不随代码提交。
