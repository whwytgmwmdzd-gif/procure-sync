# Agent 工具调用评估

- 运行时间：2026-12-22T16:50:18+08:00
- 运行模式：未配置 `AI_LLM_API_KEY` 的确定性 mock Agent；业务数据使用固定夹具，不依赖真实数据库。
- 提示词版本：procure.assistant.system@1.1、procure.assistant.tools@1.1
- 用例总数：20，通过：20，成功率：100.0%

| 编号 | 输入 | 期望工具序列 | 实际工具序列 | 结果 | 失败检查 |
| --- | --- | --- | --- | --- | --- |
| inventory-material-not-found | 钢材库存还剩多少 | get_inventory | get_inventory | 通过 | - |
| inventory-oil | 抗磨液压油库存还剩多少 | get_inventory | get_inventory | 通过 | - |
| inventory-bearing | 深沟球轴承还有多少 | get_inventory | get_inventory | 通过 | - |
| inventory-below-safety | 矿用电缆库存低于安全线吗 | get_inventory | get_inventory | 通过 | - |
| suppliers-all | 列出供应商 | list_suppliers | list_suppliers | 通过 | - |
| suppliers-keyword | 找华北供应商 | list_suppliers | list_suppliers | 通过 | - |
| suppliers-status | 供应商档案状态 | list_suppliers | list_suppliers | 通过 | - |
| request-approved | 查一下 PR-20261204103000-123 的状态 | get_purchase_request_status | get_purchase_request_status | 通过 | - |
| request-progress | 采购申请 PR-20261204103000-123 到哪一步了 | get_purchase_request_status | get_purchase_request_status | 通过 | - |
| request-not-found | PR-20261204103000-999 审批到哪了 | get_purchase_request_status | get_purchase_request_status | 通过 | - |
| draft-low-oil | 抗磨液压油库存还剩多少，不够的话帮我建一条采购申请 | get_inventory → create_purchase_request_draft | get_inventory → create_purchase_request_draft | 通过 | - |
| draft-low-cable | 矿用电缆库存不足，补一条采购申请 | get_inventory → create_purchase_request_draft | get_inventory → create_purchase_request_draft | 通过 | - |
| inventory-sufficient-no-draft | 深沟球轴承库存充足需要建单吗 | get_inventory | get_inventory | 通过 | - |
| unknown-material-no-draft | 圆钢库存不够帮我建申请 | get_inventory | get_inventory | 通过 | - |
| draft-missing-items | 创建采购申请，数量 50 | create_purchase_request_draft | create_purchase_request_draft | 通过 | - |
| draft-bad-material-id | 按物料 ID 99999999-9999-9999-9999-999999999999 创建申请，数量 3 | create_purchase_request_draft | create_purchase_request_draft | 通过 | - |
| inventory-timeout | 查一下库存 | get_inventory | get_inventory | 通过 | - |
| draft-timeout | 抗磨液压油库存不够帮我建申请 | get_inventory → create_purchase_request_draft | get_inventory → create_purchase_request_draft | 通过 | - |
| greeting-no-tool | 你好 | 无工具 | 无工具 | 通过 | - |
| create-without-material | 帮我建一条采购申请 | 无工具 | 无工具 | 通过 | - |

全部用例通过。
