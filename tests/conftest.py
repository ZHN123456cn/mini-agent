import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from miniagent.cli import build_runtime  # noqa: E402
from miniagent.llm import MockLLM  # noqa: E402


@pytest.fixture
def runs_dir(tmp_path: Path) -> Path:
    return tmp_path / "runs"


@pytest.fixture
def make_agent():
    """按剧本装配一个 Agent。剧本是 MockLLM 依次吐出的模型输出。"""

    def _make(
        scripts,
        runs_dir: Path,
        user: str = "alice",
        session_id: str = "w1",
        max_turns: int = 8,
        budget: int = 4000,
        keep_recent: int = 6,
    ):
        llm = MockLLM(scripts)
        runtime = build_runtime(
            user_id=user,
            session_id=session_id,
            runs_dir=runs_dir,
            max_turns=max_turns,
            budget=budget,
            keep_recent=keep_recent,
            trace=True,
            llm=llm,
        )
        return runtime, llm

    return _make
