<template>
  <el-card>
    <template #header>
      <div class="toolbar">
        <BusinessHeading code="SUP" title="供应商管理" description="按编码或名称查找供应商，核对联系人与启用状态。" />
        <div class="toolbar-actions">
          <el-input v-model="keyword" :disabled="loading" clearable placeholder="供应商编码或名称" @keyup.enter="loadSuppliers" @clear="loadSuppliers" />
          <el-button :loading="loading" @click="loadSuppliers">查询</el-button>
          <el-button type="primary" @click="openDialog">新建供应商</el-button>
        </div>
      </div>
    </template>

    <el-table v-loading="loading" :data="suppliers" border>
      <el-table-column prop="code" label="编码" width="140" />
      <el-table-column prop="name" label="供应商名称" min-width="200" />
      <el-table-column prop="contactName" label="联系人" width="120" />
      <el-table-column prop="contactPhone" label="联系电话" width="150" />
      <el-table-column prop="status" label="状态" width="100">
        <template #default="{ row }">
          <el-tag :type="row.status === 'enabled' ? 'success' : 'info'">
            {{ row.status === 'enabled' ? '启用' : '停用' }}
          </el-tag>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dialogVisible" title="新建供应商" width="480px">
      <el-form :model="form" label-width="90px">
        <el-form-item label="编码" required>
          <el-input v-model="form.code" placeholder="如 SUP-003" />
        </el-form-item>
        <el-form-item label="名称" required>
          <el-input v-model="form.name" placeholder="供应商名称" />
        </el-form-item>
        <el-form-item label="联系人">
          <el-input v-model="form.contactName" />
        </el-form-item>
        <el-form-item label="联系电话">
          <el-input v-model="form.contactPhone" />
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

import { supplierApi, type SupplierRecord } from '@/api/procurement'

/** 供应商列表 */
const suppliers = ref<SupplierRecord[]>([])
/** 当前供应商搜索词 */
const keyword = ref('')
/** 列表加载状态 */
const loading = ref(false)
/** 新建弹窗显示状态 */
const dialogVisible = ref(false)
/** 保存按钮加载状态 */
const saving = ref(false)
/** 新建供应商表单 */
const form = reactive({
  code: '',
  name: '',
  contactName: '',
  contactPhone: ''
})

/** 加载供应商列表 */
async function loadSuppliers(): Promise<void> {
  loading.value = true
  try {
    const data = await supplierApi.list(keyword.value.trim() || undefined)
    suppliers.value = data.items
  } finally {
    loading.value = false
  }
}

/** 打开新建弹窗 */
function openDialog(): void {
  Object.assign(form, { code: '', name: '', contactName: '', contactPhone: '' })
  dialogVisible.value = true
}

/** 保存供应商 */
async function submit(): Promise<void> {
  if (!form.code.trim() || !form.name.trim()) {
    ElMessage.warning('请填写供应商编码和名称')
    return
  }

  saving.value = true
  try {
    await supplierApi.create({ ...form })
    ElMessage.success('供应商已创建')
    dialogVisible.value = false
    await loadSuppliers()
  } finally {
    saving.value = false
  }
}

onMounted(loadSuppliers)
</script>

<style scoped>
.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.toolbar-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
</style>
