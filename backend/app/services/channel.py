"""签名通道领域服务。

「通道确认」动作会读取加密机清退交接表：
- 通道所挂设备已清退且清退前已有受理（original_only）：只办原动作，
  凭原受理号完成最后一次确认，沿原回执结案，结案后不再受理；
- 通道所挂设备已清退且无清退前受理：新的通道确认/提交确认一律拒绝，
  不进入可接单状态，并留下可沿清退回执查回的拦截回执；
- 设备未清退：走通用状态机，清退前受理过的确认同样沿原回执登记结果。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.hsm import (
    CHANNEL_STOPPED_STATUS,
    HANDOFF_DONE,
    HANDOFF_MODULE,
    RECEIPT_MODULE,
    RETIRED_STATUS,
    _next_id,
    _next_serial,
    _now,
)
from app.store import store


class ChannelService(BaseModuleService):
    MODULE = "channel"
    ENTITY = "通道"
    OPERATION_TERM = "通道确认"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "通道编号", "通道类型", "当前负载", "最大并发", "负责人", "附注", "挂载设备编号"
    ]
    REQUIRED_FIELDS = ["通道编号", "通道类型", "当前负载"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回", CHANNEL_STOPPED_STATUS]
    ACTION_RULES = {"通道确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def run_action(
        self, entry_id: int, action: str, remark: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        # 清退联动需要同时写通道、回执台账与交接表，整体放进一个跨模块事务。
        with store.write_many([self.MODULE, "hsm", RECEIPT_MODULE, HANDOFF_MODULE]):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            if self._device_retired(entry):
                return self._retired_action(entry, action, remark)
            entry, message = self._transition(entry, action)
            if entry is not None and action == "通道确认":
                self._record_confirmation(entry, remark, effective=True, status="已生效")
            return entry, message

    def _device_retired(self, entry: dict[str, Any]) -> bool:
        # 只看挂载设备是否已清退：通道结案后状态会变为「已确认」，不能再用通道状态判断。
        device_code = entry.get("挂载设备编号")
        if not device_code:
            return False
        return any(
            row.get("设备编号") == device_code and row.get("status") == RETIRED_STATUS
            for row in store.rows("hsm")
        )

    def _retired_action(
        self, entry: dict[str, Any], action: str, remark: str | None
    ) -> tuple[dict[str, Any] | None, str]:
        receipts = store.rows(RECEIPT_MODULE)
        handoff = store.rows(HANDOFF_MODULE)
        code = entry.get("通道编号")

        # 已结案的通道不再受理任何动作，原动作也只允许完成一次。
        if entry.get("closed"):
            return None, f"通道 {code} 的清退交接已结案，不再受理动作「{action}」"

        if entry.get("original_only"):
            original_no = entry.get("original_receipt", "")
            supplied = str(remark or "").strip() or original_no
            if action != "通道确认":
                return None, f"通道 {code} 已随设备清退停接，只办原动作「通道确认」"
            if supplied != original_no:
                return None, f"受理号 {supplied or '（空）'} 与原受理号不符，不能办理清退前确认"

            receipt = next(
                (row for row in receipts if row.get("receipt_no") == original_no), None
            )
            if receipt is None:
                return None, f"原受理号 {original_no} 查无回执，无法沿原回执结案"
            if receipt.get("closed"):
                return None, f"原受理号 {original_no} 已结案，最后一次确认已完成"

            # 持原受理号完成最后一次确认：沿原回执登记结果并结案。
            entry["status"] = "已确认"
            entry["pending"] = False
            entry["closed"] = True
            receipt["status"] = "已生效"
            receipt["effective"] = True
            receipt["closed"] = True
            for item in handoff:
                if item.get("receipt_no") == original_no and item.get("pending"):
                    item["status"] = HANDOFF_DONE
                    item["pending"] = False
                    item["detail"] = "持原受理号完成最后一次确认，沿原回执结案"
            return entry, f"通道 {code} 持原受理号 {original_no} 完成最后一次确认并结案"

        # 随设备清退、清退前未受理过的通道：新启用一律拒绝，保留拦截回执。
        if action not in ("通道确认", "提交确认"):
            return None, f"通道 {code} 已随设备清退停接，动作「{action}」不予受理"
        rc_prefix = f"RC-{code}"
        blocked_no = f"{rc_prefix}-{_next_serial(receipts, rc_prefix):04d}"
        receipts.append({
            "id": _next_id(receipts),
            "receipt_no": blocked_no,
            "module": self.MODULE,
            "entry_id": entry["id"],
            "channel_code": code,
            "device_code": entry.get("挂载设备编号", ""),
            "action": action,
            "status": "已拦截",
            "effective": False,
            "closed": True,
            "retirement_receipt": entry.get("retirement_receipt", ""),
            "detail": "纳入本次清退的通道，新通道确认不能生效、不进入可接单状态",
            "created_at": _now(),
        })
        return None, f"通道 {code} 已随设备清退，{action}被拒绝（回执 {blocked_no} 可查）"

    def _record_confirmation(
        self, entry: dict[str, Any], remark: str | None, *, effective: bool, status: str
    ) -> None:
        receipts = store.rows(RECEIPT_MODULE)
        code = entry.get("通道编号")
        original_no = str(remark or "").strip()
        if original_no:
            receipt = next(
                (row for row in receipts if row.get("receipt_no") == original_no), None
            )
            if receipt is not None:
                receipt["status"] = status
                receipt["effective"] = effective
                return
        rc_prefix = f"RC-{code}"
        receipt_no = f"{rc_prefix}-{_next_serial(receipts, rc_prefix):04d}"
        receipts.append({
            "id": _next_id(receipts),
            "receipt_no": receipt_no,
            "module": self.MODULE,
            "entry_id": entry["id"],
            "channel_code": code,
            "device_code": entry.get("挂载设备编号", ""),
            "action": "通道确认",
            "status": status,
            "effective": effective,
            "closed": True,
            "retirement_receipt": entry.get("retirement_receipt", ""),
            "detail": "在役设备通道确认已生效",
            "created_at": _now(),
        })
