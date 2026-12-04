<template>
  <el-card>
    <template #header>
      <div class="toolbar">
        <BusinessHeading code="MAT" title="物料管理" description="查找物料编码、规格和单位，维护采购使用的基础档案。" />
        <div class="toolbar-actions">
          <el-input v-model="keyword" :disabled="loading" clearable placeholder="物料编码或名称" @keyup.enter="loadMaterials" @clear="loadMaterials" />
          <el-button :loading="loading" @click="loadMaterials">查询</el-button>
          <el-button type="primary" @click="openDialog">新建物料</el-button>
        </div>
      </div>
    </template>

    <el-table v-loading="loading" :data="materials" border>
      <el-table-column prop="code" label="编码" width="140" />
      <el-table-column prop="name" label="物料名称" min-width="180" />
      <el-table-column prop="spec" label="规格型号" min-width="160" />
      <el-table-column prop="unit" label="单位" width="80" />
      <el-table-column prop="category" label="分类" width="120" />
      <el-table-column label="安全库存" min-width="110"><template #default="{ row }">{{ row.safetyStock ?? '未设置' }}</template></el-table-column>
      <el-table-column prop="status" label="状态" width="100">
        <template #default="{ row }">
          <el-tag :type="row.status === 'enabled' ? 'success' : 'info'">
            {{ row.status === 'enabled' ? '启用' : '停用' }}
          </el-tag>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dialogVisible" title="新建物料" width="480px">
      <el-form :model="form" label-width="90px">
        <el-form-item label="编码" required>
          <el-input v-model="form.code" placeholder="如 MAT-004" />
        </el-form-item>
        <el-form-item label="名称" required>
          <el-input v-model="form.name" />
        </el-form-item>
        <el-form-item label="规格型号">
          <el-input v-model="form.spec" />
        </el-form-item>
        <el-form-item label="单位" required>
          <el-input v-model="form.unit" placeholder="件、套、米" />
        </el-form-item>
        <el-form-item label="分类">
          <el-input v-model="form.category" />
        </el-form-item>
        <el-form-item label="安全库存"><el-input-number v-model="form.safetyStock" :min="0" :precision="4" placeholder="可选" /><span class="material-hint">低于此数量时，采购协同中心显示预警。</span></el-form-item>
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

import { materialApi, type MaterialRecord } from '@/api/procurement'

/** 物料列表 */
const materials = ref<MaterialRecord[]>([])
/** 当前物料搜索词 */
const keyword = ref('')
/** 列表加载状态 */
const loading = ref(false)
/** 新建弹窗显示状态 */
const dialogVisible = ref(false)
/** 保存按钮加载状态 */
const saving = ref(false)
/** 新建物料表单 */
const form = reactive({
  code: '',
  name: '',
  spec: '',
  unit: '',
  category: '',
  /** 留空时不启用安全库存预警。 */
  safetyStock: undefined as number | undefined
})

/** 加载物料列表 */
async function loadMaterials(): Promise<void> {
  loading.value = true
  try {
    const data = await materialApi.list(keyword.value.trim() || undefined)
    materials.value = data.items
  } finally {
    loading.value = false
  }
}

/** 打开新建弹窗 */
function openDialog(): void {
  Object.assign(form, { code: '', name: '', spec: '', unit: '', category: '', safetyStock: undefined })
  dialogVisible.value = true
}

/** 保存物料 */
async function submit(): Promise<void> {
  if (!form.code.trim() || !form.name.trim() || !form.unit.trim()) {
    ElMessage.warning('请填写编码、名称和单位')
    return
  }

  saving.value = true
  try {
    await materialApi.create({ ...form })
    ElMessage.success('物料已创建')
    dialogVisible.value = false
    await loadMaterials()
  } finally {
    saving.value = false
  }
}

onMounted(loadMaterials)
</script>

<style scoped>
.material-hint { font-size: 12px; color: #64748b; line-height: 1.6; margin-top: 6px; }
.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.toolbar-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
</style>
