"""类别停用资格修复的端到端验收测试。

覆盖任务描述的完整业务链路：
1. 管理员停用「账户安全」，生成类别停用回执，回执可核对停用后生效范围与证据批次；
2. 停用前受理的旧咨询/旧复核保留当时主题，可凭停用前证据与回执回查资格；
3. 停用后新受理的同原文咨询只在可用范围内判定，停用类别不进预测结果、不自动归类；
4. 可用范围为空时按转人工条件办理并自动建复核；
5. 重开同一请求（幂等键/回查接口）衔接原办理，不重复打分；
6. 停用动作不重算任何原记录。
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest


@pytest.fixture(autouse=True)
def isolated_store():
    """Use a temporary sqlite database, reimport app modules."""
    with tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False) as tf:
        db_path = tf.name
    os.environ["WORKBENCH_DB"] = db_path
    for mod in [k for k in list(sys.modules) if k.startswith("app")]:
        del sys.modules[mod]
    yield
    try:
        os.unlink(db_path)
    except OSError:
        pass


def _seed_row(module: str, **fields):
    """Append a row to a module, persisting via edit context."""
    from app.store import store
    with store.edit(module):
        rows = store.rows(module)
        nid = max((int(r.get("id", 0)) for r in rows), default=0) + 1
        entry = {"id": nid, "pending": False, "abnormal": False}
        entry.update(fields)
        rows.append(entry)
    return nid


ACCOUNT_CATEGORY = "账户安全"
OLD_TEXT = "我的账号好像被盗了，收到异地登录提醒怎么办"
NEW_TEXT = OLD_TEXT  # 验收时“原文完全匹配”的新咨询


def _seed_account_security_world(*, with_other_category=False, strict_thresholds=True):
    """构造停用前的账户安全证据世界，返回关键 id。"""
    cat_id = _seed_row(
        "category",
        类别名称=ACCOUNT_CATEGORY,
        关键词集="账号,被盗,异地登录,登录提醒,验证码,设备",
        优先级="1",
        启用状态="已启用",
        status="已确认",
        登记编号="CATE-ACCT-01",
        负责人="运营",
        生效版本="v2.0",
        备注说明="账户安全类别",
    )
    # 停用前批次的已确认标注（旧类别仍在这批证据里）
    old_label_id = _seed_row(
        "label_tool",
        原始文本="账号疑似被盗异地登录提醒",
        标注类别=ACCOUNT_CATEGORY,
        标注人员="标注员甲",
        标注日期="2026-11-20",
        status="已确认",
        登记编号="LABE-BATCH-PRE-01",
        负责人="标注员甲",
        生效版本="batch-20261120",
        备注说明="停用前标注批次",
    )
    _seed_row(
        "keyword_lib",
        关键词="账号疑似被盗异地登录提醒",
        所属类别=ACCOUNT_CATEGORY,
        匹配权重="2.0",
        status="已确认",
        登记编号="KEYW-ACCT-01",
        添加日期="2026-11-20",
        负责人="运营",
        生效版本="v2.0",
        备注说明="",
    )
    _seed_row(
        "threshold",
        参数名称="min_confidence",
        当前阈值="0.80" if strict_thresholds else "0.05",
        生效时间="2026-11-20 09:00",
        调整原因="验收用高阈值强制转人工",
        status="已确认",
        登记编号="THRE-01",
        负责人="系统",
        生效版本="v1",
        备注说明="",
    )
    _seed_row(
        "threshold",
        参数名称="confidence_margin",
        当前阈值="0.50" if strict_thresholds else "0.01",
        生效时间="2026-11-20 09:00",
        调整原因="验收用高间隔强制转人工",
        status="已确认",
        登记编号="THRE-02",
        负责人="系统",
        生效版本="v1",
        备注说明="",
    )
    other_cat_id = None
    if with_other_category:
        other_cat_id = _seed_row(
            "category",
            类别名称="账户登录",
            关键词集="验证码,登录,密码,手机号",
            优先级="2",
            启用状态="已启用",
            status="已确认",
            登记编号="CATE-LOGIN-01",
            负责人="运营",
            生效版本="v2.0",
            备注说明="仍可用类别",
        )
        _seed_row(
            "keyword_lib",
            关键词="登录收不到验证码",
            所属类别="账户登录",
            匹配权重="1.5",
            status="已确认",
            登记编号="KEYW-LOGIN-01",
            添加日期="2026-11-21",
            负责人="运营",
            生效版本="v2.0",
            备注说明="",
        )
    return {
        "category_id": cat_id,
        "old_label_id": old_label_id,
        "other_category_id": other_cat_id,
    }


class TestCategoryDeactivationReceipt:

    def test_deactivate_issues_receipt_with_scope_and_batches(self, isolated_store):
        from app.services.category import CategoryService
        from app.services.qualification import QualificationService

        world = _seed_account_security_world(with_other_category=True)
        svc = CategoryService()
        entry, msg = svc.run_action(world["category_id"], "停用类别", remark="确认不再使用")

        assert entry is not None
        assert entry["启用状态"] == "已停用"
        assert entry["status"] == "已确认"
        receipt = entry["停用回执"][-1]
        assert receipt["回执编号"].startswith("CATE-STOP-")
        assert receipt["类别名称"] == ACCOUNT_CATEGORY
        assert receipt["停用原因"] == "确认不再使用"
        # 生效范围已收缩为只剩「账户登录」
        assert receipt["生效范围快照"]["可用类别"] == ["账户登录"]
        # 回执可列出停用前证据批次
        batch_names = [b["批次标识"] for b in receipt["受影响证据批次"]]
        assert "LABE-BATCH-PRE-01" in batch_names
        pre_batches = [b for b in receipt["受影响证据批次"] if b["停用前批次"] is True]
        assert any("LABE-BATCH-PRE-01" in b["记录编号"] for b in pre_batches)

        qual = QualificationService()
        assert qual.available_names() == ["账户登录"]
        assert svc.get_enabled_categories()[0]["类别名称"] == "账户登录"
        payload = svc.get_deactivation_receipt(world["category_id"])
        assert payload["receipt"]["回执编号"] == receipt["回执编号"]
        assert payload["scope"]["可用类别"] == ["账户登录"]

    def test_repeated_deactivate_reuses_receipt(self, isolated_store):
        from app.services.category import CategoryService

        world = _seed_account_security_world()
        svc = CategoryService()
        e1, m1 = svc.run_action(world["category_id"], "停用类别")
        e2, m2 = svc.run_action(world["category_id"], "停用类别")
        assert e2["停用回执编号"] == e1["停用回执编号"]
        assert "沿用" in m2
        assert len(e2["停用回执"]) == 1


class TestOldReviewTraceability:

    def test_old_inquiry_and_review_keep_pre_deactivation_evidence(self, isolated_store):
        from app.services.category import CategoryService
        from app.services.inquiry import InquiryService
        from app.services.intent_predict import IntentPredictService
        from app.services.human_review import HumanReviewService
        from app.store import store

        world = _seed_account_security_world()

        # 停用前受理旧咨询：高阈值下低置信度，自动进入人工复核
        inquiry_svc = InquiryService()
        old_inquiry, missing = inquiry_svc.create_entry({
            "用户编号": "USR-OLD-001",
            "咨询内容": OLD_TEXT,
            "咨询渠道": "在线客服",
            "负责人": "客服小王",
            "请求幂等键": "REQ-OLD-001",
        })
        assert not missing
        preds = [
            p for p in store.rows("intent_predict")
            if p.get("关联咨询id") == old_inquiry["id"]
        ]
        assert len(preds) == 1
        old_pred = preds[0]
        assert ACCOUNT_CATEGORY in old_pred["预测分类"]
        assert old_pred["abnormal"] is True
        old_reviews = [
            r for r in store.rows("human_review")
            if r.get("关联咨询id") == old_inquiry["id"]
        ]
        assert len(old_reviews) == 1
        old_review = old_reviews[0]
        assert ACCOUNT_CATEGORY in old_review["原预测分类"]
        assert old_review["关联预测登记编号"] == old_pred["登记编号"]
        # 评分时快照里账户安全仍可用
        assert ACCOUNT_CATEGORY in old_pred["资格快照"]["可用类别"]

        # 记录停用前的原记录快照
        pred_before = dict(store.find("intent_predict", old_pred["id"]))
        review_before = dict(store.find("human_review", old_review["id"]))

        # 运营停用账户安全
        _, msg = CategoryService().run_action(world["category_id"], "停用类别")
        assert "CATE-STOP-" in msg

        # 停用不得重算原记录
        assert store.find("intent_predict", old_pred["id"])["预测分类"] == pred_before["预测分类"]
        assert store.find("human_review", old_review["id"])["原预测分类"] == review_before["原预测分类"]

        # 客服打开旧复核：凭回执确认资格与人工状态
        enriched = HumanReviewService().get_entry(old_review["id"])
        assert enriched["已进入人工"] is True
        qual = enriched["资格核验"]
        assert qual["判断主题"] == ACCOUNT_CATEGORY
        assert qual["主题资格"] == "停用前有效"
        assert qual["停用回执编号"].startswith("CATE-STOP-")
        assert enriched["类别停用回执"]["类别名称"] == ACCOUNT_CATEGORY
        assert any(
            "LABE-BATCH-PRE-01" in b["记录编号"]
            for b in enriched["停用前证据批次"]
        )
        assert enriched["关联咨询"]["登记编号"] == old_inquiry["登记编号"]
        assert enriched["关联预测"]["登记编号"] == old_pred["登记编号"]

        # 列表接口同样带资格摘要
        items, total = HumanReviewService().list_entries(page=1, size=50)
        row = next(item for item in items if item["id"] == old_review["id"])
        assert row["资格核验"]["主题资格"] == "停用前有效"
        assert row["类别停用回执编号"]


class TestNewInquiryAfterDeactivation:

    def test_new_matching_inquiry_scope_empty_goes_human_without_stopped_theme(self, isolated_store):
        from app.services.category import CategoryService
        from app.services.inquiry import InquiryService
        from app.store import store

        world = _seed_account_security_world()
        CategoryService().run_action(world["category_id"], "停用类别", remark="账户安全不再使用")

        # 停用后新发一条原文完全匹配的咨询（新用户、无幂等键 → 全新办理）
        new_inquiry, missing = InquiryService().create_entry({
            "用户编号": "USR-NEW-002",
            "咨询内容": NEW_TEXT,
            "咨询渠道": "在线客服",
            "负责人": "客服小李",
        })
        assert not missing
        new_preds = [
            p for p in store.rows("intent_predict")
            if p.get("关联咨询id") == new_inquiry["id"]
        ]
        assert len(new_preds) == 1
        new_pred = new_preds[0]
        # 停用类别绝不填入结果
        assert new_pred["预测分类"] == ""
        assert new_pred["预测主题"] in (None, "")
        assert new_pred["转人工原因"] == "AVAILABLE_SCOPE_EMPTY"
        assert new_pred["abnormal"] is True
        assert new_pred["资格快照"]["可用类别"] == []

        new_reviews = [
            r for r in store.rows("human_review")
            if r.get("关联咨询id") == new_inquiry["id"]
        ]
        assert len(new_reviews) == 1
        new_review = new_reviews[0]
        assert new_review["原预测分类"] == ""
        assert new_review["复核触发原因"] == "AVAILABLE_SCOPE_EMPTY"

        # 新复核的资格回查：无主题，按转人工条件办理，且能拿到停用回执
        from app.services.human_review import HumanReviewService
        trace = HumanReviewService().get_entry(new_review["id"])
        assert trace["资格核验"]["主题资格"] == "无主题"
        assert trace["类别停用回执"]["类别名称"] == ACCOUNT_CATEGORY
        assert trace["已进入人工"] is True

    def test_new_inquiry_with_other_scope_never_uses_stopped_label(self, isolated_store):
        from app.services.category import CategoryService
        from app.services.inquiry import InquiryService
        from app.services.intent_predict import IntentPredictService

        world = _seed_account_security_world(with_other_category=True)
        CategoryService().run_action(world["category_id"], "停用类别")

        result = IntentPredictService().predict_intent(NEW_TEXT)
        assert ACCOUNT_CATEGORY not in str(result.get("预测分类") or "")
        assert ACCOUNT_CATEGORY not in (result.get("资格快照") or {}).get("可用类别", [])
        assert result["需人工复核"] is True  # 高阈值 + 文本与账户登录证据不匹配

        inquiry, _ = InquiryService().create_entry({
            "用户编号": "USR-NEW-003",
            "咨询内容": NEW_TEXT,
            "咨询渠道": "电话",
        })
        from app.store import store
        pred = [p for p in store.rows("intent_predict") if p.get("关联咨询id") == inquiry["id"]][0]
        assert ACCOUNT_CATEGORY not in pred["预测分类"]
        assert pred["资格快照"]["可用类别"] == ["账户登录"]

    def test_deactivated_label_and_review_samples_excluded_from_corpus(self, isolated_store):
        """直接验证语料收集：停用类别的标注与复核回流样本不参与新预测。"""
        from app.services.category import CategoryService
        from app.services.intent_predict import IntentPredictService
        from app.services.human_review import HumanReviewService
        from app.store import store

        world = _seed_account_security_world(strict_thresholds=False)
        # 一条已确认的、人工改判到账户安全的复核回流样本（停用前批次）
        rev_id = _seed_row(
            "human_review",
            原预测分类="账户登录",
            人工判定=ACCOUNT_CATEGORY,
            修正原因="账号异地登录提醒是账户安全问题",
            复核人="复核员赵",
            登记编号="HUMA-PRE-01",
            负责人="复核员赵",
            生效版本="batch-20261120",
            备注说明="停用前复核",
            复核时间="2026-11-21 10:00:00",
            status="已确认",
            pending=False,
            abnormal=True,
        )
        # 停用前：账户安全证据充分，文本应判为账户安全
        before = IntentPredictService().predict_intent("账号异地登录提醒")
        assert before["预测分类"] == ACCOUNT_CATEGORY

        CategoryService().run_action(world["category_id"], "停用类别")
        after = IntentPredictService().predict_intent("账号异地登录提醒")
        assert after["预测分类"] != ACCOUNT_CATEGORY
        assert ACCOUNT_CATEGORY not in str(after.get("预测分类") or "")
        # 旧复核记录本身保持已确认、人工判定不变
        assert store.find("human_review", rev_id)["人工判定"] == ACCOUNT_CATEGORY
        trace = HumanReviewService().get_entry(rev_id)
        # 原预测主题（账户登录）资格不受账户安全停用影响
        assert trace["资格核验"]["判断主题"] == "账户登录"
        # 人工改判主题（账户安全）按停用前复核时间回查为停用前有效
        assert trace["人工判定核验"]["判断主题"] == ACCOUNT_CATEGORY
        assert trace["人工判定核验"]["主题资格"] == "停用前有效"
        assert trace["类别停用回执"]["类别名称"] == ACCOUNT_CATEGORY


class TestResumeSameRequest:

    def test_repeat_registration_with_key_continues_original(self, isolated_store):
        from app.services.inquiry import InquiryService
        from app.store import store

        _seed_account_security_world()
        svc = InquiryService()
        values = {
            "用户编号": "USR-RESUME",
            "咨询内容": OLD_TEXT,
            "咨询渠道": "在线客服",
            "请求幂等键": "REQ-RESUME-001",
        }
        first, missing = svc.create_entry(values)
        assert not missing
        preds_after_first = [
            p for p in store.rows("intent_predict") if p.get("关联咨询id") == first["id"]
        ]
        assert len(preds_after_first) == 1

        # 重开同一个请求（相同幂等键）：返回原咨询，不新增预测/复核
        second, missing2 = svc.create_entry(dict(values))
        assert not missing2
        assert second["id"] == first["id"]
        preds = [p for p in store.rows("intent_predict") if p.get("关联咨询id") == first["id"]]
        assert len(preds) == 1

        trace = svc.resume_request(request_key="REQ-RESUME-001")
        assert trace is not None
        assert trace["inquiry"]["id"] == first["id"]
        assert len(trace["predictions"]) == 1
        assert trace["已进入人工"] is True  # 高阈值自动复核

    def test_resume_by_number_returns_chain_without_writes(self, isolated_store):
        from app.services.inquiry import InquiryService

        _seed_account_security_world()
        svc = InquiryService()
        inquiry, _ = svc.create_entry({
            "用户编号": "USR-RESUME-2",
            "咨询内容": OLD_TEXT,
            "咨询渠道": "在线客服",
        })
        trace = svc.resume_request(inquiry_id=inquiry["id"])
        assert trace["inquiry"]["登记编号"] == inquiry["登记编号"]
        assert trace["predictions"]


class TestHttpAcceptanceFlow:
    """通过 FastAPI 路由走一遍验收脚本（含回执与回查接口）。"""

    def test_full_http_scenario(self, isolated_store):
        from fastapi.testclient import TestClient
        from app.main import app
        from app.services.inquiry import InquiryService
        from app.store import store

        world = _seed_account_security_world()  # 仅账户安全一个可用类别 + 高阈值
        with TestClient(app) as client:
            # 停用前：旧咨询先走完登记→预测→自动复核（高阈值下进入人工）
            old_inquiry, missing = InquiryService().create_entry({
                "用户编号": "USR-HTTP-OLD",
                "咨询内容": OLD_TEXT,
                "咨询渠道": "在线客服",
                "负责人": "客服小王",
                "请求幂等键": "REQ-HTTP-OLD",
            })
            assert not missing
            old_review = next(
                r for r in store.rows("human_review")
                if r.get("关联咨询id") == old_inquiry["id"]
            )

            # 运营停用账户安全（类别停用页面动作，带备注）
            resp = client.post(
                f"/api/category/{world['category_id']}/actions",
                json={"action": "停用类别", "remark": "页面确认账户安全不再使用"},
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["ok"] is True
            receipt_no = body["entry"]["停用回执编号"]
            assert receipt_no.startswith("CATE-STOP-")
            assert body["entry"]["启用状态"] == "已停用"

            # 管理员凭类别停用回执核对生效范围（空范围）
            r = client.get(f"/api/category/{world['category_id']}/deactivation-receipt")
            assert r.status_code == 200, r.text
            receipt_payload = r.json()
            assert receipt_payload["receipt"]["回执编号"] == receipt_no
            assert receipt_payload["scope"]["可用类别"] == []
            assert any(
                "LABE-BATCH-PRE-01" in b["记录编号"]
                for b in receipt_payload["receipt"]["受影响证据批次"]
            )
            assert client.get("/api/category/deactivation-receipts").json()["total"] >= 1
            scope = client.get("/api/feature/category-scope").json()["scope"]
            assert scope["可用类别"] == []

            # 客服打开旧复核：HTTP 详情即资格核验视图，旧主题按停用前证据回查
            old_detail = client.get(f"/api/human_review/{old_review['id']}").json()
            assert old_detail["已进入人工"] is True
            assert old_detail["资格核验"]["主题资格"] == "停用前有效"
            assert old_detail["资格核验"]["停用回执编号"] == receipt_no
            assert ACCOUNT_CATEGORY in old_detail["review"]["原预测分类"]
            trace = client.get(
                f"/api/feature/review-trace?review_id={old_review['id']}"
            ).json()
            assert trace["停用前证据批次"]

            # 运营进入人工复核列表：旧复核仍在，且列表项带资格摘要
            review_list = client.get("/api/human_review?size=200").json()["items"]
            old_row = next(r for r in review_list if r["id"] == old_review["id"])
            assert old_row["资格核验"]["主题资格"] == "停用前有效"

            # 再发一条原文完全匹配的新咨询（HTTP 登记入口）
            resp = client.post("/api/inquiry", json={"values": {
                "用户编号": "USR-HTTP-NEW",
                "咨询内容": OLD_TEXT,
                "咨询渠道": "在线客服",
                "请求幂等键": "REQ-HTTP-NEW",
            }})
            assert resp.status_code == 200, resp.text
            created = resp.json()
            assert created["ok"] is True
            new_inquiry_id = created["entry"]["id"]

            preds = [
                p for p in store.rows("intent_predict")
                if p.get("关联咨询id") == new_inquiry_id
            ]
            assert len(preds) == 1
            assert preds[0]["预测分类"] == ""
            assert preds[0]["转人工原因"] == "AVAILABLE_SCOPE_EMPTY"

            reviews = client.get("/api/human_review?size=200").json()["items"]
            new_review = next(
                r for r in reviews if r.get("关联咨询id") == new_inquiry_id
            )
            assert new_review["原预测分类"] == ""
            detail = client.get(f"/api/human_review/{new_review['id']}").json()
            assert detail["已进入人工"] is True
            assert detail["资格核验"]["主题资格"] == "无主题"
            assert detail["类别停用回执"]["类别名称"] == ACCOUNT_CATEGORY

            # 重开同一个新请求：衔接原办理，不产生第二条链路
            resume = client.post(
                "/api/feature/inquiry-resume", json={"请求幂等键": "REQ-HTTP-NEW"}
            )
            assert resume.status_code == 200, resume.text
            assert resume.json()["inquiry"]["id"] == new_inquiry_id
            assert resume.json()["办理衔接"]["复核数"] == 1

            inquiry_trace = client.get(
                f"/api/feature/inquiry-trace?inquiry_id={new_inquiry_id}"
            )
            assert inquiry_trace.status_code == 200
            assert inquiry_trace.json()["办理衔接"]["复核数"] >= 1

            # 重复登记同一幂等键：通用登记接口也返回原咨询
            repeat = client.post("/api/inquiry", json={"values": {
                "用户编号": "USR-HTTP-NEW",
                "咨询内容": OLD_TEXT,
                "咨询渠道": "在线客服",
                "请求幂等键": "REQ-HTTP-NEW",
            }}).json()
            assert repeat["entry"]["id"] == new_inquiry_id
            assert len([
                p for p in store.rows("intent_predict")
                if p.get("关联咨询id") == new_inquiry_id
            ]) == 1

            # 未知类别回执 → 404；不存在的复核回查 → 404
            assert (
                client.get("/api/category/99999/deactivation-receipt").status_code == 404
            )
            assert (
                client.get("/api/feature/review-trace?review_id=99999").status_code == 404
            )

