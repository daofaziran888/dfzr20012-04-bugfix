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
          <td
            v-for="column in meta.fields"
            :key="column"
            :class="{ 'cell-multiline': meta.multilineFields?.includes(column) }"
            :data-testid="`cell-${row.id}-${column}`"
          >{{ displayValue(row[column]) }}</td>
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
              v-if="meta.rescanAction"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${meta.rescanAction}`"
              @click="openRescan(row)"
            >
              {{ meta.rescanAction }}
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
        <label v-for="field in createFields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <textarea
            v-if="meta.textareaFields?.includes(field)"
            v-model="createValues[field]"
            :data-testid="`create-${field}`"
            rows="5"
          />
          <input
            v-else
            v-model="createValues[field]"
            :data-testid="`create-${field}`"
          />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="rescanTarget" class="modal-backdrop" data-testid="rescan-modal">
      <form class="modal" @submit.prevent="submitRescan">
        <h3>恢复原扫描 · {{ rescanTarget["登记编号"] || rescanTarget.id }}</h3>
        <p class="page-desc">
          补交附件后重试原报告：沿用原报告编号，只追加真正新增且已核实的风险，已登记的建议不会重复派发。
        </p>
        <label class="create-field">
          <span>附件材料</span>
          <textarea
            v-model="rescanValues['附件材料']"
            data-testid="rescan-appendix"
            rows="6"
            placeholder="粘贴补交的附件原文（例如附件二全文）"
          />
        </label>
        <label class="create-field">
          <span>合同正文（可选，更正后的全文）</span>
          <textarea
            v-model="rescanValues['扫描结果']"
            data-testid="rescan-contract"
            rows="8"
            placeholder="如需更正合同正文，请粘贴更正后的全文；留空则沿用原报告正文"
          />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="rescanTarget = null">取消</button>
          <button class="btn primary" data-testid="submit-rescan" type="submit" :disabled="rescanning">
            {{ rescanning ? '重试中…' : '重试原报告' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="noticeMessage" class="notice-text" data-testid="notice">{{ noticeMessage }}</span>
      <span v-if="errorMessage" class="error-text" data-testid="error">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  moduleMeta,
  retryScan,
  runAction as applyAction,
} from '@/api/backend-service'
import type { CellValue, EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const noticeMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const createFields = computed(() =>
  meta.createFields?.length ? meta.createFields : meta.fields,
)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const rescanTarget = ref<EntryRow | null>(null)
const rescanValues = ref<Record<string, string>>({})
const rescanning = ref(false)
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

function displayValue(value: CellValue): string {
  if (value === null || value === undefined || value === '') return '—'
  return String(value)
}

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
  createValues.value = Object.fromEntries(createFields.value.map((field) => [field, '']))
  errorMessage.value = ''
  noticeMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  noticeMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    noticeMessage.value = result.message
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
    noticeMessage.value = result.message
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

function openRescan(row: EntryRow) {
  rescanTarget.value = row
  rescanValues.value = { 附件材料: '', 扫描结果: '' }
  errorMessage.value = ''
  noticeMessage.value = ''
}

async function submitRescan() {
  if (!rescanTarget.value) return
  rescanning.value = true
  errorMessage.value = ''
  noticeMessage.value = ''
  try {
    const values: Record<string, string> = {}
    if (rescanValues.value['附件材料']?.trim()) values['附件材料'] = rescanValues.value['附件材料']
    if (rescanValues.value['扫描结果']?.trim()) values['扫描结果'] = rescanValues.value['扫描结果']
    const result = await retryScan(meta.key, Number(rescanTarget.value.id), values)
    if (!result.ok) throw new Error(result.message)
    rescanTarget.value = null
    noticeMessage.value = result.message
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '重试扫描失败'
  } finally {
    rescanning.value = false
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
