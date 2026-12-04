<template>
  <el-card>
    <template #header>
      <div class="toolbar">
        <BusinessHeading code="07" title="付款录入" description="按发票未付余额登记付款，核对付款方式和时间。" />
        <el-button type="primary" @click="openDialog()">新增付款</el-button>
      </div>
    </template>

    <el-table v-loading="loading" :data="payments" border>
      <el-table-column prop="paymentNo" label="付款单号" width="190" />
      <el-table-column label="发票号" width="190">
        <template #default="{ row }">{{ row.invoice?.invoiceNo ?? '-' }}</template>
      </el-table-column>
      <el-table-column label="订单号" width="190">
        <template #default="{ row }">{{ row.invoice?.order?.orderNo ?? '-' }}</template>
      </el-table-column>
      <el-table-column label="付款金额" width="130">
        <template #default="{ row }">¥ {{ formatMoney(row.amount) }}</template>
      </el-table-column>
      <el-table-column label="方式" width="100">
        <template #default="{ row }">{{ methodText(row.method) }}</template>
      </el-table-column>
      <el-table-column label="状态" width="100">
        <template #default="{ row }">
          <el-tag :type="statusTagType(row.status)">{{ statusText(row.status) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="付款时间" width="180">
        <template #default="{ row }">{{ formatDateTime(row.paidAt) }}</template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dialogVisible" title="新增付款" width="540px">
      <el-form :model="form" label-width="90px">
        <el-form-item label="发票" required>
          <el-select
            v-model="form.invoiceId"
            placeholder="选择未付款发票"
            style="width: 100%"
            @change="fillAmount"
          >
            <el-option
              v-for="invoice in payableInvoices"
              :key="invoice.id"
            :label="`${invoice.invoiceNo} 待付 ¥${formatMoney(invoice.remainingAmount)}`"
              :value="invoice.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="付款金额" required>
          <el-input-number v-model="form.amount" :min="0.01" :max="selectedInvoiceBalance" :precision="2" />
        </el-form-item>
        <el-form-item label="付款方式">
          <el-select v-model="form.method" style="width: 100%">
            <el-option label="银行转账" value="bank" />
            <el-option label="现金" value="cash" />
            <el-option label="其他" value="other" />
          </el-select>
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
import { useRoute } from 'vue-router'

import {
  invoiceApi,
  paymentApi,
  type InvoiceRecord,
  type PaymentRecord
} from '@/api/procurement'
import { formatDateTime, formatMoney, statusTagType, statusText } from '@/utils/procurement'

/** 付款列表 */
const payments = ref<PaymentRecord[]>([])
/** 发票列表 */
const invoices = ref<InvoiceRecord[]>([])
/** 列表加载状态 */
const loading = ref(false)
/** 弹窗显示状态 */
const dialogVisible = ref(false)
/** 保存按钮加载状态 */
const saving = ref(false)
/** 付款表单 */
const form = reactive({ invoiceId: '', amount: 0, method: 'bank', remark: '' })

const route = useRoute()

/** 可付款发票 */
const payableInvoices = computed(() =>
  invoices.value.filter((item) => item.status !== 'paid' && Number(item.remainingAmount) > 0)
)
/** 当前发票未付余额，限制本次付款不超过可付金额 */
const selectedInvoiceBalance = computed(() => {
  const invoice = invoices.value.find((item) => item.id === form.invoiceId)
  return Number(invoice?.remainingAmount ?? invoice?.amount ?? 0)
})

/** 加载付款与发票 */
async function loadData(): Promise<void> {
  loading.value = true
  try {
    const [paymentData, invoiceData] = await Promise.all([paymentApi.list(), invoiceApi.list()])
    payments.value = paymentData.items
    invoices.value = invoiceData.items

  } finally {
    loading.value = false
  }
}

/**
 * 打开付款弹窗
 * @param invoiceId 预选发票 ID
 */
function openDialog(invoiceId = ''): void {
  Object.assign(form, { invoiceId, amount: 0, method: 'bank', remark: '' })
  if (invoiceId) {
    fillAmount()
  }
  dialogVisible.value = true
}

/** 选择发票后带出金额 */
function fillAmount(): void {
  const invoice = invoices.value.find((item) => item.id === form.invoiceId)
  if (invoice) {
    form.amount = Number(invoice.remainingAmount ?? invoice.amount)
  }
}

/** 登记付款 */
async function submit(): Promise<void> {
  if (!form.invoiceId || form.amount <= 0) {
    ElMessage.warning('请选择发票并填写付款金额')
    return
  }

  saving.value = true
  try {
    await paymentApi.create({ ...form })
    ElMessage.success('付款已登记')
    dialogVisible.value = false
    await loadData()
  } finally {
    saving.value = false
  }
}

/**
 * 付款方式文案
 * @param method 付款方式编码
 * @returns 中文文案
 */
function methodText(method: string): string {
  return { bank: '银行转账', cash: '现金', other: '其他' }[method] ?? method
}

/** 跳转预选只在首次加载时执行，避免成功登记后重复付款 */
onMounted(async () => {
  await loadData()
  const invoiceId = route.query.invoiceId
  if (!invoiceId) return
  if (payableInvoices.value.some((invoice) => invoice.id === invoiceId)) openDialog(String(invoiceId))
  else ElMessage.info('该发票不在当前待付列表中')
})
</script>

<style scoped>
.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
</style>
