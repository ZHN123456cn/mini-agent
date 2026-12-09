"""read_docs：按文件名读取本地文档全文。

和 search 的区别：search 是模糊检索返回片段，read_docs 是精确定位读整篇。
真实项目里两者常配对使用——先用 search 找到候选，再用 read_docs 读细节。

读文件是危险操作，这里有三道闸：
1. 路径白名单：resolve 之后必须仍在 docs_dir 之内，拦 ../ 与绝对路径
2. 后缀白名单：只放行文本类后缀，避免把 .env / .key 读进上下文
3. 体积上限：单次读取截断，防止一个大文件吃光 context 预算
"""

from __future__ import annotations

from pathlib import Path

from .base import Tool, ToolSpec

# 只读文本类文件。刻意不含 .env / .pem / .key —— 让 read_docs 无法成为泄密通道。
_ALLOWED_SUFFIXES = {".md", ".markdown", ".txt", ".rst", ".json", ".yaml", ".yml"}
_MAX_CHARS = 8000


class ReadDocsTool(Tool):
    spec = ToolSpec(
        name="read_docs",
        description=(
            "按文件名读取本地文档的完整内容。可用文档见 list 动作。"
            "适合在 search 找到候选之后读取细节，或用户直接点名某个文档时使用。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "doc": {
                    "type": "string",
                    "description": "文档文件名，如 architecture.md（省略后缀时自动补 .md）。不填则列出全部可用文档。",
                },
                "max_chars": {
                    "type": "integer",
                    "description": f"最多返回字符数，默认 {_MAX_CHARS}",
                },
            },
            "required": [],
        },
    )

    def __init__(self, docs_dir: Path) -> None:
        self.docs_dir = Path(docs_dir)

    def run(self, ctx, args) -> str:
        doc = str(args.get("doc") or "").strip()

        # 无参数 = 列目录，方便模型先看看有什么可读
        if not doc:
            return self._list()

        reason = self._reject_reason(doc)
        if reason:
            return reason

        path = self._resolve(doc)
        if path is None:
            return f"没有找到文档「{doc}」。{self._list()}"

        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise RuntimeError(f"读取 {path.name} 失败（{type(exc).__name__}: {exc}）") from exc

        raw_max = args.get("max_chars", _MAX_CHARS)
        try:
            limit = int(raw_max)
        except (TypeError, ValueError):
            limit = _MAX_CHARS
        limit = max(200, min(limit, 20000))

        if len(text) > limit:
            return f"【{path.name}】前 {limit} 字（全文 {len(text)} 字，已截断）\n\n{text[:limit]}\n\n...（后续内容未显示）"
        return f"【{path.name}】\n\n{text}"

    def _resolve(self, doc: str) -> Path | None:
        """把用户给的名字解析成 docs_dir 内的真实文件；越界一律返回 None。"""
        if not self.docs_dir.exists():
            return None
        root = self.docs_dir.resolve()

        name = doc if Path(doc).suffix else f"{doc}.md"
        candidate = (root / name).resolve()

        # 关键防线：resolve 之后必须仍在 root 之内。
        # ../ 会被 resolve 消掉，绝对路径会让 candidate 直接跳出 root。
        if candidate != root and root not in candidate.parents:
            return None
        if not candidate.is_file():
            return None
        return candidate

    def _reject_reason(self, doc: str) -> str:
        """在读之前就判掉不该读的东西。返回空串表示放行。

        隐藏文件（.env / .gitignore / .npmrc 之类）一律不读——
        这类文件是凭据泄漏最常见的位置，且名字不带常规后缀，
        靠后缀白名单拦不住。
        """
        name = Path(doc).name
        if name.startswith("."):
            return f"拒绝读取「{name}」：隐藏文件不对外开放。"
        suffix = Path(name).suffix.lower()
        # 省略后缀时按补 .md 后的结果判断
        if not suffix:
            suffix = ".md"
        if suffix not in _ALLOWED_SUFFIXES:
            return f"拒绝读取「{name}」：只允许 {', '.join(sorted(_ALLOWED_SUFFIXES))} 这类文本文件。"
        return ""

    def _list(self) -> str:
        if not self.docs_dir.exists():
            return "文档目录不存在。"
        names = sorted(
            p.name
            for p in self.docs_dir.iterdir()
            if p.is_file() and p.suffix.lower() in _ALLOWED_SUFFIXES
        )
        if not names:
            return "文档目录为空。"
        return "可用文档：" + "、".join(names)
