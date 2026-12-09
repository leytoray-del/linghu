<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'

import { adminApi } from '@/api'
import type { AuditEntry, AuditFilters, AuditMeta } from '@/types/api'
import { showError } from '@/utils/feedback'
import { fmtDateTime } from '@/utils/format'

const ACTION_TYPE: Record<string, 'success' | 'warning' | 'danger' | 'info' | 'primary'> = {
  CREATE: 'success',
  UPDATE: 'primary',
  DELETE: 'danger',
  SIGN_IN: 'info',
  SIGN_OUT: 'info',
}
/** "System" is chosen in the person list with this value; it means changes made by the system itself. */
const SYSTEM = -1

const meta = ref<AuditMeta | null>(null)
const rows = ref<AuditEntry[]>([])
const total = ref(0)
const loading = ref(true)
const filters = reactive({
  category: '',
  action: '',
  entity: '',
  actor: null as number | null,
  q: '',
  dates: null as [string, string] | null,
  page: 1,
  pageSize: 50,
})

const categoryLabel = computed(() => Object.fromEntries((meta.value?.categories ?? []).map((c) => [c.value, c.label])))
const actionLabel = computed(() => Object.fromEntries((meta.value?.actions ?? []).map((a) => [a.value, a.label])))
const entityOptions = computed(() => {
  const all = meta.value?.entities ?? {}
  if (filters.category) return all[filters.category] ?? []
  return [...new Set(Object.values(all).flat())].sort()
})

function params(): AuditFilters {
  const p: AuditFilters = { page: filters.page, page_size: filters.pageSize }
  if (filters.category) p.category = filters.category
  if (filters.action) p.action = filters.action
  if (filters.entity) p.entity = filters.entity
  if (filters.actor === SYSTEM) p.system_only = true
  else if (filters.actor !== null) p.actor_id = filters.actor
  if (filters.q.trim()) p.q = filters.q.trim()
  if (filters.dates) {
    p.date_from = filters.dates[0]
    p.date_to = filters.dates[1]
  }
  return p
}

async function load(): Promise<void> {
  loading.value = true
  try {
    const page = await adminApi.audit(params())
    rows.value = page.items
    total.value = page.total
  } catch (e) {
    showError(e)
  } finally {
    loading.value = false
  }
}

function search(): void {
  if (filters.page === 1) void load()
  else filters.page = 1
}

function reset(): void {
  Object.assign(filters, {
    category: '',
    action: '',
    entity: '',
    actor: null,
    q: '',
    dates: null,
  })
  search()
}

watch(
  () => [filters.category, filters.action, filters.entity, filters.actor, filters.dates],
  () => search(),
)
watch(
  () => [filters.page, filters.pageSize],
  () => void load(),
)
watch(
  () => filters.category,
  () => {
    if (filters.entity && !entityOptions.value.includes(filters.entity)) filters.entity = ''
  },
)

onMounted(async () => {
  try {
    meta.value = await adminApi.auditMeta()
  } catch (e) {
    showError(e)
  }
  await load()
})

/** job_title -> Job title */
function fieldName(key: string): string {
  const words = key
    .replace(/_id$/, '')
    .replace(/_/g, ' ')
    .replace(/\b(ip|no|pct|wbs)\b/g, (w) => ({ ip: 'IP', no: 'number', pct: '%', wbs: 'WBS' })[w] ?? w)
  return words.charAt(0).toUpperCase() + words.slice(1)
}

function show(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

interface ChangeLine {
  field: string
  old?: string
  value: string
}

function changeLines(row: AuditEntry): ChangeLine[] {
  const changes = row.changes ?? {}
  return Object.entries(changes).map(([key, value]) => {
    if (row.action === 'UPDATE' && Array.isArray(value) && value.length === 2) {
      return {
        field: fieldName(key),
        old: show(value[0]),
        value: show(value[1]),
      }
    }
    return { field: fieldName(key), value: show(value) }
  })
}

function summary(row: AuditEntry): string {
  if (row.action !== 'UPDATE' || !row.changes) return ''
  const names = Object.keys(row.changes).map(fieldName)
  return names.length > 3 ? `${names.slice(0, 3).join(', ')} and ${names.length - 3} more` : names.join(', ')
}
</script>

<template>
  <div class="audit">
    <div class="filters">
      <el-select v-model="filters.category" placeholder="All categories" clearable aria-label="Category">
        <el-option v-for="c in meta?.categories ?? []" :key="c.value" :label="c.label" :value="c.value" />
      </el-select>
      <el-select v-model="filters.entity" placeholder="All records" clearable filterable aria-label="Record type">
        <el-option v-for="e in entityOptions" :key="e" :label="e" :value="e" />
      </el-select>
      <el-select v-model="filters.action" placeholder="All actions" clearable aria-label="Action">
        <el-option v-for="a in meta?.actions ?? []" :key="a.value" :label="a.label" :value="a.value" />
      </el-select>
      <el-select v-model="filters.actor" placeholder="Anyone" clearable filterable aria-label="Done by">
        <el-option v-for="p in meta?.actors ?? []" :key="p.id ?? 'system'" :label="p.name" :value="p.id ?? SYSTEM" />
      </el-select>
      <div class="dates">
        <el-date-picker
          v-model="filters.dates"
          type="daterange"
          value-format="YYYY-MM-DD"
          start-placeholder="From"
          end-placeholder="To"
          aria-label="Dates"
          style="width: 100%"
        />
      </div>
      <el-input
        v-model="filters.q"
        placeholder="Search name, number or value"
        clearable
        aria-label="Search"
        class="q"
        @keyup.enter="search"
        @clear="search"
      />
      <div class="buttons">
        <el-button type="primary" @click="search">Search</el-button>
        <el-button @click="reset">Clear</el-button>
      </div>
    </div>

    <el-table v-loading="loading" :data="rows" row-key="id" empty-text="Nothing matches these filters." class="table">
      <el-table-column type="expand" width="36">
        <template #default="{ row }">
          <div class="detail">
            <p v-if="!row.changes" class="muted">No further details were recorded.</p>
            <table v-else class="changes">
              <thead>
                <tr>
                  <th>Field</th>
                  <th v-if="row.action === 'UPDATE'">Before</th>
                  <th>{{ row.action === 'UPDATE' ? 'After' : 'Value' }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="line in changeLines(row as AuditEntry)" :key="line.field">
                  <td class="field">{{ line.field }}</td>
                  <td v-if="row.action === 'UPDATE'" class="old">
                    {{ line.old }}
                  </td>
                  <td>{{ line.value }}</td>
                </tr>
              </tbody>
            </table>
            <p class="muted ref">Record ID: {{ row.entity_id ?? '—' }} · Entry {{ row.id }}</p>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="When" width="160">
        <template #default="{ row }">
          {{ fmtDateTime(row.occurred_at) }}
        </template>
      </el-table-column>
      <el-table-column label="Done by" min-width="140" prop="actor_name" />
      <el-table-column label="Action" width="110">
        <template #default="{ row }">
          <el-tag :type="ACTION_TYPE[row.action] ?? 'info'" size="small" disable-transitions>
            {{ actionLabel[row.action] ?? row.action }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="What" min-width="240">
        <template #default="{ row }">
          <div class="what">
            <span>
              <strong>{{ row.entity }}</strong>
              <span v-if="row.label"> · {{ row.label }}</span>
            </span>
            <span v-if="summary(row as AuditEntry)" class="muted small">{{ summary(row as AuditEntry) }}</span>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="Category" width="150">
        <template #default="{ row }">
          <span class="muted">{{ categoryLabel[row.category] ?? row.category }}</span>
        </template>
      </el-table-column>
    </el-table>

    <el-pagination
      v-model:current-page="filters.page"
      v-model:page-size="filters.pageSize"
      :total="total"
      :page-sizes="[25, 50, 100, 200]"
      layout="total, sizes, prev, pager, next"
      background
      class="pager"
    />
  </div>
</template>

<style scoped>
.audit {
  display: grid;
  gap: 14px;
  margin-top: 14px;
}
.filters {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
}
.filters .dates {
  grid-column: span 2;
  width: 100%;
}
.filters .q {
  grid-column: span 1;
}
.buttons {
  display: flex;
  gap: 8px;
}
.what {
  display: grid;
  gap: 2px;
}
.small {
  font-size: 12px;
}
.detail {
  padding: 4px 16px 10px 48px;
}
.changes {
  border-collapse: collapse;
  width: 100%;
  font-size: 13px;
}
.changes th {
  text-align: left;
  font-weight: 600;
  color: var(--erf-muted);
  padding: 4px 10px 4px 0;
  border-bottom: 1px solid var(--erf-line);
}
.changes td {
  padding: 4px 10px 4px 0;
  border-bottom: 1px solid var(--erf-line);
  vertical-align: top;
  word-break: break-word;
}
.changes .field {
  white-space: nowrap;
  color: var(--erf-muted);
  width: 1%;
}
.changes .old {
  color: var(--erf-muted);
  text-decoration: line-through;
}
.ref {
  margin: 8px 0 0;
  font-size: 12px;
}
.pager {
  justify-content: flex-end;
}
@media (max-width: 860px) {
  .filters {
    grid-template-columns: minmax(0, 1fr);
  }
  .filters .dates {
    grid-column: auto;
  }
  .detail {
    padding-left: 8px;
  }
}
</style>
