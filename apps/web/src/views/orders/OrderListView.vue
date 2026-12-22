<template>
  <el-card>
    <template #header>
      <div class="toolbar">
        <BusinessHeading code="04" title="采购订单" description="核对订单金额与预计到货日期，确认订单后办理入库。" />
        <el-button
          v-if="userStore.can('quotations:view')"
          type="primary"
          @click="router.push('/quotations')"
        >
          去报价生成订单
        </el-button>
      </div>
    </template>

    <el-table v-loading="loading" :data="orders" border>
      <el-table-column prop="orderNo" label="订单号" width="190" />
      <el-table-column label="供应商" min-width="180">
        <template #default="{ row }">{{ row.supplier?.name ?? '-' }}</template>
      </el-table-column>
      <el-table-column label="金额" width="130">
        <template #default="{ row }">¥ {{ formatMoney(row.totalAmount) }}</template>
      </el-table-column>
      <el-table-column label="状态" width="100">
        <template #default="{ row }">
          <el-tag :type="statusTagType(row.status)">{{ statusText(row.status) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="预计到货" width="190">
        <template #default="{ row }">{{ formatDateTime(row.expectedDate) }}</template>
      </el-table-column>
      <el-table-column label="明细" min-width="220">
        <template #default="{ row }">{{ itemSummary(row) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="220" fixed="right">
        <template #default="{ row }">
          <el-button
            v-if="userStore.can('orders:confirm') && row.status === 'draft'"
            size="small"
            type="primary"
            @click="confirmOrder(row)"
          >
            确认订单
          </el-button>
          <el-button
            v-if="userStore.can('orders:edit') && row.status === 'draft'"
            size="small"
            @click="openEditDialog(row)"
          >
            修改
          </el-button>
          <el-button
            v-if="userStore.can('orders:delete') && row.status === 'draft'"
            size="small"
            type="danger"
            plain
            @click="removeOrder(row)"
          >
            删除
          </el-button>
          <el-button
            v-if="userStore.can('orders:receive') && row.status === 'confirmed'"
            size="small"
            type="success"
            @click="openReceiveDialog(row)"
          >
            采购入库
          </el-button>
          <el-button
            v-if="
              userStore.can('invoices:create') &&
              userStore.can('invoices:view') &&
              ['received', 'invoiced'].includes(row.status) &&
              Number(row.billableAmount) > 0
            "
            size="small"
            type="warning"
            @click="goInvoice(row)"
          >
            登记发票
          </el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="editVisible" title="修改采购订单" width="860px" :close-on-click-modal="false">
      <el-form :model="form" label-width="100px">
        <el-alert
          v-if="usesStoredOrderAmount"
          :title="`该报价单仅记录整单金额 ¥${formatMoney(fallbackOrderAmount)}，明细单价未提供。未修改分项单价前，订单金额沿用整单报价。`"
          type="info"
          :closable="false"
          class="order-price-alert"
        />
        <el-form-item label="供应商" required>
          <el-select v-model="form.supplierId" placeholder="选择供应商" style="width: 100%">
            <el-option
              v-for="supplier in selectableSuppliers"
              :key="supplier.id"
              :label="supplier.name"
              :value="supplier.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="预计到货日期">
          <el-date-picker
            v-model="form.expectedDate"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="选择日期"
            style="width: 100%"
          />
        </el-form-item>
        <el-form-item label="订单明细" required>
          <div class="order-items">
            <div class="order-items__head" aria-hidden="true">
              <span>物料</span>
              <span>数量</span>
              <span>单价（元）</span>
              <span>备注</span>
              <span>操作</span>
            </div>
            <div v-for="(item, index) in form.items" :key="index" class="order-items__row">
              <el-select v-model="item.materialId" placeholder="选择物料" filterable>
                <el-option
                  v-for="material in materials"
                  :key="material.id"
                  :label="`${material.code} ${material.name}`"
                  :value="material.id"
                />
              </el-select>
              <el-input-number v-model="item.quantity" :min="0.0001" :precision="4" />
              <el-input-number
                v-model="item.unitPrice"
                :min="0"
                :precision="2"
                @change="enableDetailedPricing"
              />
              <el-input v-model="item.remark" placeholder="可选" />
              <el-button
                link
                type="danger"
                :disabled="form.items.length <= 1"
                @click="removeItem(index)"
              >
                删除
              </el-button>
            </div>
            <el-button link type="primary" @click="addItem">+ 添加明细</el-button>
          </div>
        </el-form-item>
        <el-form-item label="订单金额">¥ {{ formatMoney(editTotalAmount) }}</el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="saveOrder">保存修改</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="receiveVisible" title="确认采购入库" width="760px" :close-on-click-modal="false">
      <el-alert
        title="确认后会将以下物料数量整单写入库存流水，并更新为已入库。"
        type="info"
        :closable="false"
        class="receive-alert"
      />
      <el-table :data="inboundPreviewRows" border>
        <el-table-column label="物料" min-width="220">
          <template #default="{ row }">
            {{ row.code ? `${row.code} ` : '' }}{{ row.name || '未命名物料' }}
          </template>
        </el-table-column>
        <el-table-column label="本单入库" width="130">
          <template #default="{ row }">
            {{ formatQuantity(row.quantity) }} {{ row.unit }}
          </template>
        </el-table-column>
        <el-table-column label="当前库存" width="130">
          <template #default="{ row }">
            {{ row.balance == null ? '—' : `${formatQuantity(row.balance)} ${row.unit}` }}
          </template>
        </el-table-column>
        <el-table-column label="入库后库存" width="140">
          <template #default="{ row }">
            {{ row.balance == null ? '—' : `${formatQuantity(row.balance + row.quantity)} ${row.unit}` }}
          </template>
        </el-table-column>
      </el-table>
      <template #footer>
        <el-button @click="receiveVisible = false">取消</el-button>
        <el-button
          type="success"
          :loading="receiving"
          :disabled="!inboundPreviewRows.length"
          @click="confirmReceiveOrder"
        >
          确认入库
        </el-button>
      </template>
    </el-dialog>
  </el-card>
</template>

<script setup lang="ts">
import BusinessHeading from '@/components/business-heading.vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

import {
  inventoryApi,
  materialApi,
  orderApi,
  supplierApi,
  type InventorySummaryRecord,
  type MaterialRecord,
  type OrderRecord,
  type SupplierRecord
} from '@/api/procurement'
import { useUserStore } from '@/stores/user'
import {
  formatDateTime,
  formatMoney,
  formatQuantity,
  statusTagType,
  statusText
} from '@/utils/procurement'

/** 订单明细编辑行 */
interface EditableOrderItem {
  /** 物料 ID */
  materialId: string
  /** 采购数量 */
  quantity: number
  /** 采购单价 */
  unitPrice: number
  /** 明细备注 */
  remark: string
}

/** 采购入库确认弹窗中的物料明细 */
interface InboundPreviewRow {
  /** 物料 ID */
  materialId: string
  /** 物料编码快照 */
  code: string
  /** 物料名称快照 */
  name: string
  /** 计量单位快照 */
  unit: string
  /** 本单入库数量，重复物料会合并 */
  quantity: number
  /** 入库前当前库存，无库存查看权限时为空 */
  balance: number | null
}

/** 当前登录会话，用于按按钮权限显示操作 */
const userStore = useUserStore()
/** 订单列表 */
const orders = ref<OrderRecord[]>([])
/** 供应商下拉数据 */
const suppliers = ref<SupplierRecord[]>([])
/** 物料下拉数据 */
const materials = ref<MaterialRecord[]>([])
/** 当前库存、待入库与补库建议，用于入库前后对比 */
const inventorySummary = ref<InventorySummaryRecord[]>([])
/** 列表加载状态 */
const loading = ref(false)
/** 修改弹窗显示状态 */
const editVisible = ref(false)
/** 采购入库确认弹窗显示状态 */
const receiveVisible = ref(false)
/** 正在修改的订单 */
const editing = ref<OrderRecord>()
/** 正在确认入库的订单 */
const receivingOrder = ref<OrderRecord>()
/** 保存状态 */
const saving = ref(false)
/** 入库确认按钮加载状态 */
const receiving = ref(false)
/** 报价单整单金额，分项单价缺失或与整单金额不一致时作为修改期回退值 */
const fallbackOrderAmount = ref<number>()
/** 是否已按分项单价计算金额，只有用户修改单价后才从整单报价切换 */
const detailedPricing = ref(true)
/** 订单编辑表单 */
const form = reactive({
  supplierId: '',
  expectedDate: '',
  items: [] as EditableOrderItem[]
})

const router = useRouter()

/** 编辑订单时可选的供应商，保留已停用的当前供应商用于回显 */
const selectableSuppliers = computed(() => {
  const list = [...suppliers.value]
  if (editing.value?.supplier && !list.some((item) => item.id === editing.value?.supplierId)) {
    list.push(editing.value.supplier)
  }
  return list
})

/** 是否正在沿用报价单整单金额 */
const usesStoredOrderAmount = computed(
  () => !detailedPricing.value && fallbackOrderAmount.value !== undefined
)

/** 修改弹窗中的订单总额；分项单价不可信时优先保留报价整单金额 */
const editTotalAmount = computed(() => {
  if (!detailedPricing.value && fallbackOrderAmount.value !== undefined) {
    return fallbackOrderAmount.value
  }
  return form.items.reduce((sum, item) => sum + item.quantity * item.unitPrice, 0)
})

/** 按物料 ID 读取库存汇总 */
const inventoryMap = computed(
  () => new Map(inventorySummary.value.map((item) => [item.materialId, item]))
)

/** 合并同一物料的订单明细，生成入库前后库存预览 */
const inboundPreviewRows = computed<InboundPreviewRow[]>(() => {
  const order = receivingOrder.value
  if (!order) return []
  const rows = new Map<string, InboundPreviewRow>()
  for (const item of order.items ?? []) {
    const quantity = Number(item.quantity)
    if (!item.materialId || !Number.isFinite(quantity) || quantity <= 0) continue
    const stock = inventoryMap.value.get(item.materialId)
    const existing = rows.get(item.materialId)
    if (existing) {
      existing.quantity += quantity
      continue
    }
    rows.set(item.materialId, {
      materialId: item.materialId,
      code: item.materialCode ?? stock?.code ?? '',
      name: item.materialName ?? stock?.name ?? '',
      unit: item.unit ?? stock?.unit ?? '',
      quantity,
      balance: stock?.balance ?? null
    })
  }
  return [...rows.values()]
})

/** 加载订单及编辑需要的供应商、物料 */
async function loadOrders(): Promise<void> {
  loading.value = true
  try {
    const [orderData, supplierData, materialData, stockData] = await Promise.all([
      orderApi.list(),
      userStore.can('suppliers:view') ? supplierApi.list() : Promise.resolve(null),
      userStore.can('materials:view') ? materialApi.list() : Promise.resolve(null),
      userStore.can('inventory:view') ? inventoryApi.summary() : Promise.resolve(null)
    ])
    orders.value = orderData.items
    suppliers.value = supplierData?.items ?? []
    materials.value = materialData?.items ?? []
    inventorySummary.value = stockData?.items ?? []
  } finally {
    loading.value = false
  }
}

/**
 * 打开修改订单弹窗
 * @param row 订单记录
 */
function openEditDialog(row: OrderRecord): void {
  const items = row.items.map((item) => ({
    materialId: item.materialId,
    quantity: Number(item.quantity ?? 0),
    unitPrice: Number(item.unitPrice ?? 0),
    remark: item.remark ?? ''
  }))
  const storedTotal = Number(row.totalAmount ?? 0)
  const detailTotal = items.reduce(
    (sum, item) => sum + item.quantity * item.unitPrice,
    0
  )
  const hasReliableDetailPricing = Math.abs(detailTotal - storedTotal) <= 0.005
  editing.value = row
  detailedPricing.value = hasReliableDetailPricing
  fallbackOrderAmount.value = hasReliableDetailPricing ? undefined : storedTotal
  Object.assign(form, {
    supplierId: row.supplierId,
    expectedDate: row.expectedDate ? row.expectedDate.slice(0, 10) : '',
    items
  })
  if (!form.items.length) addItem()
  editVisible.value = true
}

/** 用户修改分项单价后，订单金额改为按明细数量与单价重新计算 */
function enableDetailedPricing(): void {
  detailedPricing.value = true
}

/** 添加一条订单明细 */
function addItem(): void {
  form.items.push({ materialId: '', quantity: 1, unitPrice: 0, remark: '' })
}

/**
 * 删除一条订单明细
 * @param index 行下标
 */
function removeItem(index: number): void {
  if (form.items.length > 1) form.items.splice(index, 1)
}

/** 保存订单修改 */
async function saveOrder(): Promise<void> {
  if (!editing.value || saving.value) return
  if (!form.supplierId) {
    ElMessage.warning('请选择供应商')
    return
  }
  if (form.items.some((item) => !item.materialId)) {
    ElMessage.warning('请为每条订单明细选择物料')
    return
  }
  saving.value = true
  try {
    await orderApi.update(editing.value.id, {
      supplierId: form.supplierId,
      expectedDate: form.expectedDate || undefined,
      totalAmount: Number(editTotalAmount.value.toFixed(2)),
      items: form.items.map((item) => ({
        materialId: item.materialId,
        quantity: item.quantity,
        unitPrice: item.unitPrice,
        remark: item.remark.trim()
      }))
    })
    ElMessage.success('订单已更新')
    editVisible.value = false
    await loadOrders()
  } finally {
    saving.value = false
  }
}

/**
 * 确认后删除草稿订单
 * @param row 订单记录
 */
async function removeOrder(row: OrderRecord): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确定删除草稿订单“${row.orderNo}”吗？已确认或已开票的订单不能删除。`,
      '删除订单',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  await orderApi.remove(row.id)
  ElMessage.success('订单已删除')
  await loadOrders()
}

/**
 * 确认订单
 * @param row 订单记录
 */
async function confirmOrder(row: OrderRecord): Promise<void> {
  await orderApi.confirm(row.id)
  ElMessage.success('订单已确认')
  await loadOrders()
}

/**
 * 打开采购入库确认弹窗，并在有权查看库存时刷新最新结存
 * @param row 待入库订单
 */
async function openReceiveDialog(row: OrderRecord): Promise<void> {
  receivingOrder.value = row
  receiveVisible.value = true
  if (!userStore.can('inventory:view')) return
  try {
    const stockData = await inventoryApi.summary()
    inventorySummary.value = stockData.items
  } catch {
    // 请求拦截器已展示库存刷新失败原因，仍保留订单明细供仓库人员核对数量。
  }
}

/** 确认整单采购入库并刷新库存关联数据 */
async function confirmReceiveOrder(): Promise<void> {
  if (!receivingOrder.value || receiving.value) return
  receiving.value = true
  try {
    await orderApi.receive(receivingOrder.value.id)
    ElMessage.success('已采购入库，库存流水已生成')
    receiveVisible.value = false
    receivingOrder.value = undefined
    await loadOrders()
  } finally {
    receiving.value = false
  }
}

/**
 * 跳转登记发票
 * @param row 订单记录
 */
function goInvoice(row: OrderRecord): void {
  router.push({ path: '/invoices', query: { orderId: row.id } })
}

/**
 * 汇总订单明细
 * @param row 订单记录
 * @returns 明细摘要
 */
function itemSummary(row: OrderRecord): string {
  if (!row.items?.length) {
    return '-'
  }
  return row.items
    .slice(0, 2)
    .map((item) => `${item.materialName ?? '物料'}×${item.quantity}`)
    .join('、')
}

onMounted(loadOrders)
</script>

<style scoped>
.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.order-price-alert {
  margin-bottom: 16px;
}

.order-items {
  width: 100%;
  overflow-x: auto;
}

.order-items__head,
.order-items__row {
  display: grid;
  grid-template-columns: minmax(170px, 1.3fr) 120px 130px minmax(120px, 1fr) 50px;
  gap: 8px;
  align-items: center;
  min-width: 650px;
  padding: 8px 0;
}

.order-items__head {
  color: var(--el-text-color-secondary);
  font-size: 12px;
  border-bottom: 1px solid var(--el-border-color-lighter);
}

.order-items__row {
  border-bottom: 1px dashed var(--el-border-color-lighter);
}

.receive-alert {
  margin-bottom: 14px;
}
</style>
