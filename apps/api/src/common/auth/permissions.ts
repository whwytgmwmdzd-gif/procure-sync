/** 系统全部按钮与页面权限编码，角色管理页面按此目录展示勾选项 */
export const ALL_PERMISSION_CODES = [
  'dashboard:view',
  'suppliers:view',
  'suppliers:create',
  'suppliers:edit',
  'suppliers:delete',
  'materials:view',
  'materials:create',
  'materials:edit',
  'materials:delete',
  'purchase-requests:view',
  'purchase-requests:create',
  'purchase-requests:edit',
  'purchase-requests:submit',
  'purchase-requests:delete',
  'rfqs:view',
  'rfqs:create',
  'rfqs:edit',
  'rfqs:delete',
  'rfqs:send',
  'rfqs:close',
  'quotations:view',
  'quotations:create',
  'quotations:edit',
  'quotations:delete',
  'quotations:select',
  'quotations:reject',
  'approvals:view',
  'approvals:approve',
  'approvals:reject',
  'knowledge:view',
  'knowledge:manage',
  'orders:view',
  'orders:create',
  'orders:edit',
  'orders:delete',
  'orders:confirm',
  'orders:receive',
  'inventory:view',
  'inventory:create',
  'inventory:edit',
  'inventory:delete',
  'invoices:view',
  'invoices:create',
  'invoices:edit',
  'invoices:delete',
  'payments:view',
  'payments:create',
  'payments:edit',
  'payments:delete',
  'users:view',
  'users:create',
  'users:edit',
  'users:delete',
  'roles:view',
  'roles:edit',
  'settings:view',
  'settings:edit',
  'data:all-departments'
] as const

/** 权限编码类型，所有路由与前端按钮统一使用这里的枚举值 */
export type PermissionCode = (typeof ALL_PERMISSION_CODES)[number]

/** 单个权限的展示信息 */
export interface PermissionDefinition {
  /** 权限编码 */
  code: PermissionCode
  /** 页面上显示的按钮或入口名称 */
  label: string
  /** 权限用途说明 */
  description: string
}

/** 权限目录分组 */
export interface PermissionGroup {
  /** 分组编码 */
  key: string
  /** 分组名称 */
  label: string
  /** 分组下可勾选的权限 */
  permissions: PermissionDefinition[]
}

/** 角色管理页面使用的完整权限目录 */
export const PERMISSION_CATALOG: PermissionGroup[] = [
  {
    key: 'dashboard',
    label: '工作台',
    permissions: [{ code: 'dashboard:view', label: '查看工作台', description: '查看工作台统计与采购协同数据。' }]
  },
  {
    key: 'suppliers',
    label: '供应商',
    permissions: [
      { code: 'suppliers:view', label: '查看供应商', description: '进入供应商页面并查看列表。' },
      { code: 'suppliers:create', label: '新建供应商', description: '新建供应商档案。' },
      { code: 'suppliers:edit', label: '修改供应商', description: '编辑已有供应商档案。' },
      { code: 'suppliers:delete', label: '删除供应商', description: '删除未被业务单据引用的供应商。' }
    ]
  },
  {
    key: 'materials',
    label: '物料',
    permissions: [
      { code: 'materials:view', label: '查看物料', description: '进入物料页面并查看列表及下拉选项。' },
      { code: 'materials:create', label: '新建物料', description: '新建物料主数据。' },
      { code: 'materials:edit', label: '修改物料', description: '编辑物料名称、规格、状态等信息。' },
      { code: 'materials:delete', label: '删除物料', description: '删除未被申请或库存流水引用的物料。' }
    ]
  },
  {
    key: 'purchase-requests',
    label: '物料申请',
    permissions: [
      { code: 'purchase-requests:view', label: '查看申请', description: '进入物料申请页面；普通角色仅查看本部门申请与统计。' },
      { code: 'purchase-requests:create', label: '新建申请', description: '创建采购申请草稿。' },
      { code: 'purchase-requests:edit', label: '修改申请', description: '修改草稿或待审批的本人申请。' },
      { code: 'purchase-requests:submit', label: '提交申请', description: '提交草稿或修改重提被驳回的申请。' },
      { code: 'purchase-requests:delete', label: '删除申请', description: '删除草稿或被驳回的申请。' }
    ]
  },
  {
    key: 'rfqs',
    label: '询价单',
    permissions: [
      { code: 'rfqs:view', label: '查看询价单', description: '进入询价单页面并查看报价。' },
      { code: 'rfqs:create', label: '新建询价单', description: '从已审批申请发起询价。' },
      { code: 'rfqs:edit', label: '修改询价单', description: '修改草稿询价的标题和截止日期。' },
      { code: 'rfqs:delete', label: '删除询价单', description: '删除没有报价或订单的草稿询价。' },
      { code: 'rfqs:send', label: '发送询价', description: '将草稿询价发送给供应商。' },
      { code: 'rfqs:close', label: '关闭询价', description: '关闭正在报价的询价单。' }
    ]
  },
  {
    key: 'quotations',
    label: '供应商报价',
    permissions: [
      { code: 'quotations:view', label: '查看报价', description: '进入报价页面并比较供应商价格。' },
      { code: 'quotations:create', label: '录入报价', description: '录入供应商报价。' },
      { code: 'quotations:edit', label: '修改报价', description: '修改未处理的报价金额、有效期和备注。' },
      { code: 'quotations:delete', label: '删除报价', description: '删除未选中的报价。' },
      { code: 'quotations:select', label: '选中报价', description: '选中报价并自动淘汰同询价的其他报价。' },
      { code: 'quotations:reject', label: '淘汰报价', description: '淘汰未处理的供应商报价。' }
    ]
  },
  {
    key: 'approvals',
    label: '审批中心',
    permissions: [
      { code: 'approvals:view', label: '查看审批中心', description: '查看待审批申请与审批历史。' },
      { code: 'approvals:approve', label: '审批通过', description: '通过他人的待审批申请。' },
      { code: 'approvals:reject', label: '驳回申请', description: '退回他人的待审批申请。' }
    ]
  },
  {
    key: 'knowledge',
    label: '知识库',
    permissions: [
      { code: 'knowledge:view', label: '查看知识库管理', description: '查看知识库文档、版本、切块与审计记录。' },
      { code: 'knowledge:manage', label: '管理知识库', description: '上传、编辑、送审、审核、发布、归档、回滚与重建索引。' }
    ]
  },
  {
    key: 'orders',
    label: '采购订单',
    permissions: [
      { code: 'orders:view', label: '查看订单', description: '进入采购订单页面并查看订单列表。' },
      { code: 'orders:create', label: '创建订单', description: '由选中报价生成订单或批量创建订单。' },
      { code: 'orders:edit', label: '修改订单', description: '修改草稿订单的供应商、日期与明细。' },
      { code: 'orders:delete', label: '删除订单', description: '删除尚未确认的草稿订单。' },
      { code: 'orders:confirm', label: '确认订单', description: '确认草稿订单以进入待入库状态。' },
      { code: 'orders:receive', label: '采购入库', description: '对已确认订单办理采购入库。' }
    ]
  },
  {
    key: 'inventory',
    label: '库存流水',
    permissions: [
      { code: 'inventory:view', label: '查看库存', description: '查看库存结存与流水。' },
      { code: 'inventory:create', label: '登记库存变动', description: '新增手工入出库或盘点调整流水。' },
      { code: 'inventory:edit', label: '修改库存流水', description: '修改手工库存流水并重新校验结存。' },
      { code: 'inventory:delete', label: '删除库存流水', description: '删除库存流水并重新校验结存。' }
    ]
  },
  {
    key: 'invoices',
    label: '采购发票',
    permissions: [
      { code: 'invoices:view', label: '查看发票', description: '进入发票页面并查看开票状态。' },
      { code: 'invoices:create', label: '登记发票', description: '为已入库订单登记发票。' },
      { code: 'invoices:edit', label: '修改发票', description: '修改尚未付款的发票。' },
      { code: 'invoices:delete', label: '删除发票', description: '删除尚未付款的发票。' }
    ]
  },
  {
    key: 'payments',
    label: '付款',
    permissions: [
      { code: 'payments:view', label: '查看付款', description: '进入付款页面并查看付款记录。' },
      { code: 'payments:create', label: '新增付款', description: '登记付款并回写发票余额。' },
      { code: 'payments:edit', label: '修改付款', description: '修改付款金额、方式和备注并重算余额。' },
      { code: 'payments:delete', label: '删除付款', description: '删除付款记录并重算发票和订单状态。' }
    ]
  },
  {
    key: 'system',
    label: '系统管理',
    permissions: [
      { code: 'users:view', label: '查看人员管理', description: '查看人员与角色配置页面。' },
      { code: 'users:create', label: '新增人员', description: '创建系统登录账号。' },
      { code: 'users:edit', label: '修改人员', description: '调整人员角色、状态或重置密码。' },
      { code: 'users:delete', label: '删除人员', description: '删除没有业务历史引用的人员账号。' },
      { code: 'roles:view', label: '查看角色权限', description: '查看角色及按钮权限配置。' },
      { code: 'roles:edit', label: '配置角色权限', description: '新增、修改、删除角色并保存权限勾选。' },
      { code: 'settings:view', label: '查看物料选项配置', description: '进入物料下拉选项配置页面。' },
      { code: 'settings:edit', label: '修改物料选项配置', description: '维护物料规格、单位和分类的常用选项。' },
      {
        code: 'data:all-departments',
        label: '跨部门数据访问',
        description: '跨部门查看和管理业务单据、审批与统计；普通账号仅可访问本部门数据。'
      }
    ]
  }
]

/** 审批员角色的默认按钮权限，仅在该角色尚无任何权限映射时写入 */
export const DEFAULT_APPROVER_PERMISSIONS: PermissionCode[] = [
  'dashboard:view',
  'suppliers:view',
  'suppliers:create',
  'suppliers:edit',
  'suppliers:delete',
  'materials:view',
  'materials:create',
  'materials:edit',
  'materials:delete',
  'purchase-requests:view',
  'purchase-requests:create',
  'purchase-requests:edit',
  'purchase-requests:submit',
  'purchase-requests:delete',
  'rfqs:view',
  'rfqs:create',
  'rfqs:edit',
  'rfqs:delete',
  'rfqs:send',
  'rfqs:close',
  'quotations:view',
  'quotations:create',
  'quotations:edit',
  'quotations:delete',
  'quotations:select',
  'quotations:reject',
  'approvals:view',
  'approvals:approve',
  'approvals:reject',
  'orders:view',
  'orders:create',
  'orders:edit',
  'orders:delete',
  'orders:confirm',
  'orders:receive',
  'inventory:view',
  'inventory:create',
  'inventory:edit',
  'inventory:delete',
  'invoices:view',
  'invoices:create',
  'invoices:edit',
  'invoices:delete',
  'payments:view',
  'payments:create',
  'payments:edit',
  'payments:delete',
  'data:all-departments'
]

/** 普通员工角色的默认按钮权限 */
export const DEFAULT_USER_PERMISSIONS: PermissionCode[] = [
  'dashboard:view',
  'suppliers:view',
  'materials:view',
  'purchase-requests:view',
  'purchase-requests:create',
  'purchase-requests:edit',
  'purchase-requests:submit',
  'purchase-requests:delete',
  'rfqs:view',
  'quotations:view',
  'orders:view',
  'inventory:view',
  'invoices:view',
  'payments:view'
]

/** 判断文本是否为合法的权限编码 */
export function isPermissionCode(value: string): value is PermissionCode {
  return (ALL_PERMISSION_CODES as readonly string[]).includes(value)
}
