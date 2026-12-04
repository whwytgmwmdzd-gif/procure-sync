<template>
  <el-card>
    <template #header>
      <div class="toolbar">
        <BusinessHeading code="04" title="采购订单" description="核对订单金额与预计到货日期，确认订单后办理入库。" />
        <el-button type="primary" @click="router.push('/quotations')">去报价生成订单</el-button>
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
      <el-table-column label="预计到货" width="150">
        <template #default="{ row }">{{ formatDateTime(row.expectedDate) }}</template>
      </el-table-column>
      <el-table-column label="明细" min-width="220">
        <template #default="{ row }">{{ itemSummary(row) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="260" fixed="right">
        <template #default="{ row }">
          <el-button
            v-if="row.status === 'draft'"
            size="small"
            type="primary"
            @click="confirmOrder(row)"
          >
            确认订单
          </el-button>
          <el-button
            v-if="row.status === 'confirmed'"
            size="small"
            type="success"
            @click="receiveOrder(row)"
          >
            采购入库
          </el-button>
          <el-button
            v-if="['received', 'invoiced'].includes(row.status) && Number(row.billableAmount) > 0"
            size="small"
            type="warning"
            @click="goInvoice(row)"
          >
            登记发票
          </el-button>
        </template>
      </el-table-column>
    </el-table>
  </el-card>
</template>

<script setup lang="ts">
import BusinessHeading from '@/components/business-heading.vue'
import { ElMessage } from 'element-plus'
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { orderApi, type OrderRecord } from '@/api/procurement'
import { formatDateTime, formatMoney, statusTagType, statusText } from '@/utils/procurement'

/** 订单列表 */
const orders = ref<OrderRecord[]>([])
/** 列表加载状态 */
const loading = ref(false)

const router = useRouter()

/** 加载订单列表 */
async function loadOrders(): Promise<void> {
  loading.value = true
  try {
    const data = await orderApi.list()
    orders.value = data.items
  } finally {
    loading.value = false
  }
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
 * 采购入库
 * @param row 订单记录
 */
async function receiveOrder(row: OrderRecord): Promise<void> {
  await orderApi.receive(row.id)
  ElMessage.success('已采购入库，库存流水已生成')
  await loadOrders()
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
</style>
