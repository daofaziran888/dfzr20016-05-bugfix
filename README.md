# 客服意图自动分拣台

客服人员将用户咨询文本输入分拣台，系统基于本地规则匹配和文本相似度计算自动预测意图分类，低置信度转人工复核，复核结果回流参与下一次匹配优化。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 咨询登记 | `inquiry` | 咨询记录 | 用户编号、咨询内容、咨询渠道 |
| 意图预测 | `intent_predict` | 预测结果 | 原始咨询、预测分类、置信度分数 |
| 人工复核 | `human_review` | 复核记录 | 原预测分类、人工判定、修正原因 |
| 意图分类 | `category` | 意图类别 | 类别名称、关键词集、优先级 |
| 关键词库 | `keyword_lib` | 关键词 | 关键词、所属类别、匹配权重 |
| 相似案例 | `similar_case` | 历史案例 | 参考咨询、参考分类、相似度分值 |
| 用户反馈 | `feedback` | 反馈记录 | 关联咨询、反馈类型、反馈日期 |
| 转接路由 | `routing` | 路由规则 | 意图类别、目标坐席、转接条件 |
| 模型统计 | `model_stats` | 统计指标 | 统计日期、总预测量、准确率 |
| 批量导入 | `batch_load` | 导入批次 | 数据来源、导入数量、导入日期 |
| 坐席管理 | `agent` | 坐席信息 | 坐席姓名、技能组、在线状态 |
| 升级报送 | `escalation` | 升级记录 | 咨询编号、升级原因、当前处理 |
| 应答模板 | `template_reply` | 话术模板 | 模板名称、适用类别、话术内容 |
| 响应时效 | `sla` | 时效记录 | 咨询编号、首次响应、解决时长 |
| 质检抽样 | `quality` | 质检记录 | 被检咨询、质检标准、抽检评分 |
| 知识条目 | `knowledge` | 知识库 | 条目标题、所属分类、内容摘要 |
| 标注工具 | `label_tool` | 标注数据 | 原始文本、标注类别、标注人员 |
| 阈值配置 | `threshold` | 配置参数 | 参数名称、当前阈值、生效时间 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 工作台使用

分类器在本机用带标签的反馈样本构建 TF-IDF 向量，按余弦相似度寻找邻近样本。样本不足或类别分数接近时转人工复核，复核记录会进入后续预测。无需模型密钥。

## 类别停用与资格回执

类别资格统一由 `app/services/qualification.py` 判定：只有 `status=已确认` 且 `启用状态=已启用` 的类别属于当前可用范围。新咨询预测在评分开始时捕获范围快照，类别关键词、已确认标注（`label_tool`）和人工复核回流样本（`human_review`）只有主题仍在可用范围内才进入语料；停用类别的证据一律不提供自动归类，可用范围为空时按转人工条件办理且不把停用类别写入结果。

在「意图分类」页对类别执行 **停用类别**（通用动作接口 `POST /api/category/{id}/actions`，`{"action":"停用类别"}`）会：

- 将类别置为 `启用状态=已停用`，并在类别记录上挂载不可变的**类别停用回执**（`回执编号` 形如 `CATE-STOP-0001`）；
- 回执包含停用时间、操作人、原因、停用后生效范围快照和受影响证据批次（标注/关键词/复核，标注是否停用前批次）；
- 停用只写类别台账与回执，不重算任何已有的预测/复核记录；历史预测与人工改判保留当时主题。

回查接口（需在通用资源路由之前注册）：

- `GET /api/category/deactivation-receipts`、`GET /api/category/{id}/deactivation-receipt`（别名 `/receipt`）：管理员凭回执核对生效范围；
- `GET /api/feature/category-scope`、`GET /api/feature/deactivation-receipt?category=账户安全`：当前可用范围与按类别/回执号查回执；
- `GET /api/human_review/{id}` 与 `GET /api/feature/review-trace?review_id=...`：客服打开复核时得到该笔判断的资格核验（如「停用前有效」）、对应停用回执、停用前证据批次和 咨询→预测→复核 链路；
- `GET /api/feature/inquiry-trace`、`POST /api/feature/inquiry-resume`：回查或重开同一咨询请求，衔接原办理、不重新打分；登记时携带 `请求幂等键`（或 `幂等键`/`request_key`/`重开编号`）重复提交会返回原咨询链路。

前端「意图分类」行提供「停用回执」按钮，「人工复核」行提供「资格核验」按钮，弹窗展示回执范围、证据批次与资格判定。验收场景见 `backend/tests/test_category_deactivation.py`。
