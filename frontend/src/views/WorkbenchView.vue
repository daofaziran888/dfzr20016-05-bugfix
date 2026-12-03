<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
            <button
              v-if="meta.key === 'category'"
              class="link inspect-link"
              type="button"
              :data-testid="`receipt-${row.id}`"
              @click="openReceipt(row)"
            >
              停用回执
            </button>
            <button
              v-if="meta.key === 'human_review'"
              class="link inspect-link"
              type="button"
              :data-testid="`qualification-${row.id}`"
              @click="openQualification(row)"
            >
              资格核验
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <p v-if="noticeMessage" class="notice-bar" data-testid="action-notice">{{ noticeMessage }}</p>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>

    <div v-if="detail" class="modal-backdrop" data-testid="detail-modal" @click.self="closeDetail">
      <div class="modal detail-modal" role="dialog" aria-modal="true" :aria-label="detail.title">
        <h3>{{ detail.title }}</h3>
        <p v-if="detail.loading" class="detail-hint">正在读取回执与资格信息…</p>
        <p v-else-if="detail.error" class="error-text" data-testid="detail-error">{{ detail.error }}</p>
        <div v-else-if="detail.data" class="detail-body" data-testid="detail-body">
          <!-- 类别停用回执 -->
          <template v-if="detail.kind === 'receipt'">
            <section class="qual-card">
              <h4>停用回执</h4>
              <dl class="kv">
                <dt>回执编号</dt><dd>{{ text(detail.data.receipt?.回执编号) }}</dd>
                <dt>类别名称</dt><dd>{{ text(detail.data.receipt?.类别名称) }}</dd>
                <dt>停用时间</dt><dd>{{ text(detail.data.receipt?.停用时间) }}</dd>
                <dt>操作人</dt><dd>{{ text(detail.data.receipt?.操作人) }}</dd>
                <dt>停用原因</dt><dd>{{ text(detail.data.receipt?.停用原因) }}</dd>
              </dl>
            </section>
            <section class="qual-card">
              <h4>停用后生效范围</h4>
              <p class="scope-line">可用类别：<strong>{{ names(detail.data.receipt?.生效范围快照?.可用类别) }}</strong></p>
              <p class="detail-hint">{{ text(detail.data.receipt?.资格结论) }}</p>
            </section>
            <section class="qual-card">
              <h4>受影响证据批次</h4>
              <ul class="batch-list">
                <li v-for="(batch, idx) in batchList(detail.data.receipt?.受影响证据批次)" :key="idx">
                  <span class="batch-tag">{{ text(batch.证据类型) }}</span>
                  <span>{{ text(batch.批次日期, '日期未知') }} · {{ names(batch.记录编号) }} · {{ batch.条数 }} 条</span>
                  <span :class="['batch-flag', batch.停用前批次 === true ? 'pre' : 'unknown']">
                    {{ batch.停用前批次 === true ? '停用前批次' : '批次时间待核' }}
                  </span>
                </li>
                <li v-if="!batchList(detail.data.receipt?.受影响证据批次).length" class="detail-hint">无引用该类别的证据批次</li>
              </ul>
            </section>
          </template>

          <!-- 人工复核资格核验 -->
          <template v-else>
            <section class="qual-card">
              <h4>办理状态</h4>
              <dl class="kv">
                <dt>是否已进入人工</dt><dd>{{ detail.data.已进入人工 ? '是，已生成人工复核记录' : '否' }}</dd>
                <dt>复核状态</dt><dd>{{ text(detail.data.人工状态) }}</dd>
                <dt>咨询编号</dt><dd>{{ text(detail.data.关联咨询?.登记编号) }}</dd>
                <dt>预测编号</dt><dd>{{ text(detail.data.关联预测?.登记编号) }}</dd>
              </dl>
            </section>
            <section class="qual-card" :data-qual="detail.data.资格核验?.主题资格">
              <h4>原预测判断资格</h4>
              <p class="scope-line">
                主题：<strong>{{ text(detail.data.资格核验?.判断主题, '（未填类别）') }}</strong>
                <span class="qual-badge">{{ text(detail.data.资格核验?.主题资格) }}</span>
              </p>
              <p class="detail-hint">{{ text(detail.data.资格核验?.判定说明) }}</p>
              <dl class="kv">
                <dt>核对依据</dt><dd>{{ text(detail.data.资格核验?.核对依据) }}</dd>
                <dt>停用回执</dt><dd>{{ text(detail.data.资格核验?.停用回执编号) }}</dd>
              </dl>
            </section>
            <section v-if="detail.data.人工判定核验" class="qual-card">
              <h4>人工改判主题资格</h4>
              <p class="scope-line">
                主题：<strong>{{ text(detail.data.人工判定核验?.判断主题) }}</strong>
                <span class="qual-badge">{{ text(detail.data.人工判定核验?.主题资格) }}</span>
              </p>
              <p class="detail-hint">{{ text(detail.data.人工判定核验?.判定说明) }}</p>
            </section>
            <section v-if="detail.data.类别停用回执" class="qual-card">
              <h4>类别停用回执</h4>
              <dl class="kv">
                <dt>回执编号</dt><dd>{{ text(detail.data.类别停用回执?.回执编号) }}</dd>
                <dt>停用类别</dt><dd>{{ text(detail.data.类别停用回执?.类别名称) }}</dd>
                <dt>停用时间</dt><dd>{{ text(detail.data.类别停用回执?.停用时间) }}</dd>
                <dt>停用后范围</dt><dd>{{ names(detail.data.类别停用回执?.生效范围) }}</dd>
              </dl>
            </section>
            <section class="qual-card">
              <h4>停用前证据回查</h4>
              <ul class="batch-list">
                <li v-for="(batch, idx) in batchList(detail.data.停用前证据批次)" :key="idx">
                  <span class="batch-tag">{{ text(batch.证据类型) }}</span>
                  <span>{{ text(batch.批次日期, '日期未知') }} · {{ names(batch.记录编号) }} · {{ batch.条数 }} 条</span>
                  <span class="batch-flag pre">停用前批次</span>
                </li>
                <li v-if="!batchList(detail.data.停用前证据批次).length" class="detail-hint">
                  该判断没有可列出的停用前证据批次，可对照上方停用回执核对
                </li>
              </ul>
              <p class="detail-hint">当前可用范围：{{ names(detail.data.当前可用范围) }}</p>
            </section>
          </template>
        </div>
        <div class="page-actions modal-actions">
          <button class="btn primary" type="button" data-testid="close-detail" @click="closeDetail">关闭</button>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import { request } from '@/api/client'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const noticeMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})

type DetailKind = 'receipt' | 'review'
type DetailView = {
  title: string
  kind: DetailKind
  loading: boolean
  error: string
  data: Record<string, any> | null
}
const detail = ref<DetailView | null>(null)

function text(value: unknown, fallback = '—'): string {
  if (value === null || value === undefined || value === '') return fallback
  return String(value)
}

function names(value: unknown): string {
  if (Array.isArray(value) && value.length) return value.map((item) => String(item)).join('、')
  return '（空）'
}

function batchList(value: unknown): Record<string, any>[] {
  return Array.isArray(value) ? (value as Record<string, any>[]) : []
}

async function fetchDetail(path: string): Promise<Record<string, any>> {
  const response = await request(path)
  const payload = await response.json().catch(() => ({}))
  if (!response.ok) {
    throw new Error(typeof payload.detail === 'string' ? payload.detail : `接口返回 ${response.status}`)
  }
  return payload as Record<string, any>
}

async function openReceipt(row: EntryRow) {
  detail.value = {
    title: `类别停用回执 · ${String(row['类别名称'] ?? row.id)}`,
    kind: 'receipt',
    loading: true,
    error: '',
    data: null,
  }
  try {
    detail.value.data = await fetchDetail(`/api/category/${Number(row.id)}/deactivation-receipt`)
  } catch (error) {
    detail.value.error = error instanceof Error ? error.message : '停用回执读取失败'
  } finally {
    detail.value.loading = false
  }
}

async function openQualification(row: EntryRow) {
  detail.value = {
    title: `复核资格核验 · ${String(row['登记编号'] ?? row.id)}`,
    kind: 'review',
    loading: true,
    error: '',
    data: null,
  }
  try {
    // 人工复核详情接口已附带资格核验、停用回执与办理链路（只读，不重新打分）。
    detail.value.data = await fetchDetail(`/api/human_review/${Number(row.id)}`)
  } catch (error) {
    detail.value.error = error instanceof Error ? error.message : '资格核验读取失败'
  } finally {
    detail.value.loading = false
  }
}

function closeDetail() {
  detail.value = null
}
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  noticeMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    noticeMessage.value = result.message || '操作已完成'
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>

<style scoped>
.notice-bar {
  margin: 8px 0 0;
  padding: 8px 12px;
  border-radius: 8px;
  background: #e7f4ee;
  color: #166554;
  font-size: 13px;
}
.inspect-link {
  margin-left: 10px;
  font-weight: 600;
}
.detail-modal {
  width: min(720px, 100%);
}
.detail-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
  margin: 12px 0;
}
.qual-card {
  border: 1px solid var(--border, #d7e0da);
  border-radius: 10px;
  padding: 12px 14px;
  background: #fbfdfc;
}
.qual-card h4 {
  margin: 0 0 8px;
  font-size: 14px;
  color: #344e40;
}
.kv {
  display: grid;
  grid-template-columns: 96px 1fr;
  gap: 4px 12px;
  margin: 0;
  font-size: 13px;
}
.kv dt {
  color: var(--muted, #6b7c72);
}
.kv dd {
  margin: 0;
  word-break: break-all;
}
.scope-line {
  margin: 0 0 6px;
  font-size: 14px;
}
.detail-hint {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--muted, #6b7c72);
  line-height: 1.6;
}
.qual-badge {
  display: inline-block;
  margin-left: 8px;
  padding: 2px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  background: #eef2ff;
  color: #3730a3;
}
.qual-card[data-qual='停用前有效'] .qual-badge {
  background: #e7f4ee;
  color: #166554;
}
.qual-card[data-qual='停用后无效'] .qual-badge,
.qual-card[data-qual='不在可用范围'] .qual-badge {
  background: #fdecea;
  color: #b42318;
}
.qual-card[data-qual='无主题'] .qual-badge {
  background: #fff4e5;
  color: #b54708;
}
.batch-list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 13px;
}
.batch-list li {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.batch-tag {
  background: #e6ede7;
  color: #344e40;
  border-radius: 6px;
  padding: 1px 8px;
  font-size: 12px;
  white-space: nowrap;
}
.batch-flag {
  font-size: 12px;
  padding: 1px 8px;
  border-radius: 999px;
}
.batch-flag.pre {
  background: #e7f4ee;
  color: #166554;
}
.batch-flag.unknown {
  background: #f1f5f9;
  color: #64748b;
}
.modal-actions {
  justify-content: flex-end;
}
</style>
