# 工具协议

## 一个工具要声明什么

```python
@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict      # JSON Schema
```

三样东西正好对应题面要求："每个工具包含名称、描述、参数 Schema"。

## 同一份 Schema 用两次，方向相反

**正向**——给模型看，用于决策：

`registry.to_prompt_block()` 把整个 spec 数组 `json.dumps` 后拼进 system prompt。
模型看到的是 `"required": ["expression"]`、`"enum": ["add","list","complete"]`
这样的精确结构，而不是自然语言描述。

**反向**——用于校验，用于兜底：

`registry.validate_args()` 用同一份 Schema 检查模型给来的参数：必填项缺失、
类型不符、枚举越界、多余参数。错误信息原样回给模型让它自己改。

新增工具只写一个 ToolSpec，不用改 prompt、不用改校验器、不用在主循环里加分支。

## 失败分三类

`ToolResult.error_kind` 是结构化的，不靠输出字符串前缀去猜：

| error_kind | 含义 | 典型原因 |
|---|---|---|
| `unknown_tool` | 工具不存在 | 模型编了个名字 |
| `invalid_args` | 参数不合法 | 类型错、漏必填、枚举越界 |
| `tool_crashed` | 工具内部抛异常 | 除零、文件损坏、网络失败 |

三类在排查时意义完全不同：第一类是 prompt 里 Schema 没写清，第二类是模型
没读懂 Schema，第三类才是代码 bug。

## 现有工具

| 工具 | 实现要点 |
|---|---|
| `calculator` | `ast.parse` 解析表达式树，白名单放行 BinOp/UnaryOp/Constant。**不用 eval** |
| `todo` | JSON 落盘，按 user 存、每条带 session_id，编号取 max+1 |
| `weather` | 7 城市字典，纯 mock，未收录城市返回可查列表而非报错 |
| `search` | 4 篇内置片段，按分词打分取 top_k |
| `read_docs` | 按文件名读整篇，带路径白名单 + 后缀白名单 + 体积上限 |

## 为什么要 read_docs 和 search 两个

`search` 是模糊检索返回片段，`read_docs` 是精确定位读整篇。真实项目里两者
配对使用：先 search 找到候选，再 read_docs 读细节。

读文件是危险操作，`read_docs` 有三道闸：`resolve()` 之后必须仍在 docs 目录内
（拦 `../` 和绝对路径）、后缀白名单（拒绝 `.env` / `.key`）、单次读取截断
（防一个大文件吃光 context 预算）。
