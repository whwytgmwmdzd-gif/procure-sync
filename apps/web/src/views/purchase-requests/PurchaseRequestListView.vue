<template>
  <el-card>
    <template #header>
      <div class="toolbar">
        <span>物料申请（采购申请）</span>
        <el-button type="primary" @click="openDialog">新建申请</el-button>
      </div>
    </template>

    <el-table v-loading="loading" :data="requests" border>
      <el-table-column prop="requestNo" label="申请单号" width="190" />
      <el-table-column prop="title" label="标题" min-width="180" />
      <el-table-column prop="department" label="部门" width="120" />
      <el-table-column prop="totalAmount" label="金额" width="120">
        <template #default="{ row }">¥ {{ formatMoney(row.totalAmount) }}</template>
      </el-table-column>
      <el-table-column label="状态" width="100">
        <template #default="{ row }">
          <el-tag :type="statusTagType(row.status)">{{ statusText(row.status) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="明细" min-width="200">
        <template #default="{ row }">
          <span>{{ row.items?.length ?? 0 }} 项：{{ itemSummary(row) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="260" fixed="right">
        <template #default="{ row }">
          <el-button v-if="row.status === 'draft'" size="small" type="primary" @click="submit(row)">
            提交
          </el-button>
          <el-button
            v-if="row.status === 'submitted'"
            size="small"
            type="success"
            @click="approve(row)"
          >
            审批通过
          </el-button>
          <el-button
            v-if="row.status === 'submitted'"
            size="small"
            type="danger"
            @click="reject(row)"
          >
            驳回
          </el-button>
          <el-button
            v-if="row.status === 'approved'"
            size="small"
            type="warning"
            @click="createRfq(row)"
          >
            发起询价
          </el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dialogVisible" title="新建物料申请" width="760px">
      <el-form :model="form" label-width="90px">
        <el-form-item label="标题" required>
          <el-input v-model="form.title" placeholder="如 井下设备月度备件申请" />
        </el-form-item>
        <el-form-item label="申请部门">
          <el-input v-model="form.department" />
        </el-form-item>
        <el-form-item label="申请事由">
          <el-input v-model="form.reason" type="textarea" :rows="2" />
        </el-form-item>
        <el-form-item label="申请明细" required>
          <div class="items">
            <div v-for="(item, index) in form.items" :key="index" class="items__row">
              <el-select v-model="item.materialId" placeholder="选择物料" style="width: 220px">
                <el-option
                  v-for="material in materials"
                  :key="material.id"
                  :label="`${material.code} ${material.name}`"
                  :value="material.id"
                />
              </el-select>
              <el-input-number v-model="item.quantity" :min="0.01" :precision="2" />
              <el-input-number v-model="item.unitPrice" :min="0" :precision="2" />
              <el-button link type="danger" @click="removeItem(index)">删除</el-button>
            </div>
            <el-button link type="primary" @click="addItem">+ 添加明细</el-button>
          </div>
        </el-form-item>
        <el-form-item label="预计金额">¥ {{ formatMoney(totalAmount) }}</el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="createRequest">保存</el-button>
      </template>
    </el-dialog>
  </el-card>
</template>

<script setup lang="ts">
import { ElMessage } from 'element-plus'
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

import {
  materialApi,
  purchaseRequestApi,
  rfqApi,
  type MaterialRecord,
  type PurchaseRequestRecord
} from '@/api/procurement'
import { formatMoney, statusTagType, statusText } from '@/utils/procurement'

/** 采购申请列表 */
const requests = ref<PurchaseRequestRecord[]>([])
/** 物料下拉数据 */
const materials = ref<MaterialRecord[]>([])
/** 列表加载状态 */
const loading = ref(false)
/** 弹窗显示状态 */
const dialogVisible = ref(false)
/** 保存按钮加载状态 */
const saving = ref(false)
/** 新建申请表单 */
const form = reactive({
  title: '',
  department: '',
  reason: '',
  items: [{ materialId: '', quantity: 1, unitPrice: 0 }]
})

const router = useRouter()

/** 预计总金额 */
const totalAmount = computed(() =>
  form.items.reduce((sum, item) => sum + item.quantity * item.unitPrice, 0)
)

/** 加载列表数据 */
async function loadData(): Promise<void> {
  loading.value = true
  try {
    const [requestData, materialData] = await Promise.all([
      purchaseRequestApi.list(),
      materialApi.list()
    ])
    requests.value = requestData.items
    materials.value = materialData.items
  } finally {
    loading.value = false
  }
}

/** 打开新建弹窗 */
function openDialog(): void {
  Object.assign(form, {
    title: '',
    department: '',
    reason: '',
    items: [{ materialId: '', quantity: 1, unitPrice: 0 }]
  })
  dialogVisible.value = true
}

/** 添加明细行 */
function addItem(): void {
  form.items.push({ materialId: '', quantity: 1, unitPrice: 0 })
}

/**
 * 删除明细行
 * @param index 行下标
 */
function removeItem(index: number): void {
  if (form.items.length > 1) {
    form.items.splice(index, 1)
  }
}

/** 创建采购申请 */
async function createRequest(): Promise<void> {
  if (!form.title.trim()) {
    ElMessage.warning('请填写申请标题')
    return
  }
  if (form.items.some((item) => !item.materialId)) {
    ElMessage.warning('请为每条明细选择物料')
    return
  }

  saving.value = true
  try {
    await purchaseRequestApi.create({
      title: form.title,
      department: form.department,
      reason: form.reason,
      items: form.items
    })
    ElMessage.success('采购申请已创建')
    dialogVisible.value = false
    await loadData()
  } finally {
    saving.value = false
  }
}

/**
 * 提交申请
 * @param row 申请记录
 */
async function submit(row: PurchaseRequestRecord): Promise<void> {
  await purchaseRequestApi.submit(row.id)
  ElMessage.success('已提交')
  await loadData()
}

/**
 * 审批通过
 * @param row 申请记录
 */
async function approve(row: PurchaseRequestRecord): Promise<void> {
  await purchaseRequestApi.approve(row.id)
  ElMessage.success('审批通过')
  await loadData()
}

/**
 * 驳回申请
 * @param row 申请记录
 */
async function reject(row: PurchaseRequestRecord): Promise<void> {
  await purchaseRequestApi.reject(row.id)
  ElMessage.success('已驳回')
  await loadData()
}

/**
 * 发起询价
 * @param row 申请记录
 */
async function createRfq(row: PurchaseRequestRecord): Promise<void> {
  await rfqApi.create({ requestId: row.id, title: `${row.title} 询价` })
  ElMessage.success('询价单已创建')
  await router.push('/rfqs')
}

/**
 * 汇总申请明细用于列表展示
 * @param row 申请记录
 * @returns 明细摘要
 */
function itemSummary(row: PurchaseRequestRecord): string {
  return row.items
    .slice(0, 2)
    .map((item) => `${item.material?.name ?? '物料'}×${item.quantity}`)
    .join('、')
}

onMounted(loadData)
</script>

<style scoped>
.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.items {
  width: 100%;
}

.items__row {
  display: flex;
  gap: 12px;
  align-items: center;
  margin-bottom: 8px;
}
</style>
