"""todo：待办管理（题目明确要求必须实现）。

存储取舍：待办属于**人**，不属于窗口。所以按 user 存，
每条带上 source_session，召回时可以按会话过滤——否则窗口 1 和窗口 2
的待办会互相串台。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .base import Tool, ToolSpec


class TodoStore:
    def __init__(self, data_dir: Path) -> None:
        self.path = Path(data_dir) / "todos.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _load(self) -> dict:
        if not self.path.exists():
            return {"users": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {"users": {}}
        return data if isinstance(data, dict) and "users" in data else {"users": {}}

    def _save(self, data: dict) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def _items(self, data: dict, user_id: str) -> list[dict]:
        return data["users"].setdefault(user_id, [])

    def add(self, user_id: str, title: str, session_id: str) -> dict:
        data = self._load()
        items = self._items(data, user_id)
        next_no = 1 + max(
            [int(i["id"][1:]) for i in items if i.get("id", "").startswith("t") and i["id"][1:].isdigit()],
            default=0,
        )
        item = {
            "id": f"t{next_no}",
            "title": title.strip(),
            "done": False,
            "session_id": session_id,
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        items.append(item)
        self._save(data)
        return item

    def list(self, user_id: str, session_id: str | None = None, only_open: bool = False) -> list[dict]:
        data = self._load()
        items = data["users"].get(user_id, [])
        if session_id is not None:
            items = [i for i in items if i.get("session_id") == session_id]
        if only_open:
            items = [i for i in items if not i.get("done")]
        return list(items)

    def complete(self, user_id: str, todo_id: str) -> dict | None:
        data = self._load()
        for item in data["users"].get(user_id, []):
            if item.get("id") == todo_id:
                item["done"] = True
                self._save(data)
                return item
        return None

    def render(self, user_id: str, session_id: str | None = None) -> str:
        items = self.list(user_id, session_id=session_id)
        if not items:
            return "（当前没有待办）"
        lines = []
        for item in items:
            mark = "x" if item.get("done") else " "
            lines.append(f"- [{mark}] {item['id']} {item['title']}")
        return "\n".join(lines)


class TodoFacts:
    """把本会话待办渲染进 context 的事实层。

    只依赖 context.FactProvider 的结构约定（facts(session) -> list[str]），
    所以 context 不需要 import 这个类，删掉 todo 工具也不会连带改 context。
    """

    def __init__(self, store: TodoStore) -> None:
        self.store = store

    def facts(self, session) -> list[str]:
        return [
            "本会话待办：",
            self.store.render(session.user_id, session_id=session.session_id),
        ]


class TodoTool(Tool):
    spec = ToolSpec(
        name="todo",
        description=(
            "管理用户待办事项。action=add 新增（需 title），"
            "action=list 查看（可选 only_open 只看未完成），"
            "action=complete 标记完成（需 id）。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["add", "list", "complete"],
                    "description": "要执行的动作",
                },
                "title": {"type": "string", "description": "待办内容，action=add 时必填"},
                "id": {"type": "string", "description": "待办编号，如 t1，action=complete 时必填"},
                "only_open": {"type": "boolean", "description": "list 时是否只看未完成"},
            },
            "required": ["action"],
        },
    )

    def __init__(self, store: TodoStore) -> None:
        self.store = store

    def run(self, ctx, args) -> str:
        action = args["action"]
        if action == "add":
            title = str(args.get("title", "")).strip()
            if not title:
                raise ValueError("action=add 时必须提供 title")
            item = self.store.add(ctx.user_id, title, ctx.session_id)
            return f"已添加待办 {item['id']}：{item['title']}"
        if action == "list":
            only_open = bool(args.get("only_open", False))
            items = self.store.list(ctx.user_id, session_id=ctx.session_id, only_open=only_open)
            if not items:
                return "当前会话没有待办。"
            return "当前会话待办：\n" + "\n".join(
                f"- [{ 'x' if i.get('done') else ' '}] {i['id']} {i['title']}" for i in items
            )
        if action == "complete":
            todo_id = str(args.get("id", "")).strip()
            if not todo_id:
                raise ValueError("action=complete 时必须提供 id")
            item = self.store.complete(ctx.user_id, todo_id)
            if item is None:
                return f"没有找到编号为 {todo_id} 的待办。"
            return f"已完成待办 {item['id']}：{item['title']}"
        raise ValueError(f"不支持的 action: {action}")
