"""意图分类领域服务：管理客服意图类别，关联关键词集，用作 TF-IDF 分类的标签类别。

类别停用（``停用类别``）会生成「类别停用回执」，回执记录停用时间、操作人、
停用后生效范围快照与受影响证据批次；预测资格统一由
``app.services.qualification.QualificationService`` 判定。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.qualification import QualificationService, STOP_ACTION
from app.store import store


class CategoryService(BaseModuleService):
    MODULE = "category"
    ENTITY = "意图类别"
    OPERATION_TERM = "启用类别"
    ACTION_HOLD = None
    LIST_FIELDS = ["类别名称", "关键词集", "优先级", "启用状态", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["类别名称", "关键词集", "优先级"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "启用类别": "已确认",
        STOP_ACTION: "已确认",
        "提交确认": "待确认",
        "撤回记录": "已撤回",
    }
    NEGATIVE_ACTIONS = ["撤回记录", STOP_ACTION]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [f for f in self.REQUIRED_FIELDS if not str(values.get(f) or "").strip()]
        if missing:
            return None, missing
        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry["启用状态"] = entry.get("启用状态", "未启用")
        entry["优先级"] = entry.get("优先级", "0")
        entry["登记编号"] = entry.get("登记编号") or f"CATE-{entry['id']:04d}"
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry, []

    def _run_action(
        self, entry_id: int, action: str, remark: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不在可执行范围内"

        if action == "启用类别":
            entry["启用状态"] = "已启用"
            entry["status"] = "已确认"
            entry["pending"] = False
            entry["abnormal"] = False
            return entry, f"{self.ENTITY}「{entry.get('类别名称')}」已启用"

        if action == STOP_ACTION:
            entry["status"] = "已确认"
            entry["pending"] = False
            entry["abnormal"] = True
            return self._deactivate(entry, remark=remark)

        if action == "撤回记录":
            # 类别撤回与停用等价：同样收缩资格并出具回执，避免两条停用路径不一致。
            entry["status"] = "已撤回"
            entry["pending"] = False
            entry["abnormal"] = True
            if str(entry.get("启用状态", "")) != "已停用":
                self._apply_deactivation(entry, remark=remark or "类别记录撤回，确认不再使用")
            return entry, f"{self.ENTITY}「{entry.get('类别名称')}」已撤回并停用，停用回执可核对生效范围"

        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"

    def _deactivate(
        self, entry: dict[str, Any], *, remark: str | None = None
    ) -> tuple[dict[str, Any], str]:
        """执行类别停用并生成回执；重复停用沿用原回执，保证回执可核对。"""
        qual = QualificationService()
        existing = qual.latest_receipt(entry)
        if str(entry.get("启用状态", "")).strip() == "已停用" and existing is not None:
            return entry, (
                f"类别「{entry.get('类别名称')}」已停用，沿用类别停用回执 "
                f"{existing.get('回执编号')} 核对生效范围"
            )
        receipt = self._apply_deactivation(
            entry,
            remark=remark or "管理员确认该类别不再使用",
            operator=entry.get("负责人") or "管理员",
        )
        scope_count = len((receipt.get("生效范围快照") or {}).get("可用类别", []))
        return entry, (
            f"类别「{entry.get('类别名称')}」已停用，已生成类别停用回执 "
            f"{receipt.get('回执编号')}；停用后生效范围含 {scope_count} 个可用类别，"
            "新咨询不再以该类别自动归类"
        )

    def _apply_deactivation(
        self,
        entry: dict[str, Any],
        *,
        remark: str | None = None,
        operator: str | None = None,
    ) -> dict[str, Any]:
        """改写类别资格字段并把回执挂到类别记录上（调用方须在 edit 上下文内）。"""
        qual = QualificationService()
        receipt = qual.build_receipt(entry, reason=remark, operator=operator)
        receipts = entry.get("停用回执")
        if isinstance(receipts, list):
            receipts.append(receipt)
        elif isinstance(receipts, dict):
            receipts = [receipts, receipt]
        else:
            receipts = [receipt]
        entry["停用回执"] = receipts
        entry["当前停用回执编号"] = receipt["回执编号"]
        # 平铺字段，方便列表/导出与外部核对直接读取。
        entry["回执编号"] = receipt["回执编号"]
        entry["停用回执编号"] = receipt["回执编号"]
        entry["停用时间"] = receipt["停用时间"]
        entry["停用原因"] = receipt["停用原因"]
        entry["停用操作人"] = receipt["操作人"]
        entry["启用状态"] = "已停用"
        return receipt

    def get_enabled_categories(self) -> list[dict[str, Any]]:
        """获取所有当前具备预测资格的类别，供 TF-IDF 分类使用。"""
        return QualificationService().usable_category_rows()

    def get_deactivation_receipt(self, entry_id: int) -> dict[str, Any] | None:
        """读取某类别最新的停用回执及当前生效范围。"""
        category = store.find(self.MODULE, entry_id)
        if category is None:
            return None
        qual = QualificationService()
        receipt = qual.latest_receipt(category)
        if receipt is None:
            return None
        return {
            "category": {
                "id": category.get("id"),
                "登记编号": category.get("登记编号", ""),
                "类别名称": category.get("类别名称", ""),
                "启用状态": category.get("启用状态", ""),
                "status": category.get("status", ""),
            },
            "receipt": receipt,
            "scope": qual.current_scope(),
        }
