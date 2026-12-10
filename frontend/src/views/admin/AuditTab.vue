<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'

import { adminApi } from '@/api'
import type { AuditEntry, AuditFilters, AuditMeta } from '@/types/api'
import { showError } from '@/utils/feedback'
import { fmtDateTime } from '@/utils/format'

type TagType = 'success' | 'warning' | 'danger' | 'info' | 'primary'
const ACTION_TYPE: Record<string, TagType> = {
  Added: 'success',
  Registered: 'success',
  Imported: 'success',
  Submitted: 'success',
  Approved: 'success',
  Restored: 'success',
  Returned: 'success',
  Activated: 'success',
  Edited: 'primary',
  'Requested change': 'primary',
  'Reset password': 'primary',
  'Changed password': 'primary',
  'Sent back': 'warning',
  Withdrew: 'warning',
  Closed: 'warning',
  Deleted: 'danger',
  Rejected: 'danger',
  Cancelled: 'danger',
  Deactivated: 'danger',
  'Failed sign-in': 'danger',
  'Signed in': 'info',
  'Signed out': 'info',
}
/** "System" is chosen in the person list with this value: actions the system took by itself. */
const SYSTEM = -1

const meta = ref<AuditMeta | null>(null)
const rows = ref<AuditEntry[]>([])
const total = ref(0)
const loading = ref(true)
const filters = reactive({
  category: '',
  action: '',
  recordType: '',
  actor: null as number | null,
  q: '',
  dates: null as [string, string] | null,
  page: 1,
  pageSize: 50,
})

const categoryLabel = computed(() => Object.fromEntries((meta.value?.categories ?? []).map((c) => [c.value, c.label])))
const recordTypes = computed(() => {
  const all = meta.value?.record_types ?? {}
  if (filters.category) return all[filters.category] ?? []
  return [...new Set(Object.values(all).flat())].sort()
})

function params(): AuditFilters {
  const p: AuditFilters = { page: filters.page, page_size: filters.pageSize }
  if (filters.category) p.category = filters.category
  if (filters.action) p.action = filters.action
  if (filters.recordType) p.record_type = filters.recordType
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
  Object.assign(filters, { category: '', action: '', recordType: '', actor: null, q: '', dates: null })
}

watch(
  () => [filters.category, filters.action, filters.recordType, filters.actor, filters.dates],
  () => search(),
)
watch(
  () => [filters.page, filters.pageSize],
  () => void load(),
)
watch(
  () => filters.category,
  () => {
    if (filters.recordType && !recordTypes.value.includes(filters.recordType)) filters.recordType = ''
  },
)
watch(
  () => filters.q,
  (q) => {
    if (!q) search()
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

function entry(row: unknown): AuditEntry {
  return row as AuditEntry
}
</script>

<template>
  <div class="audit">
    <div class="filters">
      <el-select v-model="filters.category" placeholder="All modules" clearable aria-label="Module">
        <el-option v-for="c in meta?.categories ?? []" :key="c.value" :label="c.label" :value="c.value" />
      </el-select>
      <el-select v-model="filters.recordType" placeholder="All records" clearable filterable aria-label="Record">
        <el-option v-for="t in recordTypes" :key="t" :label="t" :value="t" />
      </el-select>
      <el-select v-model="filters.action" placeholder="All actions" clearable filterable aria-label="Action">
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
        placeholder="Search a name, number or word"
        clearable
        aria-label="Search"
        @keyup.enter="search"
      />
      <div class="buttons">
        <el-button type="primary" @click="search">Search</el-button>
        <el-button @click="reset">Clear</el-button>
      </div>
    </div>

    <el-table v-loading="loading" :data="rows" row-key="id" empty-text="Nothing matches these filters.">
      <el-table-column type="expand" width="36">
        <template #default="{ row }">
          <div class="detail">
            <p v-if="!entry(row).details.length" class="muted">No further details.</p>
            <dl v-else class="facts">
              <template v-for="(d, n) in entry(row).details" :key="n">
                <dt>{{ d.field }}</dt>
                <dd v-if="d.before !== undefined">
                  <span class="old">{{ d.before }}</span>
                  <span class="arrow" aria-label="changed to">→</span>
                  <span class="new">{{ d.after }}</span>
                </dd>
                <dd v-else>{{ d.value }}</dd>
              </template>
            </dl>
            <p class="muted small ref">{{ categoryLabel[entry(row).category] ?? entry(row).category }}</p>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="When" width="138">
        <template #default="{ row }">
          <span class="small">{{ fmtDateTime(entry(row).occurred_at) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="Who" width="130" prop="actor_name" />
      <el-table-column label="Action" width="128">
        <template #default="{ row }">
          <el-tag :type="ACTION_TYPE[entry(row).action] ?? 'info'" size="small" disable-transitions>
            {{ entry(row).action }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="Record" width="160">
        <template #default="{ row }">
          <div class="record">
            <span class="muted small">{{ entry(row).record_type }}</span>
            <router-link v-if="entry(row).link && entry(row).record" :to="entry(row).link!" class="key">
              {{ entry(row).record }}
            </router-link>
            <span v-else class="key">{{ entry(row).record ?? '—' }}</span>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="What happened" min-width="200">
        <template #default="{ row }">{{ entry(row).summary }}</template>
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
}
.buttons {
  display: flex;
  gap: 8px;
}
.record {
  display: grid;
  gap: 1px;
}
.key {
  font-weight: 600;
  word-break: break-all;
}
.small {
  font-size: 12px;
}
.detail {
  padding: 4px 16px 10px 48px;
}
.facts {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: 6px 18px;
  margin: 0;
  font-size: 13px;
}
.facts dt {
  color: var(--erf-muted);
}
.facts dd {
  margin: 0;
  word-break: break-word;
}
.old {
  color: var(--erf-muted);
  text-decoration: line-through;
}
.arrow {
  margin: 0 8px;
  color: var(--erf-muted);
}
.new {
  font-weight: 600;
}
.ref {
  margin: 10px 0 0;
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
  .facts {
    grid-template-columns: minmax(0, 1fr);
    gap: 2px;
  }
  .facts dd {
    margin-bottom: 8px;
  }
}
</style>
