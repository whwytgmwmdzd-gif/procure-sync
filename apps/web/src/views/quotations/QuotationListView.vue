<template>
  <el-card>
    <template #header>
      <div class="toolbar">
        <BusinessHeading code="03" title="供应商报价与比价" description="比较同一询价单的供应商报价，选定后生成采购订单。" />
        <el-button type="primary" @click="openDialog">录入报价</el-button>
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
          <el-tag :type="statusTagType(row.status)">{{ statusText(row.status) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="有效期" width="150">
        <template #default="{ row }">{{ formatDateTime(row.validUntil) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="250" fixed="right">
        <template #default="{ row }">
          <el-button
            v-if="row.status === 'submitted'"
            size="small"
            type="success"
            @click="selectQuotation(row)"
          >
            选中
          </el-button>
          <el-button
            v-if="row.status === 'submitted'"
            size="small"
            type="danger"
            @click="rejectQuotation(row)"
          >
            淘汰
          </el-button>
          <el-button
            v-if="row.status === 'selected' && !row.purchaseOrder"
            size="small"
            type="primary"
            @click="createOrder(row)"
          >
            生成订单
          </el-button>
          <el-link v-if="row.purchaseOrder" type="primary" @click="router.push('/orders')">已生成订单</el-link>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dialogVisible" title="录入供应商报价" width="560px">
      <el-form :model="form" label-width="100px">
        <el-form-item label="询价单" required>
          <el-select v-model="form.rfqId" placeholder="选择询价单" style="width: 100%">
            <el-option
              v-for="rfq in rfqs"
              :key="rfq.id"
              :label="`${rfq.rfqNo} ${rfq.title}`"
              :value="rfq.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="供应商" required>
          <el-select v-model="form.supplierId" placeholder="选择供应商" style="width: 100%">
            <el-option
              v-for="supplier in suppliers"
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
import { ElMessage } from 'element-plus'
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
import { formatDateTime, formatMoney, statusTagType, statusText } from '@/utils/procurement'

/** 报价列表 */
const quotations = ref<QuotationRecord[]>([])
/** 询价单下拉数据 */
const rfqs = ref<RfqRecord[]>([])
/** 供应商下拉数据 */
const suppliers = ref<SupplierRecord[]>([])
/** 列表加载状态 */
const loading = ref(false)
/** 弹窗显示状态 */
const dialogVisible = ref(false)
/** 保存按钮加载状态 */
const saving = ref(false)
/** 新建报价表单 */
const form = reactive({
  rfqId: '',
  supplierId: '',
  totalAmount: 0,
  validUntil: '',
  remark: ''
})

const route = useRoute()
const router = useRouter()

/** 分询价单比较有效报价，同价供应商并列显示 */
const lowestPrices = computed(() => {
  const prices = new Map<string, number>()
  for (const item of quotations.value) {
    if (item.status !== 'rejected') prices.set(item.rfqId, Math.min(prices.get(item.rfqId) ?? Infinity, Number(item.totalAmount)))
  }
  return prices
})

/** 加载报价、询价单与供应商 */
async function loadData(): Promise<void> {
  loading.value = true
  try {
    const rfqId = typeof route.query.rfqId === 'string' ? route.query.rfqId : undefined
    const [quotationData, rfqData, supplierData] = await Promise.all([
      quotationApi.list(rfqId),
      rfqApi.list(),
      supplierApi.list()
    ])
    quotations.value = quotationData.items
    rfqs.value = rfqData.items.filter((item) => ['sent', 'quoting'].includes(item.status))
    suppliers.value = supplierData.items.filter((item) => item.status === 'enabled')
  } finally {
    loading.value = false
  }
}

/** 打开录入弹窗 */
function openDialog(): void {
  const rfqId = typeof route.query.rfqId === 'string' ? route.query.rfqId : ''
  Object.assign(form, {
    rfqId: rfqs.value.some((item) => item.id === rfqId) ? rfqId : '',
    supplierId: '',
    totalAmount: 0,
    validUntil: '',
    remark: ''
  })
  dialogVisible.value = true
}

/** 创建报价 */
async function createQuotation(): Promise<void> {
  if (!form.rfqId || !form.supplierId || form.totalAmount <= 0) {
    ElMessage.warning('请选择询价单、供应商并填写报价金额')
    return
  }

  saving.value = true
  try {
    await quotationApi.create({ ...form, validUntil: form.validUntil || undefined })
    ElMessage.success('报价已录入')
    dialogVisible.value = false
    await loadData()
  } finally {
    saving.value = false
  }
}

/**
 * 选中报价
 * @param row 报价记录
 */
async function selectQuotation(row: QuotationRecord): Promise<void> {
  await quotationApi.select(row.id)
  ElMessage.success('已选中该报价，其他报价将自动淘汰')
  await loadData()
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

.lowest {
  margin-left: 6px;
}
</style>
