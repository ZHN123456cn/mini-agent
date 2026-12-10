"""Session：多窗口隔离 + 落盘续聊。

每个 (user, session) 一个 JSONL 文件，消息逐条追加。
进程重启后再打开同一 session_id 就能接着聊——这是题目里
「用户 A 可以随时接着窗口 1/2 继续聊」的实现方式。
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

# 只挡真正会破坏路径的字符，中文等 Unicode 字母保留——
# 早先版本会把「窗口一」「窗口二」都塌成 default，导致两个窗口写进同一个文件。
_ILLEGAL = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def safe_name(value: str) -> str:
    """防目录穿越：去掉路径分隔符与 Windows 非法字符，保留中文。"""
    cleaned = _ILLEGAL.sub("_", str(value)).strip(" ._")
    if not cleaned or cleaned in (".", ".."):
        return "default"
    return cleaned[:64]


@dataclass
class Session:
    session_id: str
    user_id: str
    messages: list[dict] = field(default_factory=list)
    summary: str = ""
    turn_count: int = 0
    created_at: str = ""

    def append(self, role: str, content: str) -> dict:
        msg = {"role": role, "content": content, "ts": time.strftime("%Y-%m-%d %H:%M:%S")}
        self.messages.append(msg)
        return msg

    def transcript(self, limit: int | None = None) -> list[dict]:
        msgs = self.messages[-limit:] if limit else self.messages
        return [{"role": m["role"], "content": m["content"]} for m in msgs]


class SessionStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _dir(self, user_id: str) -> Path:
        d = self.root / safe_name(user_id)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _paths(self, user_id: str, session_id: str) -> tuple[Path, Path]:
        d = self._dir(user_id)
        # 不能用 Path.with_suffix：它会把 session 名里最后一个点之后的部分当成
        # 扩展名替换掉，于是 "w1.v2" 和 "w1.v3" 都会变成 "w1.jsonl"，
        # 两个窗口写进同一个文件、互相串台。这里显式拼文件名。
        name = safe_name(session_id)
        return d / f"{name}.jsonl", d / f"{name}.meta.json"

    def exists(self, user_id: str, session_id: str) -> bool:
        log_path, _ = self._paths(user_id, session_id)
        return log_path.exists()

    def open(self, user_id: str, session_id: str) -> Session:
        log_path, meta_path = self._paths(user_id, session_id)
        session = Session(session_id=safe_name(session_id), user_id=user_id)
        session.created_at = time.strftime("%Y-%m-%d %H:%M:%S")

        if log_path.exists():
            for line in log_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue  # 半行/损坏行跳过，不因一行坏数据毁掉整段会话
                # 字段校验：手工编辑或异版本写入可能缺字段，缺了就跳过，
                # 否则会在 context.build 里抛 KeyError，直接毁掉整个 session
                if not isinstance(record, dict) or "role" not in record or "content" not in record:
                    continue
                session.messages.append(record)
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                session.summary = meta.get("summary", "") or ""
                session.turn_count = int(meta.get("turn_count", 0) or 0)
                session.created_at = meta.get("created_at", session.created_at)
            except (json.JSONDecodeError, OSError):
                pass
        return session

    def append(self, session: Session, role: str, content: str) -> dict:
        msg = session.append(role, content)
        log_path, _ = self._paths(session.user_id, session.session_id)
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(msg, ensure_ascii=False) + "\n")
        return msg

    def replace_messages(self, session: Session, messages: list[dict]) -> None:
        """压缩后重写消息文件（保留被裁掉的历史在 .archive.jsonl 里，便于复盘）。"""
        log_path, _ = self._paths(session.user_id, session.session_id)
        if log_path.exists():
            archive = log_path.with_name(f"{log_path.stem}.archive.jsonl")
            with archive.open("a", encoding="utf-8") as fh:
                fh.write(log_path.read_text(encoding="utf-8"))
        session.messages = list(messages)
        with log_path.open("w", encoding="utf-8") as fh:
            for msg in messages:
                fh.write(json.dumps(msg, ensure_ascii=False) + "\n")
        self.save_meta(session)

    def save_meta(self, session: Session) -> None:
        _, meta_path = self._paths(session.user_id, session.session_id)
        meta = {
            "session_id": session.session_id,
            "user_id": session.user_id,
            "summary": session.summary,
            "turn_count": session.turn_count,
            "created_at": session.created_at,
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "messages": len(session.messages),
        }
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    def list_sessions(self, user_id: str) -> list[str]:
        d = self._dir(user_id)
        return sorted(p.stem for p in d.glob("*.jsonl") if not p.name.endswith(".archive.jsonl"))
