# mini-agent：从零实现的最小可用 Agent

一个不依赖任何 Agent 框架（langgraph / openhands / openclaw）的最小可用 Agent。
主循环、工具注册与调度、LLM 输出解析、session 持久化、context 装配与压缩全部自行实现，
唯一的运行时依赖 `httpx` 只用来发 `/chat/completions` 请求。

## 要求核对表

题干每一项 → 代码落点（精确到行号）→ 怎么自己验证一遍。评审只需扫这一张表。

| 题干要求 | 落点 | 怎么验证 |
|---|---|---|
| **要求1** 从零完成 | `src/` 全部 18 个文件 | `grep -rE "langchain\|langgraph\|openhands\|autogen" src/` 无结果 |
| Step1 接收用户输入 | `runtime.py:72` | 空输入直接返回 `error=empty_input`，不进 loop |
| Step2 判断回复还是调工具 | `parser.py:128` | 三态 `final` / `tool` / `invalid`，11 条解析测试 |
| Step3 调用工具 | `runtime.py:173` → `registry.py:98` | 查表 → Schema 校验 → 执行 → 异常兜底 |
| Step4 继续还是返回 | `runtime.py:107` | Observation 回流继续；Final 退出；超限强制收尾 |
| ≥3 工具、todo 必须 | `tools/` 5 个 | calculator / **todo** / weather / search / read_docs |
| 工具注册（名称+描述+Schema） | `tools/base.py:10` | `ToolSpec(name, description, parameters)` |
| LLM 基于 Schema 决策 | `registry.py:94` | Schema 原文拼进 system prompt；`runtime.py` 里工具名出现 **0** 次 |
| 解析思考/调用/答案 | `parser.py` | `Parsed(thought, tool_name, tool_args, final)` + 5 类容错 |
| session 独立、可续聊 | `session.py:70` | 双窗口互不可见；重启后历史恢复 |
| 最大轮次限制 | `runtime.py:198` | 超限强制收尾，`truncated=True`，不抛错 |
| 记住之前状态 | `session.py:38` + `context.py:119` | 每轮落盘 JSONL，下轮装配回放 |
| 纯对话追问 | `context.py:119` | 最近 K 轮原文保真，不拆散工具调用与结果 |
| 带工具的追问 | `runtime.py:107` | 一轮内可连调多个工具，结果回填后再决策 |
| 哪些信息进 context | `context.py` 四层 | 见「Context 的取舍」 |
| context 基础压缩 | `context.py:134` | 实测 4892 → 1811 tokens，事实层与最近轮不丢 |
| 基本异常处理 | `runtime.py` + `registry.py` | 9 类场景，见「异常处理」 |
| 工具调用 trace | `trace.py:48` + `trace_report.py` | 12 类事件 JSONL + 可读报告，见「可观测性」 |
| **要求3** 测试用例 | `tests/` | 136 条，覆盖率 94%，断网可跑 |

AI 使用记录（Prompt 与关键决策过程）见 [`AI-LOG.md`](AI-LOG.md)。

## 快速开始

### 1. 零依赖体验（不需要 API Key）

```bash
cd mini-agent
python demo.py
```

用剧本化的假模型跑完整链路，演示三件事：多窗口 session 隔离、一次输入连续调两个工具、
进程重启后续聊。会打印 trace 文件内容，不需要联网。

### 2. 跑测试（不需要 API Key）

```bash
cd mini-agent
pip install pytest
python -m pytest -q
```

### 3. 接真实模型对话

```bash
cd mini-agent
cp .env.example .env      # 填入 LLM_API_KEY
pip install -e .          # 安装包本身（否则 python -m miniagent 找不到模块）
python -m miniagent.cli --user alice --session w1
```

Windows 下也可以直接双击 `start-w1.bat` / `start-w2.bat`，会开两个独立窗口。

开第二个窗口验证隔离：另起一个终端

```bash
python -m miniagent.cli --user alice --session w2
```

两个窗口各聊各的，`Ctrl+C` 退出后重新进入同一 `--session`，历史自动恢复。
`--list-sessions` 可以看到该用户已有的窗口。

聊完想看这次到底发生了什么：

```bash
python -m miniagent.trace_report --session w1
```

会按「第几次对话 / 第几圈模型调用」把每步还原成时间线，并汇总工具调用分布、
失败分类、耗时和 token。详见「可观测性」一节。

## 系统设计

```
                    ┌─────────────────────────────┐
  用户输入 ────────▶ │  cli.py                      │
                    └──────────────┬──────────────┘
                                   ▼
                    ┌─────────────────────────────┐
                    │  runtime.py  主循环           │
                    │  Step1 收输入                 │
                    │  Step2 解析：final / tool？   │◀──── parser.py
                    │  Step3 调工具                 │─────▶ tools/registry.py
                    │  Step4 Observation 回流 or 退出│            │
                    └──────┬───────────────┬──────┘            ▼
                           │               │              tools/*.py
                    context.py         session.py        (calculator
                    (四层装配 + 压缩)   (JSONL 落盘)      todo/weather/
                           │               │             search/read_docs)
                           │               │
                           ▼               ▼
                      llm.py          trace.py
                   (仅 HTTP 传输)    (JSONL 事件流)
```

一次 `run()` 的实际数据流：

1. 用户输入追加到 session，立即落盘（`session.py`）
2. `context.py` 装配 messages：固定层 + 事实层 + 摘要层 + 最近 K 轮原文
3. `llm.py` 发出请求，拿回**原始文本**（不做任何结构化解析）
4. `parser.py` 把文本解析成 `final` / `tool` / `invalid` 三态
5. `tool` → `registry` 查表 → 校验参数 → 执行 → 结果包成 `Observation:` 回填，回到第 2 步
6. `final` → 落盘并返回；`invalid` → 纠正一次，再不行降级当答案
7. 每一步都写进 `trace.jsonl`

## 工具

五个工具，每个都只声明 `ToolSpec(name, description, parameters)`，并在 `run()` 里实现行为。
主循环不认识它们中的任何一个——选哪个由模型读 Schema 后自己决定。

| 工具 | 实现要点 | 为什么这么做 |
|---|---|---|
| `calculator` | `ast.parse` 解析表达式树，白名单只放行 `BinOp` / `UnaryOp` / `Constant` | **不用 `eval`**。`__import__('os').system('dir')` 会在 AST 层被判 `不支持的表达式节点: Call`，而非执行后才发现 |
| `todo` | JSON 落盘，按 `user_id` 存、每条带 `session_id`；编号取 `max+1` | 待办属于人、不属于窗口。写入走 `os.replace` 原子替换，防止写一半崩溃留下坏文件 |
| `weather` | 7 城市字典，纯 mock，`rstrip("市")` 兼容"成都市" | 未收录城市返回可查列表而不是报错——报错会让模型卡住，列表能让它自己换一个 |
| `search` | 4 篇内置片段，按分词打分取 top_k（夹在 1–5） | 题目明确允许 mock。返回片段而非整篇，避免一次吃光预算 |
| `read_docs` | 按文件名读 `docs/` 下的整篇文档 | 与 `search` 配对使用：先搜到候选，再读细节。读文件有三道闸，见下 |

### read_docs 的三道闸

读本地文件是危险操作，因此：

1. **路径白名单**：`resolve()` 之后的路径必须仍在 `docs/` 之内，`../` 与绝对路径都会跳出去被拦
2. **后缀 + 隐藏文件白名单**：只放行 `.md/.txt/.json/.yaml` 等文本后缀；`.` 开头的文件（`.env`、`.npmrc`）一律拒绝——这类文件名字不带常规后缀，光靠后缀表拦不住
3. **体积上限**：单次最多返回 8000 字（可调，上限 20000），超出截断并标注，防止一个大文件吃光 context

读不到文件时返回「可用文档：...」而不是干巴巴的报错，模型据此自己挑一个正确的名字继续。

`docs/` 下有三篇本项目自己的文档（架构、上下文策略、工具协议），可以直接拿来试：

```
帮我读一下 tool-protocol.md，看看失败分几类
```

## Context 的取舍：什么进、什么不进

模型每一轮看到的 messages 只由四段拼成，顺序固定：

| 层 | 内容 | 为什么 |
|---|---|---|
| 固定层 | 角色指令 + 工具 Schema | 每轮完全一致，可命中服务端前缀缓存；工具能力必须常驻，否则模型会"忘记"自己能调工具 |
| 事实层 | 待办清单、用户标识 | 结构化数据，**永不参与摘要**。压缩最怕丢的就是这类精确状态 |
| 摘要层 | 早期对话的滚动摘要 | 只在压缩后出现，替代被裁掉的历史 |
| 原文层 | 最近 K 轮完整消息 | 追问靠它。摘要会丢细节，最近的话必须保真 |

**故意不进 context 的东西**：完整 trace、工具的内部实现细节、每次调用的耗时。
这些是给人看的（`runs/traces/`），塞给模型只会挤占预算。

压缩策略（`maybe_compress`）：

- 触发条件：装配后的估算 token > 预算 × 80%
- 压缩方式：把最近 K 轮之前的历史交给模型做一次摘要，要求保留「目标 / 已完成 / 未决问题」
- 压缩后：`runs/sessions/<user>/<sid>.archive.jsonl` 留档被裁掉的历史，方便复盘
- 失败处理：摘要调用异常或返回空 → 放弃本次压缩，原状态不变（不会出现"压缩到一半把历史弄丢"）

## Memory 的召回时机与放置方式

这里把 memory 分成三类，召回时机各不相同：

| 类型 | 存哪 | 何时召回 | 放在哪 |
|---|---|---|---|
| 会话工作记忆 | `sessions/<user>/<sid>.jsonl` | 每次 `run()` 装配 context 时 | 原文层（最近 K 轮） |
| 压缩摘要 | 同目录 `.meta.json` 的 `summary` | 摘要非空时每轮注入 | 摘要层 |
| 结构化事实（待办） | `runs/data/todos.json` | **每轮都实时读**，不缓存 | 事实层，system 消息里 |

关键设计：**事实层不依赖对话历史**。即使 200 轮前的"记下买咖啡"早被摘要吃掉，
`todos.json` 里的条目依然完整地出现在每轮的 system 消息中。
这解决了"压缩之后模型忘了用户交代过什么"这个最常见的问题。

召回的粒度也做了区分：待办按 `user_id` 存（属于人），但每条带 `session_id`，
列表时按会话过滤——所以窗口 1 的待办不会出现在窗口 2，但它们同属一个用户，不会重复记两遍。

这里有个刻意的取舍：`list` 按会话过滤，`complete` 不按会话过滤。
因为待办是「人」的资产，用户完全可能在窗口 2 里说"把昨天那条关掉"；
但列表必须只显示当前窗口，否则就违反了题目要求的窗口隔离。

事实层是插件式的：`ContextBuilder` 只认 `facts(session) -> list[str]` 这个约定
（`FactProvider` Protocol），待办由 `TodoFacts` 提供。要加入"用户长期偏好""硬约束"
这类永不压缩的事实，写一个新 provider 塞进列表即可，`context.py` 一行都不用改。

## 异常处理

原则：**任何异常都不抛给用户，都转成模型能读懂的一句话或用户能读懂的一句话。**

| 场景 | 处理 | 用户看到的结果 |
|---|---|---|
| LLM 网络错误 / 5xx / 超时 / 429 | 指数退避重试 2 次 | 「模型服务暂时不可用……会话记录已保留」 |
| LLM 返回 400 / 401 / 403 | **不重试**，立即失败并透出状态码 | 同上，但 trace 里记真实 status code |
| 模型调用不存在的工具 | 返回"可用工具列表"作为 Observation | 模型自己纠正，用户无感 |
| 参数类型 / 必填项 / 枚举不符 | 校验器拦下，把具体错误回给模型 | 模型重填，用户无感 |
| 工具内部抛异常 | `dispatch` 捕获，转成 `错误：...` 的 Observation | 不中断会话 |
| 模型不按格式输出 | 插入格式纠正提示重试一次；两次都失败才降级 | 把模型原文当答案，标 `degraded=True` |
| 无限调工具 | `max_turns` 上限，插入"禁止再调用工具"提示强制收尾 | 若模型仍输出工具格式，返回人话而不是裸 ReAct 文本 |
| 空输入 / 空回复 | 直接拒绝，不进入 loop | — |
| session 文件混入半行 / 缺字段 | 逐行解析，坏行跳过 | 其余历史照常恢复，不会整段丢 |

三种工具失败在 trace 里是**分类记录**的（`unknown_tool` / `invalid_args` / `tool_crashed`），
不是靠输出字符串前缀去猜——这个区别在排查"到底是模型乱填还是工具坏了"时很关键。

## 可观测性（trace / 执行日志）

`runs/traces/<sid>.jsonl`，一行一个事件，可直接 `cat`、可 `jq`、可离线回放。

**两个轮次字段是分开的**（这里踩过坑）：

| 字段 | 含义 |
|---|---|
| `session_turn` | 会话累计第几次用户输入，同一次 run 内所有事件相同，用来分组 |
| `loop_turn` | 本次输入内的第几圈模型调用（1..max_turns），非循环事件为 `null` |

早期版本只有一个 `turn`：在 `user_input` 里表示会话轮次，在循环事件里表示圈数。
结果是同一个字段两种含义——读日志时第二轮看起来像"回到第一圈"，会误导排查。
现在两个维度分开，`grep '"session_turn": 2'` 能精确取出第二轮的全部事件。

事件类型共 12 种：

```
user_input   收到输入                     thought      模型返回 + 解析结果（latency/token）
action       决定调工具（含校验后参数）    observation  工具返回（结构化 ok）
tool_error   工具失败（含 error_kind）     parse_error  输出不符协议
compress     触发压缩                     turn_limit   达到轮次上限
error        LLM 层失败                   final        最终答案（forced=True 表示强制收尾）
run_end      run 结束（成功失败都写）       ——          用于按 run 聚合统计
```

示例（真实一次对话，天气 + 待办）：

```
[#1    ] 16:56:12  user_input   成都天气怎么样？顺便记个待办：带伞
[#1 圈1] 16:56:14  thought      1661ms  973→48tok  tool  | 先查成都天气
[#1 圈1] 16:56:14  action       weather({"city": "成都"})
[#1 圈1] 16:56:14  observation  OK  成都今天小雨，气温 21℃，湿度 85%。
[#1 圈2] 16:56:14  thought      678ms  1037→30tok  tool  | 天气已获取，现在新增待办
[#1 圈2] 16:56:14  action       todo({"action": "add", "title": "带伞"})
[#1 圈2] 16:56:15  observation  OK  已添加待办 t1：带伞
[#1 圈3] 16:56:16  thought      1410ms  1076→55tok  final  | 都处理完了
[#1 圈3] 16:56:16  final        47 字
[#1    ] 16:56:16  run_end      ok=True turns=3 3818ms
```

配套一个报告器，把 JSONL 还原成上面这种时间线 + 汇总：

```bash
python -m miniagent.trace_report --session w1          # 时间线 + 统计
python -m miniagent.trace_report --session w1 --verbose # 更长的文本片段
python -m miniagent.trace_report --list                # 有哪些 trace
```

汇总会给出：对话次数 / 成功率 / 平均耗时 / 工具调用分布 / **工具失败分类** / token 估算。
`run_end` 保证每条路径都有结束标记，所以失败的那次 run 也能被统计到，不会漏掉。

## 测试

**136 条用例，覆盖率 94%**（`pytest --cov=miniagent`），全部走 `MockLLM`（按剧本吐预设回复），
**不联网、不需要 API Key**——把 `.env` 删掉也能全绿。

| 文件 | 条数 | 覆盖 |
|---|---|---|
| `test_parser.py` | 17 | JSON 代码块、裸字符串、尾随废话、多行答案、**函数调用式/行内 JSON/反引号**、**空 Final Answer 判 invalid**、格式错误 |
| `test_registry.py` | 24 | 重名、非法标识符、Schema 生成、全部类型分支（含 bool 不算 number/integer）、枚举、多余参数、三类失败分类 |
| `test_tools.py` | 31 | 四则运算、**注入攻击拒绝**、待办增删查、会话过滤、检索命中与未命中、边界值、**read_docs 的路径穿越与敏感后缀拦截** |
| `test_runtime.py` | 13 | 直接回答、单工具、一轮双工具、跨轮追问、工具自愈、轮次上限、解析降级、LLM 故障、**空答案走纠正** |
| `test_context.py` | 12 | 四层装配、窗口裁剪、Observation 配对、压缩触发与事实保留、压缩无收益回滚 |
| `test_session.py` | 8 | 双窗口隔离、重启续聊、多用户隔离、**中文 session 名不塌陷**、**带点的 session 名不串台**、路径穿越防护 |
| `test_llm.py` | 6 | 401/400 不重试、503/429 重试、成功取原始文本、响应结构异常 |
| `test_trace.py` | 9 | **session_turn/loop_turn 不混用**、run_end 覆盖失败路径、工具失败分类、Observation 不靠字符串嗅探、强制收尾不泄漏裸 ReAct |
| `test_trace_report.py` | 11 | 报告器 CLI（`--session` / `--list` / `--verbose` / 缺失文件）、坏行容错、旧格式兼容、未知事件不崩 |
| `test_cli.py` | 5 | 空输入跳过、EOF 退出、列 session、启动时打印历史条数 |

### 测试是真的能抓 bug 吗

覆盖率只证明代码被执行过，不证明断言有效。用变异测试验过：故意改坏 5 处关键逻辑，
看测试是否亮红。

| 故意改坏 | 结果 |
|---|---|
| `registry` 去掉 enum 校验 | 被抓 |
| `runtime` 强制收尾无条件信任模型原文 | 被抓 |
| `session` 加载时不校验字段 | 被抓 |
| `context` 压缩触发条件改成永不触发（复现旧 bug） | 被抓 |
| `calculator` 安全阀失效，危险节点静默放行 | 被抓 |

这轮变异还找出一个**测试本身的漏洞**：强制收尾那条用例原本只断言「答案不含 `Action:`」，
但答案变成空字符串时也能通过——因为它把结尾提示语里的文字也算进去了。
现在改成剥掉提示语后断言答案主体长度，才真正钉住行为。

### 修完 bug 之后，再验证一次测试真的在守

后来逐行读代码又找出两处「测试全绿、行为是错的」缺陷（空 `Final Answer:` 返回空回复；
`w1.v2` 与 `w1.v3` 写进同一个文件）。修完把两处修复各自回退一遍做变异测试：
**新加的 4 条用例全部变红，恢复后 136 条全绿。**

这一步是必要的——否则「我加了测试」和「测试真的能拦住这个 bug」是两件事。
详见 [`AI-LOG.md`](AI-LOG.md) 的 2026-12-10 记录。

## 依赖边界

- 运行时依赖：`httpx`（仅 HTTP 传输）、Python 标准库
- 开发依赖：`pytest`
- 未使用任何 Agent 编排框架，未使用 OpenAI Assistants 等把 loop 放到服务端的接口
- `tool_calls` 的解析、状态管理、调度逻辑全部在本仓库内

## 已知限制

- 摘要质量依赖模型，压缩后用 `archive.jsonl` 兜底可人工核查
- 检索是关键词匹配的 mock，没做向量召回（题目允许 mock）
- 单进程运行，`todos.json` 采用整文件读写的原子替换，未做多进程并发控制
- 未接入流式输出，first-token 延迟等于整段生成时间

## 关于工具 schema 的一个细节

`to_prompt_block()` 把工具的 JSON Schema **原样**放进 system prompt，而不是转成自然语言描述。
这样模型看到的就是"参数名 + 类型 + 是否必填 + 枚举值"的精确结构，
参数填错的概率明显低于散文式描述；也让新增工具只需要写一个 `ToolSpec`，不用改 prompt。
