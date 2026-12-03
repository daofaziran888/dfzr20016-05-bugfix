"""意图预测领域服务：TF-IDF 文本分类 + 置信度阈值 + 低置信度转人工复核。"""
from __future__ import annotations

from collections import Counter
from math import log, sqrt
import re
from typing import Any

from app.services.base import BaseModuleService
from app.services.qualification import (
    LOW_CONFIDENCE_SUFFIX,
    REASON_LOW_CONFIDENCE,
    QualificationService,
    REASON_NO_EVIDENCE,
    REASON_SCOPE_EMPTY,
    REASON_TEXT_TOO_SHORT,
    normalize_theme,
)
from app.store import store


def _tokenize(text: str) -> Counter:
    """中文按 bigram 切词，英文按单词切词。"""
    chunks = re.findall(r"[\u3400-\u9fff]+|[a-z0-9]+", text.lower())
    tokens: Counter = Counter()
    for chunk in chunks:
        if chunk.isascii() or len(chunk) == 1:
            tokens[chunk] += 1
        else:
            for i in range(len(chunk) - 1):
                tokens[chunk[i : i + 2]] += 1
    return tokens


def _tfidf_vector(counts: Counter, doc_count: int, freq: Counter) -> dict[str, float]:
    return {
        t: (1 + log(n)) * (1 + log((1 + doc_count) / (1 + freq[t])))
        for t, n in counts.items()
    }


def _cosine_sim(a: dict[str, float], b: dict[str, float]) -> float:
    dot = sum(v * b.get(t, 0) for t, v in a.items())
    na = sqrt(sum(v * v for v in a.values()))
    nb = sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na and nb else 0.0


def _get_threshold(param_name: str, default: float) -> float:
    """从阈值配置模块读取配置值，未配置时使用默认值。"""
    for row in store.rows("threshold"):
        if row.get("参数名称") == param_name and row.get("status") == "已确认":
            try:
                return float(row.get("当前阈值", default))
            except (ValueError, TypeError):
                return default
    return default


class IntentPredictService(BaseModuleService):
    MODULE = "intent_predict"
    ENTITY = "预测结果"
    OPERATION_TERM = "确认预测"
    ACTION_HOLD = None
    LIST_FIELDS = ["原始咨询", "预测分类", "置信度分数", "预测时间", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["原始咨询", "预测分类", "置信度分数"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认预测": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _human_result(
        self,
        score: float,
        reason: str,
        message: str,
        scope: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """构造“转人工”结果：不填入任何（尤其是已停用的）类别。"""
        return {
            "预测分类": None,
            "预测主题": None,
            "置信度分数": score,
            "参考样本": None,
            "需人工复核": True,
            "转人工原因": reason,
            "复核提示": message,
            "备选分类": None,
            "备选分数": 0.0,
            "资格快照": scope,
        }

    def predict_intent(
        self, text: str, *, scope: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """对咨询文本执行 TF-IDF 意图分类，返回预测分类、置信度分数、参考样本。

        资格规则：评分开始时捕获当前可用范围快照；类别关键词、已确认标注、
        人工复核回流样本只有其主题仍在可用范围内才进入语料。停用类别的证据
        一律不提供自动归类；可用范围为空时直接走转人工条件且不填类别。
        """
        text = text.strip()
        if len(text) < 2:
            return self._human_result(
                0.0,
                REASON_TEXT_TOO_SHORT,
                "咨询内容过短，无法自动归类，请改走人工复核",
                scope,
            )

        qual = QualificationService()
        # 一次评分使用同一份范围快照：即使评分期间运营停用了候选类别，
        # 本次判断也按开始时的资格留痕（快照随预测记录持久化）。
        scope = scope or qual.current_scope()
        qualified_names = set(scope.get("可用类别", []))

        # 收集当前具备资格的意图类别及其关键词
        categories = [
            row
            for row in store.rows("category")
            if row.get("status") == "已确认"
            and row.get("启用状态") == "已启用"
            and str(row.get("类别名称", "")).strip() in qualified_names
        ]
        if not qualified_names or not categories:
            return self._human_result(
                0.0,
                REASON_SCOPE_EMPTY,
                "当前可用类别范围为空（类别可能已停用），已按转人工条件办理，"
                "停用类别不填入预测结果，请客服人工复核",
                scope,
            )

        # 收集已确认关键词库；所属类别必须仍在可用范围内
        keywords = [
            row for row in store.rows("keyword_lib") if row.get("status") == "已确认"
        ]

        # 构建类别→关键词映射（类别自带关键词集 + 关键词库条目）
        cat_keywords: dict[str, list[str]] = {
            str(cat.get("类别名称", "")).strip(): [] for cat in categories
        }
        for cat in categories:
            cat_name = str(cat.get("类别名称", "")).strip()
            kw_set_raw = cat.get("关键词集", "")
            if kw_set_raw:
                cat_keywords[cat_name].extend(
                    [kw.strip() for kw in str(kw_set_raw).split(",") if kw.strip()]
                )
        for kw in keywords:
            cat_name = str(kw.get("所属类别", "")).strip()
            if cat_name in cat_keywords:
                kw_text = kw.get("关键词", "")
                if kw_text:
                    cat_keywords[cat_name].append(str(kw_text))

        # 构建训练样本：每个类别的关键词作为文档
        examples: list[tuple[str, str]] = []
        for cat_name, kw_list in cat_keywords.items():
            for kw_text in kw_list:
                if kw_text:
                    examples.append((cat_name, kw_text))

        # 添加已确认的标注数据作为训练样本。
        # 资格漏查修复点：标注回流时必须核对标注类别仍在可用范围，
        # 已停用类别的历史标注（含停用前批次）不得再为新咨询提供自动归类。
        for row in store.rows("label_tool"):
            if row.get("status") == "已确认":
                label = normalize_theme(row.get("标注类别"))
                raw_text = row.get("原始文本")
                if label and label in qualified_names and raw_text:
                    examples.append((label, str(raw_text)))

        # 添加 human_review 已确认的修正记录（反馈回流）；
        # 人工判定主题同样必须具备当前资格，停用类别的复核样本不进语料。
        for row in store.rows("human_review"):
            if row.get("status") == "已确认":
                corrected = normalize_theme(row.get("人工判定"))
                original_pred = normalize_theme(row.get("原预测分类"))
                reason = row.get("修正原因", "")
                if (
                    corrected
                    and corrected in qualified_names
                    and original_pred != corrected
                    and reason
                ):
                    examples.append((corrected, str(reason)))

        if not examples:
            return self._human_result(
                0.0,
                REASON_NO_EVIDENCE,
                "可用类别下没有关键词、已确认标注或复核样本，无法自动归类，请人工复核",
                scope,
            )

        # TF-IDF 计算
        documents = [_tokenize(sample) for _, sample in examples]
        freq = Counter()
        for doc in documents:
            freq.update(doc)
        doc_count = len(documents)

        query_vec = _tfidf_vector(_tokenize(text), doc_count, freq)
        doc_vecs = [_tfidf_vector(doc, doc_count, freq) for doc in documents]

        scores: dict[str, tuple[float, str]] = {}
        for (label, sample), vec in zip(examples, doc_vecs):
            sim = _cosine_sim(query_vec, vec)
            if label not in scores or sim > scores[label][0]:
                scores[label] = (sim, sample)

        ranked = sorted(scores, key=lambda lbl: scores[lbl][0], reverse=True)
        if not ranked:
            return self._human_result(
                0.0,
                REASON_NO_EVIDENCE,
                "未计算出任何可用类别得分，请人工复核",
                scope,
            )

        best_label = ranked[0]
        best_score, best_sample = scores[best_label]
        runner_up_score = scores[ranked[1]][0] if len(ranked) > 1 else 0.0

        # 从阈值配置读取判断标准
        min_conf = _get_threshold("min_confidence", 0.15)
        margin = _get_threshold("confidence_margin", 0.05)
        certain = best_score >= min_conf and best_score - runner_up_score >= margin

        base_result: dict[str, Any] = {
            "预测主题": best_label,
            "置信度分数": round(best_score, 4),
            "参考样本": best_sample,
            "备选分类": ranked[1] if len(ranked) > 1 else None,
            "备选分数": round(runner_up_score, 4) if len(ranked) > 1 else 0.0,
            "资格快照": scope,
        }
        if certain:
            return {
                **base_result,
                "预测分类": best_label,
                "需人工复核": False,
                "转人工原因": None,
                "复核提示": None,
            }
        return {
            **base_result,
            "预测分类": f"{best_label}{LOW_CONFIDENCE_SUFFIX}",
            "需人工复核": True,
            "转人工原因": REASON_LOW_CONFIDENCE,
            "复核提示": (
                f"最高主题「{best_label}」置信度不足或与备选差距过小，"
                "请客服改走人工复核"
            ),
        }

    def compute_model_stats(self) -> dict[str, Any]:
        """基于已确认的预测结果和人工复核计算模型统计数据。"""
        predictions = [
            row for row in store.rows("intent_predict")
            if row.get("status") == "已确认"
        ]
        reviews = [
            row for row in store.rows("human_review")
            if row.get("status") == "已确认"
        ]

        total = len(predictions)
        reviewed = len(reviews)
        correct = sum(
            1 for pred in predictions
            if any(
                rev.get("登记编号") == pred.get("登记编号") and
                rev.get("原预测分类") == rev.get("人工判定")
                for rev in reviews
            )
        )

        return {
            "total_predictions": total,
            "reviewed_count": reviewed,
            "correct_count": correct,
            "accuracy": round(correct / total, 4) if total else 0.0,
            "review_ratio": round(reviewed / total, 4) if total else 0.0,
        }