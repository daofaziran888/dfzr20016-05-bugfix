"""类别停用回执与资格回查接口。

* ``/api/category/deactivation-receipts``、``/api/category/{id}/deactivation-receipt``
  供管理员凭类别停用回执核对生效范围；
* ``/api/feature/category-scope``、``/api/feature/deactivation-receipt``
  提供当前可用范围与按类别/回执号查询；
* ``/api/feature/review-trace``、``/api/feature/inquiry-trace``、
  ``/api/feature/inquiry-resume`` 供客服打开人工复核时核对判断资格、
  是否已进入人工，以及重开同一请求时衔接原办理。

这些路由必须在通用资源路由 ``/api/{module}/{entry_id}`` 之前注册，
静态路径才不会被整型条目路由抢先匹配。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.services.category import CategoryService
from app.services.qualification import QualificationService
from app.store import store

receipt_router = APIRouter(prefix="/api/category", tags=["类别停用回执"])
trace_router = APIRouter(prefix="/api/feature", tags=["资格与办理回查"])


@receipt_router.get("/deactivation-receipts")
def list_deactivation_receipts() -> dict[str, Any]:
    """全部类别停用回执 + 当前生效范围。"""
    qual = QualificationService()
    receipts = qual.all_receipts()
    return {
        "total": len(receipts),
        "items": receipts,
        "available_scope": qual.current_scope(),
    }


@receipt_router.get("/{entry_id}/deactivation-receipt")
def get_category_deactivation_receipt(entry_id: int) -> dict[str, Any]:
    """按类别记录 id 读取最新停用回执（含停用后生效范围快照与证据批次）。"""
    receipt_payload = CategoryService().get_deactivation_receipt(entry_id)
    if receipt_payload is None:
        category = store.find("category", entry_id)
        if category is None:
            raise HTTPException(status_code=404, detail=f"意图类别 {entry_id} 不存在")
        raise HTTPException(
            status_code=404,
            detail=f"类别「{category.get('类别名称', entry_id)}」尚未停用，无类别停用回执",
        )
    return receipt_payload


@receipt_router.get("/{entry_id}/receipt")
def get_category_receipt_alias(entry_id: int) -> dict[str, Any]:
    """停用回执的短路径别名。"""
    return get_category_deactivation_receipt(entry_id)


@trace_router.get("/category-scope")
def get_category_scope() -> dict[str, Any]:
    """当前可用于新咨询自动归类的类别范围与全部停用回执。"""
    qual = QualificationService()
    return {"scope": qual.current_scope(), "receipts": qual.all_receipts()}


@trace_router.get("/deactivation-receipt")
def get_deactivation_receipt(
    category_id: int | None = None,
    category: str | None = None,
    receipt_no: str | None = None,
) -> dict[str, Any]:
    """按类别 id、类别名称或回执编号查询类别停用回执。"""
    receipt = QualificationService().get_receipt(
        category_id=category_id, category=category, receipt_no=receipt_no
    )
    if receipt is None:
        raise HTTPException(status_code=404, detail="未找到对应的类别停用回执")
    return {"receipt": receipt, "scope": QualificationService().current_scope()}


@trace_router.get("/review-trace")
def get_review_trace(
    review_id: int | None = None,
    登记编号: str | None = None,
) -> dict[str, Any]:
    """人工复核详情的资格核验视图：当时主题资格、停用回执、证据批次与链路。"""
    review: dict[str, Any] | None = None
    if review_id is not None:
        review = store.find("human_review", review_id)
    elif 登记编号:
        wanted = str(登记编号).strip()
        review = next(
            (row for row in store.rows("human_review") if row.get("登记编号") == wanted),
            None,
        )
    if review is None:
        raise HTTPException(status_code=404, detail="人工复核记录不存在")
    return QualificationService().trace_review(review)


@trace_router.get("/inquiry-trace")
def get_inquiry_trace(
    inquiry_id: int | None = None,
    登记编号: str | None = None,
    text: str | None = None,
    用户编号: str | None = None,
    请求幂等键: str | None = None,
) -> dict[str, Any]:
    """咨询办理链路回查：咨询、各次预测的资格核验、关联复核与停用回执。"""
    qual = QualificationService()
    inquiry = qual.find_inquiry(
        inquiry_id=inquiry_id,
        number=登记编号 or 请求幂等键,
        text=text,
        user_id=用户编号,
    )
    if inquiry is None and 请求幂等键:
        inquiry = next(
            (
                row
                for row in store.rows("inquiry")
                if str(row.get("请求幂等键") or "") == str(请求幂等键)
            ),
            None,
        )
    if inquiry is None:
        raise HTTPException(status_code=404, detail="未找到对应的咨询请求")
    return qual.trace_inquiry(inquiry)


class ResumeRequest(BaseModel):
    inquiry_id: int | None = None
    登记编号: str | None = None
    请求幂等键: str | None = None
    咨询内容: str | None = None
    用户编号: str | None = None


@trace_router.post("/inquiry-resume")
def resume_inquiry(body: ResumeRequest) -> dict[str, Any]:
    """重开同一个咨询请求：返回原办理链路并衔接，不新建记录、不重新打分。"""
    from app.services.inquiry import InquiryService

    trace = InquiryService().resume_request(
        inquiry_id=body.inquiry_id,
        number=body.登记编号,
        request_key=body.请求幂等键,
        text=body.咨询内容,
        user_id=body.用户编号,
    )
    if trace is None:
        raise HTTPException(
            status_code=404,
            detail="未找到原咨询请求，无法衔接原办理；请先登记咨询",
        )
    return {
        "ok": True,
        "message": f"已衔接原咨询 {trace['inquiry'].get('登记编号', '')} 的办理记录，未重新打分",
        **trace,
    }
