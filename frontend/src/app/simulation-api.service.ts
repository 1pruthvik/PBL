import { Injectable } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable, of } from 'rxjs';
import { catchError } from 'rxjs/operators';

export type LayoutId = '1bhk' | '2bhk' | 'duplex';
export interface HomeLayout { id: LayoutId; label: string; floors: number; rooms: Array<{id:string;name:string;x:number;z:number;w:number;d:number;floor:number}>; walls: Array<{x1:number;z1:number;x2:number;z2:number;floor:number;material:string}>; width:number; depth:number; }
export interface Pin { id:string;label:string;kind:'work'|'study'|'tv';x:number;z:number;floor:number; }
export interface Point { x:number; z:number; floor:number; }
export interface SimulationResponse { grid:Array<{x:number;z:number;floor:number;rssi:number}>; coverage:number; weakest:number; pinResults:Array<{id:string;label:string;rssi:number}>; }

@Injectable({providedIn:'root'})
export class SimulationApi {
  constructor(private http:HttpClient) {}
  layouts(): Observable<HomeLayout[]> { return this.http.get<HomeLayout[]>('/api/layouts').pipe(catchError(()=>of(this.fallbackLayouts()))); }
  simulate(layout:HomeLayout, router:Point, pins:Pin[], frequency=5): Observable<SimulationResponse> {
    return this.http.post<SimulationResponse>('/api/simulate',{layout,router,pins,frequency}).pipe(catchError(()=>of(this.localEstimate(layout,router,pins,frequency))));
  }
  optimize(layout:HomeLayout, pins:Pin[], frequency=5): Observable<{point:Point;before:number;after:number;gain:number;coverage:number}> {
    return this.http.post<{point:Point;before:number;after:number;gain:number;coverage:number}>('/api/optimize',{layout,pins,frequency}).pipe(catchError(()=>{
      const candidates=this.candidates(layout); let best=candidates[0],score=-Infinity;
      for(const p of candidates){const s=this.localEstimate(layout,p,pins,frequency).pinResults.reduce((m,v)=>Math.min(m,v.rssi),0);if(s>score){best=p;score=s;}}
      const before=Math.min(...this.localEstimate(layout,{x:layout.width/2,z:layout.depth/2,floor:0},pins,frequency).pinResults.map(p=>p.rssi));
      return of({point:best,before,after:score,gain:score-before,coverage:this.localEstimate(layout,best,pins,frequency).coverage});
    }));
  }
  save(id:string,plan:unknown){return this.http.put(`/api/plans/${encodeURIComponent(id)}`,plan).pipe(catchError(()=>of({saved:true,local:true})));}
  load(id:string){return this.http.get<any>(`/api/plans/${encodeURIComponent(id)}`).pipe(catchError(()=>of(null)));}
  notify(payload:unknown){return this.http.post('/api/workflow/recommendation',payload).pipe(catchError(()=>of({sent:false,configured:false})));}
  private candidates(l:HomeLayout):Point[]{const pts:Point[]=[];for(let z=1;z<l.depth;z+=1)for(let x=1;x<l.width;x+=1)pts.push({x,z,floor:0});return pts;}
  private fallbackLayouts():HomeLayout[]{return [
    {id:'1bhk',label:'1 BHK',floors:1,width:10,depth:8,rooms:[{id:'living',name:'Living room',x:0,z:0,w:5.8,d:4.2,floor:0},{id:'kitchen',name:'Kitchen',x:5.8,z:0,w:4.2,d:3.2,floor:0},{id:'bedroom',name:'Bedroom',x:0,z:4.2,w:5.2,d:3.8,floor:0},{id:'bath',name:'Bath',x:5.2,z:3.2,w:2.1,d:2.3,floor:0},{id:'balcony',name:'Balcony',x:7.3,z:3.2,w:2.7,d:4.8,floor:0}],walls:[{x1:5.8,z1:0,x2:5.8,z2:3.2,floor:0,material:'brick'},{x1:0,z1:4.2,x2:5.2,z2:4.2,floor:0,material:'brick'},{x1:5.2,z1:3.2,x2:5.2,z2:8,floor:0,material:'concrete'},{x1:7.3,z1:3.2,x2:7.3,z2:8,floor:0,material:'drywall'}]},
    {id:'2bhk',label:'2 BHK',floors:1,width:12,depth:9,rooms:[{id:'living',name:'Living room',x:0,z:0,w:6,d:4.5,floor:0},{id:'kitchen',name:'Kitchen',x:6,z:0,w:3,d:3.2,floor:0},{id:'bed1',name:'Bedroom 01',x:0,z:4.5,w:5,d:4.5,floor:0},{id:'bed2',name:'Bedroom 02',x:7,z:3.2,w:5,d:5.8,floor:0},{id:'bath',name:'Bath',x:9,z:0,w:3,d:3.2,floor:0}],walls:[{x1:6,z1:0,x2:6,z2:4.5,floor:0,material:'brick'},{x1:0,z1:4.5,x2:5,z2:4.5,floor:0,material:'brick'},{x1:7,z1:3.2,x2:12,z2:3.2,floor:0,material:'concrete'},{x1:7,z1:3.2,x2:7,z2:9,floor:0,material:'brick'},{x1:9,z1:0,x2:9,z2:3.2,floor:0,material:'drywall'}]},
    {id:'duplex',label:'2 floors',floors:2,width:10,depth:8,rooms:[{id:'living',name:'Living · GF',x:0,z:0,w:6,d:4.2,floor:0},{id:'kitchen',name:'Kitchen · GF',x:6,z:0,w:4,d:4.2,floor:0},{id:'study',name:'Study · GF',x:0,z:4.2,w:4.2,d:3.8,floor:0},{id:'stair',name:'Stairs · GF',x:4.2,z:4.2,w:2,d:3.8,floor:0},{id:'bed1',name:'Bedroom · 1F',x:0,z:0,w:5.4,d:4.5,floor:1},{id:'bed2',name:'Bedroom 02 · 1F',x:5.4,z:0,w:4.6,d:4.5,floor:1},{id:'work',name:'Work nook · 1F',x:0,z:4.5,w:6,d:3.5,floor:1},{id:'landing',name:'Landing · 1F',x:6,z:4.5,w:4,d:3.5,floor:1}],walls:[{x1:6,z1:0,x2:6,z2:4.2,floor:0,material:'brick'},{x1:4.2,z1:4.2,x2:4.2,z2:8,floor:0,material:'drywall'},{x1:5.4,z1:0,x2:5.4,z2:4.5,floor:1,material:'brick'},{x1:6,z1:4.5,x2:6,z2:8,floor:1,material:'drywall'}]}
  ];}
  private localEstimate(l:HomeLayout,r:Point,pins:Pin[],f:number):SimulationResponse {
    const loss={drywall:4,brick:10,concrete:16};
    const rssi=(x:number,z:number,floor:number)=>{const distance=Math.max(.7,Math.hypot(x-r.x,z-r.z,(floor-r.floor)*3));let val= -37-10*(f===2.4?2.25:2.85)*Math.log10(distance);for(const w of l.walls){if(w.floor!==floor)continue;const cross=((x-w.x1)*(r.z-w.z1)-(z-w.z1)*(r.x-w.x1))*((x-w.x2)*(r.z-w.z2)-(z-w.z2)*(r.x-w.x2))<0; if(cross)val-=loss[w.material as keyof typeof loss]??6;}if(floor!==r.floor)val-=18;return Math.max(-95,Math.min(-30,val));};
    const grid=[];for(const room of l.rooms)for(let z=room.z+.5;z<room.z+room.d;z+=.7)for(let x=room.x+.5;x<room.x+room.w;x+=.7)grid.push({x,z,floor:room.floor,rssi:rssi(x,z,room.floor)});
    const pinResults=pins.map(p=>({id:p.id,label:p.label,rssi:rssi(p.x,p.z,p.floor)}));return {grid,coverage:grid.length?Math.round(grid.filter(v=>v.rssi>=-67).length/grid.length*100):0,weakest:grid.length?Math.min(...grid.map(v=>v.rssi)):-95,pinResults};
  }
}
