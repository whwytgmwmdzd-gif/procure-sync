<template>
  <el-card>
    <template #header>
      <div class="toolbar">
        <BusinessHeading code="06" title="采购发票" description="为已入库订单登记发票，查看开票金额及付款状态。" />
        <el-button
          v-if="userStore.can('invoices:create')"
          type="primary"
          @click="openDialog()"
        >
          登记发票
        </el-button>
      </div>
    </template>

    <el-table v-loading="loading" :data="invoices" border>
      <el-table-column prop="invoiceNo" label="发票号" width="190" />
      <el-table-column label="订单号" width="190">
        <template #default="{ row }">{{ row.order?.orderNo ?? '-' }}</template>
      </el-table-column>
      <el-table-column label="供应商" min-width="180">
        <template #default="{ row }">{{ row.order?.supplier?.name ?? '-' }}</template>
      </el-table-column>
      <el-table-column label="金额" width="130">
        <template #default="{ row }">¥ {{ formatMoney(row.amount) }}</template>
      </el-table-column>
      <el-table-column label="状态" width="100">
        <template #default="{ row }">
          <el-tag :type="statusTagType(row.status)">{{ statusText(row.status) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="开票时间" width="180">
        <template #default="{ row }">{{ formatDateTime(row.issuedAt) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="208" fixed="right">
        <template #default="{ row }">
          <div class="table-actions">
            <el-button
              v-if="userStore.can('payments:view') && row.status !== 'paid'"
              size="small"
              type="primary"
              @click="goPayment(row)"
            >
              去付款
            </el-button>
            <el-button
              v-if="userStore.can('invoices:edit') && canEditOrDelete(row)"
              size="small"
              @click="openEditDialog(row)"
            >
              修改
            </el-button>
            <el-button
              v-if="userStore.can('invoices:delete') && canEditOrDelete(row)"
              size="small"
              type="danger"
              plain
              @click="removeInvoice(row)"
            >
              删除
            </el-button>
            <el-button
              v-if="canViewOnly(row)"
              size="small"
              @click="openViewDialog(row)"
            >
              查看
            </el-button>
          </div>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog
      v-model="dialogVisible"
      :title="viewOnly ? '查看采购发票' : editing ? '修改采购发票' : '登记采购发票'"
      width="540px"
    >
      <el-form :model="form" label-width="90px">
        <el-form-item label="采购订单" :required="!viewOnly">
          <el-select
            v-model="form.orderId"
            placeholder="选择已入库订单"
            style="width: 100%"
            :disabled="viewOnly || Boolean(editing)"
            @change="fillAmount"
          >
            <el-option
              v-for="order in selectableOrders"
              :key="order.id"
              :label="viewOnly ? order.orderNo : `${order.orderNo} 可开票 ¥${formatMoney(order.billableAmount)}`"
              :value="order.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="发票号">
          <el-input v-model="form.invoiceNo" placeholder="留空自动生成" :disabled="viewOnly" />
        </el-form-item>
        <el-form-item label="发票金额" :required="!viewOnly">
          <el-input-number v-model="form.amount" :min="0" :precision="2" :disabled="viewOnly" />
        </el-form-item>
        <el-form-item label="税额">
          <el-input-number v-model="form.taxAmount" :min="0" :precision="2" :disabled="viewOnly" />
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="form.remark" type="textarea" :rows="2" :disabled="viewOnly" />
        </el-form-item>
      </el-form>
      <template #footer>
        <template v-if="viewOnly">
          <el-button type="primary" @click="dialogVisible = false">关闭</el-button>
        </template>
        <template v-else>
          <el-button @click="dialogVisible = false">取消</el-button>
          <el-button type="primary" :loading="saving" @click="submit">保存</el-button>
        </template>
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
  invoiceApi,
  orderApi,
  type InvoiceRecord,
  type OrderRecord
} from '@/api/procurement'
import { useUserStore } from '@/stores/user'
import { formatDateTime, formatMoney, statusTagType, statusText } from '@/utils/procurement'

/** 当前登录会话，用于按按钮权限显示操作 */
const userStore = useUserStore()

/** 发票列表 */
const invoices = ref<InvoiceRecord[]>([])
/** 订单列表 */
const orders = ref<OrderRecord[]>([])
/** 列表加载状态 */
const loading = ref(false)
/** 弹窗显示状态 */
const dialogVisible = ref(false)
/** 查看模式显示状态：只读展示已付款或不可操作的发票 */
const viewOnly = ref(false)
/** 正在修改的发票，空值表示新建 */
const editing = ref<InvoiceRecord>()
/** 保存按钮加载状态 */
const saving = ref(false)
/** 登记发票表单 */
const form = reactive({
  orderId: '',
  invoiceNo: '',
  amount: 0,
  taxAmount: 0,
  remark: ''
})

const route = useRoute()
const router = useRouter()

/** 可开票订单 */
const invoiceableOrders = computed(() =>
  orders.value.filter((item) => ['received', 'invoiced'].includes(item.status) && Number(item.billableAmount) > 0)
)
/** 编辑发票时保留原订单选项，即使订单当前已无可开票余额也能回显 */
const selectableOrders = computed(() => {
  const list = [...invoiceableOrders.value]
  if (editing.value?.order && !list.some((item) => item.id === editing.value?.orderId)) {
    list.push(editing.value.order)
  }
  return list
})

/** 加载发票与订单 */
async function loadData(): Promise<void> {
  loading.value = true
  try {
    const [invoiceData, orderData] = await Promise.all([
      invoiceApi.list(),
      userStore.can('orders:view') ? orderApi.list() : Promise.resolve(null)
    ])
    invoices.value = invoiceData.items
    orders.value = orderData?.items ?? []

  } finally {
    loading.value = false
  }
}

/**
 * 打开登记弹窗
 * @param orderId 预选订单 ID
 */
function openDialog(orderId = ''): void {
  viewOnly.value = false
  editing.value = undefined
  Object.assign(form, { orderId, invoiceNo: '', amount: 0, taxAmount: 0, remark: '' })
  if (orderId) {
    fillAmount()
  }
  dialogVisible.value = true
}

/**
 * 打开修改发票弹窗
 * @param row 发票记录
 */
function openEditDialog(row: InvoiceRecord): void {
  viewOnly.value = false
  editing.value = row
  Object.assign(form, {
    orderId: row.orderId,
    invoiceNo: row.invoiceNo,
    amount: Number(row.amount),
    taxAmount: Number(row.taxAmount),
    remark: row.remark ?? ''
  })
  dialogVisible.value = true
}

/**
 * 打开只读的发票详情
 * @param row 发票记录
 */
function openViewDialog(row: InvoiceRecord): void {
  openEditDialog(row)
  viewOnly.value = true
}

/**
 * 只有尚未产生付款的已开票记录可以修改或删除
 * @param row 发票记录
 * @returns 是否允许操作
 */
function canEditOrDelete(row: InvoiceRecord): boolean {
  return row.status === 'issued' && Number(row.remainingAmount ?? row.amount) === Number(row.amount)
}

/**
 * 没有付款、修改或删除入口时提供只读查看，避免操作列为空
 * @param row 发票记录
 * @returns 是否只展示查看按钮
 */
function canViewOnly(row: InvoiceRecord): boolean {
  const canOperate = canEditOrDelete(row)
  const hasPaymentAction = userStore.can('payments:view') && row.status !== 'paid'
  const hasEditAction = userStore.can('invoices:edit') && canOperate
  const hasDeleteAction = userStore.can('invoices:delete') && canOperate
  return !hasPaymentAction && !hasEditAction && !hasDeleteAction
}

/** 选择订单后带出金额 */
function fillAmount(): void {
  const order = orders.value.find((item) => item.id === form.orderId)
  if (order) {
    form.amount = Number(order.billableAmount)
  }
}

/** 登记发票 */
async function submit(): Promise<void> {
  if (!form.orderId || form.amount <= 0) {
    ElMessage.warning('请选择订单并填写发票金额')
    return
  }

  saving.value = true
  try {
    if (editing.value) {
      await invoiceApi.update(editing.value.id, {
        ...form,
        invoiceNo: form.invoiceNo || undefined
      })
      ElMessage.success('发票已更新')
    } else {
      await invoiceApi.create({ ...form, invoiceNo: form.invoiceNo || undefined })
      ElMessage.success('发票已登记')
    }
    dialogVisible.value = false
    await loadData()
  } finally {
    saving.value = false
  }
}

/**
 * 确认后删除尚未付款的发票
 * @param row 发票记录
 */
async function removeInvoice(row: InvoiceRecord): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确定删除发票“${row.invoiceNo}”吗？删除后订单会恢复到可开票状态。`,
      '删除发票',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  await invoiceApi.remove(row.id)
  ElMessage.success('发票已删除')
  await loadData()
}

/**
 * 跳转付款
 * @param row 发票记录
 */
function goPayment(row: InvoiceRecord): void {
  router.push({ path: '/payments', query: { invoiceId: row.id } })
}

/** 仅首次进入时处理上游订单，保存后刷新列表不再打开弹窗 */
onMounted(async () => {
  await loadData()
  const orderId = route.query.orderId
  if (!orderId) return
  if (invoiceableOrders.value.some((order) => order.id === orderId)) openDialog(String(orderId))
  else ElMessage.info('该订单不在当前可开票列表中')
})
</script>

<style scoped>
.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
</style>
