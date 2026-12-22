<template>
  <el-card>
    <template #header>
      <div class="toolbar">
        <BusinessHeading code="02" title="询价单" description="从已通过的申请发起询价，跟进截止日期与供应商报价。" />
        <el-button
          v-if="userStore.can('rfqs:create')"
          type="primary"
          @click="openDialog()"
        >
          新建询价单
        </el-button>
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
      <el-table-column label="操作" width="300" fixed="right">
        <template #default="{ row }">
          <el-button
            v-if="userStore.can('rfqs:send') && row.status === 'draft'"
            size="small"
            type="primary"
            @click="sendRfq(row)"
          >
            发送询价
          </el-button>
          <el-button
            v-if="userStore.can('rfqs:close') && (row.status === 'sent' || row.status === 'quoting')"
            size="small"
            type="warning"
            @click="closeRfq(row)"
          >
            关闭
          </el-button>
          <el-button
            v-if="userStore.can('rfqs:edit') && row.status === 'draft'"
            size="small"
            @click="openDialog(row)"
          >
            修改
          </el-button>
          <el-button
            v-if="userStore.can('rfqs:delete') && row.status === 'draft'"
            size="small"
            type="danger"
            plain
            @click="removeRfq(row)"
          >
            删除
          </el-button>
          <el-button
            v-if="userStore.can('quotations:view')"
            size="small"
            @click="viewQuotations(row)"
          >
            查看报价
          </el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dialogVisible" :title="editing ? '修改询价单' : '新建询价单'" width="560px">
      <el-form :model="form" label-width="100px">
        <el-form-item label="关联申请" required>
          <el-select
            v-model="form.requestId"
            placeholder="选择已审批的采购申请"
            style="width: 100%"
            :disabled="Boolean(editing)"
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
import { ElMessage, ElMessageBox } from 'element-plus'
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

import {
  purchaseRequestApi,
  rfqApi,
  type PurchaseRequestRecord,
  type RfqRecord
} from '@/api/procurement'
import { useUserStore } from '@/stores/user'
import { formatDateTime, statusTagType, statusText } from '@/utils/procurement'

/** 当前登录会话，用于按按钮权限显示操作 */
const userStore = useUserStore()
/** 询价单列表 */
const rfqs = ref<RfqRecord[]>([])
/** 采购申请列表 */
const requests = ref<PurchaseRequestRecord[]>([])
/** 列表加载状态 */
const loading = ref(false)
/** 弹窗显示状态 */
const dialogVisible = ref(false)
/** 正在修改的询价单，空值表示新建 */
const editing = ref<RfqRecord>()
/** 保存按钮加载状态 */
const saving = ref(false)
/** 新建或修改询价表单 */
const form = reactive({ requestId: '', title: '', deadline: '' })

const router = useRouter()

/** 可发起询价的申请 */
const approvedRequests = computed(() => {
  if (editing.value?.requestId && !requests.value.some((item) => item.id === editing.value?.requestId)) {
    return [
      ...requests.value.filter((item) => item.status === 'approved'),
      {
        id: editing.value.requestId,
        requestNo: editing.value.request?.requestNo ?? editing.value.requestId,
        title: editing.value.request?.title ?? ''
      } as PurchaseRequestRecord
    ]
  }
  return requests.value.filter((item) => item.status === 'approved')
})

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

/**
 * 打开询价单弹窗
 * @param row 传入表示修改，不传表示新建
 */
function openDialog(row?: RfqRecord): void {
  editing.value = row
  Object.assign(form, {
    requestId: row?.requestId ?? '',
    title: row?.title ?? '',
    deadline: row?.deadline ? row.deadline.slice(0, 10) : ''
  })
  dialogVisible.value = true
}

/** 选择申请后自动填充标题 */
function fillTitle(): void {
  if (editing.value) return
  const request = requests.value.find((item) => item.id === form.requestId)
  if (request) {
    form.title = `${request.title} 询价`
  }
}

/** 创建或修改询价单 */
async function createRfq(): Promise<void> {
  if ((!editing.value && !form.requestId) || !form.title.trim()) {
    ElMessage.warning('请选择采购申请并填写标题')
    return
  }

  saving.value = true
  try {
    if (editing.value) {
      await rfqApi.update(editing.value.id, {
        title: form.title.trim(),
        deadline: form.deadline || null
      })
      ElMessage.success('询价单已更新')
    } else {
      await rfqApi.create({ ...form, deadline: form.deadline || undefined })
      ElMessage.success('询价单已创建')
    }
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
 * 确认后删除草稿询价单
 * @param row 询价单记录
 */
async function removeRfq(row: RfqRecord): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确定删除草稿询价单“${row.rfqNo}”吗？`,
      '删除询价单',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  await rfqApi.remove(row.id)
  ElMessage.success('询价单已删除')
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
