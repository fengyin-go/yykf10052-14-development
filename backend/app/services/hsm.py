"""加密机状态领域服务。

除通用的登记/状态确认骨架外，承载退役设备批量清退：
- 多台设备按整组提交一次清退申请，生成唯一清退回执，重复提交只生效一次；
- 逐台处理该设备所挂签名通道：清退前已受理的确认只办原动作，
  未受理的通道确认不得在清退后进入可接单状态；
- 迟到的挂接请求关联实际清退回执，处置结果落到交接待办；
- 清退交接表由签名通道的「通道确认」动作读取，已受理确认可凭原回执查回并结案。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

RETIREMENT_MODULE = "_retirement"
HANDOFF_MODULE = "_handoff"
RECEIPT_MODULE = "_receipt"

RETIRED_STATUS = "已清退"
CHANNEL_STOPPED_STATUS = "已停接"
HANDOFF_PENDING = "暂待核对"
HANDOFF_ORIGINAL = "待结案"
HANDOFF_DONE = "已结案"


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def _next_serial(rows: list[dict[str, Any]], prefix: str) -> int:
    """取 prefix-NNNN 形式回执号的下一个序号；严格匹配前缀，避免 RC-Q2 命中 RC-Q20。"""
    marker = prefix + "-"
    used = [
        int(str(row.get("receipt_no", ""))[len(marker):])
        for row in rows
        if str(row.get("receipt_no", "")).startswith(marker)
        and str(row.get("receipt_no", ""))[len(marker):].isdigit()
    ]
    return max(used, default=0) + 1


class HsmService(BaseModuleService):
    MODULE = "hsm"
    ENTITY = "加密机"
    OPERATION_TERM = "状态确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["设备编号", "运行状态", "密钥槽数", "温度读数", "负责人", "附注"]
    REQUIRED_FIELDS = ["设备编号", "运行状态", "密钥槽数"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回", RETIRED_STATUS]
    ACTION_RULES = {"状态确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    # ---- 批量清退 ------------------------------------------------------

    def submit_retirement(self, device_codes: list[str]) -> tuple[dict[str, Any] | None, str]:
        codes = [str(code or "").strip() for code in device_codes if str(code or "").strip()]
        if not codes:
            return None, "请至少选择一台退役设备"
        codes = list(dict.fromkeys(codes))

        with store.write_many([
            self.MODULE, "channel", RETIREMENT_MODULE, HANDOFF_MODULE, RECEIPT_MODULE
        ]):
            retirement_rows = store.rows(RETIREMENT_MODULE)
            devices = store.rows(self.MODULE)

            # 幂等：同一组设备的清退申请只生效一次，重复提交回原清退回执。
            existing = next(
                (
                    row for row in retirement_rows
                    if list(row.get("device_codes", [])) == codes
                ),
                None,
            )
            if existing is not None:
                return existing, f"清退申请 {existing['receipt_no']} 已生效，重复提交不再处理"

            missing = [code for code in codes
                       if not any(row.get("设备编号") == code for row in devices)]
            if missing:
                return None, f"设备不存在或已归档：{'、'.join(missing)}"

            # 设备级幂等：已清退设备不再二次清退，原清退回执保持不变。
            pending_codes = [
                code for code in codes
                if next(row for row in devices if row.get("设备编号") == code)
                .get("status") != RETIRED_STATUS
            ]
            if not pending_codes:
                return None, "所选设备均已清退，重复申请不再生效"
            skipped = [code for code in codes if code not in pending_codes]

            receipt_rows = store.rows(RECEIPT_MODULE)
            handoff_rows = store.rows(HANDOFF_MODULE)
            channels = store.rows("channel")
            # 清退回执在清退申请表内独立编号，与通道回执（RC- 前缀）互不干扰。
            retire_serial = _next_id(retirement_rows)
            receipt_no = f"RT-{retire_serial:04d}"
            handoff_ids: list[int] = []

            for code in pending_codes:
                device = next(row for row in devices if row.get("设备编号") == code)
                device["status"] = RETIRED_STATUS
                device["pending"] = False
                device["abnormal"] = False
                device["retirement_receipt"] = receipt_no

                # 逐台处理该设备所挂的每一条通道，不属于已选设备的通道不会被停接。
                for channel in channels:
                    if channel.get("挂载设备编号") != code:
                        continue
                    if channel.get("status") == CHANNEL_STOPPED_STATUS:
                        continue
                    channel["status"] = CHANNEL_STOPPED_STATUS
                    channel["pending"] = False
                    channel["abnormal"] = False
                    channel["retirement_receipt"] = receipt_no

                    accepted = next(
                        (
                            r for r in receipt_rows
                            if r.get("channel_code") == channel.get("通道编号")
                            and r.get("action") == "通道确认"
                            and r.get("status") == "已受理"
                            and not r.get("closed")
                        ),
                        None,
                    )
                    if accepted is not None:
                        # 清退前已受理：只办原动作，凭原受理号完成最后一次确认。
                        accepted["retirement_receipt"] = receipt_no
                        channel["original_only"] = True
                        channel["original_receipt"] = accepted["receipt_no"]
                        # 复用清退前已落表的原确认待办：回填清退回执，不重复造单。
                        prior = next(
                            (
                                row for row in handoff_rows
                                if row.get("receipt_no") == accepted["receipt_no"]
                                and row.get("channel_code") == channel["通道编号"]
                            ),
                            None,
                        )
                        if prior is not None:
                            prior["retirement_receipt"] = receipt_no
                            prior["device_code"] = code
                            prior["status"] = HANDOFF_ORIGINAL
                            prior["pending"] = True
                            item = prior
                        else:
                            item = {
                                "id": _next_id(handoff_rows),
                                "pending": True,
                                "retirement_receipt": receipt_no,
                                "receipt_no": accepted["receipt_no"],
                                "device_code": code,
                                "channel_code": channel["通道编号"],
                                "kind": "原确认待办",
                                "status": HANDOFF_ORIGINAL,
                                "action": "通道确认",
                                "detail": "清退前已受理，持原受理号完成最后一次确认后结案",
                            }
                            handoff_rows.append(item)
                        handoff_ids.append(item["id"])
                    else:
                        # 未受理：纳入本次清退，新通道确认不能生效，也不进入可接单状态。
                        channel["original_only"] = False
                        item = {
                            "id": _next_id(handoff_rows),
                            "pending": True,
                            "retirement_receipt": receipt_no,
                            "receipt_no": "",
                            "device_code": code,
                            "channel_code": channel["通道编号"],
                            "kind": "停接通道",
                            "status": HANDOFF_PENDING,
                            "action": "通道确认",
                            "detail": "随设备清退停接，未受理的通道确认不再开放",
                        }
                        handoff_rows.append(item)
                        handoff_ids.append(item["id"])
                        rc_prefix = f"RC-{channel['通道编号']}"
                        blocked_no = f"{rc_prefix}-{_next_serial(receipt_rows, rc_prefix):04d}"
                        receipt_rows.append({
                            "id": _next_id(receipt_rows),
                            "receipt_no": blocked_no,
                            "module": "channel",
                            "entry_id": channel["id"],
                            "channel_code": channel["通道编号"],
                            "device_code": code,
                            "action": "通道确认",
                            "status": "已拦截",
                            "effective": False,
                            "closed": True,
                            "retirement_receipt": receipt_no,
                            "detail": "清退生效后新通道确认纳入本次清退，不予生效",
                            "created_at": _now(),
                        })

            retirement = {
                "id": _next_id(retirement_rows),
                "receipt_no": receipt_no,
                "device_codes": pending_codes,
                "skipped_codes": skipped,
                "status": "已生效",
                "handoff_ids": handoff_ids,
                "created_at": _now(),
            }
            retirement_rows.append(retirement)
            note = f"，已清退设备 {'、'.join(skipped)} 跳过" if skipped else ""
            return retirement, (
                f"清退已按整组提交，回执 {receipt_no}，"
                f"逐台处置 {len(handoff_ids)} 条挂接通道{note}"
            )

    # ---- 迟到挂接 ------------------------------------------------------

    def attach_channel(self, device_code: str, channel_code: str) -> tuple[dict[str, Any] | None, str]:
        device_code = str(device_code or "").strip()
        channel_code = str(channel_code or "").strip()
        if not device_code or not channel_code:
            return None, "设备编号与通道编号均必填"

        with store.write_many([
            self.MODULE, "channel", RETIREMENT_MODULE, HANDOFF_MODULE, RECEIPT_MODULE
        ]):
            device = next(
                (row for row in store.rows(self.MODULE)
                 if row.get("设备编号") == device_code),
                None,
            )
            if device is None:
                return None, f"设备 {device_code} 不存在或已归档"
            channel = next(
                (row for row in store.rows("channel")
                 if row.get("通道编号") == channel_code),
                None,
            )
            if channel is None:
                return None, f"通道 {channel_code} 不存在或已归档"

            receipt_rows = store.rows(RECEIPT_MODULE)
            handoff_rows = store.rows(HANDOFF_MODULE)
            rc_prefix = f"RC-{channel_code}"
            receipt_no = f"{rc_prefix}-{_next_serial(receipt_rows, rc_prefix):04d}"
            retired = device.get("status") == RETIRED_STATUS

            if retired:
                # 设备已清退：挂接关联实际清退回执，落到交接待办，挂接不生效但通道停接留痕。
                retirement_receipt = device.get("retirement_receipt", "")
                channel["挂载设备编号"] = device_code
                channel["status"] = CHANNEL_STOPPED_STATUS
                channel["pending"] = False
                channel["retirement_receipt"] = retirement_receipt
                item = {
                    "id": _next_id(handoff_rows),
                    "pending": True,
                    "retirement_receipt": retirement_receipt,
                    "receipt_no": receipt_no,
                    "device_code": device_code,
                    "channel_code": channel_code,
                    "kind": "迟到挂接",
                    "status": HANDOFF_PENDING,
                    "action": "通道挂接",
                    "detail": "挂接说明迟到，目标设备已清退，关联清退回执待核对",
                }
                handoff_rows.append(item)
                receipt = {
                    "id": _next_id(receipt_rows),
                    "receipt_no": receipt_no,
                    "module": "hsm",
                    "entry_id": device["id"],
                    "channel_code": channel_code,
                    "device_code": device_code,
                    "action": "通道挂接",
                    "status": "已拦截",
                    "effective": False,
                    "closed": True,
                    "retirement_receipt": retirement_receipt,
                    "detail": "迟到挂接关联实际清退回执，未生效",
                    "created_at": _now(),
                }
                receipt_rows.append(receipt)
                return receipt, f"设备 {device_code} 已清退，挂接暂待核对并关联清退回执 {retirement_receipt}"

            # 设备在役：正常挂接。
            channel["挂载设备编号"] = device_code
            receipt = {
                "id": _next_id(receipt_rows),
                "receipt_no": receipt_no,
                "module": "hsm",
                "entry_id": device["id"],
                "channel_code": channel_code,
                "device_code": device_code,
                "action": "通道挂接",
                "status": "已受理",
                "effective": True,
                "closed": True,
                "retirement_receipt": "",
                "detail": "通道挂接已生效",
                "created_at": _now(),
            }
            receipt_rows.append(receipt)
            return receipt, f"通道 {channel_code} 已挂接到设备 {device_code}"

    # ---- 交接/回执查询 --------------------------------------------------

    def list_handoff(self, status: str | None = None) -> list[dict[str, Any]]:
        rows = store.rows(HANDOFF_MODULE)
        if status:
            rows = [row for row in rows if row.get("status") == status]
        return rows

    def list_retirement(self) -> list[dict[str, Any]]:
        return store.rows(RETIREMENT_MODULE)

    def find_receipt(self, receipt_no: str) -> dict[str, Any] | None:
        receipt_no = str(receipt_no or "").strip()
        return next(
            (row for row in store.rows(RECEIPT_MODULE)
             if row.get("receipt_no") == receipt_no),
            None,
        )

    def list_receipts(self, channel_code: str | None = None) -> list[dict[str, Any]]:
        rows = store.rows(RECEIPT_MODULE)
        if channel_code:
            rows = [row for row in rows if row.get("channel_code") == channel_code]
        return rows
