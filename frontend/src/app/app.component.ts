import { AfterViewInit, Component, ElementRef, OnDestroy, ViewChild, inject } from '@angular/core';
import { CommonModule } from '@angular/common';
import { HomeScene } from './home-scene';
import { HomeLayout, LayoutId, Pin, Point, SimulationApi, SimulationResponse } from './simulation-api.service';

@Component({selector:'wy-root',standalone:true,imports:[CommonModule],templateUrl:'./app.component.html',styleUrl:'./app.component.css'})
export class AppComponent implements AfterViewInit,OnDestroy {
  @ViewChild('sceneHost',{static:true}) sceneHost!:ElementRef<HTMLDivElement>;
  private api=inject(SimulationApi);private scene?:HomeScene;private updateTimer?:ReturnType<typeof setTimeout>;
  layouts:HomeLayout[]=[];layout!:HomeLayout;router:Point={x:4.4,z:3.1,floor:0}; pins:Pin[]=[]; result?:SimulationResponse;planId='';
  selectedLayout:LayoutId='1bhk'; band=5; isBusy=false; notice=''; noticeKind=''; activeFloor=0; showHelp=false; lastSaved='';
  ngAfterViewInit():void {const hadCloudId=this.existingPlanId();this.planId=this.ensurePlanId();this.api.layouts().subscribe(items=>{this.layouts=items;const saved=this.readSaved();if(saved){this.initializePlan(items,saved);return;}if(hadCloudId){this.api.load(this.planId).subscribe(plan=>this.initializePlan(items,plan));return;}this.initializePlan(items,null);});}
  private initializePlan(items:HomeLayout[],saved:any):void{this.layout=items.find(v=>v.id===(saved?.layout as LayoutId))??items[0];this.selectedLayout=this.layout.id;this.router=saved?.router??this.initialRouter(this.layout);this.pins=saved?.pins??this.initialPins(this.layout);this.band=Number(saved?.band)===2.4?2.4:5;this.activeFloor=0;this.initScene();this.refresh();}
  ngOnDestroy():void{clearTimeout(this.updateTimer);this.scene?.destroy();}
  private initScene():void{this.scene=new HomeScene(this.sceneHost.nativeElement);this.scene.onMove=(point,id)=>{if(id){const pin=this.pins.find(p=>p.id===id);if(pin){pin.x=point.x;pin.z=point.z;}}else this.router={...point};this.queueRefresh();};this.scene.onSelect=(point)=>this.addPinAt(point);this.scene.update(this.layout,this.router,this.pins,this.result);}
  selectLayout(id:LayoutId):void{const next=this.layouts.find(l=>l.id===id);if(!next)return;this.layout=next;this.selectedLayout=id;this.router=this.initialRouter(next);this.pins=this.initialPins(next);this.result=undefined;this.activeFloor=0;this.refresh();this.saveLocal();}
  refresh():void{if(!this.layout)return;this.api.simulate(this.layout,this.router,this.pins,this.band).subscribe(r=>{this.result=r;this.scene?.update(this.layout,this.router,this.pins,r);});}
  private queueRefresh():void{this.scene?.update(this.layout,this.router,this.pins,this.result);clearTimeout(this.updateTimer);this.updateTimer=setTimeout(()=>this.refresh(),90);}
  onBandChange(event:Event):void{this.band=Number((event.target as HTMLSelectElement).value);this.refresh();}
  findBestSpot():void{this.isBusy=true;this.notice='Checking the rooms against each other…';this.api.optimize(this.layout,this.pins,this.band).subscribe({next:answer=>{this.router={...answer.point};this.isBusy=false;this.refresh();this.notice=`Sweet spot found · predicted weakest room improves by ${Math.max(0,Math.round(answer.gain))} dB`;this.noticeKind='success';this.saveLocal();this.api.notify({event:'best_spot_found',layout:this.layout.label,router:this.router,improvementDb:Math.round(answer.gain),coveragePercent:answer.coverage,rooms:this.result?.pinResults});setTimeout(()=>this.notice='',6500);},error:()=>{this.isBusy=false;this.notice='Could not finish the recommendation. Try again.';this.noticeKind='error';}});}
  addPin(kind:'work'|'study'|'tv'):void{const p:Pin={id:`${kind}-${Date.now()}`,kind,label:kind==='work'?'Work call':kind==='study'?'Study spot':'TV corner',x:this.layout.width*.65,z:this.layout.depth*.56,floor:this.activeFloor};this.pins=[...this.pins,p];this.queueRefresh();this.saveLocal();this.notice=`${p.label} added — drag it to its real location.`;this.noticeKind='';setTimeout(()=>this.notice='',4500);}
  removePin(id:string,event:Event):void{event.stopPropagation();this.pins=this.pins.filter(p=>p.id!==id);this.refresh();this.saveLocal();}
  addPinAt(point:Point):void{this.addPin('work');const p=this.pins[this.pins.length-1];if(p){p.x=point.x;p.z=point.z;p.floor=point.floor;this.scene?.update(this.layout,this.router,this.pins,this.result);this.refresh();}}
  switchFloor(floor:number):void{this.activeFloor=floor;this.scene?.setActiveFloor(floor);this.scene?.focusHome();}
  focusScene():void{this.scene?.focusHome();}
  savePlan():void{const plan={layout:this.layout.id,router:this.router,pins:this.pins,band:this.band,updatedAt:new Date().toISOString()};this.saveLocal();this.api.save(this.planId,plan).subscribe(()=>{this.lastSaved=new Date().toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'});this.notice='Your home plan is saved on this device'+(this.lastSaved?` · ${this.lastSaved}`:'');this.noticeKind='success';setTimeout(()=>this.notice='',4000);});}
  private saveLocal():void{if(!this.layout)return;try{localStorage.setItem('wifi-yahan-home',JSON.stringify({layout:this.layout.id,router:this.router,pins:this.pins,band:this.band}));}catch{}}
  private readSaved():any{try{return JSON.parse(localStorage.getItem('wifi-yahan-home')??'null');}catch{return null;}}
  private existingPlanId():string|null{try{return localStorage.getItem('wifi-yahan-plan-id');}catch{return null;}}
  private ensurePlanId():string{try{const existing=localStorage.getItem('wifi-yahan-plan-id');if(existing)return existing;const id=globalThis.crypto?.randomUUID?.()??`${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;localStorage.setItem('wifi-yahan-plan-id',id);return id;}catch{return `local-${Date.now().toString(36)}`;}}
  private initialRouter(l:HomeLayout):Point{return{x:Math.round(l.width*.43*10)/10,z:Math.round(l.depth*.42*10)/10,floor:0};}
  private initialPins(l:HomeLayout):Pin[]{const living=l.rooms.find(r=>/living/i.test(r.name))??l.rooms[0];const bedroom=l.rooms.find(r=>/bedroom|bed/i.test(r.name));const work=l.rooms.find(r=>/work|study/i.test(r.name));return [{id:'watch-tv',kind:'tv',label:'TV corner',x:living.x+living.w*.78,z:living.z+living.d*.72,floor:living.floor},...(bedroom?[{id:'video-call',kind:'work' as const,label:'Video calls',x:bedroom.x+bedroom.w*.69,z:bedroom.z+bedroom.d*.48,floor:bedroom.floor}]:[]),...(work?[{id:'study-pin',kind:'study' as const,label:'Study spot',x:work.x+work.w*.52,z:work.z+work.d*.55,floor:work.floor}]:[])];}
  roomSignal(room:{x:number;z:number;w:number;d:number;floor:number}):number{const cells=this.result?.grid.filter(p=>p.floor===room.floor&&p.x>=room.x&&p.x<=room.x+room.w&&p.z>=room.z&&p.z<=room.z+room.d)??[];return cells.length?Math.round(cells.reduce((a,b)=>a+b.rssi,0)/cells.length):0;}
  roomGrade(value:number):string{return value>=-60?'Strong':value>=-70?'Good':value>=-80?'Patchy':'Weak';}
  signalPercent(value:number):number{return Math.max(8,Math.min(100,(value+95)/.55));}
  pointSignal(id:string):number{return this.result?.pinResults.find(p=>p.id===id)?.rssi??-70;}
  formatSignal(value:number):string{return value?`${Math.round(value)} dBm`:'…';}
  get showFloorTabs():boolean{return !!this.layout&&this.layout.floors>1;}
  get coverage():number{return this.result?.coverage??0;}
  get weakRoom():string{if(!this.result?.pinResults.length)return '—';return [...this.result.pinResults].sort((a,b)=>a.rssi-b.rssi)[0].label;}
  trackPin(_:number,p:Pin):string{return p.id;}
}
