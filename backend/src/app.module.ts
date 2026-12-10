import { Module } from '@nestjs/common';
import { ServeStaticModule } from '@nestjs/serve-static';
import { join } from 'node:path';
import { WifiController } from './wifi.controller';
import { WifiService } from './wifi.service';
import { MetricsService } from './metrics.service';

@Module({ imports: [ServeStaticModule.forRoot({ rootPath: join(__dirname, '../../dist/frontend/browser'), exclude: ['/api/(.*)', '/metrics', '/health'] })], controllers: [WifiController], providers: [WifiService, MetricsService] })
export class AppModule {}
