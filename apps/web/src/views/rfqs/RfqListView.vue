<template>
  <el-card>
    <template #header>
      <div class="toolbar">
        <BusinessHeading code="02" title="询价单" description="从已通过的申请发起询价，跟进截止日期与供应商报价。" />
        <el-button type="primary" @click="openDialog">新建询价单</el-button>
      </div>
    </template>

    <el-table v-loading="loading" :data="rfqs" border>
      <el-table-column prop="rfqNo" label="询价单号" width="190" />
      <el-table-column prop="title" label="标题" min-width="180" />
      <el-table-column label="关联申请" min-width="160">
        <template #default="{ row }">{{ row.request?.requestNo ?? '-' }}</template>
      </el-table-column>
      <el-table-column label="报价数" width="90">
        <template #default="{ row }">{{ row.quotations?.length ?? 0 }}</template>
      </el-table-column>
      <el-table-column label="状态" width="100">
        <template #default="{ row }">
          <el-tag :type="statusTagType(row.status)">{{ statusText(row.status) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="截止时间" width="170">
        <template #default="{ row }">{{ formatDateTime(row.deadline) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="240" fixed="right">
        <template #default="{ row }">
          <el-button
            v-if="row.status === 'draft'"
            size="small"
            type="primary"
            @click="sendRfq(row)"
          >
            发送询价
          </el-button>
          <el-button
            v-if="row.status === 'sent' || row.status === 'quoting'"
            size="small"
            type="warning"
            @click="closeRfq(row)"
          >
            关闭
          </el-button>
          <el-button size="small" @click="viewQuotations(row)">查看报价</el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dialogVisible" title="新建询价单" width="560px">
      <el-form :model="form" label-width="100px">
        <el-form-item label="关联申请" required>
          <el-select
            v-model="form.requestId"
            placeholder="选择已审批的采购申请"
            style="width: 100%"
            @change="fillTitle"
          >
            <el-option
              v-for="request in approvedRequests"
              :key="request.id"
              :label="`${request.requestNo} ${request.title}`"
              :value="request.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="标题" required>
          <el-input v-model="form.title" />
        </el-form-item>
        <el-form-item label="截止时间">
          <el-date-picker
            v-model="form.deadline"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="选择日期"
            style="width: 100%"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="createRfq">保存</el-button>
      </template>
    </el-dialog>
  </el-card>
</template>

<script setup lang="ts">
import BusinessHeading from '@/components/business-heading.vue'
import { ElMessage } from 'element-plus'
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

import {
  purchaseRequestApi,
  rfqApi,
  type PurchaseRequestRecord,
  type RfqRecord
} from '@/api/procurement'
import { formatDateTime, statusTagType, statusText } from '@/utils/procurement'

/** 询价单列表 */
const rfqs = ref<RfqRecord[]>([])
/** 采购申请列表 */
const requests = ref<PurchaseRequestRecord[]>([])
/** 列表加载状态 */
const loading = ref(false)
/** 弹窗显示状态 */
const dialogVisible = ref(false)
/** 保存按钮加载状态 */
const saving = ref(false)
/** 新建询价表单 */
const form = reactive({ requestId: '', title: '', deadline: '' })

const router = useRouter()

/** 可发起询价的申请 */
const approvedRequests = computed(() => requests.value.filter((item) => item.status === 'approved'))

/** 加载询价单和采购申请 */
async function loadData(): Promise<void> {
  loading.value = true
  try {
    const [rfqData, requestData] = await Promise.all([
      rfqApi.list(),
      purchaseRequestApi.list()
    ])
    rfqs.value = rfqData.items
    requests.value = requestData.items
  } finally {
    loading.value = false
  }
}

/** 打开新建弹窗 */
function openDialog(): void {
  Object.assign(form, { requestId: '', title: '', deadline: '' })
  dialogVisible.value = true
}

/** 选择申请后自动填充标题 */
function fillTitle(): void {
  const request = requests.value.find((item) => item.id === form.requestId)
  if (request) {
    form.title = `${request.title} 询价`
  }
}

/** 创建询价单 */
async function createRfq(): Promise<void> {
  if (!form.requestId || !form.title.trim()) {
    ElMessage.warning('请选择采购申请并填写标题')
    return
  }

  saving.value = true
  try {
    await rfqApi.create({ ...form, deadline: form.deadline || undefined })
    ElMessage.success('询价单已创建')
    dialogVisible.value = false
    await loadData()
  } finally {
    saving.value = false
  }
}

/**
 * 发送询价
 * @param row 询价单
 */
async function sendRfq(row: RfqRecord): Promise<void> {
  await rfqApi.send(row.id)
  ElMessage.success('询价单已发送')
  await loadData()
}

/**
 * 关闭询价
 * @param row 询价单
 */
async function closeRfq(row: RfqRecord): Promise<void> {
  await rfqApi.close(row.id)
  ElMessage.success('询价单已关闭')
  await loadData()
}

/**
 * 查看报价
 * @param row 询价单
 */
function viewQuotations(row: RfqRecord): void {
  router.push({ path: '/quotations', query: { rfqId: row.id } })
}

onMounted(loadData)
</script>

<style scoped>
.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
</style>
