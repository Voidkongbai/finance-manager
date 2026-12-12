<script setup lang="ts">
import { computed, ref, shallowRef } from 'vue'
import { ledger, bookRequest, mutate, refresh, ledgerEpoch } from '../composables/ledger'
import { ApiError, readable, saveBlob } from '../api/client'
import type { ImportResult } from '../types'
import AlertMessage from '../components/AlertMessage.vue'
const file = shallowRef<File | null>(null),
  preview = shallowRef<{ file: File; version: number; epoch: number } | null>(null),
  result = ref<ImportResult | null>(null),
  error = ref(''),
  stage = ref('尚未预览'),
  committing = ref(false),
  downloading = ref(false)
const stageKind = computed(() => {
  if (stage.value === '已提交') return 'committed'
  if (stage.value.startsWith('已预览')) return 'preview'
  if (stage.value.includes('未通过')) return 'failed'
  return 'idle'
})
let version = 0
function choose(event: Event) {
  file.value = (event.target as HTMLInputElement).files?.[0] ?? null
  version++
  preview.value = null
  result.value = null
  error.value = ''
  stage.value = '尚未预览'
}
async function inspect() {
  const selected = file.value
  if (!selected) return
  version++
  const mine = version
  preview.value = null
  result.value = null
  error.value = ''
  if (!selected.name.toLowerCase().endsWith('.xlsx') || selected.size > 5 * 1024 * 1024) {
    error.value = '请选择不超过5 MiB的.xlsx文件'
    return
  }
  try {
    await mutate(async (c) => {
      const body = new FormData()
      body.append('file', selected)
      const data = await bookRequest<ImportResult>(
        '/excel/import?dry_run=true',
        { method: 'POST', body },
        c,
      )
      if (mine !== version) return
      result.value = data
      preview.value = { file: selected, version: mine, epoch: ledgerEpoch() }
      stage.value = '已预览 · 未提交'
    })
  } catch (e) {
    if (mine === version) {
      error.value = readable(e)
      stage.value = '校验未通过'
    }
  }
}
async function commit() {
  const selected = preview.value
  if (!selected || selected.version !== version || selected.epoch !== ledgerEpoch()) return
  error.value = ''
  committing.value = true
  try {
    await mutate(async (c) => {
      const body = new FormData()
      body.append('file', selected.file)
      const data = await bookRequest<ImportResult>(
        '/excel/import?dry_run=false',
        { method: 'POST', body },
        c,
      )
      result.value = data
      preview.value = null
      stage.value = '已提交'
      await refresh()
    })
  } catch (e) {
    error.value = readable(e)
    if (e instanceof ApiError && e.status && e.status !== 503) {
      preview.value = null
      stage.value = '提交未通过，请重新预览'
    }
  } finally {
    committing.value = false
  }
}
async function download(path: string, name: string) {
  downloading.value = true
  error.value = ''
  try {
    saveBlob(await bookRequest<Blob>('/excel/' + path, { blob: true }), name)
  } catch (e) {
    error.value = readable(e)
  } finally {
    downloading.value = false
  }
}
</script>
<template>
  <section class="excel-layout">
    <AlertMessage :message="error" />
    <article class="panel">
      <h2>模板与导出</h2>
      <p class="hint">金额、日期和版本号须为文本。</p>
      <div class="button-row">
        <button
          class="secondary"
          :disabled="downloading"
          @click="download('template', 'template.xlsx')"
        >
          下载空模板</button
        ><button
          class="secondary"
          :disabled="downloading"
          @click="download('template?example=true', 'example.xlsx')"
        >
          下载合成示例</button
        ><button :disabled="downloading" @click="download('export', 'ledger.xlsx')">
          导出当前账本
        </button>
      </div>
      <p class="hint">导出含有效和作废流水；完整审计请通过数据库备份保留。</p>
    </article>
    <article class="panel">
      <div class="panel-heading">
        <h2>导入 Excel</h2>
        <span id="import-stage" class="badge" :data-stage="stageKind" role="status">{{
          stage
        }}</span>
      </div>
      <p class="hint">仅导入当前账本。支持 .xlsx，最多 5 MiB、10,000 条业务记录。</p>
      <form id="import-form" @submit.prevent="inspect">
        <label
          >选择工作簿<input
            id="import-file"
            type="file"
            accept=".xlsx"
            required
            :disabled="committing"
            @change="choose"
        /></label>
        <div class="button-row">
          <button
            class="secondary"
            :disabled="ledger.writing || ledger.loading || committing || !file"
          >
            1. 预览与校验</button
          ><button
            id="commit-import"
            type="button"
            :disabled="ledger.writing || !preview"
            @click="commit"
          >
            2. 确认提交预览文件
          </button>
        </div>
      </form>
      <div v-if="result" id="import-result" aria-live="polite">
        <p class="hint">
          {{
            result.committed ? '已整批提交，以下为实际结果' : '校验通过，尚未写入，请核对后确认提交'
          }}
        </p>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>数据</th>
                <th>新增</th>
                <th>跳过</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="[key, label] in [
                  ['accounts', '账户'],
                  ['categories', '分类'],
                  ['transactions', '流水'],
                ] as const"
                :key="key"
              >
                <td>{{ label }}</td>
                <td>{{ result.counts[key].inserted }}</td>
                <td>{{ result.counts[key].skipped }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
      <p class="hint">
        预览不保存账目。更换文件或账本将清除预览，提交重新校验，任一行失败则整批回滚。
      </p>
    </article>
  </section>
</template>
