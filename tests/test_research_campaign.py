"""战役驱动器的护栏层(Issue #104):每轮前置自检、预算、急停、结果核对、停止条件。

驱动器本身**不做任何判定**:通过与否只看评估结果里的 `passed`(来自确定性门槛),
这里测的是「该停的时候一定停」与「不会因为没过而放宽、加预算、重来」。
全部用假的 `Steps`(不连毕昇/网关/MCP),纯函数 + 临时目录,研究侧 CI 也能真跑。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import research_campaign as rcamp

NOW = 1_800_000_000.0
KEY = "V15"


class FakeSteps:
    """记录被调用的次数;`results` 按顺序给出每次评估的结果。"""

    def __init__(self, results, on_submit=None):
        self.results = list(results)
        self.submitted = []
        self.on_submit = on_submit

    def submit(self, idea):
        self.submitted.append(idea)
        if self.on_submit:
            self.on_submit(len(self.submitted))
        return f"run-{len(self.submitted)}"

    def wait(self, run_id):
        return self.results.pop(0)


def result(passed=False, key=KEY):
    return {"key": key, "passed": passed, "run_id": "x"}


@pytest.fixture
def paths(tmp_path):
    ledger = tmp_path / "trials.jsonl"
    return rcamp.Paths(stop_file=tmp_path / "STOP", trials_file=ledger, submissions_file=tmp_path / "submissions.jsonl")


QUOTA = rcamp.Quota(limit=20, window_hours=24)


def write_submissions(path: Path, ats):
    path.write_text("".join(json.dumps({"at": a, "name": f"c{i}.py", "sha256": "0" * 64}) + "\n" for i, a in enumerate(ats)),
                    encoding="utf-8")


def run(ideas, steps, paths, camp=None, quota=QUOTA):
    return rcamp.run_campaign(ideas, camp or rcamp.Campaign(product_key=KEY), paths, quota, steps, clock=lambda: NOW)


# ---------- 急停 ----------

def test_stop_file_prevents_any_submission(paths):
    paths.stop_file.write_text("", encoding="utf-8")
    steps = FakeSteps([result()])
    report = run(["a"], steps, paths)
    assert steps.submitted == [] and "STOP" in report.halted_reason


def test_stop_file_is_rechecked_every_round(paths):
    steps = FakeSteps([result(), result()], on_submit=lambda n: paths.stop_file.write_text("", encoding="utf-8"))
    report = run(["a", "b", "c"], steps, paths)
    assert steps.submitted == ["a"]                                     # 第 1 轮之后有人建了 STOP ⇒ 第 2 轮不再提交
    assert "STOP" in report.halted_reason and report.submitted == 1


# ---------- 24 小时额度 ----------

def test_quota_exhausted_stops_before_submitting(paths):
    write_submissions(paths.submissions_file, [NOW - 3600] * 20)
    steps = FakeSteps([result()])
    report = run(["a"], steps, paths)
    assert steps.submitted == [] and "额度" in report.halted_reason


def test_old_submissions_do_not_count_against_the_window(paths):
    write_submissions(paths.submissions_file, [NOW - 25 * 3600] * 20)      # 都在 24 小时之外
    steps = FakeSteps([result()])
    run(["a"], steps, paths)
    assert steps.submitted == ["a"]


def test_quota_used_counts_only_the_window(paths):
    write_submissions(paths.submissions_file, [NOW - 100, NOW - 200, NOW - 90_000])
    assert rcamp.quota_used(paths.submissions_file, NOW, 24) == 2
    assert rcamp.quota_used(paths.submissions_file.with_name("missing.jsonl"), NOW, 24) == 0     # 没有文件 = 0


def test_unreadable_submissions_file_fails_closed(paths):
    paths.submissions_file.write_text("{not json\n", encoding="utf-8")
    steps = FakeSteps([result()])
    report = run(["a"], steps, paths)
    assert steps.submitted == [] and report.halted_reason


@pytest.mark.parametrize("at", ["NaN", "Infinity", "-Infinity", '"x"', "true", "null"])
def test_a_non_finite_or_non_numeric_timestamp_fails_closed(paths, at):
    """NaN 会让「在窗口内」的比较恒为假——悄悄少算已提交数而放行。读不懂的时间戳一律当不可读。"""
    row = '{"at": %s, "name": "a.py", "sha256": "%s"}' % (at, "0" * 64)
    paths.submissions_file.write_text(row + chr(10), encoding="utf-8")
    steps = FakeSteps([result()])
    report = run(["a"], steps, paths)
    assert steps.submitted == [] and "提交记录不可读" in report.halted_reason


def test_a_future_timestamp_counts_as_used(paths):
    write_submissions(paths.submissions_file, [NOW + 10_000] * 20)           # 时钟漂移:宁可多算
    steps = FakeSteps([result()])
    assert run(["a"], steps, paths).halted_reason and steps.submitted == []


# ---------- 预算(用户决定:默认无战役上限) ----------

def test_no_campaign_cap_by_default_runs_every_idea(paths):
    steps = FakeSteps([result() for _ in range(5)])
    report = run(list("abcde"), steps, paths)
    assert len(steps.submitted) == 5 and report.halted_reason is None


def test_configured_cap_is_enforced(paths):
    steps = FakeSteps([result() for _ in range(5)])
    report = run(list("abcde"), steps, paths, camp=rcamp.Campaign(product_key=KEY, max_candidates=2))
    assert len(steps.submitted) == 2 and "预算" in report.halted_reason


def test_cap_of_zero_submits_nothing(paths):
    steps = FakeSteps([])
    report = run(["a"], steps, paths, camp=rcamp.Campaign(product_key=KEY, max_candidates=0))
    assert steps.submitted == [] and "预算" in report.halted_reason


# ---------- 结果核对 / 停止条件 ----------

def test_a_result_for_the_wrong_product_halts_the_campaign(paths):
    steps = FakeSteps([result(key="C15"), result()])
    report = run(["a", "b"], steps, paths)
    assert steps.submitted == ["a"] and "品种" in report.halted_reason      # 防止「评估跑错品种」再来一次


@pytest.mark.parametrize("bad", [{}, {"key": KEY}, {"key": KEY, "passed": "yes"}, {"key": KEY, "passed": 1}, None])
def test_a_malformed_result_halts_the_campaign(paths, bad):
    steps = FakeSteps([bad, result()])
    report = run(["a", "b"], steps, paths)
    assert steps.submitted == ["a"] and report.halted_reason                  # passed 必须是布尔:不猜


def test_a_passing_candidate_stops_the_campaign_and_is_only_a_finalist(paths):
    steps = FakeSteps([result(False), result(True), result(False)])
    report = run(["a", "b", "c"], steps, paths)
    assert steps.submitted == ["a", "b"]                                     # 出现过门槛的候选即停,不「再多跑几个」
    assert report.finalists == ["run-2"] and "入围" in report.halted_reason
    assert not hasattr(report, "promoted")                                    # 不自动晋级、不自动上线


def test_failures_never_relax_anything(paths):
    camp = rcamp.Campaign(product_key=KEY, max_candidates=3)
    steps = FakeSteps([result() for _ in range(10)])
    report = run(list("abcdefghij"), steps, paths, camp=camp)
    assert len(steps.submitted) == 3                                          # 没过不加预算
    assert [r["passed"] for r in report.results] == [False, False, False]


# ---------- 异常与账本 ----------

def test_an_exception_in_submit_halts_and_is_reported(paths):
    class Boom(FakeSteps):
        def submit(self, idea):
            raise RuntimeError("网关不可用")

    report = run(["a", "b"], Boom([]), paths)
    assert "网关不可用" in report.halted_reason and report.submitted == 0


def test_a_corrupt_trial_ledger_halts_before_submitting(paths):
    paths.trials_file.write_text("garbage\n", encoding="utf-8")
    steps = FakeSteps([result()])
    report = run(["a"], steps, paths)
    assert steps.submitted == [] and "账本" in report.halted_reason


def test_report_records_the_trial_denominator_before_and_after(paths, tmp_path):
    from risk.trial_ledger import record_trials

    record_trials(paths.trials_file, "submission", 1, at=NOW)
    steps = FakeSteps([result()], on_submit=lambda n: record_trials(paths.trials_file, "submission", 126, at=NOW))
    report = run(["a"], steps, paths)
    assert report.trials_before == 1 and report.trials_after == 127


def test_report_text_never_suggests_running_more_rounds(paths):
    steps = FakeSteps([result()])
    text = run(["a"], steps, paths).text()
    assert "再多跑" not in text and "再来几轮" not in text
    assert "未通过" in text and "不构成" in text


def test_wait_exception_after_a_successful_submit_is_counted_and_reported(paths):
    class WaitBoom(FakeSteps):
        def wait(self, run_id):
            raise TimeoutError("等结果超时")

    steps = WaitBoom([])
    report = run(["a", "b"], steps, paths)
    assert steps.submitted == ["a"] and report.submitted == 1                 # 已提交就算一次,不重试、不跳过
    assert report.unresolved == ["run-1"] and "run-1" in report.text()        # 孤儿 run_id 留给人对账


def test_an_unusable_result_also_leaves_its_run_id_for_reconciliation(paths):
    steps = FakeSteps([result(key="C15")])
    report = run(["a"], steps, paths)
    assert report.unresolved == ["run-1"]


@pytest.mark.parametrize("bad_now", [float("nan"), float("inf"), float("-inf"), None, "1", True])
def test_a_bad_clock_reading_halts_instead_of_disabling_the_quota(paths, bad_now):
    steps = FakeSteps([result()])
    report = rcamp.run_campaign(["a"], rcamp.Campaign(product_key=KEY), paths, QUOTA, steps, clock=lambda: bad_now)
    assert steps.submitted == [] and "时钟" in report.halted_reason


def test_a_negative_timestamp_is_unreadable_not_expired(paths):
    write_submissions(paths.submissions_file, [-5.0])
    steps = FakeSteps([result()])
    assert steps.submitted == [] and "提交记录不可读" in run(["a"], steps, paths).halted_reason


def test_the_window_boundary_matches_the_gateway(paths):
    """网关用 `now - at < window`:恰好等于窗口的那条已经不算。驱动器必须同一口径,否则两边对额度的认识不一致。"""
    write_submissions(paths.submissions_file, [NOW - 24 * 3600, NOW - 24 * 3600 + 1])
    assert rcamp.quota_used(paths.submissions_file, NOW, 24) == 1


def test_a_zero_quota_limit_blocks_everything(paths):
    steps = FakeSteps([result()])
    report = rcamp.run_campaign(["a"], rcamp.Campaign(product_key=KEY), paths, rcamp.Quota(limit=0, window_hours=24), steps,
                                clock=lambda: NOW)
    assert steps.submitted == [] and "额度" in report.halted_reason
