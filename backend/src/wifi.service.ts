import { Injectable, OnModuleDestroy, OnModuleInit } from '@nestjs/common';
import { S3Client, PutObjectCommand, GetObjectCommand } from '@aws-sdk/client-s3';
import { createClient, RedisClientType } from 'redis';
import { MetricsService } from './metrics.service';

export interface Room { id:string;name:string;x:number;z:number;w:number;d:number;floor:number }
export interface Wall { x1:number;z1:number;x2:number;z2:number;floor:number;material:string }
export interface Layout { id:string;label:string;floors:number;width:number;depth:number;rooms:Room[];walls:Wall[] }
export interface Point {x:number;z:number;floor:number}
export interface Pin extends Point {id:string;label:string;kind:string}
const layouts:Layout[]=[
 {id:'1bhk',label:'1 BHK',floors:1,width:10,depth:8,rooms:[{id:'living',name:'Living room',x:0,z:0,w:5.8,d:4.2,floor:0},{id:'kitchen',name:'Kitchen',x:5.8,z:0,w:4.2,d:3.2,floor:0},{id:'bedroom',name:'Bedroom',x:0,z:4.2,w:5.2,d:3.8,floor:0},{id:'bath',name:'Bath',x:5.2,z:3.2,w:2.1,d:2.3,floor:0},{id:'balcony',name:'Balcony',x:7.3,z:3.2,w:2.7,d:4.8,floor:0}],walls:[{x1:5.8,z1:0,x2:5.8,z2:3.2,floor:0,material:'brick'},{x1:0,z1:4.2,x2:5.2,z2:4.2,floor:0,material:'brick'},{x1:5.2,z1:3.2,x2:5.2,z2:8,floor:0,material:'concrete'},{x1:7.3,z1:3.2,x2:7.3,z2:8,floor:0,material:'drywall'}]},
 {id:'2bhk',label:'2 BHK',floors:1,width:12,depth:9,rooms:[{id:'living',name:'Living room',x:0,z:0,w:6,d:4.5,floor:0},{id:'kitchen',name:'Kitchen',x:6,z:0,w:3,d:3.2,floor:0},{id:'bed1',name:'Bedroom 01',x:0,z:4.5,w:5,d:4.5,floor:0},{id:'bed2',name:'Bedroom 02',x:7,z:3.2,w:5,d:5.8,floor:0},{id:'bath',name:'Bath',x:9,z:0,w:3,d:3.2,floor:0}],walls:[{x1:6,z1:0,x2:6,z2:4.5,floor:0,material:'brick'},{x1:0,z1:4.5,x2:5,z2:4.5,floor:0,material:'brick'},{x1:7,z1:3.2,x2:12,z2:3.2,floor:0,material:'concrete'},{x1:7,z1:3.2,x2:7,z2:9,floor:0,material:'brick'},{x1:9,z1:0,x2:9,z2:3.2,floor:0,material:'drywall'}]},
 {id:'duplex',label:'2 floors',floors:2,width:10,depth:8,rooms:[{id:'living',name:'Living · GF',x:0,z:0,w:6,d:4.2,floor:0},{id:'kitchen',name:'Kitchen · GF',x:6,z:0,w:4,d:4.2,floor:0},{id:'study',name:'Study · GF',x:0,z:4.2,w:4.2,d:3.8,floor:0},{id:'stair',name:'Stairs · GF',x:4.2,z:4.2,w:2,d:3.8,floor:0},{id:'bed1',name:'Bedroom · 1F',x:0,z:0,w:5.4,d:4.5,floor:1},{id:'bed2',name:'Bedroom 02 · 1F',x:5.4,z:0,w:4.6,d:4.5,floor:1},{id:'work',name:'Work nook · 1F',x:0,z:4.5,w:6,d:3.5,floor:1},{id:'landing',name:'Landing · 1F',x:6,z:4.5,w:4,d:3.5,floor:1}],walls:[{x1:6,z1:0,x2:6,z2:4.2,floor:0,material:'brick'},{x1:4.2,z1:4.2,x2:4.2,z2:8,floor:0,material:'drywall'},{x1:5.4,z1:0,x2:5.4,z2:4.5,floor:1,material:'brick'},{x1:6,z1:4.5,x2:6,z2:8,floor:1,material:'drywall'}]}
];
const losses:Record<string,number>={drywall:4,brick:10,concrete:16,glass:3,wood:5};

@Injectable()
export class WifiService implements OnModuleInit, OnModuleDestroy {
  private redis?: RedisClientType; private s3?:S3Client; private localPlans=new Map<string,unknown>();
  private bucket=process.env.AWS_PLANS_BUCKET||'';
  constructor(private metrics:MetricsService) { if(process.env.AWS_REGION)this.s3=new S3Client({region:process.env.AWS_REGION}); }
  async onModuleInit(){if(process.env.REDIS_URL){this.redis=createClient({url:process.env.REDIS_URL});this.redis.on('error',e=>console.warn('Redis unavailable; continuing without cache',e.message));try{await this.redis.connect();console.log('Redis cache connected');}catch(e){console.warn('Redis not connected; simulation will run uncached');this.redis=undefined;}}}
  async onModuleDestroy(){if(this.redis?.isOpen)await this.redis.quit();this.s3?.destroy();}
  getLayouts(){return layouts;}
  private rssi(layout:Layout,router:Point,x:number,z:number,floor:number,frequency:number):number {
    const d=Math.max(.65,Math.hypot(x-router.x,z-router.z,(floor-router.floor)*3.4));
    let value=-38-10*(frequency===2.4?2.18:2.68)*Math.log10(d);
    for(const wall of layout.walls){if(wall.floor===floor&&this.crosses(router,{x,z,floor},wall))value-=(losses[wall.material]??7)*(frequency===2.4?.82:1);}
    if(floor!==router.floor)value-=frequency===2.4?15:20;
    return Math.max(-96,Math.min(-30,value));
  }
  private crosses(a:Point,b:Point,w:Wall):boolean {
    const orient=(p:Point,qx:number,qz:number,rx:number,rz:number)=>Math.sign((qz-p.z)*(rx-qx)-(qx-p.x)*(rz-qz));
    const c={x:w.x1,z:w.z1,floor:w.floor},d={x:w.x2,z:w.z2,floor:w.floor};
    return orient(a,b.x,b.z,c.x,c.z)!==orient(a,b.x,b.z,d.x,d.z)&&orient(c,d.x,d.z,a.x,a.z)!==orient(c,d.x,d.z,b.x,b.z);
  }
  private simulation(layout:Layout,router:Point,pins:Pin[],frequency:number){
    const grid:Array<{x:number;z:number;floor:number;rssi:number}>=[];
    for(const room of layout.rooms)for(let z=room.z+.35;z<room.z+room.d-.1;z+=.62)for(let x=room.x+.35;x<room.x+room.w-.1;x+=.62)grid.push({x:+x.toFixed(2),z:+z.toFixed(2),floor:room.floor,rssi:this.rssi(layout,router,x,z,room.floor,frequency)});
    const pinResults=pins.map(pin=>({id:pin.id,label:pin.label,rssi:+this.rssi(layout,router,pin.x,pin.z,pin.floor,frequency).toFixed(1)}));
    const coverage=grid.length?Math.round(grid.filter(c=>c.rssi>=-67).length/grid.length*100):0;
    const weakest=grid.length?Math.round(Math.min(...grid.map(c=>c.rssi))): -96;
    return {grid,coverage,weakest,pinResults};
  }
  async simulate(body:any){
    const layout=this.resolveLayout(body.layout),router=this.clampPoint(body.router,layout),pins=Array.isArray(body.pins)?body.pins as Pin[]:[],frequency=Number(body.frequency)===2.4?2.4:5;
    const cacheKey=`simulation:${this.hash(JSON.stringify({layout:layout.id,router,pins,frequency}))}`;
    const start=process.hrtime.bigint();this.metrics.simulations.inc({source:'api'});
    if(this.redis){try{const cached=await this.redis.get(cacheKey);if(cached){this.metrics.cacheHits.inc({result:'hit'});this.metrics.simulationSeconds.observe({source:'redis'},Number(process.hrtime.bigint()-start)/1e9);return JSON.parse(cached);}this.metrics.cacheHits.inc({result:'miss'});}catch{this.metrics.cacheHits.inc({result:'unavailable'});}}
    const result=this.simulation(layout,router,pins,frequency);
    if(this.redis)try{await this.redis.set(cacheKey,JSON.stringify(result),{EX:90});}catch{}
    this.metrics.simulationSeconds.observe({source:'compute'},Number(process.hrtime.bigint()-start)/1e9);return result;
  }
  optimize(body:any){
    const layout=this.resolveLayout(body.layout),pins=Array.isArray(body.pins)?body.pins as Pin[]:[],frequency=Number(body.frequency)===2.4?2.4:5;
    const rooms=layout.rooms;const candidates:Point[]=[];
    for(const room of rooms)for(let z=room.z+.8;z<room.z+room.d-.4;z+=.8)for(let x=room.x+.8;x<room.x+room.w-.4;x+=.8)candidates.push({x:+x.toFixed(2),z:+z.toFixed(2),floor:room.floor});
    if(!candidates.length)candidates.push({x:layout.width/2,z:layout.depth/2,floor:0});
    const initial:Point={x:layout.width*.43,z:layout.depth*.42,floor:0};const score=(p:Point)=>{
      const result=this.simulation(layout,p,pins,frequency);const cellValues=result.grid.map(c=>c.rssi).sort((a,b)=>a-b);const p10=cellValues[Math.floor(cellValues.length*.1)]??-96;
      const pinValues=result.pinResults.map(v=>v.rssi);const pinWorst=pinValues.length?Math.min(...pinValues):p10;const pinAvg=pinValues.length?pinValues.reduce((a,b)=>a+b,0)/pinValues.length:p10;
      return {objective:pinWorst*.50+pinAvg*.18+p10*.20+result.coverage*.12,weakest:pinWorst,coverage:result.coverage};
    };
    const before=score(initial);let best=candidates[0],bestScore=-Infinity,bestWeak=-96;
    for(const candidate of candidates){const value=score(candidate);if(value.objective>bestScore){best=candidate;bestScore=value.objective;bestWeak=value.weakest;}}
    this.metrics.recommendations.inc({outcome:'success'});
    return {point:best,before:before.weakest,after:bestWeak,gain:+(bestWeak-before.weakest).toFixed(1),coverage:this.simulation(layout,best,pins,frequency).coverage};
  }
  async savePlan(id:string,plan:unknown){this.localPlans.set(id,plan);if(this.redis)try{await this.redis.set(`plan:${id}`,JSON.stringify(plan));}catch{}if(this.s3&&this.bucket)try{await this.s3.send(new PutObjectCommand({Bucket:this.bucket,Key:`plans/${id}.json`,Body:JSON.stringify(plan),ContentType:'application/json',ServerSideEncryption:'AES256'}));return{saved:true,storage:'aws-s3',cache:this.redis?'redis':'disabled'};}catch(e){console.warn('S3 plan save failed',e);}return{saved:true,storage:'local-session',cache:this.redis?'redis':'disabled'};}
  async getPlan(id:string){if(this.redis)try{const value=await this.redis.get(`plan:${id}`);if(value)return JSON.parse(value);}catch{}if(this.s3&&this.bucket)try{const obj=await this.s3.send(new GetObjectCommand({Bucket:this.bucket,Key:`plans/${id}.json`}));const body=await obj.Body?.transformToString();if(body)return JSON.parse(body);}catch{}return this.localPlans.get(id)??null;}
  private resolveLayout(input:any):Layout{if(typeof input==='string'){const found=layouts.find(v=>v.id===input);if(found)return found;}if(input&&Array.isArray(input.rooms)&&Array.isArray(input.walls)&&Number.isFinite(Number(input.width))&&Number.isFinite(Number(input.depth)))return input as Layout;return layouts[0];}
  private clampPoint(input:any,l:Layout):Point{const floor=Math.max(0,Math.min(l.floors-1,Number(input?.floor)||0));return{x:Math.max(.25,Math.min(l.width-.25,Number(input?.x)||l.width/2)),z:Math.max(.25,Math.min(l.depth-.25,Number(input?.z)||l.depth/2)),floor};}
  private hash(value:string):string{let h=2166136261;for(let i=0;i<value.length;i++){h^=value.charCodeAt(i);h=Math.imul(h,16777619);}return(h>>>0).toString(36);}
}
