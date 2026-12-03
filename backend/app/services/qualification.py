"""类别资格与类别停用回执：全链路唯一的类别资格判定来源。

业务背景
--------
类别停用页面确认某类别（如「账户安全」）不再使用后，咨询登记入口仍可能从
已确认的标注/复核回流样本中拿到停用主题。两处对不上的根因是同一份
类别资格在“标注回流进训练语料”时漏查。

本模块把资格规则集中到一处：

* 新咨询自动归类只使用「当前可用范围」——``status=已确认`` 且
  ``启用状态=已启用`` 的类别；停用类别的关键词、已确认标注、复核回流
  样本一律不得参与新归类。
* 停用动作生成不可变的「类别停用回执」，回执带停用后的生效范围快照和
  受影响证据批次，管理员凭回执核对生效范围。
* 停用只写类别台账与回执，绝不重算已存在的预测/复核记录；历史预测与
  人工改判保留当时主题，回查时按记录形成时间与回执停用时间比对资格，
  停用前的批次仍可作为当时证据。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.store import store

#: 类别停用动作名（类别模块的专用动作）。
STOP_ACTION = "停用类别"

#: 转人工原因码：可用类别范围为空。
REASON_SCOPE_EMPTY = "AVAILABLE_SCOPE_EMPTY"
#: 转人工原因码：可用类别下没有任何关键词/标注/复核样本。
REASON_NO_EVIDENCE = "NO_QUALIFIED_EVIDENCE"
#: 转人工原因码：置信度或类别间隔不足。
REASON_LOW_CONFIDENCE = "LOW_CONFIDENCE"
#: 转人工原因码：文本过短。
REASON_TEXT_TOO_SHORT = "TEXT_TOO_SHORT"

_THEME_SUFFIX = "(低置信度)"
#: 预测结果对低置信度主题追加的展示后缀（intent_predict 使用）。
LOW_CONFIDENCE_SUFFIX = _THEME_SUFFIX


def now_stamp() -> str:
    """当前时间戳（与其他服务一致使用本地容器时间的 ``YYYY-MM-DD HH:MM:SS``）。"""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def parse_stamp(value: Any) -> datetime | None:
    """宽松解析记录里的时间/日期字符串，失败返回 None。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def normalize_theme(value: Any) -> str:
    """归一化主题名：去掉预测时追加的低置信度后缀与空白。"""
    if value is None:
        return ""
    text = str(value).strip()
    if text.endswith(_THEME_SUFFIX):
        text = text[: -len(_THEME_SUFFIX)].strip()
    return text


class QualificationService:
    """类别可用范围、停用回执与历史资格回查。"""

    # ---- 类别台账与可用范围 -------------------------------------------------

    def category_rows(self) -> list[dict[str, Any]]:
        return list(store.rows("category"))

    def find_category(
        self,
        *,
        category_id: int | str | None = None,
        name: str | None = None,
    ) -> dict[str, Any] | None:
        rows = self.category_rows()
        if category_id is not None and str(category_id).strip():
            try:
                target = int(category_id)
            except (ValueError, TypeError):
                target = None
            if target is not None:
                for row in rows:
                    if int(row.get("id", -1)) == target:
                        return row
        if name is not None and str(name).strip():
            wanted = str(name).strip()
            for row in rows:
                if str(row.get("类别名称", "")).strip() == wanted:
                    return row
            folded = wanted.casefold()
            for row in rows:
                if str(row.get("类别名称", "")).strip().casefold() == folded:
                    return row
        return None

    @staticmethod
    def is_usable(row: dict[str, Any]) -> bool:
        """该类别当前是否具备新咨询自动归类资格。"""
        return (
            row.get("status") == "已确认"
            and str(row.get("启用状态", "")).strip() == "已启用"
        )

    def usable_category_rows(
        self, *, exclude_id: int | str | None = None
    ) -> list[dict[str, Any]]:
        rows = [row for row in self.category_rows() if self.is_usable(row)]
        if exclude_id is not None:
            try:
                excluded = int(exclude_id)
            except (ValueError, TypeError):
                excluded = None
            if excluded is not None:
                rows = [row for row in rows if int(row.get("id", -1)) != excluded]
        return sorted(
            rows,
            key=lambda row: (-int(str(row.get("优先级") or 0) or 0), int(row.get("id", 0))),
        )

    def available_names(self, *, exclude_id: int | str | None = None) -> list[str]:
        return [
            str(row.get("类别名称", "")).strip()
            for row in self.usable_category_rows(exclude_id=exclude_id)
            if str(row.get("类别名称", "")).strip()
        ]

    def current_scope(self) -> dict[str, Any]:
        """评分开始时捕获的可用范围快照（在一次预测内保持不变）。"""
        rows = self.usable_category_rows()
        return {
            "范围版本": f"SCOPE-{datetime.now().strftime('%Y%m%d%H%M%S')}-{len(rows):02d}",
            "生成时间": now_stamp(),
            "可用类别": [str(row.get("类别名称", "")).strip() for row in rows],
            "可用类别明细": [
                {
                    "id": row.get("id"),
                    "登记编号": row.get("登记编号", ""),
                    "类别名称": row.get("类别名称", ""),
                    "优先级": row.get("优先级", "0"),
                }
                for row in rows
            ],
            "可用数量": len(rows),
            "资格规则": (
                "仅 status=已确认 且 启用状态=已启用 的类别可参与新咨询自动归类；"
                "停用类别的关键词、已确认标注与复核回流样本一律排除"
            ),
        }

    # ---- 类别停用回执 -------------------------------------------------------

    @staticmethod
    def receipts_of(category: dict[str, Any]) -> list[dict[str, Any]]:
        """读取挂在类别记录上的全部停用回执（兼容列表/单对象/平铺字段）。"""
        raw = category.get("停用回执")
        if isinstance(raw, list):
            receipts = [item for item in raw if isinstance(item, dict)]
        elif isinstance(raw, dict):
            receipts = [raw]
        else:
            receipts = []
        if not receipts and category.get("停用回执编号"):
            receipts.append(
                {
                    "回执编号": category.get("停用回执编号"),
                    "类别id": category.get("id"),
                    "类别登记编号": category.get("登记编号", ""),
                    "类别名称": category.get("类别名称", ""),
                    "停用时间": category.get("停用时间", ""),
                    "停用原因": category.get("停用原因", ""),
                    "操作人": category.get("停用操作人", "管理员"),
                }
            )
        return receipts

    def latest_receipt(self, category: dict[str, Any]) -> dict[str, Any] | None:
        receipts = self.receipts_of(category)
        return receipts[-1] if receipts else None

    def all_receipts(self) -> list[dict[str, Any]]:
        receipts: list[dict[str, Any]] = []
        for category in self.category_rows():
            for receipt in self.receipts_of(category):
                item = dict(receipt)
                item.setdefault("类别id", category.get("id"))
                item.setdefault("类别登记编号", category.get("登记编号", ""))
                item.setdefault("类别名称", category.get("类别名称", ""))
                receipts.append(item)
        receipts.sort(key=lambda item: str(item.get("停用时间", "")))
        return receipts

    def get_receipt(
        self,
        *,
        category_id: int | str | None = None,
        category: str | None = None,
        receipt_no: str | None = None,
    ) -> dict[str, Any] | None:
        if receipt_no and str(receipt_no).strip():
            wanted = str(receipt_no).strip()
            for receipt in self.all_receipts():
                if str(receipt.get("回执编号", "")) == wanted:
                    return receipt
        cat = self.find_category(category_id=category_id, name=category)
        if cat is None:
            return None
        return self.latest_receipt(cat)

    def next_receipt_no(self) -> str:
        return f"CATE-STOP-{len(self.all_receipts()) + 1:04d}"

    def evidence_batches(
        self, category_name: str, stop_time: str | None = None
    ) -> list[dict[str, Any]]:
        """汇总引用该类别的关键词/标注/复核证据批次，并标注是否停用前批次。"""
        wanted = normalize_theme(category_name)
        stop_dt = parse_stamp(stop_time) if stop_time else None
        groups: dict[tuple[str, str, str], dict[str, Any]] = {}

        def add(
            source_type: str,
            row: dict[str, Any],
            batch_date: Any,
            batch_id: Any,
            text: Any = "",
        ) -> None:
            date_text = str(batch_date or "").strip()
            version = str(row.get("生效版本", "") or "")
            key = (source_type, date_text, version)
            group = groups.setdefault(
                key,
                {
                    "证据类型": source_type,
                    "批次日期": date_text,
                    "生效版本": version,
                    "批次标识": str(batch_id or f"{source_type}-{date_text or 'unknown'}"),
                    "记录编号": [],
                    "条数": 0,
                    "状态": set(),
                    "文本示例": [],
                    "停用前批次": None,
                },
            )
            group["条数"] += 1
            number = row.get("登记编号")
            if number:
                group["记录编号"].append(str(number))
            if row.get("status"):
                group["状态"].add(str(row.get("status")))
            if text and len(group["文本示例"]) < 3:
                group["文本示例"].append(str(text)[:60])
            record_dt = parse_stamp(batch_date) or parse_stamp(
                row.get("标注日期") or row.get("添加日期") or row.get("预测时间")
            )
            if stop_dt and record_dt:
                group["停用前批次"] = record_dt <= stop_dt

        for row in store.rows("label_tool"):
            if normalize_theme(row.get("标注类别")) == wanted:
                add(
                    "标注数据",
                    row,
                    row.get("标注日期"),
                    row.get("登记编号"),
                    row.get("原始文本"),
                )
        for row in store.rows("keyword_lib"):
            if str(row.get("所属类别", "")).strip() == wanted:
                add(
                    "关键词",
                    row,
                    row.get("添加日期"),
                    row.get("登记编号"),
                    row.get("关键词"),
                )
        for row in store.rows("human_review"):
            if (
                normalize_theme(row.get("原预测分类")) == wanted
                or normalize_theme(row.get("人工判定")) == wanted
            ):
                add(
                    "人工复核",
                    row,
                    row.get("复核日期") or row.get("预测时间"),
                    row.get("登记编号"),
                    row.get("修正原因"),
                )

        batches: list[dict[str, Any]] = []
        for group in groups.values():
            group["状态"] = sorted(state for state in group["状态"] if state)
            group["记录编号"] = list(dict.fromkeys(group["记录编号"]))[:20]
            batches.append(group)
        batches.sort(key=lambda item: (str(item.get("批次日期", "")), str(item.get("证据类型", ""))))
        return batches

    def build_receipt(
        self,
        category: dict[str, Any],
        *,
        reason: str | None = None,
        operator: str | None = None,
        stop_time: str | None = None,
    ) -> dict[str, Any]:
        """构造停用回执（在类别记录被改写前调用，快照按“停用后范围”计算）。"""
        stop_time = stop_time or now_stamp()
        name = str(category.get("类别名称", "")).strip()
        remaining = self.usable_category_rows(exclude_id=category.get("id"))
        scope = {
            "范围版本": f"SCOPE-AFTER-STOP-{parse_stamp(stop_time).strftime('%Y%m%d%H%M%S') if parse_stamp(stop_time) else datetime.now().strftime('%Y%m%d%H%M%S')}",
            "生成时间": stop_time,
            "可用类别": [str(row.get("类别名称", "")).strip() for row in remaining],
            "可用类别明细": [
                {
                    "id": row.get("id"),
                    "登记编号": row.get("登记编号", ""),
                    "类别名称": row.get("类别名称", ""),
                    "优先级": row.get("优先级", "0"),
                }
                for row in remaining
            ],
            "可用数量": len(remaining),
        }
        return {
            "回执编号": self.next_receipt_no(),
            "回执标题": f"类别停用回执·{name}",
            "类别id": category.get("id"),
            "类别登记编号": category.get("登记编号", ""),
            "类别名称": name,
            "停用动作": STOP_ACTION,
            "停用时间": stop_time,
            "操作人": operator or category.get("负责人") or "管理员",
            "停用原因": reason or "管理员确认该类别不再使用",
            "停用前状态": {
                "status": category.get("status", ""),
                "启用状态": category.get("启用状态", ""),
            },
            "生效范围快照": scope,
            "受影响证据批次": self.evidence_batches(name, stop_time),
            "资格结论": (
                f"停用生效后，新受理咨询仅在上述 {len(remaining)} 个可用类别范围内自动归类；"
                f"「{name}」的关键词、已确认标注与复核回流样本不再提供自动归类。"
                "停用前已经生成的预测和人工改判保留当时主题，"
                "可凭本回执按停用前证据回查，停用本身不重算原记录。"
            ),
            "客服办理提示": (
                "客服打开对应人工复核时，可凭本回执核对该笔判断形成时的类别资格，"
                "以及该咨询是否已经进入人工复核。"
            ),
        }

    # ---- 历史资格判定与办理链路回查 -----------------------------------------

    def qualify_theme(
        self,
        theme: Any,
        *,
        at: Any = None,
        category_row: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """判定某个主题在指定时间（默认当前）的资格，供复核回查使用。"""
        normalized = normalize_theme(theme)
        if not normalized:
            return {
                "判断主题": "",
                "主题资格": "无主题",
                "当时具备资格": None,
                "判定说明": "该笔判断未填入类别，按转人工条件办理，停用类别未写入结果。",
                "停用回执编号": None,
                "停用时间": None,
                "核对依据": "预测结果转人工条件",
            }

        cat = category_row or self.find_category(name=normalized)
        at_dt = parse_stamp(at) if at else None
        if cat is None:
            return {
                "判断主题": normalized,
                "主题资格": "类别未登记",
                "当时具备资格": None,
                "判定说明": "类别台账中查无此类别，需人工核验其证据来源。",
                "停用回执编号": None,
                "停用时间": None,
                "核对依据": "category 模块台账",
            }

        receipt = self.latest_receipt(cat)
        stop_dt = parse_stamp(receipt.get("停用时间")) if receipt else None
        if receipt and stop_dt:
            receipt_summary = {
                "回执编号": receipt.get("回执编号"),
                "停用时间": receipt.get("停用时间"),
                "停用原因": receipt.get("停用原因"),
                "生效范围": (receipt.get("生效范围快照") or {}).get("可用类别", []),
            }
            if at_dt is None:
                return {
                    "判断主题": normalized,
                    "主题资格": "已停用",
                    "当时具备资格": None,
                    "判定说明": (
                        f"「{normalized}」已于 {receipt.get('停用时间')} 停用；"
                        "历史记录按其形成时间对照停用回执核对资格。"
                    ),
                    "停用回执": receipt_summary,
                    "停用回执编号": receipt.get("回执编号"),
                    "停用时间": receipt.get("停用时间"),
                    "核对依据": f"类别停用回执 {receipt.get('回执编号')}",
                }
            if at_dt <= stop_dt:
                return {
                    "判断主题": normalized,
                    "主题资格": "停用前有效",
                    "当时具备资格": True,
                    "判定说明": (
                        f"该判断形成于 {at}，早于类别停用时间 {receipt.get('停用时间')}；"
                        "判断当时「" + normalized + "」具备预测资格，原主题保持不变，"
                        "可凭停用前标注/复核批次回查。"
                    ),
                    "停用回执": receipt_summary,
                    "停用回执编号": receipt.get("回执编号"),
                    "停用时间": receipt.get("停用时间"),
                    "核对依据": f"类别停用回执 {receipt.get('回执编号')} + 停用前证据批次",
                }
            return {
                "判断主题": normalized,
                "主题资格": "停用后无效",
                "当时具备资格": False,
                "判定说明": (
                    f"该判断形成于 {at}，晚于类别停用时间 {receipt.get('停用时间')}；"
                    "停用后该类别不应再提供自动归类，此记录属于资格漏查，需人工复核纠正。"
                ),
                "停用回执": receipt_summary,
                "停用回执编号": receipt.get("回执编号"),
                "停用时间": receipt.get("停用时间"),
                "核对依据": f"类别停用回执 {receipt.get('回执编号')} + 记录时间",
            }

        if self.is_usable(cat):
            return {
                "判断主题": normalized,
                "主题资格": "当前可用",
                "当时具备资格": True,
                "判定说明": "该类别当前为已确认且已启用，可用于新咨询自动归类。",
                "停用回执编号": None,
                "停用时间": None,
                "核对依据": "category 模块启用状态",
            }

        return {
            "判断主题": normalized,
            "主题资格": "不在可用范围",
            "当时具备资格": False,
            "判定说明": "该类别当前不是已确认+已启用状态，不能用于新咨询自动归类。",
            "停用回执编号": None,
            "停用时间": None,
            "核对依据": "category 模块状态/启用状态",
        }

    # ---- 咨询→预测→复核 办理链路 -------------------------------------------

    def find_inquiry(
        self,
        *,
        inquiry_id: int | str | None = None,
        number: str | None = None,
        text: str | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any] | None:
        rows = list(store.rows("inquiry"))
        if inquiry_id is not None and str(inquiry_id).strip():
            try:
                target = int(inquiry_id)
            except (ValueError, TypeError):
                target = None
            if target is not None:
                found = next((row for row in rows if int(row.get("id", -1)) == target), None)
                if found:
                    return found
        if number and str(number).strip():
            wanted = str(number).strip()
            found = next(
                (
                    row
                    for row in rows
                    if row.get("登记编号") == wanted
                    or row.get("请求幂等键") == wanted
                    or row.get("幂等键") == wanted
                ),
                None,
            )
            if found:
                return found
        if user_id and text is not None:
            wanted_text = str(text).strip()
            found = next(
                (
                    row
                    for row in rows
                    if str(row.get("用户编号", "")) == str(user_id)
                    and str(row.get("咨询内容", "")).strip() == wanted_text
                ),
                None,
            )
            if found:
                return found
        if text is not None and str(text).strip():
            wanted_text = str(text).strip()
            matches = [
                row for row in rows if str(row.get("咨询内容", "")).strip() == wanted_text
            ]
            if matches:
                return matches[-1]
        if user_id and str(user_id).strip():
            matches = [row for row in rows if str(row.get("用户编号", "")) == str(user_id)]
            if matches:
                return matches[-1]
        return None

    @staticmethod
    def _inquiry_id_from_note(text: Any) -> int | None:
        if not text:
            return None
        import re

        match = re.search(r"INQU-0*(\d+)", str(text))
        return int(match.group(1)) if match else None

    def predictions_for_inquiry(self, inquiry: dict[str, Any]) -> list[dict[str, Any]]:
        iid = int(inquiry.get("id", -1))
        number = inquiry.get("登记编号", "")
        linked: list[dict[str, Any]] = []
        for pred in store.rows("intent_predict"):
            if pred.get("关联咨询id") is not None and int(pred.get("关联咨询id", -1)) == iid:
                linked.append(pred)
                continue
            if number and pred.get("关联咨询编号") == number:
                linked.append(pred)
                continue
            if self._inquiry_id_from_note(pred.get("备注说明")) == iid:
                linked.append(pred)
        return linked

    def reviews_for_inquiry(self, inquiry: dict[str, Any]) -> list[dict[str, Any]]:
        iid = int(inquiry.get("id", -1))
        number = inquiry.get("登记编号", "")
        pred_numbers = {
            str(pred.get("登记编号", ""))
            for pred in self.predictions_for_inquiry(inquiry)
            if pred.get("登记编号")
        }
        linked: list[dict[str, Any]] = []
        for review in store.rows("human_review"):
            if review.get("关联咨询id") is not None and int(review.get("关联咨询id", -1)) == iid:
                linked.append(review)
                continue
            if number and review.get("关联咨询编号") == number:
                linked.append(review)
                continue
            if review.get("关联预测登记编号") and review.get("关联预测登记编号") in pred_numbers:
                linked.append(review)
                continue
            if self._inquiry_id_from_note(review.get("备注说明")) == iid:
                linked.append(review)
        return linked

    def trace_review(self, review: dict[str, Any]) -> dict[str, Any]:
        """组装一笔人工复核的资格核验与办理衔接视图（只读，不重算）。"""
        inquiry: dict[str, Any] | None = None
        prediction: dict[str, Any] | None = None

        if review.get("关联预测id") is not None:
            prediction = store.find("intent_predict", int(review["关联预测id"]))
        if prediction is None and review.get("关联预测登记编号"):
            prediction = next(
                (
                    row
                    for row in store.rows("intent_predict")
                    if row.get("登记编号") == review.get("关联预测登记编号")
                ),
                None,
            )

        if review.get("关联咨询id") is not None:
            inquiry = store.find("inquiry", int(review["关联咨询id"]))
        elif review.get("关联咨询编号"):
            inquiry = self.find_inquiry(number=review.get("关联咨询编号"))

        if inquiry is None:
            linked_iid = self._inquiry_id_from_note(review.get("备注说明"))
            if linked_iid is not None:
                inquiry = store.find("inquiry", linked_iid)

        if prediction is None and inquiry is not None:
            preds = self.predictions_for_inquiry(inquiry)
            theme = normalize_theme(review.get("原预测分类"))
            same_theme = [
                pred
                for pred in preds
                if normalize_theme(pred.get("预测分类")) == theme
            ]
            prediction = (same_theme[-1] if same_theme else (preds[-1] if preds else None))

        theme = normalize_theme(review.get("原预测分类") or (prediction or {}).get("预测分类"))
        scored_at = (prediction or {}).get("预测时间")
        qualification = self.qualify_theme(theme, at=scored_at)
        # 解析完整回执（资格核验里只放摘要）：优先按回执号/主题，
        # 无主题的转人工复核回退到最近一份停用回执。
        receipt_no = qualification.get("停用回执编号")
        receipt = self.get_receipt(receipt_no=receipt_no) if receipt_no else None
        if receipt is None and theme:
            receipt = self.get_receipt(category=theme)
        if receipt is None:
            all_receipts = self.all_receipts()
            receipt = all_receipts[-1] if all_receipts else None
        batches = self.evidence_batches(theme, receipt.get("停用时间") if receipt else None)

        human_label = normalize_theme(review.get("人工判定"))
        human_qualification = (
            self.qualify_theme(human_label, at=review.get("复核时间") or scored_at)
            if human_label
            else None
        )

        return {
            "review": review,
            "已进入人工": True,
            "人工状态": review.get("status", ""),
            "复核编号": review.get("登记编号", ""),
            "关联咨询": self._brief_inquiry(inquiry),
            "关联预测": self._brief_prediction(prediction),
            "资格核验": qualification,
            "人工判定核验": human_qualification,
            "当前可用范围": self.available_names(),
            "类别停用回执": receipt,
            "证据批次": batches,
            "停用前证据批次": [batch for batch in batches if batch.get("停用前批次") is True],
            "办理衔接": {
                "咨询编号": (inquiry or {}).get("登记编号"),
                "预测编号": (prediction or {}).get("登记编号"),
                "复核编号": review.get("登记编号"),
                "链路完整": bool(inquiry or prediction or review),
            },
        }

    def enrich_review_row(self, review: dict[str, Any]) -> dict[str, Any]:
        """给列表/详情中的复核记录附加轻量资格核验（返回副本，不改存储）。"""
        trace = self.trace_review(review)
        enriched = dict(review)
        enriched["资格核验"] = trace["资格核验"]
        receipt = trace.get("类别停用回执") or {}
        enriched["类别停用回执编号"] = (
            trace["资格核验"].get("停用回执编号") or receipt.get("回执编号")
        )
        enriched["已进入人工"] = True
        return enriched

    def trace_inquiry(self, inquiry: dict[str, Any]) -> dict[str, Any]:
        predictions = self.predictions_for_inquiry(inquiry)
        reviews = self.reviews_for_inquiry(inquiry)
        pred_views = []
        for pred in predictions:
            qualification = self.qualify_theme(
                pred.get("预测分类"), at=pred.get("预测时间")
            )
            pred_views.append(
                {
                    "prediction": pred,
                    "资格核验": qualification,
                    "类别停用回执": qualification.get("停用回执"),
                }
            )
        review_views = [self.trace_review(review) for review in reviews]
        return {
            "inquiry": inquiry,
            "当前可用范围": self.current_scope(),
            "全部停用回执": self.all_receipts(),
            "predictions": pred_views,
            "reviews": review_views,
            "已进入人工": bool(reviews),
            "办理衔接": {
                "咨询编号": inquiry.get("登记编号", ""),
                "预测数": len(predictions),
                "复核数": len(reviews),
            },
        }

    @staticmethod
    def _brief_inquiry(inquiry: dict[str, Any] | None) -> dict[str, Any] | None:
        if not inquiry:
            return None
        return {
            "id": inquiry.get("id"),
            "登记编号": inquiry.get("登记编号", ""),
            "用户编号": inquiry.get("用户编号", ""),
            "咨询内容": inquiry.get("咨询内容", ""),
            "status": inquiry.get("status", ""),
            "登记时间": inquiry.get("登记时间", ""),
        }

    @staticmethod
    def _brief_prediction(prediction: dict[str, Any] | None) -> dict[str, Any] | None:
        if not prediction:
            return None
        return {
            "id": prediction.get("id"),
            "登记编号": prediction.get("登记编号", ""),
            "原始咨询": prediction.get("原始咨询", ""),
            "预测分类": prediction.get("预测分类", ""),
            "置信度分数": prediction.get("置信度分数", ""),
            "预测时间": prediction.get("预测时间", ""),
            "转人工原因": prediction.get("转人工原因"),
            "status": prediction.get("status", ""),
        }
