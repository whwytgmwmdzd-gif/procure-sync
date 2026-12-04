<template>
  <el-card>
    <template #header>
      <div class="toolbar">
        <BusinessHeading code="05" title="库存流水" description="登记出入库与盘点调整，按关联单号核对库存变动。" />
        <el-button v-if="userStore.canReview" type="primary" @click="openDialog">登记库存变动</el-button>
      </div>
    </template>

    <el-table v-loading="loading" :data="movements" border>
      <el-table-column label="时间" width="180">
        <template #default="{ row }">{{ formatDateTime(row.createdAt) }}</template>
      </el-table-column>
      <el-table-column label="物料" min-width="180">
        <template #default="{ row }">
          {{ row.material ? `${row.material.code} ${row.material.name}` : row.materialId }}
        </template>
      </el-table-column>
      <el-table-column label="类型" width="100">
        <template #default="{ row }">
          <el-tag :type="row.type === 'IN' ? 'success' : row.type === 'OUT' ? 'warning' : 'info'">
            {{ row.type === 'IN' ? '入库' : row.type === 'OUT' ? '出库' : '调整' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="quantity" label="数量" width="120" />
      <el-table-column prop="referenceNo" label="关联单号" width="190" />
      <el-table-column prop="remark" label="备注" min-width="180" />
    </el-table>

    <el-dialog v-model="dialogVisible" title="登记库存变动" width="520px">
      <el-form :model="form" label-width="90px">
        <el-form-item label="变动类型" required><el-radio-group v-model="form.type" @change="form.quantity = 1"><el-radio-button value="IN">入库</el-radio-button><el-radio-button value="OUT">出库</el-radio-button><el-radio-button value="ADJUST">盘点调整</el-radio-button></el-radio-group></el-form-item>
        <el-form-item label="物料" required>
          <el-select v-model="form.materialId" placeholder="选择物料" style="width: 100%">
            <el-option
              v-for="material in materials"
              :key="material.id"
              :label="`${material.code} ${material.name}`"
              :value="material.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="变动数量" required>
          <el-input-number v-model="form.quantity" :min="form.type === 'ADJUST' ? undefined : 0.0001" :precision="4" />
          <p v-if="form.type === 'ADJUST'" class="inventory-hint">填写增减量：正数增加、负数减少；不是盘点后的总数。</p>
        </el-form-item>
        <el-form-item label="关联单号">
          <el-input v-model="form.referenceNo" placeholder="采购订单号/送货单号" />
        </el-form-item>
        <el-form-item label="备注" :required="form.type === 'ADJUST'">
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
import { onMounted, reactive, ref } from 'vue'

import {
  inventoryApi,
  materialApi,
  type MaterialRecord,
  type StockMovementRecord
} from '@/api/procurement'
import { formatDateTime } from '@/utils/procurement'
import { useUserStore } from '@/stores/user'

/** 库存写入权限与服务端校验一致。 */
const userStore = useUserStore()

/** 库存流水列表 */
const movements = ref<StockMovementRecord[]>([])
/** 物料下拉数据 */
const materials = ref<MaterialRecord[]>([])
/** 列表加载状态 */
const loading = ref(false)
/** 弹窗显示状态 */
const dialogVisible = ref(false)
/** 保存按钮加载状态 */
const saving = ref(false)
/** 入库登记表单 */
const form = reactive({ materialId: '', type: 'IN', quantity: 1, referenceNo: '', remark: '' })

/** 加载库存流水与物料 */
async function loadData(): Promise<void> {
  loading.value = true
  try {
    const [movementData, materialData] = await Promise.all([
      inventoryApi.movements(),
      materialApi.list()
    ])
    movements.value = movementData.items
    materials.value = materialData.items
  } finally {
    loading.value = false
  }
}

/** 打开入库弹窗 */
function openDialog(): void {
  Object.assign(form, { materialId: '', type: 'IN', quantity: 1, referenceNo: '', remark: '' })
  dialogVisible.value = true
}

/** 保存入库流水 */
async function submit(): Promise<void> {
  if (!form.materialId) {
    ElMessage.warning('请选择物料')
    return
  }

  saving.value = true
  try {
    await inventoryApi.create({ ...form })
    ElMessage.success('库存变动已登记')
    dialogVisible.value = false
    await loadData()
  } finally {
    saving.value = false
  }
}

onMounted(loadData)
</script>

<style scoped>
.inventory-hint { color: #64748b; font-size: 12px; line-height: 1.6; margin-bottom: 0; }
.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
</style>
