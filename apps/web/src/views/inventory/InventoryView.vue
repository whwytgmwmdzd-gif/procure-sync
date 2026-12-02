<template>
  <el-card>
    <template #header>
      <div class="toolbar">
        <span>采购入库 / 库存流水</span>
        <el-button type="primary" @click="openDialog">入库登记</el-button>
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

    <el-dialog v-model="dialogVisible" title="入库登记" width="520px">
      <el-form :model="form" label-width="90px">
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
        <el-form-item label="入库数量" required>
          <el-input-number v-model="form.quantity" :min="0.01" :precision="2" />
        </el-form-item>
        <el-form-item label="关联单号">
          <el-input v-model="form.referenceNo" placeholder="采购订单号/送货单号" />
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
import { ElMessage } from 'element-plus'
import { onMounted, reactive, ref } from 'vue'

import {
  inventoryApi,
  materialApi,
  type MaterialRecord,
  type StockMovementRecord
} from '@/api/procurement'
import { formatDateTime } from '@/utils/procurement'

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
const form = reactive({ materialId: '', quantity: 1, referenceNo: '', remark: '' })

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
  Object.assign(form, { materialId: '', quantity: 1, referenceNo: '', remark: '' })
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
    await inventoryApi.create({ ...form, type: 'IN' })
    ElMessage.success('入库已登记')
    dialogVisible.value = false
    await loadData()
  } finally {
    saving.value = false
  }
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
