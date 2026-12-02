"""战役驱动器的真实提交通道(Issue #104 第 2 步):把 `research_campaign.Steps` 接到研究 MCP 的同步核心。

本模块**只做搬运与核对**,不做任何判定:
- `submit`:发起研究 → 请求自动批准(必须看到「已按本机配置自动批准」,别的回答一律当失败)→ 推进工作流
  → 取到评估 run_id;任何一步没达成就抛 `ChannelError`,驱动器据此停下。**不重试提交**(重试会多扣试验次数)。
- `wait`:轮询结果文件,直到状态不再是 `running`;超时抛 `TimeoutError`,**不猜**。
  失败/被打断的评估原样返回(没有布尔 `passed`),由驱动器的结果核对来停。

想法来源恒为 `user`(与 MCP 工具入口一致);批准走的是**自动账**,不经人读——
这正是 #29 候选进程隔离要防的风险,所以命令行入口要求显式 `--confirm-live`,并在报告里写明隔离开关的状态。
"""
from __future__ import annotations

import re
import time
from typing import Callable, Protocol

AUTO_APPROVED_MARK = "已按本机配置自动批准"
RUN_ID = re.compile(r"\d{8}-\d{6}-\d{6}")
STATUS_POLLS = 3                       # 批准后最多推进几次工作流来等 run_id 出现


class ChannelError(Exception):
    """提交通道里某一步没达成;调用方(驱动器)一律当作「停」。"""


class Ops(Protocol):
    def start(self, idea: str) -> str: ...
    def approve(self, name: str) -> str: ...
    def status(self) -> str: ...
    def session(self) -> dict: ...
    def load_result(self, run_id: str) -> dict: ...


def _session_fingerprint(session: dict) -> tuple:
    """会话的「进度指纹」:会话 id + 想法 + 候选 + 候选哈希。

    `_start_research` **把失败当文本返回**(不抛异常),所以「提交前后的指纹相同」
    就意味着这次发起研究**没有把会话往前推**——此时会话里的候选仍是**上一轮**的,
    拿它去批准、等它的 run_id,等于把别的候选当成这次的结果。
    """
    session = session if isinstance(session, dict) else {}
    return (session.get("session_id"), session.get("idea"), session.get("candidate"), session.get("candidate_sha"))


class LiveSteps:
    def __init__(self, ops: Ops, *, poll_seconds: float = 20.0, timeout_seconds: float = 1800.0,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic):
        self.ops = ops
        self.poll_seconds = poll_seconds
        self.timeout_seconds = timeout_seconds
        self._sleep = sleep
        self._clock = clock

    def submit(self, idea: str) -> str:
        before = _session_fingerprint(self.ops.session())
        stale_run = (self.ops.session() or {}).get("eval_run_id")
        self.ops.start(idea)
        session = self.ops.session() or {}
        if _session_fingerprint(session) == before:
            # 发起研究失败(它把失败当文本返回)或没把会话往前推 ⇒ 会话里还是**上一轮**的候选。
            raise ChannelError("发起研究没有推进会话(可能已失败),不拿旧候选继续")
        candidate = session.get("candidate")
        if not isinstance(candidate, str) or not candidate:
            raise ChannelError("没有产生候选文件,不能请求批准")
        message = self.ops.approve(candidate)
        if not isinstance(message, str) or AUTO_APPROVED_MARK not in message:
            raise ChannelError("候选没有被自动批准,不推进工作流")
        for _ in range(STATUS_POLLS):
            self.ops.status()
            run_id = (self.ops.session() or {}).get("eval_run_id")
            if run_id is None:
                self._sleep(self.poll_seconds)
                continue
            if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
                raise ChannelError("评估 run_id 格式不对")
            if run_id == stale_run:
                # 上一轮的 run_id:等它等于把**上一次**的评估当成这次的结果。
                raise ChannelError("拿到的 run_id 是上一轮的,不作为本次结果")
            return run_id
        raise ChannelError("批准后没有拿到评估 run_id(工作流可能没有推进)")

    def wait(self, run_id: str) -> dict:
        started = self._clock()
        while True:
            state = self.ops.load_result(run_id)
            if not isinstance(state, dict) or state.get("status") != "running":
                return state
            if self._clock() - started > self.timeout_seconds:
                raise TimeoutError(f"评估 {run_id} 超过 {self.timeout_seconds:g} 秒仍在运行")
            self._sleep(self.poll_seconds)


class ServerOps:
    """真实的 `Ops`:薄包一层 `tools/research_mcp/server.py` 的同步核心(来源固定 `user`)。"""

    def __init__(self):
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "research_mcp"))
        import server as mcp_server                                  # noqa: PLC0415 - 惰性:导入有副作用(读配置)
        import research_config as rc                                 # noqa: PLC0415
        import research_sandbox as rs                                # noqa: PLC0415
        self._m, self._rc, self._rs = mcp_server, rc, rs

    def start(self, idea: str) -> str:
        return self._m._start_research(idea, provenance="user")

    def approve(self, name: str) -> str:
        return self._m._request_approval_inline(name, None)

    def status(self) -> str:
        return self._m._research_status()

    def session(self) -> dict:
        return self._m.current_session() or {}

    def load_result(self, run_id: str) -> dict:
        results_dir = self._rc.resolve_paths(self._rc.load(), self._rc.ROOT)["results_dir"]
        return self._rs.load_result(run_id, results_dir)


def main(argv=None) -> int:
    """命令行入口:真的会往网关提交候选、增加试验账本次数,所以必须显式 `--confirm-live`。默认只提交 1 个。"""
    import argparse
    from pathlib import Path

    import research_campaign as rcamp
    import research_config as rc

    ap = argparse.ArgumentParser(description="用真实通道跑一个小战役(默认 1 个候选)")
    ap.add_argument("--idea", action="append", required=True, help="研究想法(可重复)")
    ap.add_argument("--product", required=True, help="期望的结果品种,例如 V15")
    ap.add_argument("--max-candidates", type=int, default=1)
    ap.add_argument("--confirm-live", action="store_true", help="确认真的提交到网关(消耗试验次数)")
    args = ap.parse_args(argv)
    if not args.confirm_live:
        print("拒绝运行:这会真的提交候选并增加试验账本次数,请加 --confirm-live。")
        return 2
    cfg = rc.load()
    results_dir = Path(rc.resolve_paths(cfg, rc.ROOT)["results_dir"])
    paths = rcamp.Paths(stop_file=rc.ROOT / "data" / "research-control" / "STOP",
                        trials_file=results_dir / "trials.jsonl", submissions_file=results_dir / "submissions.jsonl")
    iteration = cfg["iteration"]
    quota = rcamp.Quota(limit=int(iteration["max_iterations"]), window_hours=float(iteration["window_hours"]))
    camp = rcamp.Campaign(product_key=args.product, max_candidates=args.max_candidates)
    report = rcamp.run_campaign(args.idea, camp, paths, quota, LiveSteps(ServerOps()), clock=time.time)
    print(report.text())
    return 0 if report.halted_reason is None or report.finalists else 1


if __name__ == "__main__":
    raise SystemExit(main())
