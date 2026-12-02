"""战役驱动器的真实提交通道适配(Issue #104 第 2 步):把 `Steps` 接到研究 MCP 的同步核心。

全部用假的 `Ops`(不连毕昇/网关),只验证**适配层自己的判断**:
- 提交 = 发起研究 → 请求自动批准 → 推进工作流 → 取到评估 run_id;任何一步没达成就抛错(驱动器会停);
- 等结果 = 轮询结果文件直到不再 running;超时抛错而不是猜;
- 不重试提交(重试会多扣试验次数)。
"""
from __future__ import annotations

import pytest

import research_campaign_live as live


class FakeOps:
    def __init__(self, *, candidate="c1.py", approve_msg="已按本机配置自动批准候选 c1.py(自动账)",
                 run_ids=(None, "20261201-100000-000001"), states=None, start_msg="已发起研究。想法:x",
                 stale_session=None):
        self.candidate = candidate
        self.approve_msg = approve_msg
        self.start_msg = start_msg
        self.run_ids = list(run_ids)          # 每次 status() 之后 session 里看到的 eval_run_id
        self.states = list(states or [])
        self.calls = []
        self._session = dict(stale_session or {})
        self._stale = dict(self._session)

    def start(self, idea):
        self.calls.append(("start", idea))
        if self.start_msg.startswith("已发起研究"):
            self._session = {"candidate": self.candidate, "session_id": "s-new", "idea": idea}
        return self.start_msg

    def approve(self, name):
        self.calls.append(("approve", name))
        return self.approve_msg

    def status(self):
        self.calls.append(("status",))
        rid = self.run_ids.pop(0) if self.run_ids else None
        if rid:
            self._session["eval_run_id"] = rid
        return "ok"

    def session(self):
        return dict(self._session)

    def load_result(self, run_id):
        self.calls.append(("load", run_id))
        return self.states.pop(0)


def steps(ops, **kw):
    return live.LiveSteps(ops, sleep=lambda s: None, clock=iter(range(0, 10_000)).__next__, **kw)


def test_submit_runs_start_approve_status_in_order_and_returns_run_id():
    ops = FakeOps()
    assert steps(ops).submit("想法") == "20261201-100000-000001"
    assert [c[0] for c in ops.calls][:3] == ["start", "approve", "status"]
    assert ops.calls[1] == ("approve", "c1.py")


def test_no_candidate_means_no_approval_and_an_error():
    ops = FakeOps(candidate=None)
    with pytest.raises(live.ChannelError, match="候选"):
        steps(ops).submit("想法")
    assert all(c[0] != "approve" for c in ops.calls)


def test_a_failed_start_does_not_reuse_the_previous_sessions_candidate():
    """`_start_research` 把失败当**文本**返回(不抛异常)。若不核对,就会拿**上一轮**的候选去批准、
    再去等**上一轮**的 run_id ——等于把别的候选当成这次的结果。"""
    stale = {"candidate": "old.py", "session_id": "s-old", "idea": "上一轮的想法",
             "eval_run_id": "20261101-000000-000001"}
    ops = FakeOps(start_msg="发起研究失败:毕昇开放 API 返回 500:boom", stale_session=stale)
    with pytest.raises(live.ChannelError):
        steps(ops).submit("新想法")
    assert all(c[0] != "approve" for c in ops.calls)


def test_a_start_that_did_not_advance_the_session_is_not_success():
    """开始研究没有把会话往前推(会话 id 没变)⇒ 没产生新候选,不能拿旧候选继续。"""
    stale = {"candidate": "old.py", "session_id": "s-old", "idea": "上一轮的想法"}
    ops = FakeOps(start_msg="已发起研究。想法:新想法", stale_session=stale)
    ops.start = lambda idea: (ops.calls.append(("start", idea)), "已发起研究。想法:新想法")[1]   # 会话不动
    with pytest.raises(live.ChannelError):
        steps(ops).submit("新想法")
    assert all(c[0] != "approve" for c in ops.calls)


@pytest.mark.parametrize("msg", ["静态筛查未通过,不予批准:x", "该候选已经批准过,不需要再批。", "本想法的来源是 'web'", ""])
def test_anything_but_an_auto_approval_is_an_error(msg):
    ops = FakeOps(approve_msg=msg)
    with pytest.raises(live.ChannelError, match="批准"):
        steps(ops).submit("想法")
    assert all(c[0] != "status" for c in ops.calls)         # 没批准就不推进工作流


def test_missing_run_id_after_advancing_is_an_error_not_a_retry_of_submit():
    ops = FakeOps(run_ids=(None, None, None))
    with pytest.raises(live.ChannelError, match="run_id"):
        steps(ops).submit("想法")
    assert sum(1 for c in ops.calls if c[0] == "start") == 1  # 不重试提交:重试会多扣试验次数


def test_run_id_may_appear_on_a_later_status_poll():
    ops = FakeOps(run_ids=(None, None, "20261201-100000-000002"))
    assert steps(ops).submit("想法") == "20261201-100000-000002"
    assert sum(1 for c in ops.calls if c[0] == "start") == 1


def test_run_id_with_a_bad_shape_is_rejected():
    ops = FakeOps(run_ids=("../etc/passwd", None, None))
    with pytest.raises(live.ChannelError, match="run_id"):
        steps(ops).submit("想法")


def test_the_previous_rounds_run_id_is_not_taken_for_this_rounds_result():
    """上一轮的 run_id 还在会话里 ⇒ 等它等于把**上一次**的评估当成本次结果。"""
    stale = {"candidate": "c1.py", "session_id": "s-old", "idea": "上一轮",
             "eval_run_id": "20261101-000000-000001"}
    ops = FakeOps(run_ids=("20261101-000000-000001", None, None), stale_session=stale)
    with pytest.raises(live.ChannelError, match="上一轮"):
        steps(ops).submit("想法")


def test_wait_polls_until_the_run_is_no_longer_running():
    ops = FakeOps(states=[{"status": "running"}, {"status": "running"}, {"status": "done", "key": "V15", "passed": False}])
    assert steps(ops).wait("20261201-100000-000001") == {"status": "done", "key": "V15", "passed": False}
    assert sum(1 for c in ops.calls if c[0] == "load") == 3


def test_wait_times_out_instead_of_guessing():
    ops = FakeOps(states=[{"status": "running"}] * 1000)
    with pytest.raises(TimeoutError):
        live.LiveSteps(ops, sleep=lambda s: None, clock=iter(range(0, 100_000, 100)).__next__, timeout_seconds=500).wait(
            "20261201-100000-000001")


@pytest.mark.parametrize("status", ["error", "interrupted"])
def test_a_failed_evaluation_is_returned_as_is_so_the_driver_halts_on_it(status):
    ops = FakeOps(states=[{"status": status}])
    out = steps(ops).wait("20261201-100000-000001")
    assert out["status"] == status and "passed" not in out        # 驱动器的结果核对会因缺 passed 而停
