<template>
  <div>
    <el-card>
      <template #header>工作台</template>
      <p>采购协同管理系统骨架已就绪，业务模块待接入。</p>
    </el-card>

    <el-row :gutter="16" class="dashboard__row">
      <el-col v-for="item in modules" :key="item.title" :span="6">
        <el-card shadow="hover">
          <div class="dashboard__module-title">{{ item.title }}</div>
          <div class="dashboard__module-desc">{{ item.description }}</div>
        </el-card>
      </el-col>
    </el-row>
  </div>
</template>

<script setup lang="ts">
/** 首页模块占位数据 */
const modules = [
  { title: '供应商', description: '供应商档案与准入管理' },
  { title: '物料', description: '物料主数据与分类管理' },
  { title: '采购申请', description: '申请单编制与提交' },
  { title: '审批中心', description: '待办审批与审批记录' }
]
</script>

<style scoped>
.dashboard__row {
  margin-top: 16px;
}

.dashboard__module-title {
  font-size: 15px;
  font-weight: 600;
}

.dashboard__module-desc {
  margin-top: 8px;
  color: #909399;
  font-size: 13px;
}
</style>
