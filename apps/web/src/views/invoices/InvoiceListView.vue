<template>
  <el-card>
    <template #header>
      <div class="toolbar">
        <BusinessHeading code="06" title="采购发票" description="为已入库订单登记发票，查看开票金额及付款状态。" />
        <el-button type="primary" @click="openDialog()">登记发票</el-button>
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
      <el-table-column label="操作" width="120" fixed="right">
        <template #default="{ row }">
          <el-button
            v-if="row.status !== 'paid'"
            size="small"
            type="primary"
            @click="goPayment(row)"
          >
            去付款
          </el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dialogVisible" title="登记采购发票" width="540px">
      <el-form :model="form" label-width="90px">
        <el-form-item label="采购订单" required>
          <el-select
            v-model="form.orderId"
            placeholder="选择已入库订单"
            style="width: 100%"
            @change="fillAmount"
          >
            <el-option
              v-for="order in invoiceableOrders"
              :key="order.id"
              :label="`${order.orderNo} 可开票 ¥${formatMoney(order.billableAmount)}`"
              :value="order.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="发票号">
          <el-input v-model="form.invoiceNo" placeholder="留空自动生成" />
        </el-form-item>
        <el-form-item label="发票金额" required>
          <el-input-number v-model="form.amount" :min="0" :precision="2" />
        </el-form-item>
        <el-form-item label="税额">
          <el-input-number v-model="form.taxAmount" :min="0" :precision="2" />
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="form.remark" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submit">保存</el-button>
      </template>
    </el-dialog>
  </el-card>
</template>

<script setup lang="ts">
import BusinessHeading from '@/components/business-heading.vue'
import { ElMessage } from 'element-plus'
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import {
  invoiceApi,
  orderApi,
  type InvoiceRecord,
  type OrderRecord
} from '@/api/procurement'
import { formatDateTime, formatMoney, statusTagType, statusText } from '@/utils/procurement'

/** 发票列表 */
const invoices = ref<InvoiceRecord[]>([])
/** 订单列表 */
const orders = ref<OrderRecord[]>([])
/** 列表加载状态 */
const loading = ref(false)
/** 弹窗显示状态 */
const dialogVisible = ref(false)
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

/** 加载发票与订单 */
async function loadData(): Promise<void> {
  loading.value = true
  try {
    const [invoiceData, orderData] = await Promise.all([invoiceApi.list(), orderApi.list()])
    invoices.value = invoiceData.items
    orders.value = orderData.items

  } finally {
    loading.value = false
  }
}

/**
 * 打开登记弹窗
 * @param orderId 预选订单 ID
 */
function openDialog(orderId = ''): void {
  Object.assign(form, { orderId, invoiceNo: '', amount: 0, taxAmount: 0, remark: '' })
  if (orderId) {
    fillAmount()
  }
  dialogVisible.value = true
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
    await invoiceApi.create({ ...form, invoiceNo: form.invoiceNo || undefined })
    ElMessage.success('发票已登记')
    dialogVisible.value = false
    await loadData()
  } finally {
    saving.value = false
  }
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
