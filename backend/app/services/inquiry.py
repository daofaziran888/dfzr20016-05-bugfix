"""咨询登记领域服务：受理客服咨询，自动触发意图预测，启动全链路处理。

资格与衔接约定：
- 登记后自动预测使用评分开始时的类别可用范围快照，快照随预测/复核记录留痕；
- 停用类别不写入预测分类；范围为空时预测返回转人工条件并自动建复核；
- 每条自动预测/复核都结构化关联回咨询，重开同一请求（携带幂等键或通过
  回查接口）仍衔接原办理，不重复登记、不重新打分。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.services.base import BaseModuleService
from app.services.qualification import QualificationService
from app.store import store

#: 同一个请求重开/重试时用于衔接原办理的幂等键字段（兼容多种命名）。
IDEMPOTENCY_FIELDS = ("请求幂等键", "幂等键", "request_key", "重开编号")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")


def _idempotency_key(values: dict[str, Any]) -> str:
    for field in IDEMPOTENCY_FIELDS:
        value = str(values.get(field) or "").strip()
        if value:
            return value
    return ""


class InquiryService(BaseModuleService):
    MODULE = "inquiry"
    ENTITY = "咨询记录"
    OPERATION_TERM = "登记咨询"
    ACTION_HOLD = None
    LIST_FIELDS = ["用户编号", "咨询内容", "咨询渠道", "登记时间", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["用户编号", "咨询内容", "咨询渠道"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"登记咨询": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """重写 create_entry：支持同请求幂等衔接；登记动作在 edit 内，跨模块预测在上下文外。"""
        request_key = _idempotency_key(values)
        if request_key:
            existing = self._find_by_idempotency_key(request_key)
            if existing is not None:
                # 重开同一个请求：衔接原办理，不新建咨询、不重复触发预测。
                return existing, []

        with store.edit(self.MODULE):
            entry, missing = self._create_entry_core(values)
        if entry and not missing:
            self._auto_predict(entry)
        return entry, missing

    def _find_by_idempotency_key(self, request_key: str) -> dict[str, Any] | None:
        for row in store.rows(self.MODULE):
            for field in ("请求幂等键", "幂等键", "request_key", "重开编号"):
                if str(row.get(field) or "").strip() == request_key:
                    return row
        return None

    def resume_request(
        self,
        *,
        inquiry_id: int | str | None = None,
        number: str | None = None,
        request_key: str | None = None,
        text: str | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any] | None:
        """重开/回查同一个咨询请求，返回原办理链路（只读，不重新打分）。"""
        qual = QualificationService()
        inquiry = qual.find_inquiry(
            inquiry_id=inquiry_id,
            number=number or request_key,
            text=text,
            user_id=user_id,
        )
        if inquiry is None and request_key:
            inquiry = self._find_by_idempotency_key(request_key)
        if inquiry is None:
            return None
        return qual.trace_inquiry(inquiry)

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        return self._create_entry_core(values)

    def _create_entry_core(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [f for f in self.REQUIRED_FIELDS if not str(values.get(f) or "").strip()]
        if missing:
            return None, missing
        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry["登记时间"] = entry.get("登记时间") or _now()
        entry["登记编号"] = entry.get("登记编号") or f"INQU-{entry['id']:04d}"
        request_key = _idempotency_key(values)
        if request_key:
            entry["请求幂等键"] = request_key
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry, []

    def _auto_predict(self, inquiry: dict[str, Any]) -> None:
        """登记咨询后自动进行意图预测。在 edit 上下文外调用，可以安全修改其他模块。"""
        from app.services.intent_predict import IntentPredictService
        text = inquiry.get("咨询内容", "")
        if not text:
            return
        predictor = IntentPredictService()
        result = predictor.predict_intent(text)
        pred_label = result.get("预测分类")
        # 停用/空范围时预测分类为 None：结果留空，绝不把停用主题填入。
        pred_text = str(pred_label) if pred_label is not None else ""
        pred_score = result.get("置信度分数", 0)
        needs_review = result.get("需人工复核", False)
        scope = result.get("资格快照") or QualificationService().current_scope()
        reason = result.get("转人工原因")
        review_hint = result.get("复核提示") or ""
        inquiry_number = inquiry.get("登记编号") or f"INQU-{int(inquiry['id']):04d}"

        # 创建意图预测记录
        with store.edit("intent_predict"):
            pred_rows = store.rows("intent_predict")
            pred_id = max((int(row.get("id", 0)) for row in pred_rows), default=0) + 1
            now = _now()
            note = f"自动触发预测 咨询{inquiry_number}"
            if needs_review:
                note += " | 需人工复核"
            if review_hint:
                note += f" | {review_hint}"
            pred_rows.append({
                "id": pred_id,
                "原始咨询": text,
                "预测分类": pred_text,
                "预测主题": result.get("预测主题") or "",
                "置信度分数": str(pred_score),
                "预测时间": now,
                "登记编号": f"INTE-{pred_id:04d}",
                "负责人": inquiry.get("负责人", ""),
                "生效版本": "v1.0",
                "备注说明": note,
                "转人工原因": reason,
                "复核提示": review_hint,
                "资格快照": scope,
                "可用类别范围": list(scope.get("可用类别", [])) if isinstance(scope, dict) else [],
                "关联咨询id": inquiry["id"],
                "关联咨询编号": inquiry.get("登记编号", ""),
                "status": "草稿",
                "pending": True,
                "abnormal": needs_review,
            })
            pred_number = f"INTE-{pred_id:04d}"

        # 低置信度/空范围自动创建人工复核记录
        if needs_review:
            with store.edit("human_review"):
                review_rows = store.rows("human_review")
                rev_id = max((int(row.get("id", 0)) for row in review_rows), default=0) + 1
                review_rows.append({
                    "id": rev_id,
                    "原预测分类": pred_text,
                    "原主题": result.get("预测主题") or "",
                    "人工判定": "",
                    "修正原因": review_hint or "低置信度自动转复核",
                    "复核触发原因": reason or "LOW_CONFIDENCE",
                    "复核人": "",
                    "登记编号": f"HUMA-{rev_id:04d}",
                    "负责人": inquiry.get("负责人", ""),
                    "生效版本": "v1.0",
                    "备注说明": (
                        f"咨询{inquiry_number} "
                        "预测置信度不足或可用范围受限，需人工复核"
                    ),
                    "资格快照": scope,
                    "关联咨询id": inquiry["id"],
                    "关联咨询编号": inquiry.get("登记编号", ""),
                    "关联预测id": pred_id,
                    "关联预测登记编号": pred_number,
                    "status": "草稿",
                    "pending": True,
                    "abnormal": False,
                })
