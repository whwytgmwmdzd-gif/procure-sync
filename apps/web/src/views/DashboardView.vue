<template>
  <div>
    <el-card>
      <template #header>采购流程工作台</template>
      <p class="intro">按 7 个阶段推进采购业务，点击卡片按钮进入对应环节。</p>
      <el-row :gutter="16">
        <el-col v-for="stage in stages" :key="stage.path" :span="6">
          <el-card shadow="hover" class="stage">
            <div class="stage__head">
              <span class="stage__index">{{ stage.index }}</span>
              <span class="stage__title">{{ stage.title }}</span>
            </div>
            <div class="stage__desc">{{ stage.description }}</div>
            <div class="stage__count">当前 {{ stage.count }} 条</div>
            <el-button type="primary" link @click="router.push(stage.path)">
              进入{{ stage.title }}
            </el-button>
          </el-card>
        </el-col>
      </el-row>
    </el-card>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive } from 'vue'
import { useRouter } from 'vue-router'

import {
  inventoryApi,
  invoiceApi,
  orderApi,
  paymentApi,
  purchaseRequestApi,
  quotationApi,
  rfqApi
} from '@/api/procurement'

/** 各阶段数据量 */
const counts = reactive({
  requests: 0,
  rfqs: 0,
  quotations: 0,
  orders: 0,
  movements: 0,
  invoices: 0,
  payments: 0
})

const router = useRouter()

/** 采购流程 7 个阶段 */
const stages = computed(() => [
  {
    index: '01',
    title: '物料申请',
    description: '提交采购需求与物料明细',
    count: counts.requests,
    path: '/purchase-requests'
  },
  {
    index: '02',
    title: '询价单',
    description: '向供应商发起询价',
    count: counts.rfqs,
    path: '/rfqs'
  },
  {
    index: '03',
    title: '供应商报价',
    description: '录入报价并进行比价',
    count: counts.quotations,
    path: '/quotations'
  },
  {
    index: '04',
    title: '采购订单',
    description: '由选中报价生成订单',
    count: counts.orders,
    path: '/orders'
  },
  {
    index: '05',
    title: '采购入库',
    description: '确认到货并生成库存流水',
    count: counts.movements,
    path: '/inventory'
  },
  {
    index: '06',
    title: '采购发票',
    description: '按订单登记采购发票',
    count: counts.invoices,
    path: '/invoices'
  },
  {
    index: '07',
    title: '付款录入',
    description: '登记付款并回写订单状态',
    count: counts.payments,
    path: '/payments'
  }
])

/** 加载各阶段数据量 */
async function loadCounts(): Promise<void> {
  const [requests, rfqs, quotations, orders, movements, invoices, payments] = await Promise.all([
    purchaseRequestApi.list(),
    rfqApi.list(),
    quotationApi.list(),
    orderApi.list(),
    inventoryApi.movements(),
    invoiceApi.list(),
    paymentApi.list()
  ])

  counts.requests = requests.total
  counts.rfqs = rfqs.total
  counts.quotations = quotations.total
  counts.orders = orders.total
  counts.movements = movements.total
  counts.invoices = invoices.total
  counts.payments = payments.total
}

onMounted(loadCounts)
</script>

<style scoped>
.intro {
  margin: 0 0 16px;
  color: #909399;
}

.stage {
  margin-bottom: 16px;
}

.stage__head {
  display: flex;
  align-items: center;
  gap: 10px;
}

.stage__index {
  color: #409eff;
  font-size: 22px;
  font-weight: 700;
}

.stage__title {
  font-size: 16px;
  font-weight: 600;
}

.stage__desc {
  min-height: 38px;
  margin-top: 10px;
  color: #606266;
  font-size: 13px;
}

.stage__count {
  margin: 8px 0;
  color: #909399;
  font-size: 13px;
}
</style>
