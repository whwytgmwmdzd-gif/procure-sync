import { ValidationPipe } from '@nestjs/common'
import { ConfigService } from '@nestjs/config'
import { NestFactory } from '@nestjs/core'
import { DocumentBuilder, SwaggerModule } from '@nestjs/swagger'

import { AppModule } from './app.module'

/**
 * 应用启动入口
 * 全局路由前缀为 /api，与前端 Axios baseURL 保持一致
 */
async function bootstrap(): Promise<void> {
  const app = await NestFactory.create(AppModule)
  const configService = app.get(ConfigService)

  app.setGlobalPrefix('api')
  app.enableCors()
  app.useGlobalPipes(
    new ValidationPipe({
      whitelist: true,
      transform: true,
      forbidNonWhitelisted: false
    })
  )

  // 统一暴露采购业务 API 文档，并允许在 Swagger 中携带登录令牌调试受保护接口。
  const swaggerConfig = new DocumentBuilder()
    .setTitle('采购协同业务 API')
    .setDescription('采购协同系统的认证、主数据、审批、库存与财务业务流程接口。')
    .setVersion('0.1.0')
    .addBearerAuth({
      type: 'http',
      scheme: 'bearer',
      description: '填写登录接口返回的 accessToken，Swagger 会自动添加 Bearer 前缀。'
    })
    .build()
  const swaggerDocument = SwaggerModule.createDocument(app, swaggerConfig)
  SwaggerModule.setup('api/docs', app, swaggerDocument, {
    customSiteTitle: '采购协同业务 API 文档',
    swaggerOptions: {
      persistAuthorization: true
    }
  })

  const port = configService.get<number>('PORT') ?? 3000
  await app.listen(port)
}

void bootstrap()
