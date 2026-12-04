<template>
  <div class="approval-page">
    <div class="page-heading">
      <BusinessHeading code="PR" title="审批中心" description="核对待办申请的事由和明细，或切换到审批记录查看处理意见。" />
      <el-button :loading="loading" @click="loadData">刷新</el-button>
    </div>

    <el-tabs v-loading="loading" type="border-card" class="approval-tabs">
      <el-tab-pane :label="`待我审批（${pendingTotal}）`">
        <el-table :data="pending" border stripe empty-text="暂无待审批申请">
          <el-table-column prop="requestNo" label="申请单号" min-width="180" />
          <el-table-column prop="title" label="申请标题" min-width="200" show-overflow-tooltip />
          <el-table-column prop="department" label="部门" min-width="110">
            <template #default="{ row }">{{ row.department || '--' }}</template>
          </el-table-column>
          <el-table-column label="金额" min-width="120" align="right">
            <template #default="{ row }">¥{{ Number(row.totalAmount).toFixed(2) }}</template>
          </el-table-column>
          <el-table-column label="提交时间" min-width="170">
            <template #default="{ row }">{{ formatTime(row.submittedAt) }}</template>
          </el-table-column>
          <el-table-column label="操作" width="100" fixed="right">
            <template #default="{ row }">
              <el-button type="primary" link @click="openReview(row)">查看并审批</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <el-tab-pane :label="`审批记录（${records.length}）`">
        <el-table :data="records" border stripe empty-text="暂无审批记录">
          <el-table-column prop="requestNo" label="申请单号" min-width="180" />
          <el-table-column prop="title" label="申请标题" min-width="200" show-overflow-tooltip />
          <el-table-column prop="approverName" label="审批人" min-width="120" />
          <el-table-column label="结果" min-width="110">
            <template #default="{ row }">
              <el-tag :type="row.action === 'approve' ? 'success' : 'danger'" size="small">
                {{ row.action === 'approve' ? '通过' : '驳回' }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="comment" label="意见" min-width="140">
            <template #default="{ row }">{{ row.comment || '--' }}</template>
          </el-table-column>
          <el-table-column label="审批时间" min-width="170">
            <template #default="{ row }">{{ formatTime(row.createdAt) }}</template>
          </el-table-column>
        </el-table>
      </el-tab-pane>
    </el-tabs>
    <el-dialog v-model="reviewVisible" title="采购申请审批" width="680px" :show-close="!saving" :close-on-click-modal="false" :close-on-press-escape="!saving">
      <template v-if="selected">
        <section class="review-summary">
          <h3>{{ selected.title }}</h3>
          <dl>
            <div><dt>申请单号</dt><dd>{{ selected.requestNo }}</dd></div>
            <div><dt>申请人</dt><dd>{{ selected.applicant?.displayName || '—' }}</dd></div>
            <div><dt>预计金额</dt><dd>¥{{ formatMoney(selected.totalAmount) }}</dd></div>
          </dl>
        </section>
        <p>申请事由：{{ selected.reason || '未填写' }}</p>
        <el-table :data="selected.items" border>
          <el-table-column prop="material.name" label="物料" min-width="120" />
          <el-table-column prop="quantity" label="数量" />
          <el-table-column prop="unitPrice" label="预计单价" />
          <el-table-column prop="amount" label="金额" />
          <el-table-column prop="remark" label="备注" />
        </el-table>
        <p v-if="selected.approvals?.[0]?.comment">上次意见：{{ selected.approvals[0].comment }}</p>
        <el-form label-position="top"><el-form-item label="审批意见">
          <el-input v-model="comment" type="textarea" :rows="3" maxlength="500" show-word-limit placeholder="驳回时请说明需要修改的内容" />
        </el-form-item></el-form>
      </template>
      <template #footer>
        <el-button :disabled="saving" @click="reviewVisible = false">取消</el-button>
        <el-button type="danger" plain :disabled="saving || !comment.trim()" @click="decide('reject')">驳回</el-button>
        <el-button type="primary" :disabled="saving" @click="decide('approve')">审批通过</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import BusinessHeading from '@/components/business-heading.vue'
import { ElMessage } from 'element-plus'
import { onMounted, ref } from 'vue'
import { isAxiosError } from 'axios'
import { formatMoney } from '@/utils/procurement'

import {
  approvalApi,
  purchaseRequestApi,
  type ApprovalRecord,
  type PurchaseRequestRecord
} from '@/api/procurement'

/** 待审批列表 */
const pending = ref<PurchaseRequestRecord[]>([])
/** 审批历史列表 */
const records = ref<ApprovalRecord[]>([])
/** 加载状态 */
const loading = ref(false)
/** 当前账号待办总数 */
const pendingTotal = ref(0)
/** 当前核对的申请 */
const selected = ref<PurchaseRequestRecord>()
/** 审批窗口显示状态 */
const reviewVisible = ref(false)
/** 本次审批意见 */
const comment = ref('')
/** 写入期间禁止重复操作 */
const saving = ref(false)

/**
 * 加载审批中心全部数据
 */
async function loadData(): Promise<void> {
  loading.value = true
  try {
    const [pendingResult, recordResult] = await Promise.all([
      approvalApi.pending(),
      approvalApi.records()
    ])
    pending.value = pendingResult.items
    pendingTotal.value = pendingResult.total
    records.value = recordResult
  } finally {
    loading.value = false
  }
}

/**
 * 审批通过指定采购申请
 * @param row 待审批申请
 */
function openReview(row: PurchaseRequestRecord): void {
  selected.value = row
  comment.value = ''
  reviewVisible.value = true
}

/**
 * 驳回指定采购申请
 * @param row 待审批申请
 */
async function decide(action: 'approve' | 'reject'): Promise<void> {
  if (!selected.value || saving.value) return
  saving.value = true
  try {
    await purchaseRequestApi[action](selected.value.id, comment.value.trim())
    reviewVisible.value = false
    ElMessage.success(action === 'approve' ? '申请已通过' : '申请已退回修改')
    await loadData()
  } catch (error) {
    if (isAxiosError(error) && error.response?.status === 409) {
      reviewVisible.value = false
      await loadData()
    }
  } finally {
    saving.value = false
  }
}

/**
 * 格式化时间显示
 * @param value ISO 时间字符串
 * @returns 本地时间文本
 */
function formatTime(value?: string): string {
  return value ? new Date(value).toLocaleString('zh-CN', { hour12: false }) : '--'
}

onMounted(loadData)
</script>

<style scoped>
.page-heading { padding: 20px; border: 1px solid #dce6ea; border-radius: 12px; background: white; flex-wrap: wrap; gap: 14px; }
.approval-tabs { border: 1px solid #dce6ea; border-radius: 12px; overflow: hidden; box-shadow: 0 4px 16px #263f5009; }
.review-summary { padding: 16px; border-radius: 10px; background: #eff7f5; overflow-wrap: anywhere; }
.review-summary h3 { margin: 0 0 14px; color: #17394e; }
.review-summary dl { display: flex; flex-wrap: wrap; gap: 12px 28px; margin: 0; }
.review-summary dt { color: #546c77; font-size: 12px; }
.review-summary dd { margin: 4px 0 0; color: #17394e; font-weight: 600; }
</style>
