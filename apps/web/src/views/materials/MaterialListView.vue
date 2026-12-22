<template>
  <el-card>
    <template #header>
      <div class="toolbar">
        <BusinessHeading code="MAT" title="物料管理" description="查找物料编码、规格和单位，维护采购使用的基础档案。" />
        <div class="toolbar-actions">
          <el-input v-model="keyword" :disabled="loading" clearable placeholder="物料编码或名称" @keyup.enter="loadMaterials" @clear="loadMaterials" />
          <el-button :loading="loading" @click="loadMaterials">查询</el-button>
          <el-button
            v-if="userStore.can('materials:create')"
            type="primary"
            @click="openDialog()"
          >
            新建物料
          </el-button>
        </div>
      </div>
    </template>

    <el-table v-loading="loading" :data="materials" border>
      <el-table-column prop="code" label="编码" width="140" />
      <el-table-column prop="name" label="物料名称" min-width="180" />
      <el-table-column prop="spec" label="规格型号" min-width="160" />
      <el-table-column prop="unit" label="单位" width="80" />
      <el-table-column prop="category" label="分类" width="120" />
      <el-table-column label="当前库存" min-width="130">
        <template #default="{ row }">
          <template v-if="stockOf(row.id)">
            <span>{{ formatQuantity(stockOf(row.id)?.balance) }} {{ row.unit }}</span>
            <el-tag v-if="stockOf(row.id)?.belowSafety" size="small" type="warning" class="material-stock-tag">
              低于安全
            </el-tag>
          </template>
          <span v-else>—</span>
        </template>
      </el-table-column>
      <el-table-column label="待入库" min-width="105">
        <template #default="{ row }">
          <span v-if="stockOf(row.id)">
            {{ formatQuantity(stockOf(row.id)?.pendingInbound) }} {{ row.unit }}
          </span>
          <span v-else>—</span>
        </template>
      </el-table-column>
      <el-table-column label="安全库存" min-width="110"><template #default="{ row }">{{ row.safetyStock ?? '未设置' }}</template></el-table-column>
      <el-table-column label="建议申请" min-width="120">
        <template #default="{ row }">
          <template v-if="stockOf(row.id)">
            <span :class="{ 'material-stock-warning': Number(stockOf(row.id)?.suggestedPurchase) > 0 }">
              {{ formatQuantity(stockOf(row.id)?.suggestedPurchase) }} {{ row.unit }}
            </span>
          </template>
          <span v-else>—</span>
        </template>
      </el-table-column>
      <el-table-column prop="status" label="状态" width="100">
        <template #default="{ row }">
          <el-tag :type="row.status === 'enabled' ? 'success' : 'info'">
            {{ row.status === 'enabled' ? '启用' : '停用' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column
        v-if="userStore.can('materials:edit') || userStore.can('materials:delete')"
        label="操作"
        width="136"
        fixed="right"
      >
        <template #default="{ row }">
          <el-button
            v-if="userStore.can('materials:edit')"
            size="small"
            @click="openDialog(row)"
          >
            修改
          </el-button>
          <el-button
            v-if="userStore.can('materials:delete')"
            size="small"
            type="danger"
            plain
            @click="removeMaterial(row)"
          >
            删除
          </el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog v-model="dialogVisible" :title="editing ? '修改物料' : '新建物料'" width="480px">
      <el-form :model="form" label-width="90px">
        <el-form-item label="编码" required>
          <el-input v-model="form.code" placeholder="如 MAT-004" />
        </el-form-item>
        <el-form-item label="名称" required>
          <el-input v-model="form.name" />
        </el-form-item>
        <el-form-item label="规格型号">
          <el-select
            v-model="form.spec"
            class="material-select"
            filterable
            allow-create
            default-first-option
            clearable
            placeholder="选择或输入规格型号"
          >
            <el-option v-for="item in specOptions" :key="item" :label="item" :value="item" />
          </el-select>
        </el-form-item>
        <el-form-item label="单位" required>
          <el-select
            v-model="form.unit"
            class="material-select"
            filterable
            allow-create
            default-first-option
            clearable
            placeholder="选择或输入单位"
          >
            <el-option v-for="item in unitOptions" :key="item" :label="item" :value="item" />
          </el-select>
        </el-form-item>
        <el-form-item label="分类">
          <el-select
            v-model="form.category"
            class="material-select"
            filterable
            allow-create
            default-first-option
            clearable
            placeholder="选择或输入分类"
          >
            <el-option v-for="item in categoryOptions" :key="item" :label="item" :value="item" />
          </el-select>
        </el-form-item>
        <el-form-item label="安全库存"><el-input-number v-model="form.safetyStock" :min="0" :precision="4" placeholder="可选" /><span class="material-hint">低于此数量时，采购协同中心显示预警。</span></el-form-item>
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
import type { MaterialOptionConfig } from '@procure-sync/shared'
import BusinessHeading from '@/components/business-heading.vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { computed, onMounted, reactive, ref } from 'vue'

import {
  inventoryApi,
  materialApi,
  type InventorySummaryRecord,
  type MaterialRecord
} from '@/api/procurement'
import { useUserStore } from '@/stores/user'
import { formatQuantity } from '@/utils/procurement'

/** 当前登录会话，用于按按钮权限显示操作 */
const userStore = useUserStore()

/** 物料列表 */
const materials = ref<MaterialRecord[]>([])
/** 当前库存、待入库与补库建议，按物料 ID 关联 */
const inventorySummary = ref<InventorySummaryRecord[]>([])
/** 已加载过的物料快照，用于汇总规格、单位与分类的历史取值 */
const knownMaterials = ref<MaterialRecord[]>([])
/** 管理员配置的下拉预设，加载失败时仍可使用历史值与手动输入 */
const optionConfig = ref<MaterialOptionConfig>({ spec: [], unit: [], category: [] })
/** 当前物料搜索词 */
const keyword = ref('')
/** 列表加载状态 */
const loading = ref(false)
/** 新建弹窗显示状态 */
const dialogVisible = ref(false)
/** 正在修改的物料，空值表示新建 */
const editing = ref<MaterialRecord>()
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
  safetyStock: undefined as number | undefined,
  status: 'enabled' as 'enabled' | 'disabled'
})

/**
 * 合并预设与历史取值，去重后生成下拉选项
 * @param presets 固定预设项，排在前面
 * @param history 历史数据中的取值，排在预设项之后
 * @returns 去重后的可选项列表
 */
function buildOptions(presets: string[], history: Array<string | null | undefined>): string[] {
  const seen = new Set<string>()
  const options: string[] = []
  for (const raw of [...presets, ...history]) {
    const value = raw?.trim()
    if (!value || seen.has(value)) continue
    seen.add(value)
    options.push(value)
  }
  return options
}

/** 规格型号可选项：管理员配置的常用规格在前，历史录入过的规格在后。 */
const specOptions = computed(() =>
  buildOptions(optionConfig.value.spec, knownMaterials.value.map((item) => item.spec))
)
/** 计量单位可选项：管理员配置的常用单位在前，历史录入过的自定义单位在后。 */
const unitOptions = computed(() =>
  buildOptions(optionConfig.value.unit, knownMaterials.value.map((item) => item.unit))
)
/** 物料分类可选项：管理员配置的常用分类在前，历史录入过的自定义分类在后。 */
const categoryOptions = computed(() =>
  buildOptions(optionConfig.value.category, knownMaterials.value.map((item) => item.category))
)
/** 按物料 ID 快速读取库存汇总，避免列表每行重复查找 */
const inventoryByMaterial = computed(
  () => new Map(inventorySummary.value.map((item) => [item.materialId, item]))
)

/**
 * 获取指定物料的库存汇总
 * @param materialId 物料 ID
 * @returns 库存汇总，无权限或未加载时为空
 */
function stockOf(materialId: string): InventorySummaryRecord | undefined {
  return inventoryByMaterial.value.get(materialId)
}

/**
 * 将新加载的物料合并进历史快照，避免按关键字筛选后下拉选项丢失
 * @param items 本次加载的物料列表
 */
function mergeKnownMaterials(items: MaterialRecord[]): void {
  const merged = new Map(knownMaterials.value.map((item) => [item.id, item]))
  for (const item of items) {
    merged.set(item.id, item)
  }
  knownMaterials.value = [...merged.values()]
}

/** 加载物料列表 */
async function loadMaterials(): Promise<void> {
  loading.value = true
  try {
    const normalizedKeyword = keyword.value.trim() || undefined
    const [data, stockData] = await Promise.all([
      materialApi.list(normalizedKeyword),
      userStore.can('inventory:view')
        ? inventoryApi.summary(normalizedKeyword)
        : Promise.resolve(null)
    ])
    materials.value = data.items
    inventorySummary.value = stockData?.items ?? []
    mergeKnownMaterials(data.items)
  } finally {
    loading.value = false
  }
}

/** 加载管理员配置的下拉预设 */
async function loadOptionConfig(): Promise<void> {
  try {
    optionConfig.value = await materialApi.getOptions()
  } catch {
    // 请求拦截器已提示失败原因，下拉仍可使用历史值与手动输入。
  }
}

/**
 * 打开物料弹窗
 * @param row 传入记录表示修改，不传表示新建
 */
function openDialog(row?: MaterialRecord): void {
  editing.value = row
  Object.assign(form, {
    code: row?.code ?? '',
    name: row?.name ?? '',
    spec: row?.spec ?? '',
    unit: row?.unit ?? '',
    category: row?.category ?? '',
    safetyStock: row?.safetyStock == null ? undefined : Number(row.safetyStock),
    status: row?.status === 'disabled' ? 'disabled' : 'enabled'
  })
  dialogVisible.value = true
}

/** 保存物料 */
async function submit(): Promise<void> {
  if (saving.value) return
  // 可清空下拉在未选中时会写回 undefined，提交前统一转为空字符串避免校验前抛错。
  const code = (form.code ?? '').trim()
  const name = (form.name ?? '').trim()
  const unit = (form.unit ?? '').trim()
  const spec = (form.spec ?? '').trim()
  const category = (form.category ?? '').trim()
  if (!code || !name || !unit) {
    ElMessage.warning('请填写编码、名称和单位')
    return
  }

  saving.value = true
  try {
    const payload = { ...form, code, name, spec, unit, category }
    if (editing.value) {
      const updated = await materialApi.update(editing.value.id, payload)
      mergeKnownMaterials([updated])
      ElMessage.success('物料已更新')
    } else {
      const created = await materialApi.create(payload)
      mergeKnownMaterials([created])
      ElMessage.success('物料已创建')
    }
    dialogVisible.value = false
    await loadMaterials()
  } finally {
    saving.value = false
  }
}

/**
 * 确认后删除物料
 * @param row 物料记录
 */
async function removeMaterial(row: MaterialRecord): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确定删除物料“${row.name}”吗？已被申请或库存引用的物料只能停用。`,
      '删除物料',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' }
    )
  } catch {
    return
  }
  await materialApi.remove(row.id)
  ElMessage.success('物料已删除')
  await loadMaterials()
}

onMounted(() => {
  void loadOptionConfig()
  void loadMaterials()
})
</script>

<style scoped>
.material-hint { font-size: 12px; color: #64748b; line-height: 1.6; margin-top: 6px; }
.material-select { width: 100%; }
.material-stock-tag { margin-left: 6px; }
.material-stock-warning { color: var(--el-color-warning); font-weight: 600; }
.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.toolbar-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
</style>
