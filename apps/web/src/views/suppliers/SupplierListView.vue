<template>
  <el-card>
    <template #header>
      <div class="toolbar">
        <BusinessHeading code="SUP" title="供应商管理" description="按编码或名称查找供应商，核对联系人与启用状态。" />
        <div class="toolbar-actions">
          <el-input v-model="keyword" :disabled="loading" clearable placeholder="供应商编码或名称" @keyup.enter="loadSuppliers" @clear="loadSuppliers" />
          <el-button :loading="loading" @click="loadSuppliers">查询</el-button>
          <el-button
            v-if="userStore.can('suppliers:create')"
            type="primary"
            @click="openDialog()"
          >
            新建供应商
          </el-button>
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
      <el-table-column
        v-if="userStore.can('suppliers:edit') || userStore.can('suppliers:delete')"
        label="操作"
        width="136"
        fixed="right"
      >
        <template #default="{ row }">
          <el-button
            v-if="userStore.can('suppliers:edit')"
            size="small"
            @click="openDialog(row)"
          >
            修改
          </el-button>
          <el-button
            v-if="userStore.can('suppliers:delete')"
            size="small"
            type="danger"
            plain
            @click="removeSupplier(row)"
          >
            删除
          </el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dialogVisible" :title="editing ? '修改供应商' : '新建供应商'" width="480px">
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
        <el-form-item label="邮箱">
          <el-input v-model="form.email" placeholder="可选" />
        </el-form-item>
        <el-form-item label="地址">
          <el-input v-model="form.address" placeholder="可选" />
        </el-form-item>
        <el-form-item label="状态">
          <el-radio-group v-model="form.status">
            <el-radio value="enabled">启用</el-radio>
            <el-radio value="disabled">停用</el-radio>
          </el-radio-group>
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
import { ElMessage, ElMessageBox } from 'element-plus'
import { onMounted, reactive, ref } from 'vue'

import { supplierApi, type SupplierRecord } from '@/api/procurement'
import { useUserStore } from '@/stores/user'

/** 当前登录会话，用于按按钮权限显示操作 */
const userStore = useUserStore()

/** 供应商列表 */
const suppliers = ref<SupplierRecord[]>([])
/** 当前供应商搜索词 */
const keyword = ref('')
/** 列表加载状态 */
const loading = ref(false)
/** 新建弹窗显示状态 */
const dialogVisible = ref(false)
/** 正在修改的供应商，空值表示新建 */
const editing = ref<SupplierRecord>()
/** 保存按钮加载状态 */
const saving = ref(false)
/** 新建供应商表单 */
const form = reactive({
  code: '',
  name: '',
  contactName: '',
  contactPhone: '',
  email: '',
  address: '',
  status: 'enabled' as 'enabled' | 'disabled'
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

/**
 * 打开供应商弹窗
 * @param row 传入记录表示修改，不传表示新建
 */
function openDialog(row?: SupplierRecord): void {
  editing.value = row
  Object.assign(form, {
    code: row?.code ?? '',
    name: row?.name ?? '',
    contactName: row?.contactName ?? '',
    contactPhone: row?.contactPhone ?? '',
    email: row?.email ?? '',
    address: row?.address ?? '',
    status: row?.status === 'disabled' ? 'disabled' : 'enabled'
  })
  dialogVisible.value = true
}

/** 保存供应商 */
async function submit(): Promise<void> {
  if (saving.value) return
  const code = form.code.trim()
  const name = form.name.trim()
  if (!code || !name) {
    ElMessage.warning('请填写供应商编码和名称')
    return
  }

  saving.value = true
  try {
    const payload = {
      ...form,
      code,
      name,
      contactName: form.contactName.trim(),
      contactPhone: form.contactPhone.trim(),
      email: form.email.trim() || undefined,
      address: form.address.trim()
    }
    if (editing.value) {
      await supplierApi.update(editing.value.id, payload)
      ElMessage.success('供应商已更新')
    } else {
      await supplierApi.create(payload)
      ElMessage.success('供应商已创建')
    }
    dialogVisible.value = false
    await loadSuppliers()
  } catch {
    // 请求拦截器已展示服务端返回的具体原因，保留弹窗与输入便于用户修正。
  } finally {
    saving.value = false
  }
}

/**
 * 确认后删除供应商
 * @param row 供应商记录
 */
async function removeSupplier(row: SupplierRecord): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确定删除供应商“${row.name}”吗？已被报价或订单引用的供应商只能停用。`,
      '删除供应商',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  await supplierApi.remove(row.id)
  ElMessage.success('供应商已删除')
  await loadSuppliers()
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
