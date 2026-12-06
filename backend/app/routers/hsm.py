"""加密机清退专项接口。

放在通用资源路由之前注册，避免 /api/hsm/... 被动态模块路由抢先匹配。
清退按整组提交、挂接与交接/回执查询都在这里，状态流转仍只落在领域服务。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.services import service_for
from app.services.hsm import HsmService

router = APIRouter(prefix="/api/hsm", tags=["加密机清退"])


class RetirementPayload(BaseModel):
    device_codes: list[str] = Field(default_factory=list)


class AttachPayload(BaseModel):
    device_code: str
    channel_code: str


def hsm_service() -> HsmService:
    service = service_for("hsm")
    assert isinstance(service, HsmService)
    return service


def result(ok: bool, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": ok, "message": message, **extra}


@router.post("/retirement")
def submit_retirement(payload: RetirementPayload) -> dict[str, Any]:
    """多选设备按整组提交清退，重复提交同一申请只生效一次。"""
    entry, message = hsm_service().submit_retirement(payload.device_codes)
    return result(entry is not None, message, entry=entry)


@router.get("/retirement")
def list_retirement() -> dict[str, Any]:
    items = hsm_service().list_retirement()
    return result(True, f"共 {len(items)} 份清退申请", items=items)


@router.post("/channels/attach")
def attach_channel(payload: AttachPayload) -> dict[str, Any]:
    """迟到的挂接请求：设备已清退则关联实际清退回执并落到交接待办。"""
    entry, message = hsm_service().attach_channel(
        payload.device_code, payload.channel_code
    )
    return result(entry is not None, message, entry=entry)


@router.get("/handoff")
def list_handoff(status: str | None = None) -> dict[str, Any]:
    items = hsm_service().list_handoff(status=status)
    return result(True, f"共 {len(items)} 条交接待办", items=items)


@router.get("/receipts")
def list_receipts(channel_code: str | None = None) -> dict[str, Any]:
    items = hsm_service().list_receipts(channel_code=channel_code)
    return result(True, f"共 {len(items)} 笔回执", items=items)


@router.get("/receipts/{receipt_no}")
def get_receipt(receipt_no: str) -> dict[str, Any]:
    """已受理的通道确认沿原回执查回，含是否生效与结案状态。"""
    receipt = hsm_service().find_receipt(receipt_no)
    if receipt is None:
        return result(False, f"回执 {receipt_no} 不存在", entry=None)
    return result(True, "回执已查回", entry=receipt)
