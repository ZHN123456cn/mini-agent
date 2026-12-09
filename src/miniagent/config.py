"""配置加载。API Key 只从环境变量/.env 读取，绝不写进代码。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


@dataclass
class Config:
    base_url: str = "https://api.deepseek.com/v1"
    api_key: str = ""
    model: str = "deepseek-chat"
    max_turns: int = 8
    context_budget: int = 4000
    keep_recent_turns: int = 6
    temperature: float = 0.2
    runs_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "runs")


def load_dotenv(path: Path | None = None) -> None:
    """极简 .env 解析，不引入第三方依赖。已存在的环境变量优先。"""
    path = path or (PROJECT_ROOT / ".env")
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def load_config(require_key: bool = True) -> Config:
    load_dotenv()
    cfg = Config(
        base_url=os.environ.get("LLM_BASE_URL", Config.base_url).rstrip("/"),
        api_key=os.environ.get("LLM_API_KEY", ""),
        model=os.environ.get("LLM_MODEL", Config.model),
        max_turns=int(os.environ.get("MINIAGENT_MAX_TURNS", Config.max_turns)),
        context_budget=int(os.environ.get("MINIAGENT_CONTEXT_BUDGET", Config.context_budget)),
    )
    if require_key and not cfg.api_key:
        raise RuntimeError(
            "未找到 LLM_API_KEY。请复制 .env.example 为 .env 并填写，"
            "或设置同名环境变量。API Key 不允许写进代码。"
        )
    return cfg
