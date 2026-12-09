"""把 trace JSONL 还原成人能读的时间线 + 汇总统计。

    python -m miniagent.trace_report --session w1
    python -m miniagent.trace_report --session w1 --verbose
    python -m miniagent.trace_report --list

trace 本身是给机器看的（一行一个 JSON），这个模块负责给人看。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from .config import load_config

# 旧版 trace 只有 turn 字段（且两种含义混用），这里做兼容读取
def _session_turn(e: dict) -> int | None:
    return e.get("session_turn", e.get("turn"))


def _loop_turn(e: dict) -> int | None:
    return e.get("loop_turn", None)


def load_events(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def _short(text, n: int = 60) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def render_timeline(events: list[dict], verbose: bool = False) -> str:
    lines: list[str] = []
    for e in events:
        ev = e.get("event", "?")
        st = _session_turn(e)
        lt = _loop_turn(e)
        tag = f"[#{st} 圈{lt}]" if lt is not None else f"[#{st}    ]"
        ts = str(e.get("ts", ""))[-8:]

        if ev == "user_input":
            body = _short(e.get("text"), 80 if verbose else 50)
        elif ev == "thought":
            body = f"{e.get('latency_ms', '-')}ms  {e.get('prompt_tokens', '-')}→{e.get('output_tokens', '-')}tok  {e.get('kind')}"
            if e.get("thought"):
                body += f"  | {_short(e['thought'], 70 if verbose else 40)}"
            if e.get("note"):
                body += f"  ({e['note']})"
        elif ev == "action":
            body = f"{e.get('tool')}({_short(json.dumps(e.get('args', {}), ensure_ascii=False), 70)})"
        elif ev == "observation":
            flag = "OK " if e.get("ok") else "ERR"
            body = f"{flag} {_short(e.get('output'), 80 if verbose else 50)}"
        elif ev == "tool_error":
            body = f"{e.get('tool')}  {e.get('error_kind')}  {_short(e.get('message'), 60)}"
        elif ev == "parse_error":
            body = f"连续第 {e.get('streak')} 次  原文 {_short(e.get('raw'), 50)}"
        elif ev == "final":
            body = f"{e.get('answer_chars', '-')} 字" + ("  (强制收尾)" if e.get("forced") else "")
        elif ev == "compress":
            body = f"摘要 {e.get('summary_chars', '-')} 字  保留 {e.get('kept_messages', '-')} 条"
        elif ev == "turn_limit":
            body = f"上限 {e.get('limit')} 次工具调用"
        elif ev == "error":
            body = f"{e.get('where')}  {_short(e.get('message'), 60)}"
        elif ev == "run_end":
            body = (
                f"ok={e.get('ok')} turns={e.get('turns')} "
                f"{e.get('duration_ms', '-')}ms"
                + (f"  error={e.get('error')}" if e.get("error") else "")
            )
        else:
                body = _short(json.dumps({k: v for k, v in e.items() if k not in ("ts", "step", "event", "session_id")}, ensure_ascii=False), 70)
        lines.append(f"{tag} {ts}  {ev:<12} {body}")
    return "\n".join(lines)


def summarize(events: list[dict]) -> str:
    runs = [e for e in events if e.get("event") == "run_end"]
    user_inputs = [e for e in events if e.get("event") == "user_input"]
    actions = [e for e in events if e.get("event") == "action"]
    tool_errors = [e for e in events if e.get("event") == "tool_error"]
    thoughts = [e for e in events if e.get("event") == "thought"]

    n_runs = len(runs) or len(user_inputs)
    ok_runs = sum(1 for r in runs if r.get("ok"))
    degraded = sum(1 for r in runs if r.get("degraded"))
    truncated = sum(1 for r in runs if r.get("truncated"))
    durations = [r.get("duration_ms") for r in runs if isinstance(r.get("duration_ms"), int)]
    avg_ms = int(sum(durations) / len(durations)) if durations else 0

    tool_counter = Counter(a.get("tool") for a in actions)
    err_counter = Counter(t.get("error_kind") for t in tool_errors)
    ptok = sum(e.get("prompt_tokens") or 0 for e in thoughts)
    otok = sum(e.get("output_tokens") or 0 for e in thoughts)

    out = [
        f"对话次数   {n_runs}    成功 {ok_runs}    降级 {degraded}    截断 {truncated}",
        f"平均耗时   {avg_ms} ms    模型调用 {len(thoughts)} 次",
        f"工具调用   {len(actions)} 次" + (f"    分布 {dict(tool_counter)}" if tool_counter else ""),
    ]
    if tool_errors:
        out.append(f"工具失败   {len(tool_errors)} 次    分类 {dict(err_counter)}")
    else:
        out.append("工具失败   0 次")
    out.append(f"token 估算 输入 {ptok} / 输出 {otok}")
    return "\n".join(out)


def resolve_path(session: str, runs_dir: Path | None = None) -> Path:
    base = Path(runs_dir or load_config(require_key=False).runs_dir) / "traces"
    return base / f"{session}.jsonl"


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass

    ap = argparse.ArgumentParser(prog="trace_report", description="查看 agent 执行 trace")
    ap.add_argument("--session", default=None, help="session 名，如 w1")
    ap.add_argument("--verbose", action="store_true", help="显示更长的文本片段")
    ap.add_argument("--list", action="store_true", help="列出已有 trace 文件")
    args = ap.parse_args(argv)

    base = Path(load_config(require_key=False).runs_dir) / "traces"

    if args.list:
        files = sorted(base.glob("*.jsonl")) if base.exists() else []
        if not files:
            print(f"（{base} 下没有 trace 文件）")
            return 0
        for f in files:
            n = len(load_events(f))
            print(f"  {f.stem:<24} {n} 条事件   {f.stat().st_size} 字节")
        return 0

    if not args.session:
        ap.error("需要 --session 或 --list")

    path = resolve_path(args.session)
    events = load_events(path)
    if not events:
        print(f"没有找到 trace：{path}")
        print("先跑一次对话，或用 --list 看有哪些 session。")
        return 1

    print(f"── trace: {path} ──\n")
    print(render_timeline(events, verbose=args.verbose))
    print("\n── 汇总 ──")
    print(summarize(events))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
