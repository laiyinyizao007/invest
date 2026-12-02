"""研究战役驱动器的护栏层(Issue #104;自动化研究计划 C 节的第 1 步)。

本模块**只做三件事**,不做任何判定、不碰任何防线函数:
1. **每轮前置自检**:`STOP` 急停文件、试验账本可读、24 小时提交额度、战役预算——任何一项不过,**立即停**;
2. **结果核对**:评估结果的品种必须等于目标品种(防止「评估跑错品种」再来一次)、`passed` 必须是布尔;
3. **停止条件**:出现过门槛的候选即停(只记为入围,**不自动晋级、不自动上线**);没过**不放宽、不加预算、不重来**。

通过与否只看评估结果里的 `passed`(来自确定性门槛),驱动器不自己下结论。

**步骤是注入的**(`Steps`:`submit(idea) -> run_id`、`wait(run_id) -> dict`):本模块不连毕昇/网关/MCP,
所以能纯函数测试。接真实提交通道(复用 `tools/research_mcp/server.py` 的 `_start_research` 等)是下一步。

预算:**默认无战役候选上限**(用户 2026-12-01 的明确决定),只受网关滚动 24 小时额度约束;
`Campaign.max_candidates` 是可选配置。**如实说明后果**:每提交一个候选,试验账本加 1 次提交 + 网格格子
(约 125),DSR 的分母随之快速膨胀,过 DSR 门槛会越来越难——报告里同时给出战役前后的分母。
"""
from __future__ import annotations

import json
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

CODE_ROOT = Path(__file__).resolve().parents[1]
if str(CODE_ROOT) not in sys.path:
    sys.path.insert(0, str(CODE_ROOT))

from risk.trial_ledger import total_trials  # noqa: E402


class CampaignError(Exception):
    """战役所需的状态不可读或不合法;调用方一律当作「停」。"""


@dataclass(frozen=True)
class Campaign:
    product_key: str                      # 结果里的 `key`,例如 "V15"
    max_candidates: int | None = None     # None = 不设战役上限(用户决定);仍受网关 24 小时额度约束


@dataclass(frozen=True)
class Paths:
    stop_file: Path
    trials_file: Path
    submissions_file: Path


@dataclass(frozen=True)
class Quota:
    limit: int
    window_hours: float


class Steps(Protocol):
    def submit(self, idea: str) -> str: ...
    def wait(self, run_id: str) -> dict: ...


@dataclass
class Report:
    submitted: int = 0
    results: list = field(default_factory=list)
    finalists: list = field(default_factory=list)
    unresolved: list = field(default_factory=list)       # 已提交但没等到(或没核对完)结果的 run_id:留给人对账
    halted_reason: str | None = None
    trials_before: int | None = None
    trials_after: int | None = None

    def text(self) -> str:
        lines = [f"提交 {self.submitted} 个候选;已得结果 {len(self.results)} 个。"]
        passed = [r for r in self.results if r["passed"]]
        lines.append(f"未通过 {len(self.results) - len(passed)} 个;出现过门槛(入围,待人工与后续独立确认){len(passed)} 个。")
        lines.append(f"试验账本累计(DSR 分母):战役前 {self.trials_before},战役后 {self.trials_after}。")
        if self.unresolved:
            lines.append(f"已提交但结果未核对完的 run_id(请人工对账):{', '.join(self.unresolved)}")
        if self.halted_reason:
            lines.append(f"停止原因:{self.halted_reason}")
        lines.append("本报告不构成「可上线」的结论;未通过的候选不触发加预算、放宽门槛或调参重来。")
        return "\n".join(lines)


def quota_used(submissions_file: Path, now: float, window_hours: float) -> int:
    """滚动窗口内已提交的候选数。文件不存在 = 0;存在但读不懂 = 抛错(fail-closed)。"""
    path = Path(submissions_file)
    if not path.exists():
        return 0
    window = window_hours * 3600.0
    used = 0
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            at = json.loads(line)["at"]
            if not isinstance(at, (int, float)) or isinstance(at, bool) or not math.isfinite(at) or at < 0:
                raise ValueError("at 不是有限的非负数字")         # NaN 会让「窗口内」判断恒假、少算已提交数而放行
            if now - float(at) < window:
                used += 1
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise CampaignError(f"提交记录不可读:{type(exc).__name__}") from exc
    return used


def preflight(camp: Campaign, paths: Paths, quota: Quota, now: float, submitted: int) -> list[str]:
    """返回不过的原因(中文);空列表 = 可以提交下一个。**任何一项读不了都算不过**。"""
    problems: list[str] = []
    if not isinstance(now, (int, float)) or isinstance(now, bool) or not math.isfinite(now):
        problems.append("时钟读数异常(非有限数字),额度窗口无法计算")      # NaN 会让窗口判断恒假而放行
    if Path(paths.stop_file).exists():
        problems.append("STOP 急停文件存在")
    try:
        total_trials(Path(paths.trials_file))
    except Exception as exc:                                     # noqa: BLE001 - 账本读不了就是读不了,统一当「停」
        problems.append(f"试验账本不可读:{type(exc).__name__}")
    try:
        if quota_used(paths.submissions_file, now, quota.window_hours) >= quota.limit:
            problems.append(f"网关滚动 {quota.window_hours:g} 小时提交额度已用完({quota.limit} 个)")
    except CampaignError as exc:
        problems.append(str(exc))
    if camp.max_candidates is not None and submitted >= camp.max_candidates:
        problems.append(f"战役预算已用完({camp.max_candidates} 个候选)")
    return problems


def _check_result(result, camp: Campaign) -> str | None:
    """返回问题描述;None = 结果可用。不猜:缺字段、类型不对一律不可用。"""
    if not isinstance(result, dict):
        return "评估结果不是对象"
    if result.get("key") != camp.product_key:
        return f"评估结果的品种不符(期望 {camp.product_key})"
    if type(result.get("passed")) is not bool:
        return "评估结果缺少布尔的 passed"
    return None


def _safe_total(path: Path) -> int | None:
    try:
        return total_trials(Path(path))
    except Exception:                                            # noqa: BLE001
        return None


def run_campaign(ideas, camp: Campaign, paths: Paths, quota: Quota, steps: Steps, clock) -> Report:
    report = Report(trials_before=_safe_total(paths.trials_file))
    for idea in ideas:
        problems = preflight(camp, paths, quota, clock(), report.submitted)
        if problems:
            report.halted_reason = ";".join(problems)
            break
        run_id = None
        try:
            run_id = steps.submit(idea)
            report.submitted += 1
            result = steps.wait(run_id)
        except Exception as exc:
            if run_id is not None:
                report.unresolved.append(run_id)                                 # noqa: BLE001 - 提交/等待失败:停,不重试、不跳过
            report.halted_reason = f"{type(exc).__name__}: {exc}"
            break
        problem = _check_result(result, camp)
        if problem:
            report.unresolved.append(run_id)
            report.halted_reason = problem
            break
        report.results.append({"run_id": run_id, "key": result["key"], "passed": result["passed"]})
        if result["passed"]:
            report.finalists.append(run_id)
            report.halted_reason = "出现入围候选,战役停止(不自动晋级、不自动上线)"
            break
    report.trials_after = _safe_total(paths.trials_file)
    return report
