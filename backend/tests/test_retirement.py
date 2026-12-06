# 加密机批量清退与签名通道联动测试
import pytest

from app.services import service_for
from app.services.hsm import RETIRED_STATUS
from app.store import store


@pytest.fixture(autouse=True)
def fresh_seed():
    store.reset_to_seed()
    yield
    store.reset_to_seed()


@pytest.fixture()
def services():
    return service_for("hsm"), service_for("channel")


def channel_row(channel_svc, code):
    return next(r for r in channel_svc.list_entries(size=50)[0] if r["通道编号"] == code)


def device_row(hsm_svc, code):
    return next(r for r in hsm_svc.list_entries(size=50)[0] if r["设备编号"] == code)


class TestScenarioSeed:
    def test_q1_original_only_q5_normal(self, services):
        _hsm, channel = services
        q1 = channel_row(channel, "Q1")
        q5 = channel_row(channel, "Q5")
        assert q1["original_only"] is True
        assert q1["original_receipt"] == "RC-Q1-0001"
        assert q5["original_only"] is False
        # 查询时只有 Q1 标记为只办原动作
        flags = {
            r["通道编号"]: r["original_only"]
            for r in channel.list_entries(size=50)[0]
            if r.get("original_only")
        }
        assert flags == {"Q1": True}

    def test_q1_accepted_receipt_exists_before_retirement(self, services):
        hsm, _channel = services
        rc = hsm.find_receipt("RC-Q1-0001")
        assert rc is not None and rc["status"] == "已受理" and rc["closed"] is False
        handoff = hsm.list_handoff()
        assert any(h["channel_code"] == "Q1" and h["receipt_no"] == "RC-Q1-0001"
                   for h in handoff)


class TestBatchRetirement:
    def test_group_submission_retire_and_stop_per_device(self, services):
        hsm, channel = services
        ret, message = hsm.submit_retirement(["M1", "M2"])
        assert ret is not None
        assert ret["device_codes"] == ["M1", "M2"]
        assert message.startswith("清退已按整组提交")
        assert device_row(hsm, "M1")["status"] == RETIRED_STATUS
        assert device_row(hsm, "M2")["status"] == RETIRED_STATUS
        # 逐台处理所挂通道
        assert channel_row(channel, "Q1")["status"] == "已停接"
        assert channel_row(channel, "Q2")["status"] == "已停接"

    def test_channels_outside_selection_not_stopped(self, services):
        hsm, channel = services
        hsm.submit_retirement(["M1", "M2"])
        # M3/Q5 不在已选设备，不能被停接
        assert device_row(hsm, "M3")["status"] != RETIRED_STATUS
        assert channel_row(channel, "Q5")["status"] != "已停接"
        # Q3 清退时尚未挂接，也不能被连带停接
        assert channel_row(channel, "Q3")["status"] == "草稿"

    def test_empty_selection_rejected(self, services):
        hsm, _channel = services
        ret, message = hsm.submit_retirement([])
        assert ret is None and "至少选择" in message

    def test_unknown_device_rejected(self, services):
        hsm, _channel = services
        ret, message = hsm.submit_retirement(["M1", "NOPE"])
        assert ret is None and "NOPE" in message


class TestIdempotency:
    def test_duplicate_submission_only_effective_once(self, services):
        hsm, _channel = services
        first, _ = hsm.submit_retirement(["M1", "M2"])
        second, message = hsm.submit_retirement(["M1", "M2"])
        assert second["receipt_no"] == first["receipt_no"]
        assert "已生效" in message
        assert len(hsm.list_retirement()) == 1

    def test_retired_device_keeps_first_receipt(self, services):
        hsm, _channel = services
        first, _ = hsm.submit_retirement(["M1", "M2"])
        ret, _msg = hsm.submit_retirement(["M2"])
        assert ret is None
        assert device_row(hsm, "M2")["retirement_receipt"] == first["receipt_no"]

    def test_mixed_group_skips_retired_without_overwrite(self, services):
        hsm, channel = services
        first, _ = hsm.submit_retirement(["M1", "M2"])
        second, message = hsm.submit_retirement(["M2", "M3"])
        assert second["device_codes"] == ["M3"]
        assert second["skipped_codes"] == ["M2"]
        assert device_row(hsm, "M2")["retirement_receipt"] == first["receipt_no"]
        assert "跳过" in message
        # M3 所属 Q5 此时才停接
        assert channel_row(channel, "Q5")["retirement_receipt"] == second["receipt_no"]

    def test_retirement_receipt_series_independent_from_channel_receipts(self, services):
        """清退回执（RT-）独立编号，不被通道回执（RC-）串号。"""
        hsm, _channel = services
        first, _ = hsm.submit_retirement(["M1", "M2"])
        assert first["receipt_no"] == "RT-0001"
        second, _ = hsm.submit_retirement(["M2", "M3"])
        assert second["receipt_no"] == "RT-0002"
        numbers = [row["receipt_no"] for row in hsm.list_retirement()]
        assert numbers == ["RT-0001", "RT-0002"]


class TestChannelConfirmationGuards:
    def test_q2_new_confirmation_rejected_and_never_orderable(self, services):
        hsm, channel = services
        hsm.submit_retirement(["M1", "M2"])
        q2 = channel_row(channel, "Q2")
        for action in ("通道确认", "提交确认"):
            result, message = channel.run_action(q2["id"], action)
            assert result is None and "拒绝" in message
            # 未受理的通道确认不得在清退后进入可接单状态
            assert channel.get_entry(q2["id"])["status"] == "已停接"
            assert channel.get_entry(q2["id"])["pending"] is False
        receipts = hsm.list_receipts(channel_code="Q2")
        assert receipts and all(r["effective"] is False and r["status"] == "已拦截"
                                for r in receipts)

    def test_q1_completes_last_confirmation_with_original_receipt(self, services):
        hsm, channel = services
        hsm.submit_retirement(["M1", "M2"])
        q1 = channel_row(channel, "Q1")
        # 错误受理号拒绝
        bad, _ = channel.run_action(q1["id"], "通道确认", remark="WRONG")
        assert bad is None
        # 只办原动作：其他动作拒绝
        other, _ = channel.run_action(q1["id"], "撤回记录")
        assert other is None
        # 持原受理号完成最后一次确认
        done, message = channel.run_action(q1["id"], "通道确认", remark="RC-Q1-0001")
        assert done is not None and done["status"] == "已确认" and done["closed"] is True
        assert "RC-Q1-0001" in message
        # 沿原回执查回，已生效并结案
        rc = hsm.find_receipt("RC-Q1-0001")
        assert rc["effective"] is True and rc["closed"] is True
        handoff = next(h for h in hsm.list_handoff()
                       if h["receipt_no"] == "RC-Q1-0001")
        assert handoff["status"] == "已结案" and handoff["pending"] is False
        # 结案后不再受理
        again, _ = channel.run_action(q1["id"], "通道确认", remark="RC-Q1-0001")
        assert again is None

    def test_q1_result_replayable_after_duplicate_retirement(self, services):
        """重复执行同一清退申请后，再用 Q1 原受理号结案，结果可回查且只清退一次。"""
        hsm, channel = services
        first, _ = hsm.submit_retirement(["M1", "M2"])
        hsm.submit_retirement(["M1", "M2"])
        q1 = channel_row(channel, "Q1")
        done, _ = channel.run_action(q1["id"], "通道确认", remark="RC-Q1-0001")
        assert done is not None
        assert len(hsm.list_retirement()) == 1
        rc = hsm.find_receipt("RC-Q1-0001")
        assert rc["retirement_receipt"] == first["receipt_no"]
        assert rc["closed"] is True and rc["effective"] is True


class TestLateAttach:
    def test_late_attach_links_actual_retirement_receipt(self, services):
        hsm, channel = services
        ret, _ = hsm.submit_retirement(["M1", "M2"])
        receipt, message = hsm.attach_channel("M2", "Q3")
        assert receipt is not None and receipt["effective"] is False
        assert receipt["retirement_receipt"] == ret["receipt_no"]
        assert "暂待核对" in message
        # 交接待办与回执台账两处都能查到结果
        handoff = next(h for h in hsm.list_handoff(status="暂待核对")
                       if h["channel_code"] == "Q3" and h["kind"] == "迟到挂接")
        assert handoff["retirement_receipt"] == ret["receipt_no"]
        assert hsm.find_receipt(receipt["receipt_no"])["retirement_receipt"] == ret["receipt_no"]
        # 通道被标记停接并挂清退回执，但挂接不生效
        q3 = channel_row(channel, "Q3")
        assert q3["status"] == "已停接" and q3["retirement_receipt"] == ret["receipt_no"]

    def test_attach_to_active_device_still_effective(self, services):
        hsm, channel = services
        hsm.submit_retirement(["M1", "M2"])
        # M3 在役，挂接正常生效
        receipt, _ = hsm.attach_channel("M3", "Q3")
        assert receipt["effective"] is True and receipt["status"] == "已受理"
        q3 = channel_row(channel, "Q3")
        assert q3["挂载设备编号"] == "M3" and q3["status"] == "草稿"


class TestHandoffAndReceipts:
    def test_handoff_falls_to_pending_queue(self, services):
        hsm, _channel = services
        hsm.submit_retirement(["M1", "M2"])
        items = hsm.list_handoff()
        # Q1 原确认待办 + Q2 停接通道
        by_channel = {}
        for item in items:
            by_channel.setdefault(item["channel_code"], []).append(item)
        assert by_channel["Q1"][0]["kind"] == "原确认待办"
        assert by_channel["Q2"][0]["kind"] == "停接通道"
        assert all(item["retirement_receipt"] for item in items)

    def test_q1_handoff_not_duplicated(self, services):
        """Q1 清退前已落交接待办，清退时复用原单，不重复造单。"""
        hsm, _channel = services
        before = [h for h in hsm.list_handoff() if h["channel_code"] == "Q1"]
        assert len(before) == 1
        hsm.submit_retirement(["M1", "M2"])
        after = [h for h in hsm.list_handoff() if h["channel_code"] == "Q1"]
        assert len(after) == 1
        assert after[0]["id"] == before[0]["id"]
        assert after[0]["status"] == "待结案"
        assert after[0]["retirement_receipt"] == "RT-0001"

    def test_receipt_query_by_channel_and_number(self, services):
        hsm, channel = services
        hsm.submit_retirement(["M1", "M2"])
        q2 = channel_row(channel, "Q2")
        channel.run_action(q2["id"], "通道确认")
        receipts = hsm.list_receipts(channel_code="Q2")
        assert receipts
        for receipt in receipts:
            fetched = hsm.find_receipt(receipt["receipt_no"])
            assert fetched["receipt_no"] == receipt["receipt_no"]
        assert hsm.find_receipt("NOT-EXIST") is None

    def test_accepted_confirmation_traceable_to_retirement(self, services):
        hsm, channel = services
        ret, _ = hsm.submit_retirement(["M1", "M2"])
        rc_before = hsm.find_receipt("RC-Q1-0001")
        assert rc_before["retirement_receipt"] == ret["receipt_no"]
        q1 = channel_row(channel, "Q1")
        channel.run_action(q1["id"], "通道确认", remark="RC-Q1-0001")
        rc_after = hsm.find_receipt("RC-Q1-0001")
        # 已经受理的确认沿原回执查回、结案，并能关联到清退回执
        assert rc_after["closed"] is True
        assert rc_after["retirement_receipt"] == ret["receipt_no"]
