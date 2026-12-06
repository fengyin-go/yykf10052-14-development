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

    <!-- 加密机：退役设备批量清退面板 -->
    <section v-if="meta.key === 'hsm'" class="retire-panel" data-testid="retire-panel">
      <div class="retire-head">
        <h3>退役设备批量清退</h3>
        <p class="page-desc">多选设备后按整组提交一次清退，逐台处置各自所挂通道；重复提交只生效一次。</p>
      </div>
      <div class="retire-toolbar">
        <span class="retire-count">已选 {{ selectedDevices.length }} 台：{{ selectedDevices.join('、') || '无' }}</span>
        <button
          class="btn primary"
          data-testid="submit-retirement"
          type="button"
          :disabled="submitting || selectedDevices.length === 0"
          @click="submitGroupRetirement"
        >
          {{ submitting ? '提交中…' : '按整组提交清退' }}
        </button>
        <button class="btn ghost" type="button" @click="loadRetirementData">刷新清退台账</button>
      </div>
      <div class="retire-cols">
        <article class="retire-card">
          <h4>清退申请 / 回执</h4>
          <ul class="ledger-list">
            <li v-for="item in retirementList" :key="String(item.receipt_no)" class="ledger-item">
              <strong>{{ item.receipt_no }}</strong>
              <span>{{ item.status }}｜设备：{{ item.device_codes.join('、') }}</span>
              <span v-if="item.skipped_codes?.length" class="muted-text">
                跳过已清退：{{ item.skipped_codes.join('、') }}
              </span>
              <span class="muted-text">{{ item.created_at }}</span>
            </li>
            <li v-if="!retirementList.length" class="empty-state">暂无清退申请</li>
          </ul>
        </article>
        <article class="retire-card">
          <h4>交接待办（处置结果）</h4>
          <ul class="ledger-list">
            <li
              v-for="item in handoffList"
              :key="`${String(item.id)}-${String(item.kind)}`"
              class="ledger-item"
              :data-pending="String(item.pending)"
            >
              <strong>{{ item.channel_code }} · {{ item.kind }}</strong>
              <span>设备 {{ item.device_code }}｜{{ item.status }}</span>
              <span class="muted-text">清退回执：{{ item.retirement_receipt || '—' }}</span>
              <span v-if="item.receipt_no" class="muted-text">受理号：{{ item.receipt_no }}</span>
            </li>
            <li v-if="!handoffList.length" class="empty-state">暂无交接待办</li>
          </ul>
        </article>
        <article class="retire-card">
          <h4>回执台账（可沿原回执查回）</h4>
          <form class="receipt-lookup" @submit.prevent="lookupReceipt">
            <input v-model="receiptQuery" data-testid="receipt-query" placeholder="输入受理号，如 RC-Q1-0001" />
            <button class="btn" type="submit">查回执</button>
          </form>
          <ul class="ledger-list">
            <li v-for="item in receiptList" :key="String(item.receipt_no)" class="ledger-item">
              <strong>{{ item.receipt_no }}</strong>
              <span>{{ item.channel_code }} · {{ item.action }} · {{ item.status }}</span>
              <span :class="item.effective ? 'ok-text' : 'muted-text'">
                {{ item.effective ? '已生效' : '未生效' }}
              </span>
              <span class="muted-text">关联清退：{{ item.retirement_receipt || '—' }}</span>
            </li>
            <li v-if="!receiptList.length" class="empty-state">暂无回执</li>
          </ul>
          <p v-if="lookupResult" class="lookup-result" data-testid="lookup-result">{{ lookupResult }}</p>
        </article>
      </div>
      <form class="attach-form" @submit.prevent="submitAttach">
        <label>
          <span>迟到挂接（设备编号）</span>
          <input v-model="attachDeviceCode" data-testid="attach-device" placeholder="如 M2" required />
        </label>
        <label>
          <span>通道编号</span>
          <input v-model="attachChannelCode" data-testid="attach-channel" placeholder="如 Q3" required />
        </label>
        <button class="btn" data-testid="submit-attach" type="button" @click="submitAttach">提交挂接</button>
      </form>
    </section>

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
          <th v-if="meta.key === 'hsm'" class="select-col">选择清退</th>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>清退标记</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="row in rows"
          :key="String(row.id)"
          :data-testid="`row-${row.id}`"
          :data-status="String(row.status)"
          :class="{ 'row-selected': meta.key === 'hsm' && selectedDevices.includes(String(row['设备编号'])) }"
        >
          <td v-if="meta.key === 'hsm'" class="select-col">
            <input
              type="checkbox"
              :data-testid="`select-${row.id}`"
              :value="String(row['设备编号'])"
              v-model="selectedDevices"
              :disabled="row.status === '已清退'"
            />
          </td>
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td>
            <span v-if="row.original_only" class="badge badge-warn" data-testid="original-only">只办原动作</span>
            <span v-else-if="row.status === '已停接'" class="badge">已停接</span>
            <span v-else-if="row.status === '已清退'" class="badge">已清退</span>
            <span v-else>—</span>
          </td>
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
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 3" class="empty-state">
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

    <!-- 通道确认：清退交接场景需要录入原受理号 -->
    <div v-if="remarkModal.show" class="modal-backdrop" data-testid="remark-modal">
      <form class="modal" @submit.prevent="confirmRemarkAction">
        <h3>{{ remarkModal.action }} · {{ remarkModal.row?.['通道编号'] }}</h3>
        <p class="page-desc">
          通道确认会读取加密机清退交接表：只办原动作的通道请填写原受理号（如 RC-Q1-0001），留空则按新动作提交。
        </p>
        <label class="create-field">
          <span>原受理号（可选）</span>
          <input v-model="remarkModal.remark" data-testid="remark-input" placeholder="已受理确认请填原受理号" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="remarkModal.show = false">取消</button>
          <button class="btn primary" type="submit">确认提交</button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'

import {
  attachChannel,
  createEntry,
  downloadEntries,
  getReceipt,
  listEntries,
  listHandoff,
  listReceipts,
  listRetirement,
  moduleMeta,
  runAction as applyAction,
  submitRetirement,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

type RetirementItem = EntryRow & {
  receipt_no: string
  device_codes: string[]
  skipped_codes?: string[]
  status: string
  created_at: string
}
type HandoffItem = EntryRow & {
  channel_code: string
  device_code: string
  kind: string
  status: string
  receipt_no: string
  retirement_receipt: string
}
type ReceiptItem = EntryRow & {
  receipt_no: string
  channel_code: string
  action: string
  status: string
  effective: boolean
  closed: boolean
  retirement_receipt: string
}

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})

// 批量清退相关状态
const selectedDevices = ref<string[]>([])
const submitting = ref(false)
const retirementList = ref<RetirementItem[]>([])
const handoffList = ref<HandoffItem[]>([])
const receiptList = ref<ReceiptItem[]>([])
const attachDeviceCode = ref('')
const attachChannelCode = ref('')
const receiptQuery = ref('')
const lookupResult = ref('')
const remarkModal = reactive<{ show: boolean; action: string; remark: string; row: EntryRow | null }>({
  show: false,
  action: '',
  remark: '',
  row: null,
})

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

function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  // 通道确认动作读取清退交接表，给值班员录入原受理号的入口。
  if (meta.key === 'channel' && action === '通道确认') {
    remarkModal.show = true
    remarkModal.action = action
    remarkModal.row = row
    remarkModal.remark = String(row.original_receipt ?? '')
    return
  }
  void executeAction(action, row, undefined)
}

async function confirmRemarkAction() {
  if (!remarkModal.row) return
  const row = remarkModal.row
  const action = remarkModal.action
  const remark = remarkModal.remark.trim() || undefined
  remarkModal.show = false
  await executeAction(action, row, remark)
}

async function executeAction(action: string, row: EntryRow, remark?: string) {
  try {
    const result = await applyAction(meta.key, Number(row.id), action, remark)
    if (!result.ok) throw new Error(result.message)
    await reload()
    if (meta.key === 'channel') await loadRetirementData()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

async function submitGroupRetirement() {
  if (!selectedDevices.value.length) return
  submitting.value = true
  errorMessage.value = ''
  try {
    const result = await submitRetirement([...selectedDevices.value])
    if (!result.ok) throw new Error(result.message)
    errorMessage.value = ''
    selectedDevices.value = []
    await Promise.all([reload(), loadRetirementData()])
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '清退提交失败'
  } finally {
    submitting.value = false
  }
}

async function submitAttach() {
  errorMessage.value = ''
  try {
    const result = await attachChannel(attachDeviceCode.value.trim(), attachChannelCode.value.trim())
    if (!result.ok) throw new Error(result.message)
    attachDeviceCode.value = ''
    attachChannelCode.value = ''
    await Promise.all([reload(), loadRetirementData()])
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '挂接提交失败'
  }
}

async function lookupReceipt() {
  errorMessage.value = ''
  lookupResult.value = ''
  const no = receiptQuery.value.trim()
  if (!no) return
  try {
    const result = await getReceipt(no)
    if (!result.ok || !result.entry) throw new Error(result.message)
    const entry = result.entry as ReceiptItem
    lookupResult.value =
      `${entry.receipt_no}｜${entry.channel_code}｜${entry.action}｜${entry.status}｜` +
      `${entry.effective ? '已生效' : '未生效'}｜${entry.closed ? '已结案' : '未结案'}｜` +
      `清退回执：${entry.retirement_receipt || '—'}`
  } catch (error) {
    lookupResult.value = error instanceof Error ? error.message : '回执查询失败'
  }
}

async function loadRetirementData() {
  try {
    const [retired, handoff, receipts] = await Promise.all([
      listRetirement(),
      listHandoff(),
      listReceipts(),
    ])
    retirementList.value = (retired.items ?? []) as RetirementItem[]
    handoffList.value = (handoff.items ?? []) as HandoffItem[]
    receiptList.value = (receipts.items ?? []) as ReceiptItem[]
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '清退台账读取失败'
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

onMounted(async () => {
  await reload()
  if (meta.key === 'hsm') await loadRetirementData()
})
</script>

<style scoped>
.retire-panel {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 16px;
  margin-bottom: 16px;
}
.retire-head h3 {
  margin: 0 0 4px;
}
.retire-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin: 12px 0;
}
.retire-count {
  font-size: 13px;
  color: var(--muted);
}
.retire-cols {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
  gap: 12px;
}
.retire-card {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 12px;
  background: #fafdfb;
}
.retire-card h4 {
  margin: 0 0 8px;
  font-size: 14px;
}
.ledger-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 260px;
  overflow-y: auto;
}
.ledger-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 12px;
  border-left: 3px solid var(--brand);
  padding: 6px 8px;
  background: #fff;
  border-radius: 4px;
}
.ledger-item[data-pending='false'] {
  border-left-color: #22c55e;
}
.muted-text {
  color: var(--muted);
}
.ok-text {
  color: #15803d;
  font-weight: 600;
}
.receipt-lookup {
  display: flex;
  gap: 6px;
  margin-bottom: 8px;
}
.receipt-lookup input,
.attach-form input {
  flex: 1;
  border: 1px solid #9eafa4;
  border-radius: 6px;
  padding: 8px;
  font: inherit;
}
.lookup-result {
  margin: 8px 0 0;
  padding: 8px;
  background: #eef4ee;
  border-radius: 6px;
  font-size: 12px;
}
.attach-form {
  display: flex;
  gap: 10px;
  align-items: flex-end;
  flex-wrap: wrap;
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px solid var(--border);
}
.attach-form label {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--muted);
  flex: 1 1 160px;
}
.select-col {
  width: 64px;
  text-align: center;
}
.row-selected {
  background: #eef4ee;
}
.badge {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 12px;
  background: #e2e8f0;
  color: #334155;
  white-space: nowrap;
}
.badge-warn {
  background: #fef3c7;
  color: #92400e;
}
</style>
