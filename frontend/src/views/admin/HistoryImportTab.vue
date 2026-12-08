<script setup lang="ts">
/**
 * Importing requests made with the old Microsoft Forms form. The file is checked first; nothing is saved
 * until the administrator confirms. Imported requests are already decided, so nobody is emailed.
 */
import { ElMessageBox } from 'element-plus'
import { ref } from 'vue'

import { adminApi } from '@/api'
import type { HistoryImportResult } from '@/types/api'
import { errorMessage, showSuccess } from '@/utils/feedback'

const fileName = ref('')
const fileData = ref('')
const preview = ref<HistoryImportResult | null>(null)
const busy = ref(false)
const error = ref<string | null>(null)
const input = ref<HTMLInputElement | null>(null)

function readFile(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result).split(',')[1] ?? '')
    reader.onerror = () => reject(reader.error)
    reader.readAsDataURL(file)
  })
}

async function pick(event: Event): Promise<void> {
  const file = (event.target as HTMLInputElement).files?.[0]
  if (input.value) input.value.value = ''
  if (!file) return
  error.value = null
  preview.value = null
  if (file.size > 4 * 1024 * 1024) {
    error.value = 'This file is larger than 4 MB. Split it into smaller files.'
    return
  }
  fileName.value = file.name
  fileData.value = await readFile(file)
  preview.value = await send(false)
}

async function send(apply: boolean): Promise<HistoryImportResult | null> {
  busy.value = true
  error.value = null
  try {
    return await adminApi.importHistory(fileData.value, apply)
  } catch (e) {
    error.value = errorMessage(e)
    return null
  } finally {
    busy.value = false
  }
}

async function apply(): Promise<void> {
  const n = preview.value?.importable ?? 0
  try {
    await ElMessageBox.confirm(
      `Import ${n} ${n === 1 ? 'request' : 'requests'}? They are added as already decided, and nobody is emailed.`,
      'Import request history',
      { confirmButtonText: 'Import', cancelButtonText: 'Cancel', type: 'info' },
    )
  } catch {
    return
  }
  const result = await send(true)
  if (!result) return
  showSuccess(`Imported ${result.importable} ${result.importable === 1 ? 'request' : 'requests'}.`)
  // Show what is in the system now: everything in the file is reported as already imported.
  preview.value = await send(false)
}
</script>

<template>
  <div class="history">
    <p class="muted">
      Choose the Excel file exported from the old resource request form. The file is checked first and nothing is
      saved until you confirm. Each request is added with the number <span class="mono">HIST-&lt;year&gt;-&lt;form ID&gt;</span>;
      requests whose end date has passed are marked Closed, and the others Approved. Requesters are matched by
      email address, so import the users first. Importing the same file again adds nothing new.
    </p>

    <div class="file">
      <el-button :loading="busy && !preview" @click="input?.click()">Choose Excel file</el-button>
      <span v-if="fileName" class="muted">{{ fileName }}</span>
      <input ref="input" type="file" accept=".xlsx" hidden @change="pick" />
    </div>

    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />

    <template v-if="preview">
      <div class="summary">
        <span><b>{{ preview.total }}</b> in the file</span>
        <span><b>{{ preview.importable }}</b> to import ({{ preview.man_days }} man-days)</span>
        <span><b>{{ preview.corrected }}</b> of them corrected</span>
        <span><b>{{ preview.already_imported }}</b> already imported</span>
        <span :class="{ bad: preview.skipped }"><b>{{ preview.skipped }}</b> not imported</span>
      </div>

      <el-table
        v-if="preview.rows.some((r) => r.problem !== 'Already imported.')"
        :data="preview.rows.filter((r) => r.problem !== 'Already imported.')"
        max-height="420"
        size="small"
      >
        <el-table-column label="Form ID" prop="form_id" width="85" />
        <el-table-column label="Request" min-width="240">
          <template #default="{ row }">
            <div>{{ row.project_name || '—' }}</div>
            <div class="muted small">{{ row.requester }}</div>
          </template>
        </el-table-column>
        <el-table-column label="Result" width="130">
          <template #default="{ row }">
            <el-tag :type="row.problem ? 'danger' : 'warning'" size="small">
              {{ row.problem ? 'Not imported' : 'Corrected' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="Details" min-width="320">
          <template #default="{ row }">
            <div v-if="row.problem" class="bad">{{ row.problem }}</div>
            <div v-for="n in row.notes" :key="n" class="small">{{ n }}</div>
          </template>
        </el-table-column>
      </el-table>

      <div class="actions">
        <el-button type="primary" :disabled="!preview.importable" :loading="busy" @click="apply">
          {{ preview.importable ? `Import ${preview.importable} ${preview.importable === 1 ? 'request' : 'requests'}` : 'Nothing to import' }}
        </el-button>
      </div>
    </template>
  </div>
</template>

<style scoped>
.history {
  display: grid;
  gap: 14px;
  max-width: 980px;
}
.history p {
  margin: 0;
}
.file,
.summary {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 18px;
  align-items: center;
}
.bad {
  color: var(--erf-bad);
}
.small {
  font-size: 12px;
}
</style>
