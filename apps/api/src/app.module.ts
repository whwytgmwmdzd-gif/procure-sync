import { Module } from '@nestjs/common'
import { ConfigModule } from '@nestjs/config'

import { ApprovalsModule } from './modules/approvals/approvals.module'
import { AuthModule } from './modules/auth/auth.module'
import { DashboardModule } from './modules/dashboard/dashboard.module'
import { InventoryModule } from './modules/inventory/inventory.module'
import { InvoicesModule } from './modules/invoices/invoices.module'
import { MaterialsModule } from './modules/materials/materials.module'
import { NotificationModule } from './modules/notification/notification.module'
import { OrdersModule } from './modules/orders/orders.module'
import { PaymentsModule } from './modules/payments/payments.module'
import { PurchaseRequestsModule } from './modules/purchase-requests/purchase-requests.module'
import { QuotationsModule } from './modules/quotations/quotations.module'
import { RfqsModule } from './modules/rfqs/rfqs.module'
import { RolesModule } from './modules/roles/roles.module'
import { SuppliersModule } from './modules/suppliers/suppliers.module'
import { UsersModule } from './modules/users/users.module'
import { HealthModule } from './health/health.module'
import { PrismaModule } from './prisma/prisma.module'

/** 应用根模块：装配配置、数据库与全部业务模块 */
@Module({
  imports: [
    ConfigModule.forRoot({ isGlobal: true }),
    PrismaModule,
    HealthModule,
    AuthModule,
    DashboardModule,
    UsersModule,
    RolesModule,
    SuppliersModule,
    MaterialsModule,
    NotificationModule,
    PurchaseRequestsModule,
    RfqsModule,
    QuotationsModule,
    ApprovalsModule,
    OrdersModule,
    InventoryModule,
    InvoicesModule,
    PaymentsModule
  ]
})
export class AppModule {}
