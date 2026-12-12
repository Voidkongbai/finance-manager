<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ApiError, readable, request, saveBlob, type Options } from '../api/client'
import { reserve } from '../api/idempotency'
import AlertMessage from '../components/AlertMessage.vue'
import AssetCategories from '../components/AssetCategories.vue'
import AssetItemDetail from '../components/AssetItemDetail.vue'
import AssetItemForm from '../components/AssetItemForm.vue'
import ModalPanel from '../components/ModalPanel.vue'
import { categoryGlyph } from '../utils/category-icons'
import {
  amountText,
  assetSorts,
  assetStatuses,
  filterAssets,
  type AssetDetail,
  type AssetFields,
  type AssetSort,
  type AssetStatus,
  type ImportResult,
  type Inventory,
} from '../utils/physical-assets'

const base = '/api/assets'
const inventory = ref<Inventory>()
const selected = ref<AssetDetail>()
const panel = ref<'create' | 'edit' | 'detail' | 'categories' | null>(null)
const keyword = ref('')
const category = ref('')
const status = ref<AssetStatus | 'all'>('holding')
const sort = ref<AssetSort>('recent')
const busy = ref(false)
const error = ref('')
const notice = ref('')
const modalError = ref('')
const modalNotice = ref('')
const backup = ref<File>()
const backupInput = ref<HTMLInputElement>()
const categories = computed(
  () => new Map(inventory.value?.categories.map((entry) => [entry.id, entry])),
)
const rows = computed(() =>
  inventory.value
    ? filterAssets(inventory.value, keyword.value, category.value, status.value, sort.value)
    : [],
)
const title = computed(() => {
  if (panel.value === 'create') return '新增物件'
  if (panel.value === 'edit') return '编辑物件'
  if (panel.value === 'categories') return '管理实物分类'
  return selected.value?.name ?? '物件详情'
})

async function refresh() {
  inventory.value = await request<Inventory>(base)
  if (category.value && !categories.value.has(category.value)) category.value = ''
}
async function run(action: () => Promise<void>, alert = error) {
  if (busy.value) return
  busy.value = true
  alert.value = ''
  if (alert === modalError) modalNotice.value = ''
  else notice.value = ''
  try {
    await action()
  } catch (failure) {
    alert.value =
      failure instanceof ApiError && !failure.status
        ? '网络连接未确认。请保留当前输入，恢复连接后重试。'
        : readable(failure)
  } finally {
    busy.value = false
  }
}
async function refreshAfterWrite(message: string, inModal = false) {
  if (inModal) modalNotice.value = message
  else notice.value = message
  try {
    await refresh()
  } catch (failure) {
    if (readable(failure)) {
      const target = inModal ? modalError : error
      target.value = '已保存，但列表刷新失败。请刷新列表查看。'
    }
  }
}
function open(next: typeof panel.value) {
  modalError.value = ''
  modalNotice.value = ''
  panel.value = next
}
function endpoint(id: string) {
  return '/items/' + encodeURIComponent(id)
}
function details(id: string) {
  void run(async () => {
    selected.value = await request<AssetDetail>(base + endpoint(id))
    open('detail')
  })
}
async function create<T>(path: string, values: object) {
  const pending = reserve('physical-assets', path, values)
  const result = await request<T>(base + path, {
    method: 'POST',
    json: { ...values, id: pending.key },
  })
  pending.confirm()
  return result
}
function save(fields: AssetFields) {
  void run(async () => {
    const isNew = panel.value === 'create'
    const item = selected.value
    selected.value = isNew
      ? await create<AssetDetail>('/items', fields)
      : await request<AssetDetail>(base + endpoint(item!.id), {
          method: 'PUT',
          json: { ...fields, revision: item!.revision },
        })
    if (isNew) {
      keyword.value = ''
      category.value = ''
      status.value = 'holding'
    }
    open('detail')
    await refreshAfterWrite('物件已保存', true)
  }, modalError)
}
function changeItem(method: 'PUT' | 'POST', suffix: string, fields: object, message: string) {
  const item = selected.value
  if (!item) return
  const path = endpoint(item.id) + suffix
  void run(async () => {
    selected.value =
      method === 'POST'
        ? await create<AssetDetail>(path, fields)
        : await request<AssetDetail>(base + path, {
            method,
            json: { ...fields, revision: item.revision },
          })
    await refreshAfterWrite(message, true)
  }, modalError)
}
function changeCategory(id: string, options: Options) {
  void run(async () => {
    await request(base + '/categories/' + encodeURIComponent(id), options)
    await refreshAfterWrite('分类已更新', true)
  }, modalError)
}
function saveCategory(id: string, fields: { name: string; icon: string }) {
  if (id) {
    changeCategory(id, { method: 'PUT', json: fields })
    return
  }
  void run(async () => {
    await create('/categories', fields)
    await refreshAfterWrite('分类已添加', true)
  }, modalError)
}
function importBackup() {
  const file = backup.value
  if (!file) return
  void run(async () => {
    if (file.size > 5 * 1024 * 1024) throw new Error('备份文件超过 5 MiB')
    const body = new FormData()
    body.append('file', file)
    const result = await request<ImportResult>(base + '/backup/import', { method: 'POST', body })
    backup.value = undefined
    if (backupInput.value) backupInput.value.value = ''
    let message = `已导入 ${result.added_items} 条物件、${result.added_categories} 个分类，保留 ${result.skipped_items} 条已有物件。`
    if (result.skipped_images) message += `其中 ${result.skipped_images} 条的图片已略过。`
    await refreshAfterWrite(message)
  })
}
function exportBackup() {
  void run(async () => {
    const blob = await request<Blob>(base + '/backup/export', { blob: true })
    saveBlob(blob, 'physical-assets.json')
  })
}
onMounted(() => void run(refresh))
</script>

<template>
  <section class="physical-assets" :aria-busy="busy">
    <AlertMessage :message="error" />
    <AlertMessage :message="notice" success />
    <div v-if="!inventory" class="empty-state">
      <p v-if="busy" role="status">正在读取实物资产…</p>
      <button v-else type="button" @click="run(refresh)">重新加载</button>
    </div>
    <template v-else>
      <div class="metrics physical-metrics" aria-label="持有中的实物资产">
        <article class="metric primary">
          <p>持有物件日均分摊</p>
          <strong>{{ amountText(inventory.summary.daily_sum) }}/天</strong>
          <small
            >{{ inventory.summary.records }} 条记录 · {{ inventory.summary.quantity }} 件</small
          >
        </article>
        <article class="metric">
          <p>持有物件购入总成本</p>
          <strong>{{ amountText(inventory.summary.cost) }}</strong>
        </article>
        <article class="metric">
          <p>已估值合计</p>
          <strong>{{
            inventory.summary.appraised_value === null
              ? '待估'
              : amountText(inventory.summary.appraised_value)
          }}</strong>
          <small v-if="inventory.summary.unappraised"
            >{{ inventory.summary.unappraised }} 条持有记录待估</small
          >
        </article>
      </div>
      <article class="panel">
        <div class="panel-heading physical-heading">
          <h2>物件清单</h2>
          <div class="physical-actions">
            <button type="button" class="secondary" :disabled="busy" @click="open('categories')">
              管理分类
            </button>
            <button type="button" :disabled="busy" @click="open('create')">新增物件</button>
          </div>
        </div>
        <div class="physical-filters">
          <label>搜索物件<input v-model="keyword" type="search" placeholder="名称等" /></label>
          <label
            >分类<select v-model="category">
              <option value="">全部分类</option>
              <option v-for="cat in inventory.categories" :key="cat.id" :value="cat.id">
                {{ cat.name }}
              </option>
            </select></label
          >
          <label
            >状态<select v-model="status">
              <option value="all">全部状态</option>
              <option v-for="(label, value) in assetStatuses" :key="value" :value="value">
                {{ label }}
              </option>
            </select></label
          >
          <label
            >排序<select v-model="sort">
              <option v-for="(label, value) in assetSorts" :key="value" :value="value">
                {{ label }}
              </option>
            </select></label
          >
        </div>
        <p v-if="!rows.length" class="table-empty">
          {{
            inventory.items.length ? '没有符合条件的物件。' : '还没有物件。新增后即可查看每日分摊。'
          }}
        </p>
        <ul v-else class="physical-rows">
          <li v-for="item in rows" :key="item.id">
            <button type="button" class="physical-row" :disabled="busy" @click="details(item.id)">
              <span class="entry-icon" aria-hidden="true">{{
                item.emoji || categoryGlyph(categories.get(item.category_id)?.icon)
              }}</span>
              <span class="physical-item-label">
                <strong>{{ item.name }}</strong>
                <small class="subtext"
                  >{{ categories.get(item.category_id)?.name
                  }}<template v-if="item.location"> · {{ item.location }}</template
                  ><template v-if="item.status !== 'holding'">
                    · {{ assetStatuses[item.status] }}</template
                  ></small
                >
              </span>
              <span class="physical-item-cost">
                <strong>{{ amountText(item.daily_cost) }}/天</strong>
                <small class="subtext">购入 {{ amountText(item.cost) }}</small>
                <small class="subtext"
                  >估值
                  {{
                    item.latest_valuation ? amountText(item.latest_valuation.amount) : '待估'
                  }}</small
                >
              </span>
            </button>
          </li>
        </ul>
        <button v-if="error" type="button" class="secondary" :disabled="busy" @click="run(refresh)">
          刷新列表
        </button>
      </article>
      <details v-if="inventory.summary.by_category.length" class="panel physical-disclosure">
        <summary>持有物件分类统计</summary>
        <dl class="physical-category-summary">
          <div v-for="entry in inventory.summary.by_category" :key="entry.category_id">
            <dt>
              {{ categoryGlyph(categories.get(entry.category_id)?.icon) }}
              {{ categories.get(entry.category_id)?.name }}
            </dt>
            <dd>
              {{ entry.records }} 条 · {{ entry.quantity }} 件 · 购入 {{ amountText(entry.cost) }}
            </dd>
          </div>
        </dl>
      </details>
      <details class="panel physical-disclosure">
        <summary>实物资产 JSON 备份</summary>
        <p class="hint">
          支持「物件簿」基础备份。合并时保留同 ID 的已有物件，图片略过，文件限 5 MiB。
        </p>
        <label
          >选择 JSON 文件<input
            ref="backupInput"
            type="file"
            accept=".json,application/json"
            :disabled="busy"
            @change="backup = ($event.target as HTMLInputElement).files?.[0]"
        /></label>
        <div class="physical-actions">
          <button type="button" class="secondary" :disabled="busy || !backup" @click="importBackup">
            合并导入
          </button>
          <button type="button" class="secondary" :disabled="busy" @click="exportBackup">
            导出 JSON
          </button>
        </div>
      </details>
      <ModalPanel :open="panel !== null" :title="title" :busy="busy" @close="open(null)">
        <AlertMessage :message="modalError" />
        <AlertMessage
          v-if="panel === 'detail' || panel === 'categories'"
          :message="modalNotice"
          success
        />
        <AssetItemForm
          v-if="panel === 'create' || (panel === 'edit' && selected)"
          :key="panel + ':' + (selected?.id ?? '')"
          :item="panel === 'edit' ? (selected ?? null) : null"
          :categories="inventory.categories"
          :day="inventory.as_of"
          :busy="busy"
          @save="save"
          @cancel="open(panel === 'edit' ? 'detail' : null)"
        />
        <AssetItemDetail
          v-else-if="panel === 'detail' && selected"
          :key="selected.id"
          :item="selected"
          :day="inventory.as_of"
          :busy="busy"
          :category-name="categories.get(selected.category_id)?.name ?? '其他'"
          @edit="open('edit')"
          @status="changeItem('PUT', '/status', { status: $event }, '状态已更新')"
          @valuation="changeItem('POST', '/valuations', $event, '估值已保存')"
        />
        <AssetCategories
          v-else-if="panel === 'categories'"
          :categories="inventory.categories"
          :busy="busy"
          @save="saveCategory"
          @remove="changeCategory($event, { method: 'DELETE' })"
        />
      </ModalPanel>
    </template>
  </section>
</template>

<style scoped>
.physical-metrics {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}
.physical-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.physical-filters {
  display: grid;
  grid-template-columns: minmax(0, 1.5fr) repeat(3, minmax(0, 1fr));
  gap: 10px;
  padding: 12px;
  background: var(--subtle);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
}
.physical-rows {
  list-style: none;
  margin: 14px 0 0;
  padding: 0;
}
.physical-row {
  width: 100%;
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  gap: 12px;
  align-items: center;
  padding: 12px 8px;
  text-align: left;
  color: var(--ink);
  background: transparent;
  border: 0;
  border-radius: 10px;
  box-shadow: none;
  transition: background-color 0.15s ease;
}
.physical-rows li + li {
  border-top: 1px solid var(--line);
}
.physical-row:enabled:hover,
.physical-row:focus-visible {
  background: var(--subtle);
  box-shadow: none;
}
.physical-item-label {
  min-width: 0;
  overflow-wrap: anywhere;
}
.physical-item-label strong {
  display: block;
  font-weight: 650;
}
.physical-item-cost {
  max-width: 150px;
  text-align: end;
  color: var(--brand);
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
.physical-item-cost strong {
  display: block;
  font-size: 15px;
  white-space: nowrap;
}
.physical-disclosure summary {
  cursor: pointer;
  font-weight: 650;
  list-style-position: outside;
  padding: 2px 0;
}
.physical-disclosure[open] summary {
  margin-bottom: 12px;
}
.physical-disclosure label {
  margin-bottom: 12px;
}
.physical-category-summary {
  margin: 0;
}
.physical-category-summary div {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: baseline;
  gap: 4px 14px;
  padding: 8px 0;
}
.physical-category-summary div + div {
  border-top: 1px solid var(--line);
}
.physical-category-summary dd {
  margin: 0;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}
.physical-assets :deep(.assets-actions) {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.physical-assets :deep(.assets-actions button) {
  margin: 0;
}
@media (max-width: 640px) {
  .physical-metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 8px;
  }
  .physical-metrics .primary {
    grid-column: 1 / -1;
  }
  .physical-filters {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 8px;
    padding: 10px;
  }
  .physical-filters > label:first-child,
  .physical-filters > label:last-child {
    grid-column: 1 / -1;
  }
  .physical-heading {
    flex-wrap: wrap;
  }
  .physical-actions {
    width: 100%;
  }
  .physical-actions button {
    flex: 1 1 0;
    min-height: 44px;
  }
  .physical-row {
    gap: 10px;
    padding: 11px 4px;
  }
  .physical-item-cost {
    max-width: 132px;
  }
  .physical-item-cost strong {
    font-size: 14px;
  }
}
@media (max-width: 480px) {
  .physical-assets :deep(.assets-actions) {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
