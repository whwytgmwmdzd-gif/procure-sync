<template>
  <el-card>
    <template #header>
      <div class="toolbar">
        <BusinessHeading code="03" title="供应商报价与比价" description="比较同一询价单的供应商报价，选定后生成采购订单。" />
        <div class="toolbar-actions">
          <el-select
            v-model="selectedRfqId"
            class="rfq-filter"
            filterable
            clearable
            placeholder="按询价单筛选"
            aria-label="按询价单筛选"
            @change="applyRfqFilter"
          >
            <el-option label="全部询价单" value="" />
            <el-option
              v-for="rfq in allRfqs"
              :key="rfq.id"
              :label="`${rfq.rfqNo} · ${rfq.title}`"
              :value="rfq.id"
            />
          </el-select>
          <el-button
            v-if="userStore.can('quotations:create')"
            type="primary"
            @click="openDialog()"
          >
            录入报价
          </el-button>
        </div>
      </div>
    </template>

    <el-table v-loading="loading" :data="quotations" border>
      <el-table-column prop="quotationNo" label="报价单号" width="190" />
      <el-table-column label="询价单" min-width="180">
        <template #default="{ row }">{{ row.rfq?.title ?? '-' }}</template>
      </el-table-column>
      <el-table-column label="供应商" min-width="180">
        <template #default="{ row }">{{ row.supplier?.name ?? '-' }}</template>
      </el-table-column>
      <el-table-column label="报价金额" width="140">
        <template #default="{ row }">
          <span>¥ {{ formatMoney(row.totalAmount) }}</span>
          <el-tag v-if="row.status !== 'rejected' && Number(row.totalAmount) === lowestPrices.get(row.rfqId)" size="small" type="success" class="lowest">
            最低价
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="状态" width="100">
        <template #default="{ row }">
          <el-tag :type="statusTagType(row.status)">{{ quotationStatusText(row.status) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="有效期" width="150">
        <template #default="{ row }">{{ formatDateTime(row.validUntil) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="300" fixed="right">
        <template #default="{ row }">
          <el-button
            v-if="userStore.can('quotations:select') && row.status === 'submitted'"
            size="small"
            type="success"
            :loading="selectingId === row.id"
            :disabled="selectedRfqIds.has(row.rfqId) || Boolean(selectingId)"
            @click="selectQuotation(row)"
          >
            {{ selectedRfqIds.has(row.rfqId) ? '已选其他报价' : '选中' }}
          </el-button>
          <el-button
            v-if="userStore.can('quotations:reject') && row.status === 'submitted'"
            size="small"
            type="danger"
            :disabled="Boolean(selectingId)"
            @click="rejectQuotation(row)"
          >
            淘汰
          </el-button>
          <el-button
            v-if="userStore.can('quotations:edit') && row.status === 'submitted'"
            size="small"
            :disabled="Boolean(selectingId)"
            @click="openDialog(row)"
          >
            修改
          </el-button>
          <el-button
            v-if="userStore.can('quotations:delete') && row.status !== 'selected' && !row.purchaseOrder"
            size="small"
            type="danger"
            plain
            :disabled="Boolean(selectingId)"
            @click="removeQuotation(row)"
          >
            删除
          </el-button>
          <el-button
            v-if="userStore.can('orders:create') && row.status === 'selected' && !row.purchaseOrder"
            size="small"
            type="primary"
            :disabled="Boolean(selectingId)"
            @click="createOrder(row)"
          >
            生成订单
          </el-button>
          <el-link
            v-if="row.purchaseOrder && userStore.can('orders:view')"
            type="primary"
            @click="router.push('/orders')"
          >
            已生成订单
          </el-link>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dialogVisible" :title="editing ? '修改供应商报价' : '录入供应商报价'" width="560px">
      <el-form :model="form" label-width="100px">
        <el-form-item label="询价单" required>
          <el-select v-model="form.rfqId" placeholder="选择询价单" style="width: 100%" :disabled="Boolean(editing)">
            <el-option
              v-for="rfq in selectableRfqs"
              :key="rfq.id"
              :label="`${rfq.rfqNo} ${rfq.title}`"
              :value="rfq.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="供应商" required>
          <el-select v-model="form.supplierId" placeholder="选择供应商" style="width: 100%" :disabled="Boolean(editing)">
            <el-option
              v-for="supplier in selectableSuppliers"
              :key="supplier.id"
              :label="supplier.name"
              :value="supplier.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="报价金额" required>
          <el-input-number v-model="form.totalAmount" :min="0" :precision="2" />
        </el-form-item>
        <el-form-item label="有效期">
          <el-date-picker
            v-model="form.validUntil"
            type="date"
            value-format="YYYY-MM-DD"
            style="width: 100%"
          />
          <p class="validity-hint" :class="{ 'is-warning': validityBeforeDeadline }">
            <template v-if="selectedRfqDeadline">
              询价截止日期为 {{ selectedRfqDeadline }}，报价有效期可以晚于该日期；早于截止日期时保存前会提醒确认。
            </template>
            <template v-else>
              报价有效期可以晚于询价截止日期；早于截止日期时保存前会提醒确认。
            </template>
          </p>
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="form.remark" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="createQuotation">保存</el-button>
      </template>
    </el-dialog>
  </el-card>
</template>

<script setup lang="ts">
import BusinessHeading from '@/components/business-heading.vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import {
  orderApi,
  quotationApi,
  rfqApi,
  supplierApi,
  type QuotationRecord,
  type RfqRecord,
  type SupplierRecord
} from '@/api/procurement'
import { useUserStore } from '@/stores/user'
import { formatDateTime, formatMoney, statusTagType, statusText } from '@/utils/procurement'

/** 当前登录会话，用于按按钮权限显示操作 */
const userStore = useUserStore()
/** 报价列表 */
const quotations = ref<QuotationRecord[]>([])
/** 全部询价单，供列表筛选下拉使用 */
const allRfqs = ref<RfqRecord[]>([])
/** 询价单下拉数据 */
const rfqs = ref<RfqRecord[]>([])
/** 供应商下拉数据 */
const suppliers = ref<SupplierRecord[]>([])
/** 列表加载状态 */
const loading = ref(false)
/** 弹窗显示状态 */
const dialogVisible = ref(false)
/** 正在修改的报价，空值表示新建 */
const editing = ref<QuotationRecord>()
/** 保存按钮加载状态 */
const saving = ref(false)
/** 正在提交选中的报价 ID，用于锁定同一询价单的其他操作 */
const selectingId = ref<string>()
/** 新建或修改报价表单 */
const form = reactive({
  rfqId: '',
  supplierId: '',
  totalAmount: 0,
  validUntil: '',
  remark: ''
})

const route = useRoute()
const router = useRouter()
/** 当前选中的询价单筛选条件，空值表示查看全部 */
const selectedRfqId = ref<string | undefined>(
  typeof route.query.rfqId === 'string' ? route.query.rfqId : undefined
)

/** 编辑时保留当前询价，避免已关闭询价不在可录入列表中导致回显为空 */
const selectableRfqs = computed(() => {
  const list = [...rfqs.value]
  if (editing.value?.rfq && !list.some((item) => item.id === editing.value?.rfqId)) {
    list.push(editing.value.rfq)
  }
  return list
})

/** 编辑时保留当前供应商，避免停用供应商导致回显为空 */
const selectableSuppliers = computed(() => {
  const list = [...suppliers.value]
  if (editing.value?.supplier && !list.some((item) => item.id === editing.value?.supplierId)) {
    list.push(editing.value.supplier)
  }
  return list
})

/** 当前表单选中的询价单，用于为报价有效期提供参考 */
const selectedRfq = computed(() =>
  selectableRfqs.value.find((item) => item.id === form.rfqId)
)

/** 当前询价截止日期，统一截取日期部分以避免时区小时造成误判 */
const selectedRfqDeadline = computed(() => selectedRfq.value?.deadline?.slice(0, 10) ?? '')

/** 有效期是否早于询价截止日期；仅提醒确认，不阻止业务保存 */
const validityBeforeDeadline = computed(
  () =>
    Boolean(form.validUntil) &&
    Boolean(selectedRfqDeadline.value) &&
    form.validUntil < selectedRfqDeadline.value
)

/** 分询价单比较有效报价，同价供应商并列显示 */
const lowestPrices = computed(() => {
  const prices = new Map<string, number>()
  for (const item of quotations.value) {
    if (item.status !== 'rejected') prices.set(item.rfqId, Math.min(prices.get(item.rfqId) ?? Infinity, Number(item.totalAmount)))
  }
  return prices
})

/** 已有选中报价的询价单集合，用于避免再次选择其他供应商 */
const selectedRfqIds = computed(
  () =>
    new Set(
      quotations.value
        .filter((item) => item.status === 'selected')
        .map((item) => item.rfqId)
    )
)

/**
 * 报价状态文案：淘汰状态在报价场景中比“已驳回”更准确
 * @param status 报价状态
 * @returns 当前报价场景下的状态名称
 */
function quotationStatusText(status: string): string {
  return status === 'rejected' ? '已淘汰' : statusText(status)
}

/** 加载报价、询价单与供应商 */
async function loadData(): Promise<void> {
  loading.value = true
  try {
    const rfqId = selectedRfqId.value || undefined
    const [quotationData, rfqData, supplierData] = await Promise.all([
      quotationApi.list(rfqId),
      rfqApi.list(),
      supplierApi.list()
    ])
    quotations.value = quotationData.items
    allRfqs.value = rfqData.items
    rfqs.value = rfqData.items.filter((item) => ['sent', 'quoting'].includes(item.status))
    suppliers.value = supplierData.items.filter((item) => item.status === 'enabled')
  } finally {
    loading.value = false
  }
}

/** 切换询价单筛选条件后刷新列表并同步地址栏，刷新页面时保持当前筛选。 */
async function applyRfqFilter(): Promise<void> {
  const rfqId = selectedRfqId.value?.trim() || undefined
  selectedRfqId.value = rfqId
  await router.replace({
    query: {
      ...route.query,
      rfqId: rfqId || undefined
    }
  })
  await loadData()
}

/**
 * 打开报价弹窗
 * @param row 传入表示修改，不传表示新建
 */
function openDialog(row?: QuotationRecord): void {
  editing.value = row
  const rfqId = row?.rfqId ?? (typeof route.query.rfqId === 'string' ? route.query.rfqId : '')
  Object.assign(form, {
    rfqId: selectableRfqs.value.some((item) => item.id === rfqId) ? rfqId : '',
    supplierId: row?.supplierId ?? '',
    totalAmount: row ? Number(row.totalAmount) : 0,
    validUntil: row?.validUntil ? row.validUntil.slice(0, 10) : '',
    remark: row?.remark ?? ''
  })
  dialogVisible.value = true
}

/** 创建或修改报价 */
async function createQuotation(): Promise<void> {
  if ((!editing.value && (!form.rfqId || !form.supplierId)) || form.totalAmount <= 0) {
    ElMessage.warning('请选择询价单、供应商并填写报价金额')
    return
  }

  if (validityBeforeDeadline.value) {
    try {
      await ElMessageBox.confirm(
        `报价有效期 ${form.validUntil} 早于询价截止日期 ${selectedRfqDeadline.value}，报价可能在询价结束前失效。确定仍要保存吗？`,
        '确认报价有效期',
        {
          type: 'warning',
          confirmButtonText: '仍然保存',
          cancelButtonText: '返回修改'
        }
      )
    } catch {
      return
    }
  }

  saving.value = true
  try {
    if (editing.value) {
      await quotationApi.update(editing.value.id, {
        totalAmount: form.totalAmount,
        validUntil: form.validUntil || null,
        remark: form.remark
      })
      ElMessage.success('报价已更新')
    } else {
      await quotationApi.create({ ...form, validUntil: form.validUntil || undefined })
      ElMessage.success('报价已录入')
    }
    dialogVisible.value = false
    await loadData()
  } finally {
    saving.value = false
  }
}

/**
 * 确认后删除未生成订单的报价
 * @param row 报价记录
 */
async function removeQuotation(row: QuotationRecord): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确定删除报价“${row.quotationNo}”吗？已选中的报价不能删除。`,
      '删除报价',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  await quotationApi.remove(row.id)
  ElMessage.success('报价已删除')
  await loadData()
}

/**
 * 选中报价
 * @param row 报价记录
 */
async function selectQuotation(row: QuotationRecord): Promise<void> {
  if (selectingId.value) return
  try {
    await ElMessageBox.confirm(
      `选中 ${row.supplier?.name || row.quotationNo} 的报价后，同一询价单的其他报价将自动淘汰，且不能更换。确定选中吗？`,
      '确认选中报价',
      {
        type: 'warning',
        confirmButtonText: '确认选中',
        cancelButtonText: '再比较一下'
      }
    )
  } catch {
    return
  }

  selectingId.value = row.id
  try {
    await quotationApi.select(row.id)
    ElMessage.success('已选中该报价，其他报价已自动淘汰')
    await loadData()
  } finally {
    selectingId.value = undefined
  }
}

/**
 * 淘汰报价
 * @param row 报价记录
 */
async function rejectQuotation(row: QuotationRecord): Promise<void> {
  await quotationApi.reject(row.id)
  ElMessage.success('已淘汰')
  await loadData()
}

/**
 * 生成采购订单
 * @param row 报价记录
 */
async function createOrder(row: QuotationRecord): Promise<void> {
  await orderApi.fromQuotation(row.id)
  ElMessage.success('采购订单已生成')
  await router.push('/orders')
}

onMounted(loadData)
</script>

<style scoped>
.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.rfq-filter {
  width: 280px;
}

.lowest {
  margin-left: 6px;
}

.validity-hint {
  width: 100%;
  margin: 6px 0 0;
  color: var(--ps-muted);
  font-size: 12px;
  line-height: 1.6;
}

.validity-hint.is-warning {
  color: var(--el-color-warning);
}

@media (max-width: 760px) {
  .rfq-filter {
    width: 100%;
  }
}
</style>
