<template>
  <el-card class="management-card">
    <template #header>
      <div class="toolbar">
        <BusinessHeading
          code="IAM"
          title="人员与权限管理"
          description="维护登录人员、分配角色，并按页面和按钮精确配置每个角色可执行的操作。"
        />
        <el-button :loading="loading" @click="loadAll">刷新</el-button>
      </div>
    </template>

    <el-tabs v-model="activeTab" type="border-card" class="management-tabs">
      <el-tab-pane v-if="userStore.can('users:view')" label="人员列表" name="users">
        <div class="users-pane">
          <div class="panel-toolbar">
            <div class="search">
              <el-input
                v-model="keyword"
                clearable
                placeholder="账号或姓名"
                @keyup.enter="loadUsers"
                @clear="loadUsers"
              />
              <el-button :loading="loading" @click="loadUsers">查询</el-button>
            </div>
            <el-button
              v-if="userStore.can('users:create')"
              type="primary"
              @click="openUserDialog()"
            >
              新增人员
            </el-button>
          </div>

          <div class="users-table">
            <!-- 表格始终占满剩余空间，数据超出行后由表格内部纵向滚动 -->
            <el-table v-loading="loading" :data="users" border height="100%">
              <el-table-column prop="username" label="登录账号" min-width="130" />
              <el-table-column prop="displayName" label="姓名" min-width="130" />
              <el-table-column label="部门" min-width="120">
                <template #default="{ row }">{{ row.department || '未设置' }}</template>
              </el-table-column>
              <el-table-column label="角色" min-width="140">
                <template #default="{ row }">
                  <el-tag type="info">{{ row.role?.name ?? '未分配' }}</el-tag>
                </template>
              </el-table-column>
              <el-table-column label="状态" width="100">
                <template #default="{ row }">
                  <el-tag :type="row.status === 'enabled' ? 'success' : 'info'">
                    {{ row.status === 'enabled' ? '启用' : '停用' }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column label="更新时间" min-width="180">
                <template #default="{ row }">{{ formatDateTime(row.updatedAt) }}</template>
              </el-table-column>
              <el-table-column
                v-if="userStore.can('users:edit') || userStore.can('users:delete')"
                label="操作"
                width="136"
                fixed="right"
              >
                <template #default="{ row }">
                  <el-button
                    v-if="userStore.can('users:edit')"
                    size="small"
                    @click="openUserDialog(row)"
                  >
                    修改
                  </el-button>
                  <el-button
                    v-if="userStore.can('users:delete')"
                    size="small"
                    type="danger"
                    plain
                    :disabled="row.id === userStore.user?.id"
                    @click="deleteUser(row)"
                  >
                    删除
                  </el-button>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </div>
      </el-tab-pane>

      <el-tab-pane v-if="userStore.can('roles:view')" label="角色权限" name="roles">
        <div class="role-layout">
          <aside class="role-list">
            <div class="role-list__head">
              <div class="role-list__title">
                <strong>角色列表</strong>
                <span class="role-list__count">{{ roles.length }} 个</span>
              </div>
              <el-button
                v-if="userStore.can('roles:edit')"
                type="primary"
                size="small"
                @click="openRoleDialog"
              >
                新增角色
              </el-button>
            </div>
            <div class="role-list__items">
              <button
                v-for="role in roles"
                :key="role.id"
                type="button"
                class="role-card"
                :class="{ 'is-active': role.id === selectedRoleId }"
                :title="role.description || role.name"
                @click="selectRole(role)"
              >
                <span class="role-card__head">
                  <strong>{{ role.name }}</strong>
                  <el-tag size="small" type="info" effect="plain">{{ role.userCount ?? 0 }} 人</el-tag>
                </span>
                <span class="role-card__code">{{ role.code }}</span>
                <span v-if="role.description" class="role-card__desc">{{ role.description }}</span>
              </button>
            </div>
          </aside>

          <section v-if="selectedRole" class="role-detail">
            <div class="role-meta">
              <div class="role-meta__title">
                <div class="role-meta__heading">
                  <h2>{{ selectedRole.name }}</h2>
                  <span class="role-meta__code">{{ selectedRole.code }}</span>
                </div>
                <p>{{ selectedRole.description || '暂无角色说明' }}</p>
              </div>
              <div class="role-meta__actions">
                <el-button
                  v-if="userStore.can('roles:edit') && !builtInCodes.includes(selectedRole.code)"
                  type="danger"
                  plain
                  :disabled="(selectedRole.userCount ?? 0) > 0"
                  :title="(selectedRole.userCount ?? 0) > 0 ? '仍有人员使用，不能删除' : ''"
                  @click="deleteRole"
                >
                  删除角色
                </el-button>
              </div>
            </div>

            <div class="role-detail__body">
              <section class="detail-card">
                <div class="detail-card__head">
                  <div>
                    <h3>角色资料</h3>
                    <p>维护角色显示名称与职责说明。</p>
                  </div>
                  <div class="detail-card__actions">
                    <el-button
                      v-if="userStore.can('roles:edit')"
                      :loading="savingRole"
                      @click="saveRoleInfo"
                    >
                      保存角色资料
                    </el-button>
                  </div>
                </div>
                <el-form :model="roleInfo" label-position="top" class="role-form">
                  <div class="role-form__grid">
                    <el-form-item label="角色名称">
                      <el-input v-model="roleInfo.name" :disabled="!userStore.can('roles:edit')" />
                    </el-form-item>
                    <el-form-item label="角色说明">
                      <el-input
                        v-model="roleInfo.description"
                        :disabled="!userStore.can('roles:edit')"
                        placeholder="说明该角色的业务职责"
                      />
                    </el-form-item>
                  </div>
                </el-form>
              </section>

              <section class="detail-card">
                <div class="detail-card__head">
                  <div>
                    <h3>按钮权限</h3>
                    <p>
                      一级选择业务模块，二级勾选具体操作按钮，保存后由后端接口强制校验。
                      <template v-if="selectedRole.code === 'admin'">系统管理员固定拥有全部权限。</template>
                    </p>
                  </div>
                  <div class="detail-card__actions">
                    <span class="permission-count">已选 {{ validSelectedCount }} / {{ totalPermissionCount }} 项</span>
                    <el-button
                      v-if="userStore.can('roles:edit') && selectedRole.code !== 'admin'"
                      type="primary"
                      :loading="savingPermissions"
                      @click="savePermissions"
                    >
                      保存权限
                    </el-button>
                  </div>
                </div>

                <div class="permission-picker">
                  <el-cascader
                    v-model="permissionForm"
                    :options="permissionTree"
                    :props="cascaderProps"
                    class="permission-cascader"
                    multiple
                    filterable
                    clearable
                    collapse-tags
                    collapse-tags-tooltip
                    :show-all-levels="false"
                    :max-collapse-tags="6"
                    :disabled="!userStore.can('roles:edit') || selectedRole.code === 'admin'"
                    placeholder="请选择业务模块与按钮权限"
                  />
                </div>
                <p class="permission-hint">
                  勾选模块可一次选中该模块下全部按钮；也可展开后只勾选具体按钮。已选项会以标签形式展示在输入框中。
                </p>
              </section>
            </div>
          </section>
        </div>
      </el-tab-pane>
    </el-tabs>

    <el-dialog
      v-model="userDialogVisible"
      :title="editingUserId ? '修改人员' : '新增人员'"
      width="500px"
      :close-on-click-modal="false"
    >
      <el-form :model="userForm" label-width="90px">
        <el-form-item label="登录账号" required>
          <el-input v-model="userForm.username" :disabled="Boolean(editingUserId)" placeholder="用于登录的唯一账号" />
        </el-form-item>
        <el-form-item label="显示名称" required>
          <el-input v-model="userForm.displayName" placeholder="显示在申请人、审批人位置" />
        </el-form-item>
        <el-form-item label="所属部门">
          <el-input
            v-model="userForm.department"
            maxlength="128"
            placeholder="用于业务数据隔离与知识库部门授权，留空归入未分配部门"
          />
        </el-form-item>
        <el-form-item label="角色" required>
          <el-select v-model="userForm.roleId" style="width: 100%" placeholder="选择角色">
            <el-option
              v-for="role in roles"
              :key="role.id"
              :label="`${role.name}（${role.code}）`"
              :value="role.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="状态">
          <el-radio-group v-model="userForm.status">
            <el-radio value="enabled">启用</el-radio>
            <el-radio value="disabled">停用</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item :label="editingUserId ? '重置密码' : '登录密码'" :required="!editingUserId">
          <el-input
            v-model="userForm.password"
            type="password"
            show-password
            autocomplete="new-password"
            :placeholder="editingUserId ? '留空则保持原密码' : '至少 6 位'"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="userDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="savingUser" @click="saveUser">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="roleDialogVisible"
      title="新增角色"
      width="480px"
      :close-on-click-modal="false"
    >
      <el-form :model="roleCreateForm" label-width="90px">
        <el-form-item label="角色编码" required>
          <el-input v-model="roleCreateForm.code" placeholder="小写字母开头，如 warehouse" />
        </el-form-item>
        <el-form-item label="角色名称" required>
          <el-input v-model="roleCreateForm.name" placeholder="如 仓库管理员" />
        </el-form-item>
        <el-form-item label="角色说明">
          <el-input v-model="roleCreateForm.description" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="roleDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="savingRole" @click="createRole">创建</el-button>
      </template>
    </el-dialog>
  </el-card>
</template>

<script setup lang="ts">
import type { UserDto } from '@procure-sync/shared'
import BusinessHeading from '@/components/business-heading.vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { computed, onMounted, reactive, ref } from 'vue'

import {
  roleApi,
  userApi,
  type PermissionGroup,
  type RoleRecord
} from '@/api/procurement'
import { useUserStore } from '@/stores/user'

/** 当前登录会话，用于控制管理按钮与管理员判定 */
const userStore = useUserStore()
/** 默认打开的标签页：没有人员查看权限时直接展示角色配置 */
const activeTab = ref(userStore.can('users:view') ? 'users' : 'roles')
/** 人员列表 */
const users = ref<UserDto[]>([])
/** 角色列表 */
const roles = ref<RoleRecord[]>([])
/** 完整按钮权限目录 */
const permissionCatalog = ref<PermissionGroup[]>([])
/** 权限下拉树：第一层为业务模块，第二层为具体按钮权限 */
const permissionTree = computed(() =>
  permissionCatalog.value.map((group) => ({
    value: `group:${group.key}`,
    label: `${group.label}（${group.permissions.length}）`,
    children: group.permissions.map((permission) => ({
      value: permission.code,
      label: permission.label
    }))
  }))
)
/** 级联下拉配置：多选且只回传末级按钮权限编码 */
const cascaderProps = {
  multiple: true,
  emitPath: false,
  checkStrictly: false,
  expandTrigger: 'hover' as const
}
/** 权限目录中的合法按钮编码集合，保存前过滤分组节点 */
const validPermissionCodes = computed(
  () => new Set(permissionCatalog.value.flatMap((group) => group.permissions.map((item) => item.code)))
)
/** 目录中的按钮总数 */
const totalPermissionCount = computed(() => validPermissionCodes.value.size)
/** 当前角色实际勾选的合法按钮数量 */
const validSelectedCount = computed(
  () => permissionForm.value.filter((code) => validPermissionCodes.value.has(code)).length
)
/** 页面数据加载状态 */
const loading = ref(false)
/** 人员搜索关键字 */
const keyword = ref('')
/** 当前选中的角色 ID */
const selectedRoleId = ref('')
/** 当前选中的角色 */
const selectedRole = computed(() =>
  roles.value.find((role) => role.id === selectedRoleId.value)
)
/** 不可删除的系统内置角色编码 */
const builtInCodes = ['admin', 'approver', 'user', 'knowledge-admin']

/** 人员新增/修改弹窗显示状态 */
const userDialogVisible = ref(false)
/** 正在修改的人员 ID，空值表示新增 */
const editingUserId = ref('')
/** 人员保存状态 */
const savingUser = ref(false)
/** 人员表单 */
const userForm = reactive({
  username: '',
  displayName: '',
  /** 用户所属部门，用于业务数据行级隔离与知识库部门授权。 */
  department: '',
  roleId: '',
  status: 'enabled' as 'enabled' | 'disabled',
  password: ''
})

/** 当前角色资料编辑表单 */
const roleInfo = reactive({ name: '', description: '' })
/** 当前角色已勾选的权限编码 */
const permissionForm = ref<string[]>([])
/** 角色资料保存状态 */
const savingRole = ref(false)
/** 权限保存状态 */
const savingPermissions = ref(false)
/** 新增角色弹窗显示状态 */
const roleDialogVisible = ref(false)
/** 新增角色表单 */
const roleCreateForm = reactive({ code: '', name: '', description: '' })

/**
 * 格式化本地时间
 * @param value ISO 时间文本
 * @returns 中文本地时间
 */
function formatDateTime(value?: string): string {
  return value ? new Date(value).toLocaleString('zh-CN', { hour12: false }) : '--'
}

/** 加载人员列表 */
async function loadUsers(): Promise<void> {
  if (!userStore.can('users:view')) return
  const data = await userApi.list(keyword.value.trim() || undefined)
  users.value = data.items
}

/** 加载角色与权限目录 */
async function loadRoles(): Promise<void> {
  if (!userStore.canAny(['users:view', 'roles:view'])) return
  const roleData = await roleApi.list()
  roles.value = roleData
  if (userStore.can('roles:view')) {
    permissionCatalog.value = await roleApi.catalog()
  }
  const stillExists = roles.value.some((role) => role.id === selectedRoleId.value)
  if (!stillExists) selectedRoleId.value = roles.value[0]?.id ?? ''
  if (selectedRole.value) selectRole(selectedRole.value)
}

/** 刷新页面全部数据 */
async function loadAll(): Promise<void> {
  loading.value = true
  try {
    await Promise.all([loadUsers(), loadRoles()])
  } finally {
    loading.value = false
  }
}

/**
 * 选择角色并同步右侧编辑表单
 * @param role 角色记录
 */
function selectRole(role: RoleRecord): void {
  selectedRoleId.value = role.id
  roleInfo.name = role.name
  roleInfo.description = role.description ?? ''
  permissionForm.value = [...(role.permissions ?? [])]
}

/**
 * 打开人员弹窗
 * @param user 传入人员表示修改，不传表示新增
 */
function openUserDialog(user?: UserDto): void {
  editingUserId.value = user?.id ?? ''
  Object.assign(userForm, {
    username: user?.username ?? '',
    displayName: user?.displayName ?? '',
    department: user?.department ?? '',
    roleId: user?.roleId ?? roles.value.find((role) => role.code === 'user')?.id ?? '',
    status: user?.status ?? 'enabled',
    password: ''
  })
  userDialogVisible.value = true
}

/** 保存人员信息；修改时密码留空不改密码 */
async function saveUser(): Promise<void> {
  if (savingUser.value) return
  if (!userForm.username.trim() || !userForm.displayName.trim() || !userForm.roleId) {
    ElMessage.warning('请填写账号、显示名称并选择角色')
    return
  }
  if (!editingUserId.value && userForm.password.length < 6) {
    ElMessage.warning('登录密码至少 6 位')
    return
  }
  if (userForm.password && userForm.password.length < 6) {
    ElMessage.warning('重置密码至少 6 位')
    return
  }

  savingUser.value = true
  try {
    const payload: Record<string, unknown> = {
      username: userForm.username.trim(),
      displayName: userForm.displayName.trim(),
      department: userForm.department.trim(),
      roleId: userForm.roleId,
      status: userForm.status
    }
    if (userForm.password) payload.password = userForm.password
    if (editingUserId.value) {
      await userApi.update(editingUserId.value, payload)
      ElMessage.success('人员信息已更新')
    } else {
      await userApi.create(payload)
      ElMessage.success('人员已创建')
    }
    userDialogVisible.value = false
    await loadUsers()
  } finally {
    savingUser.value = false
  }
}

/**
 * 删除人员账号
 * @param user 人员记录
 */
async function deleteUser(user: UserDto): Promise<void> {
  const confirmed = await confirmAction(
    `确定删除人员“${user.displayName}”吗？有采购历史引用的账号只能停用。`,
    '删除人员'
  )
  if (!confirmed) return
  await userApi.remove(user.id)
  ElMessage.success('人员已删除')
  await loadUsers()
}

/** 保存当前角色名称与说明 */
async function saveRoleInfo(): Promise<void> {
  if (!selectedRole.value || !roleInfo.name.trim()) {
    ElMessage.warning('请填写角色名称')
    return
  }
  savingRole.value = true
  try {
    await roleApi.update(selectedRole.value.id, {
      name: roleInfo.name.trim(),
      description: roleInfo.description.trim()
    })
    ElMessage.success('角色资料已保存')
    await loadRoles()
    selectRole(selectedRole.value)
  } finally {
    savingRole.value = false
  }
}

/** 保存当前角色的按钮权限 */
async function savePermissions(): Promise<void> {
  if (!selectedRole.value) return
  savingPermissions.value = true
  try {
    const selectedPermissions = permissionForm.value.filter((code) =>
      validPermissionCodes.value.has(code)
    )
    await roleApi.updatePermissions(selectedRole.value.id, selectedPermissions)
    ElMessage.success('按钮权限已保存，后端立即生效')
    await loadRoles()
  } finally {
    savingPermissions.value = false
  }
}

/** 打开新增角色弹窗 */
function openRoleDialog(): void {
  Object.assign(roleCreateForm, { code: '', name: '', description: '' })
  roleDialogVisible.value = true
}

/** 创建自定义角色并立即选中配置权限 */
async function createRole(): Promise<void> {
  if (!/^[a-z][a-z0-9_-]{1,31}$/.test(roleCreateForm.code.trim())) {
    ElMessage.warning('角色编码需以小写字母开头，长度 2 到 32 位')
    return
  }
  if (!roleCreateForm.name.trim()) {
    ElMessage.warning('请填写角色名称')
    return
  }
  savingRole.value = true
  try {
    const created = await roleApi.create({
      code: roleCreateForm.code.trim().toLowerCase(),
      name: roleCreateForm.name.trim(),
      description: roleCreateForm.description.trim()
    })
    roleDialogVisible.value = false
    ElMessage.success('角色已创建，请继续勾选按钮权限')
    await loadRoles()
    selectRole(roles.value.find((role) => role.id === created.id) ?? created)
  } finally {
    savingRole.value = false
  }
}

/** 删除未使用的自定义角色 */
async function deleteRole(): Promise<void> {
  if (!selectedRole.value) return
  const confirmed = await confirmAction(
    `确定删除角色“${selectedRole.value.name}”吗？`,
    '删除角色'
  )
  if (!confirmed) return
  await roleApi.remove(selectedRole.value.id)
  ElMessage.success('角色已删除')
  selectedRoleId.value = ''
  await loadRoles()
}

/**
 * 通用确认弹窗，取消时不抛异常
 * @param message 确认说明
 * @param title 弹窗标题
 * @returns 用户是否确认
 */
async function confirmAction(message: string, title: string): Promise<boolean> {
  try {
    await ElMessageBox.confirm(message, title, {
      confirmButtonText: '确定',
      cancelButtonText: '取消',
      type: 'warning'
    })
    return true
  } catch {
    return false
  }
}

onMounted(loadAll)
</script>

<style scoped>
.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

/* 页面整体限制在可视区内，角色与人员列表在各自容器内滚动，避免内容把整页撑长 */
.management-card {
  display: flex;
  flex: 1;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  max-height: none;
}

.management-card :deep(.el-card__header) {
  flex: none;
}

.management-card :deep(.el-card__body) {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 0;
  padding: 18px 20px;
}

.management-tabs {
  display: flex;
  flex: 1;
  flex-direction: column-reverse;
  min-height: 0;
  border-radius: 12px;
  overflow: hidden;
}

.management-tabs :deep(.el-tabs__header) {
  flex: none;
}

.management-tabs :deep(.el-tabs__content) {
  flex: 1;
  min-height: 0;
  padding: 16px;
  overflow: hidden;
}

.management-tabs :deep(.el-tab-pane) {
  height: 100%;
  min-height: 0;
}

.users-pane {
  display: flex;
  flex-direction: column;
  gap: 14px;
  height: 100%;
  min-height: 0;
}

.panel-toolbar {
  display: flex;
  flex: none;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.search {
  display: flex;
  gap: 8px;
  min-width: 280px;
}

.users-table {
  flex: 1;
  min-height: 0;
  border-radius: 10px;
  overflow: hidden;
}

.role-layout {
  display: grid;
  grid-template-columns: minmax(230px, 280px) minmax(0, 1fr);
  gap: 16px;
  height: 100%;
  min-height: 0;
}

.role-list {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 12px;
  background: var(--el-fill-color-blank);
  overflow: hidden;
}

.role-list__head {
  display: flex;
  flex: none;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 11px 14px;
  border-bottom: 1px solid var(--el-border-color-lighter);
  background: var(--el-fill-color-light);
}

.role-list__title {
  display: flex;
  align-items: baseline;
  gap: 8px;
  min-width: 0;
}

.role-list__title strong {
  font-size: 14px;
}

.role-list__count {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}

.role-list__items {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 6px;
  min-height: 0;
  padding: 8px;
  overflow-y: auto;
  scrollbar-width: thin;
  scrollbar-color: var(--el-border-color-darker) transparent;
}

.role-list__items::-webkit-scrollbar {
  width: 5px;
}

.role-list__items::-webkit-scrollbar-thumb {
  border-radius: 999px;
  background: var(--el-border-color-darker);
}

.role-card {
  display: flex;
  flex: none;
  flex-direction: column;
  gap: 4px;
  width: 100%;
  padding: 10px 12px;
  border: 1px solid transparent;
  border-radius: 9px;
  background: transparent;
  color: var(--el-text-color-primary);
  text-align: left;
  cursor: pointer;
  transition: background-color 0.16s ease, border-color 0.16s ease;
}

.role-card:hover {
  border-color: var(--el-border-color-lighter);
  background: var(--el-fill-color-light);
}

.role-card.is-active {
  border-color: var(--el-color-primary-light-5);
  background: var(--el-color-primary-light-9);
  box-shadow: inset 3px 0 0 var(--el-color-primary);
}

.role-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.role-card__head strong {
  overflow: hidden;
  font-size: 13px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.role-card__code {
  font: 11px/1.4 ui-monospace, monospace;
  color: var(--el-text-color-secondary);
}

.role-card__desc {
  display: -webkit-box;
  overflow: hidden;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.55;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.role-detail {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 12px;
  background: var(--el-fill-color-blank);
  overflow: hidden;
}

.role-meta {
  display: flex;
  flex: none;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding: 14px 18px;
  border-bottom: 1px solid var(--el-border-color-lighter);
  background: linear-gradient(105deg, var(--el-fill-color-light), var(--el-fill-color-blank) 72%);
}

.role-meta__title {
  min-width: 0;
}

.role-meta__heading {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.role-meta h2 {
  margin: 0;
  font-size: 17px;
  line-height: 1.3;
}

.role-meta__code {
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--el-fill-color-dark);
  color: var(--el-text-color-secondary);
  font: 11px/1.5 ui-monospace, monospace;
}

.role-meta p {
  margin: 5px 0 0;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.55;
}

.role-meta__actions {
  display: flex;
  flex: none;
  flex-wrap: wrap;
  gap: 8px;
}

.role-detail__body {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 14px;
  min-height: 0;
  padding: 16px 18px;
  overflow-y: auto;
  background: var(--el-fill-color-extra-light);
  scrollbar-width: thin;
  scrollbar-color: var(--el-border-color-darker) transparent;
}

.role-detail__body::-webkit-scrollbar {
  width: 6px;
}

.role-detail__body::-webkit-scrollbar-thumb {
  border-radius: 999px;
  background: var(--el-border-color-darker);
}

.detail-card {
  flex: none;
  padding: 14px 16px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 10px;
  background: var(--el-bg-color);
}

.detail-card__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}

.detail-card__head h3 {
  margin: 0 0 3px;
  font-size: 14px;
}

.detail-card__head p {
  margin: 0;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.55;
}

.detail-card__actions {
  display: flex;
  flex: none;
  align-items: center;
  gap: 10px;
  white-space: nowrap;
}

.permission-count {
  padding: 3px 9px;
  border-radius: 999px;
  background: var(--el-fill-color-light);
  color: var(--el-text-color-secondary);
  font-size: 12px;
  font-weight: 500;
}

.role-form {
  margin: 0;
}

.role-form__grid {
  display: grid;
  grid-template-columns: minmax(0, 0.8fr) minmax(0, 1.4fr);
  gap: 14px;
}

.role-form :deep(.el-form-item) {
  margin-bottom: 0;
}

.role-form :deep(.el-form-item__label) {
  padding-bottom: 4px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.4;
}

.permission-picker {
  padding: 10px 12px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 9px;
  background: var(--el-fill-color-light);
}

.permission-picker :deep(.permission-cascader) {
  width: 100%;
}

.permission-picker :deep(.el-cascader__tags) {
  flex-wrap: wrap;
  row-gap: 4px;
}

.permission-hint {
  margin: 8px 2px 0;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.55;
}

@media (max-width: 860px) {
  .management-card {
    height: 100%;
    min-height: 0;
    max-height: none;
  }

  .management-card :deep(.el-card__body) {
    display: flex;
    overflow: hidden;
  }

  .management-tabs :deep(.el-tabs__content) {
    padding: 12px;
    overflow: hidden;
  }

  .management-tabs :deep(.el-tab-pane) {
    height: 100%;
  }

  .users-pane {
    height: 100%;
  }

  .users-table {
    flex: 1;
  }

  .users-table :deep(.el-table) {
    height: 100% !important;
  }

  .role-layout {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: minmax(0, 220px) minmax(0, 1fr);
    height: 100%;
    overflow: hidden;
  }

  .role-list {
    max-height: none;
  }

  .role-detail {
    overflow: hidden;
  }

  .role-detail__body {
    padding: 12px;
    overflow-y: auto;
  }

  .role-form__grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .role-meta,
  .detail-card__head,
  .toolbar,
  .panel-toolbar {
    flex-wrap: wrap;
  }

  .search {
    width: 100%;
    min-width: 0;
    flex-wrap: wrap;
  }
}
</style>
