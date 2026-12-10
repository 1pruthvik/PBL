import { Body, Controller, Get, Header, HttpCode, HttpStatus, Param, Post, Put } from '@nestjs/common';
import { MetricsService } from './metrics.service';
import { WifiService } from './wifi.service';

@Controller()
export class WifiController {
  constructor(private readonly wifi:WifiService,private readonly metrics:MetricsService){}
  @Get('health') health(){return{status:'ok',service:'wifi-yahan-api',timestamp:new Date().toISOString(),redisConfigured:Boolean(process.env.REDIS_URL),awsPlansConfigured:Boolean(process.env.AWS_PLANS_BUCKET)};}
  @Get('layouts') layouts(){return this.wifi.getLayouts();}
  @Post('simulate') simulate(@Body() body:any){return this.wifi.simulate(body??{});}
  @Post('optimize') optimize(@Body() body:any){return this.wifi.optimize(body??{});}
  @Put('plans/:id') savePlan(@Param('id') id:string,@Body() body:unknown){return this.wifi.savePlan(id,body);}
  @Get('plans/:id') getPlan(@Param('id') id:string){return this.wifi.getPlan(id);}
  @Post('workflow/recommendation') @HttpCode(HttpStatus.ACCEPTED)
  async workflow(@Body() event:any){
    const hook=process.env.POWER_AUTOMATE_WEBHOOK_URL;
    if(!hook)return{sent:false,configured:false,message:'Set POWER_AUTOMATE_WEBHOOK_URL to your Power Automate flow HTTP trigger.'};
    try{const response=await fetch(hook,{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({event:'wifi_yahan.recommendation',occurredAt:new Date().toISOString(),...event})});return{sent:response.ok,configured:true,status:response.status};}
    catch{return{sent:false,configured:true,message:'Could not reach the configured flow. Check the flow URL and try again.'};}
  }
  @Get('metrics') @Header('Content-Type','text/plain; version=0.0.4; charset=utf-8') async metricsEndpoint(){return this.metrics.registry.metrics();}
}
