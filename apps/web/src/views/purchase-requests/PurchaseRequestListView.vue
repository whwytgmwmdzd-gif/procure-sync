<template>
  <el-card>
    <template #header>
      <div class="toolbar">
        <BusinessHeading code="01" title="物料申请" description="填写物料需求，提交审批并跟进处理意见。" />
        <el-button type="primary" @click="openDialog">新建申请</el-button>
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
      <el-table-column label="操作" width="130" fixed="right">
        <template #default="{ row }">
          <el-button v-if="row.status === 'draft' && row.applicantId === userStore.user?.id" size="small" type="primary" :disabled="loading" @click="submit(row)">
            提交
          </el-button>
          <el-button
            v-if="row.status === 'rejected' && row.applicantId === userStore.user?.id"
            size="small"
            type="warning"
            @click="editRejected(row)"
          >
            修改重提
          </el-button>
          <el-button
            v-if="row.status === 'approved'"
            size="small"
            type="warning"
            @click="createRfq(row)"
          >
            发起询价
          </el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dialogVisible" :title="editing ? `修改申请 ${editing.requestNo}` : '新建物料申请'" width="900px">
      <el-alert v-if="editing" :title="`驳回意见：${editing.approvals?.[0]?.comment || '历史单据未记录意见'}`" type="warning" :closable="false" />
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
                支持 Excel 批量导入，按物料编码匹配；预计金额 = 数量 × 预计单价
              </span>
              <div>
                <el-button link type="primary" @click="downloadTemplate">下载模板</el-button>
                <el-button link type="primary" :loading="importing" @click="triggerImport">
                  导入明细
                </el-button>
              </div>
            </div>
            <div v-for="(item, index) in form.items" :key="index" class="items__row">
              <el-select v-model="item.materialId" placeholder="选择物料" class="items__material">
                <el-option
                  v-for="material in materials"
                  :key="material.id"
                  :label="`${material.code} ${material.name}`"
                  :value="material.id"
                />
              </el-select>
              <div class="items__field">
                <span class="items__field-label">数量</span>
                <el-input-number v-model="item.quantity" :min="0.01" :precision="2" />
              </div>
              <div class="items__field">
                <span class="items__field-label">预计单价（元）</span>
                <el-input-number v-model="item.unitPrice" :min="0" :precision="2" />
              </div>
              <div class="items__field items__field--remark">
                <span class="items__field-label">备注</span>
                <el-input v-model="item.remark" placeholder="可选" />
              </div>
              <el-button link type="danger" @click="removeItem(index)">删除</el-button>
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
        <el-form-item label="预计金额">¥ {{ formatMoney(totalAmount) }}</el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" :disabled="importing" @click="createRequest">{{ editing ? '重新提交审批' : '保存草稿' }}</el-button>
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
  materialApi,
  purchaseRequestApi,
  rfqApi,
  type MaterialRecord,
  type PurchaseRequestRecord
} from '@/api/procurement'
import { formatMoney, statusTagType, statusText } from '@/utils/procurement'
import {
  downloadPurchaseRequestTemplate,
  parsePurchaseRequestImportFile
} from '@/utils/purchase-request-import'

/** 采购申请列表 */
const requests = ref<PurchaseRequestRecord[]>([])
/** 物料下拉数据 */
const materials = ref<MaterialRecord[]>([])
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

/** 预计总金额 */
const totalAmount = computed(() =>
  form.items.reduce((sum, item) => sum + item.quantity * item.unitPrice, 0)
)

/** 加载列表数据 */
async function loadData(): Promise<void> {
  loading.value = true
  try {
    const [requestData, materialData] = await Promise.all([
      purchaseRequestApi.list(),
      materialApi.list()
    ])
    requests.value = requestData.items
    materials.value = materialData.items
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

/** 复用原申请明细并保留备注供申请人修订 */
function editRejected(row: PurchaseRequestRecord): void {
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
      department: form.department,
      reason: form.reason,
      items: form.items
    }
    if (editing.value) await purchaseRequestApi.resubmit(editing.value.id, data)
    else await purchaseRequestApi.create(data)
    ElMessage.success(editing.value ? '申请已重新提交' : '草稿已保存')
    dialogVisible.value = false
    await loadData()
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
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
}

.items__hint {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}

.items__row {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: flex-end;
  margin-bottom: 8px;
}

.items__field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.items__field--remark {
  width: 160px;
}

.items__field-label {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}

.items__file-input {
  display: none;
}

.items__material { width: 220px; }

@media (max-width: 760px) {
  /* 标签放在上方，避免窄屏下明细被左侧标签挤成一列。 */
  .el-form-item { display: block; }
  .el-form-item :deep(.el-form-item__label) { width: auto !important; height: auto; line-height: 1.5; margin-bottom: 5px; }
  .items__toolbar { flex-wrap: wrap; gap: 4px; }
  .items__hint { line-height: 1.6; }
  .items__row { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); padding: 10px; border: 1px solid #dce6ea; border-radius: 8px; }
  .items__material { grid-column: 1 / -1; width: 100%; }
  .items__field, .items__field :deep(.el-input-number) { width: 100%; min-width: 0; }
  .items__row > .el-button { justify-self: end; }
}
</style>
