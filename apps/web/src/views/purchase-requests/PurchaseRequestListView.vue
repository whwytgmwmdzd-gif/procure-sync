<template>
  <el-card>
    <template #header>
      <div class="toolbar">
        <BusinessHeading code="01" title="物料申请" description="填写物料需求，提交审批并跟进处理意见。" />
        <el-button
          v-if="userStore.can('purchase-requests:create')"
          type="primary"
          @click="openDialog"
        >
          新建申请
        </el-button>
      </div>
    </template>

    <el-table v-loading="loading" :data="requests" border>
      <el-table-column prop="requestNo" label="申请单号" width="190" />
      <el-table-column prop="title" label="标题" min-width="180" />
      <el-table-column prop="department" label="部门" width="120" />
      <el-table-column prop="totalAmount" label="金额" width="120">
        <template #default="{ row }">¥ {{ formatMoney(row.totalAmount) }}</template>
      </el-table-column>
      <el-table-column label="状态" width="100">
        <template #default="{ row }">
          <el-tag :type="statusTagType(row.status)">{{ statusText(row.status) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="明细" min-width="200">
        <template #default="{ row }">
          <span>{{ row.items?.length ?? 0 }} 项：{{ itemSummary(row) }}</span>
        </template>
      </el-table-column>
      <el-table-column prop="applicant.displayName" label="申请人" min-width="110" />
      <el-table-column label="最近审批意见" min-width="160" show-overflow-tooltip>
        <template #default="{ row }">{{ row.approvals?.[0]?.comment || '—' }}</template>
      </el-table-column>
      <el-table-column label="操作" width="196" fixed="right">
        <template #default="{ row }">
          <el-button
            v-if="userStore.can('purchase-requests:edit') && (row.status === 'draft' || row.status === 'submitted') && row.applicantId === userStore.user?.id"
            size="small"
            :disabled="loading"
            @click="editRequest(row)"
          >
            修改
          </el-button>
          <el-button v-if="userStore.can('purchase-requests:submit') && row.status === 'draft' && row.applicantId === userStore.user?.id" size="small" type="primary" :disabled="loading" @click="submit(row)">
            提交
          </el-button>
          <el-button
            v-if="userStore.can('purchase-requests:submit') && row.status === 'rejected' && row.applicantId === userStore.user?.id"
            size="small"
            type="warning"
            plain
            @click="editRequest(row)"
          >
            修改重提
          </el-button>
          <el-button
            v-if="userStore.can('rfqs:create') && row.status === 'approved'"
            size="small"
            type="warning"
            plain
            @click="createRfq(row)"
          >
            发起询价
          </el-button>
          <el-button
            v-if="canDeleteRequest(row)"
            size="small"
            type="danger"
            plain
            @click="removeRequest(row)"
          >
            删除
          </el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dialogVisible" :title="editing ? `修改申请 ${editing.requestNo}` : '新建物料申请'" width="900px">
      <el-alert
        v-if="editing && editing.status === 'rejected'"
        :title="`驳回意见：${editing.approvals?.[0]?.comment || '历史单据未记录意见'}`"
        type="warning"
        :closable="false"
      />
      <el-alert
        v-else-if="editing && editing.status === 'submitted'"
        title="该申请正在等待审批，保存后将直接更新待审批内容，无需重新提交。"
        type="info"
        :closable="false"
      />
      <el-alert
        v-else-if="editing && editing.status === 'draft'"
        title="当前为草稿状态，保存修改后仍需点击“提交”才会进入审批。"
        type="info"
        :closable="false"
      />
      <el-form :model="form" label-width="90px">
        <el-form-item label="标题" required>
          <el-input v-model="form.title" placeholder="如 井下设备月度备件申请" />
        </el-form-item>
        <el-form-item label="申请部门">
          <el-input v-model="form.department" />
        </el-form-item>
        <el-form-item label="申请事由">
          <el-input v-model="form.reason" type="textarea" :rows="2" />
        </el-form-item>
        <el-form-item label="申请明细" required>
          <div class="items">
            <div class="items__toolbar">
              <span class="items__hint">
                支持 Excel 批量导入，按物料编码匹配；预估金额 = 数量 × 预估单价
                <span class="items__price-note">仅用于申请预算，最终价格以供应商报价为准</span>
                <span class="items__count">当前 {{ form.items.length }} 条明细</span>
              </span>
              <div>
                <el-button link type="primary" @click="downloadTemplate">下载模板</el-button>
                <el-button link type="primary" :loading="importing" @click="triggerImport">
                  导入明细
                </el-button>
              </div>
            </div>
            <div class="items__table">
              <div class="items__header" aria-hidden="true">
                <span>物料</span>
                <span>数量</span>
                <span>预估单价（选填）</span>
                <span>备注</span>
                <span>操作</span>
              </div>
              <div class="items__list">
                <div v-for="(item, index) in form.items" :key="index" class="items__row">
                  <div class="items__field items__field--material">
                    <span class="items__field-label">物料</span>
                    <el-select
                      v-model="item.materialId"
                      aria-label="选择物料"
                      placeholder="选择物料"
                      class="items__material"
                    >
                      <el-option
                        v-for="material in materials"
                        :key="material.id"
                        :label="`${material.code} ${material.name}`"
                        :value="material.id"
                      />
                    </el-select>
                  </div>
                  <div class="items__field">
                    <span class="items__field-label">数量</span>
                    <el-input-number
                      v-model="item.quantity"
                      aria-label="申请数量"
                      :min="0.01"
                      :precision="2"
                    />
                  </div>
                  <div class="items__field">
                    <span class="items__field-label">预估单价（选填）</span>
                    <el-input-number
                      v-model="item.unitPrice"
                      aria-label="预估单价（选填）"
                      :min="0"
                      :precision="2"
                    />
                  </div>
                  <div class="items__field items__field--remark">
                    <span class="items__field-label">备注</span>
                    <el-input v-model="item.remark" aria-label="明细备注" placeholder="可选" />
                  </div>
                  <el-button
                    class="items__remove"
                    link
                    type="danger"
                    :aria-label="`删除第 ${index + 1} 条明细`"
                    @click="removeItem(index)"
                  >
                    删除
                  </el-button>
                  <div v-if="stockMap.get(item.materialId)" class="items__stock">
                    <span>当前库存
                      <strong>{{ formatQuantity(stockMap.get(item.materialId)?.balance) }} {{ stockMap.get(item.materialId)?.unit }}</strong>
                    </span>
                    <span>待入库
                      <strong>{{ formatQuantity(stockMap.get(item.materialId)?.pendingInbound) }} {{ stockMap.get(item.materialId)?.unit }}</strong>
                    </span>
                    <span>安全库存
                      <strong>
                        {{ stockMap.get(item.materialId)?.safetyStock == null
                          ? '未设置'
                          : `${formatQuantity(stockMap.get(item.materialId)?.safetyStock)} ${stockMap.get(item.materialId)?.unit}` }}
                      </strong>
                    </span>
                    <span
                      class="items__stock-suggestion"
                      :class="{ 'is-warning': Number(stockMap.get(item.materialId)?.suggestedPurchase) > 0 }"
                    >
                      {{ stockMap.get(item.materialId)?.safetyStock == null
                        ? '请按实际需求填写'
                        : Number(stockMap.get(item.materialId)?.suggestedPurchase) > 0
                          ? `建议申请 ${formatQuantity(stockMap.get(item.materialId)?.suggestedPurchase)} ${stockMap.get(item.materialId)?.unit}`
                          : '库存与待入库已覆盖安全线' }}
                    </span>
                    <el-button
                      v-if="Number(stockMap.get(item.materialId)?.suggestedPurchase) > 0"
                      link
                      type="primary"
                      @click="applySuggestedQuantity(item, stockMap.get(item.materialId))"
                    >
                      填入建议
                    </el-button>
                  </div>
                </div>
              </div>
            </div>
            <el-button link type="primary" @click="addItem">+ 添加明细</el-button>
            <input
              ref="importFileInput"
              class="items__file-input"
              type="file"
              accept=".xlsx,.xls"
              @change="handleImportFile"
            />
          </div>
        </el-form-item>
        <el-form-item label="预估金额">¥ {{ formatMoney(totalAmount) }}</el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" :disabled="importing" @click="createRequest">
          {{ editing ? (editing.status === 'rejected' ? '重新提交审批' : '保存修改') : '保存草稿' }}
        </el-button>
      </template>
    </el-dialog>
  </el-card>
</template>

<script setup lang="ts">
import BusinessHeading from '@/components/business-heading.vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { computed, h, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useUserStore } from '@/stores/user'

import {
  inventoryApi,
  materialApi,
  purchaseRequestApi,
  rfqApi,
  type InventorySummaryRecord,
  type MaterialRecord,
  type PurchaseRequestRecord
} from '@/api/procurement'
import { formatMoney, formatQuantity, statusTagType, statusText } from '@/utils/procurement'
import {
  downloadPurchaseRequestTemplate,
  parsePurchaseRequestImportFile
} from '@/utils/purchase-request-import'

/** 采购申请列表 */
const requests = ref<PurchaseRequestRecord[]>([])
/** 物料下拉数据 */
const materials = ref<MaterialRecord[]>([])
/** 物料当前库存、待入库与补库建议 */
const inventorySummary = ref<InventorySummaryRecord[]>([])
/** 列表加载状态 */
const loading = ref(false)
/** 弹窗显示状态 */
const dialogVisible = ref(false)
/** 保存按钮加载状态 */
const saving = ref(false)
/** 明细文件导入状态 */
const importing = ref(false)
/** 隐藏的 Excel 文件选择框 */
const importFileInput = ref<HTMLInputElement>()
/** 新建申请表单 */
const form = reactive({
  title: '',
  department: '',
  reason: '',
  items: [{ materialId: '', quantity: 1, unitPrice: 0, remark: '' }]
})

const router = useRouter()
/** 当前申请人只可提交本人单据 */
const userStore = useUserStore()
/** 重提时保留原单号及退回意见 */
const editing = ref<PurchaseRequestRecord>()

/** 按物料 ID 关联库存汇总，供申请明细展示和填入建议数量 */
const stockMap = computed(
  () => new Map(inventorySummary.value.map((item) => [item.materialId, item]))
)

/** 预计总金额 */
const totalAmount = computed(() =>
  form.items.reduce((sum, item) => sum + item.quantity * item.unitPrice, 0)
)

/** 加载列表数据 */
async function loadData(): Promise<void> {
  loading.value = true
  try {
    const [requestData, materialData, stockData] = await Promise.all([
      purchaseRequestApi.list(),
      materialApi.list(),
      userStore.can('inventory:view') ? inventoryApi.summary() : Promise.resolve(null)
    ])
    requests.value = requestData.items
    materials.value = materialData.items
    inventorySummary.value = stockData?.items ?? []
  } finally {
    loading.value = false
  }
}

/** 打开新建弹窗 */
function openDialog(): void {
  editing.value = undefined
  Object.assign(form, {
    title: '',
    department: '',
    reason: '',
    items: [{ materialId: '', quantity: 1, unitPrice: 0, remark: '' }]
  })
  dialogVisible.value = true
}

/** 打开修改弹窗，复用原申请字段与明细供申请人修订 */
function editRequest(row: PurchaseRequestRecord): void {
  editing.value = row
  Object.assign(form, {
    title: row.title, department: row.department || '', reason: row.reason || '',
    items: row.items.map(item => ({ materialId: item.materialId, quantity: Number(item.quantity), unitPrice: Number(item.unitPrice), remark: item.remark || '' }))
  })
  dialogVisible.value = true
}

/** 添加明细行 */
function addItem(): void {
  form.items.push({ materialId: '', quantity: 1, unitPrice: 0, remark: '' })
}

/**
 * 将库存建议写入当前明细，仅由用户主动点击触发
 * @param item 当前申请明细
 * @param stock 物料库存汇总
 */
function applySuggestedQuantity(
  item: { quantity: number },
  stock?: InventorySummaryRecord
): void {
  if (!stock) return
  item.quantity = Math.max(Number(stock.suggestedPurchase.toFixed(2)), 0.01)
}

/** 下载批量导入模板 */
function downloadTemplate(): void {
  downloadPurchaseRequestTemplate(materials.value)
  ElMessage.success('模板已下载')
}

/** 打开本地文件选择框 */
function triggerImport(): void {
  importFileInput.value?.click()
}

/**
 * 读取并校验 Excel 中的申请明细
 * @param event 文件选择框变更事件
 */
async function handleImportFile(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) {
    return
  }
  if (!materials.value.length) {
    ElMessage.warning('物料数据尚未加载，请稍后重试')
    return
  }

  importing.value = true
  try {
    const result = await parsePurchaseRequestImportFile(file, materials.value)
    if (result.errors.length) {
      const visibleErrors = result.errors.slice(0, 10)
      const errorNodes = visibleErrors.map((message) => h('div', message))
      if (result.errors.length > visibleErrors.length) {
        errorNodes.push(h('div', `另有 ${result.errors.length - visibleErrors.length} 条错误未显示`))
      }
      void ElMessageBox.alert(
        h('div', { style: 'line-height: 1.8; max-height: 240px; overflow: auto' }, errorNodes),
        '导入失败',
        { type: 'error', confirmButtonText: '知道了' }
      )
      return
    }
    form.items = result.items.map((item) => ({
      materialId: item.materialId,
      quantity: item.quantity,
      unitPrice: item.unitPrice,
      remark: item.remark ?? ''
    }))
    ElMessage.success(`已导入 ${result.items.length} 条申请明细`)
  } catch {
    ElMessage.error('文件解析失败，请检查文件格式或重新下载模板')
  } finally {
    importing.value = false
  }
}

/**
 * 删除明细行
 * @param index 行下标
 */
function removeItem(index: number): void {
  if (form.items.length > 1) {
    form.items.splice(index, 1)
  }
}

/** 创建采购申请 */
async function createRequest(): Promise<void> {
  if (!form.title.trim()) {
    ElMessage.warning('请填写申请标题')
    return
  }
  if (form.items.some((item) => !item.materialId)) {
    ElMessage.warning('请为每条明细选择物料')
    return
  }

  saving.value = true
  try {
    const data = {
      title: form.title.trim(),
      department: form.department.trim(),
      reason: form.reason.trim(),
      items: form.items
    }
    let successMessage = '草稿已保存'
    if (editing.value) {
      // 驳回件继续走“修改重提”；草稿与待审批件原地保存并保持当前状态。
      if (editing.value.status === 'rejected') {
        await purchaseRequestApi.resubmit(editing.value.id, data)
        successMessage = '申请已重新提交'
      } else {
        await purchaseRequestApi.update(editing.value.id, data)
        successMessage = '申请已更新'
      }
    } else {
      await purchaseRequestApi.create(data)
    }
    ElMessage.success(successMessage)
    dialogVisible.value = false
    await loadData()
  } catch {
    // 请求拦截器已展示服务端错误，保留弹窗与当前输入便于修正。
  } finally {
    saving.value = false
  }
}

/**
 * 提交申请
 * @param row 申请记录
 */
async function submit(row: PurchaseRequestRecord): Promise<void> {
  await purchaseRequestApi.submit(row.id)
  ElMessage.success('已提交')
  await loadData()
}

/**
 * 判断当前账号能否删除某条申请
 * @param row 采购申请记录
 * @returns 是否显示删除按钮
 */
function canDeleteRequest(row: PurchaseRequestRecord): boolean {
  if (!userStore.can('purchase-requests:delete')) return false
  if (row.status !== 'draft' && row.status !== 'rejected') return false
  return userStore.isAdmin || row.applicantId === userStore.user?.id
}

/**
 * 确认后删除申请
 * @param row 采购申请记录
 */
async function removeRequest(row: PurchaseRequestRecord): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确定删除申请“${row.requestNo} ${row.title}”吗？删除后无法恢复。`,
      '删除申请',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  await purchaseRequestApi.remove(row.id)
  ElMessage.success('申请已删除')
  await loadData()
}

/**
 * 发起询价
 * @param row 申请记录
 */
async function createRfq(row: PurchaseRequestRecord): Promise<void> {
  await rfqApi.create({ requestId: row.id, title: `${row.title} 询价` })
  ElMessage.success('询价单已创建')
  await router.push('/rfqs')
}

/**
 * 汇总申请明细用于列表展示
 * @param row 申请记录
 * @returns 明细摘要
 */
function itemSummary(row: PurchaseRequestRecord): string {
  return row.items
    .slice(0, 2)
    .map((item) => `${item.material?.name ?? '物料'}×${item.quantity}`)
    .join('、')
}

onMounted(loadData)
</script>

<style scoped>
.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.items {
  width: 100%;
}

.items__toolbar {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}

.items__hint {
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.7;
}

.items__price-note {
  display: block;
  color: var(--el-text-color-secondary);
}

.items__count {
  display: inline-flex;
  margin-left: 8px;
  padding: 0 8px;
  color: var(--el-color-primary);
  background: var(--el-color-primary-light-9);
  border-radius: 999px;
  white-space: nowrap;
}

.items__table {
  overflow: hidden;
  margin-bottom: 8px;
  background: var(--el-bg-color);
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 10px;
}

.items__header,
.items__row {
  display: grid;
  grid-template-columns:
    minmax(180px, 1.4fr)
    minmax(128px, 0.8fr)
    minmax(148px, 1fr)
    minmax(130px, 1fr)
    54px;
  gap: 12px;
  align-items: center;
}

.items__header {
  padding: 9px 12px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  background: var(--el-fill-color-light);
  border-bottom: 1px solid var(--el-border-color-lighter);
}

.items__list {
  max-height: clamp(220px, 38vh, 360px);
  overflow-y: auto;
  overscroll-behavior: contain;
  scrollbar-gutter: stable;
}

.items__row {
  padding: 8px 12px;
  border-bottom: 1px solid var(--el-border-color-lighter);
}

.items__row:last-child {
  border-bottom: 0;
}

.items__row:nth-child(even) {
  background: var(--el-fill-color-lighter);
}

.items__stock {
  grid-column: 1 / -1;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 14px;
  padding: 8px 10px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.5;
  background: var(--el-fill-color-light);
  border-radius: 7px;
}

.items__stock strong {
  color: var(--el-text-color-primary);
  font-weight: 600;
}

.items__stock-suggestion.is-warning {
  color: var(--el-color-warning);
  font-weight: 600;
}

.items__field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.items__field--remark {
  width: auto;
}

.items__field-label {
  display: none;
  color: var(--el-text-color-secondary);
  font-size: 12px;
}

.items__field :deep(.el-input-number),
.items__field :deep(.el-input) {
  width: 100%;
}

.items__file-input {
  display: none;
}

.items__material {
  width: 100%;
}

.items__remove {
  justify-self: center;
}

@media (max-width: 760px) {
  .el-form-item { display: block; }
  .el-form-item :deep(.el-form-item__label) { width: auto !important; height: auto; line-height: 1.5; margin-bottom: 5px; }
  .items__toolbar { flex-wrap: wrap; gap: 4px; }
  .items__hint { line-height: 1.6; }
  .items__count { margin-left: 4px; }
  .items__table { overflow: visible; background: transparent; border: 0; border-radius: 0; }
  .items__header { display: none; }
  .items__list { max-height: clamp(300px, 52vh, 520px); padding: 2px; }
  .items__row {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px;
    margin-bottom: 10px;
    padding: 12px;
    background: var(--el-bg-color);
    border: 1px solid var(--el-border-color-lighter);
    border-radius: 9px;
  }
  .items__row:last-child { margin-bottom: 0; border-bottom: 1px solid var(--el-border-color-lighter); }
  .items__row:nth-child(even) { background: var(--el-bg-color); }
  .items__field--material { grid-column: 1 / -1; }
  .items__field--remark { grid-column: 1 / 2; }
  .items__field-label { display: block; }
  .items__field, .items__field :deep(.el-input-number) { width: 100%; min-width: 0; }
  .items__remove { align-self: end; justify-self: end; margin-bottom: 2px; }
}
</style>
