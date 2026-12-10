import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import type { HomeLayout, Pin, Point, SimulationResponse } from './simulation-api.service';

export class HomeScene {
  private scene = new THREE.Scene();
  private camera = new THREE.PerspectiveCamera(36, 1, 0.1, 120);
  private renderer!: THREE.WebGLRenderer;
  private controls!: OrbitControls;
  private raycaster = new THREE.Raycaster();
  private pointer = new THREE.Vector2();
  private floorPlane = new THREE.Plane(new THREE.Vector3(0, 1, 0), 0);
  private intersection = new THREE.Vector3();
  private objects = new THREE.Group();
  private routerObject = new THREE.Group();
  private pinObjects = new Map<string, THREE.Group>();
  private dragTarget: 'router' | string | null = null;
  private layout!: HomeLayout;
  private router: Point = { x: 5, z: 4, floor: 0 };
  private pins: Pin[] = [];
  private response?: SimulationResponse;
  private activeFloor = 0;
  private frame = 0;
  onMove?: (point: Point, pinId?: string) => void;
  onSelect?: (point: Point) => void;
  private resizeObserver?: ResizeObserver;

  constructor(private host: HTMLElement) {
    this.scene.background = new THREE.Color('#f3f1eb');
    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.08;
    this.host.appendChild(this.renderer.domElement);
    this.camera.position.set(13, 14, 16);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.065;
    this.controls.maxPolarAngle = Math.PI * 0.49;
    this.controls.minDistance = 9;
    this.controls.maxDistance = 32;
    this.controls.target.set(0, 0, 0);
    this.scene.add(this.objects);
    this.scene.add(new THREE.HemisphereLight('#ffffff', '#d8d2c5', 2.25));
    const key = new THREE.DirectionalLight('#fff9ea', 3.2);
    key.position.set(-8, 17, 10); key.castShadow = true;
    key.shadow.mapSize.set(2048, 2048); key.shadow.camera.left = -18; key.shadow.camera.right = 18; key.shadow.camera.top = 18; key.shadow.camera.bottom = -18;
    this.scene.add(key);
    this.scene.add(new THREE.AmbientLight('#fff8e9', 0.7));
    this.resizeObserver = new ResizeObserver(() => this.resize()); this.resizeObserver.observe(host);
    this.renderer.domElement.addEventListener('pointerdown', this.pointerDown);
    this.renderer.domElement.addEventListener('pointermove', this.pointerMove);
    this.renderer.domElement.addEventListener('pointerup', this.pointerUp);
    this.animate();
  }

  update(layout: HomeLayout, router: Point, pins: Pin[], response?: SimulationResponse): void {
    this.layout = layout; this.router = router; this.pins = pins; this.response = response;
    this.rebuild();
  }
  focusHome(): void { if (!this.layout) return; this.controls.target.set(0, (this.layout.floors - 1) * 1.35, 0); this.camera.position.set(this.layout.width * 1.15, this.layout.depth * 1.25, this.layout.width * 1.5); this.camera.lookAt(this.controls.target); }
  setActiveFloor(floor: number): void { this.activeFloor = floor; this.floorPlane.constant = -floor * 2.6; }
  destroy(): void {
    cancelAnimationFrame(this.frame); this.resizeObserver?.disconnect(); this.controls.dispose(); this.renderer.domElement.removeEventListener('pointerdown', this.pointerDown); this.renderer.domElement.removeEventListener('pointermove', this.pointerMove); this.renderer.domElement.removeEventListener('pointerup', this.pointerUp); this.renderer.dispose(); this.host.replaceChildren();
  }
  private world(x: number, z: number, floor: number): THREE.Vector3 { return new THREE.Vector3(x - this.layout.width / 2, floor * 2.6, z - this.layout.depth / 2); }
  private rebuild(): void {
    this.objects.clear(); this.pinObjects.clear();
    if (!this.layout) return;
    const floorY = (floor: number) => floor * 2.6;
    const base = new THREE.Mesh(new THREE.PlaneGeometry(this.layout.width + 1.4, this.layout.depth + 1.4), new THREE.MeshStandardMaterial({ color: '#e9e5dc', roughness: 1 }));
    base.rotation.x = -Math.PI / 2; base.position.y = -0.24; base.receiveShadow = true; this.objects.add(base);
    for (const room of this.layout.rooms) {
      const y = floorY(room.floor);
      const floor = new THREE.Mesh(new THREE.BoxGeometry(room.w, 0.16, room.d), new THREE.MeshStandardMaterial({ color: room.floor ? '#f3eee4' : '#f9f6ef', roughness: 0.93 }));
      floor.position.copy(this.world(room.x + room.w / 2, room.z + room.d / 2, room.floor)); floor.position.y = y - 0.1; floor.receiveShadow = true; floor.userData.room = room.name; floor.userData.walkable = true; this.objects.add(floor);
      this.addRoomLabel(room.name, room.x + room.w / 2, room.z + room.d / 2, y + 0.035, room.floor);
    }
    // Soft, per-cell signal tiles use the exact same simulated samples shown in the side panel.
    for (const cell of this.response?.grid ?? []) {
      const room = this.layout.rooms.find(r => r.floor === cell.floor && cell.x >= r.x && cell.x <= r.x + r.w && cell.z >= r.z && cell.z <= r.z + r.d);
      if (!room) continue;
      const color = this.signalColor(cell.rssi);
      const tile = new THREE.Mesh(new THREE.PlaneGeometry(0.69, 0.69), new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.33, depthWrite: false, side: THREE.DoubleSide }));
      tile.rotation.x = -Math.PI / 2; tile.position.copy(this.world(cell.x, cell.z, cell.floor)); tile.position.y = floorY(cell.floor) + 0.015; this.objects.add(tile);
    }
    // Open-top walls keep the complete apartment readable while making the wall shadow visible.
    for (let floor = 0; floor < this.layout.floors; floor++) {
      this.addWall(0, 0, this.layout.width, 0, floor, '#c6bba8');
      this.addWall(this.layout.width, 0, this.layout.width, this.layout.depth, floor, '#c6bba8');
      this.addWall(this.layout.width, this.layout.depth, 0, this.layout.depth, floor, '#c6bba8');
      this.addWall(0, this.layout.depth, 0, 0, floor, '#c6bba8');
    }
    for (const wall of this.layout.walls) {
      const a = this.world(wall.x1, wall.z1, wall.floor), b = this.world(wall.x2, wall.z2, wall.floor);
      const length = a.distanceTo(b); if (!length) continue;
      const materialColors: Record<string, string> = { drywall: '#d6c8b3', brick: '#bf9e7e', concrete: '#a9a9a0' };
      const mesh = new THREE.Mesh(new THREE.BoxGeometry(length, 1.22, 0.17), new THREE.MeshStandardMaterial({ color: materialColors[wall.material] ?? '#cfbea8', roughness: 0.87 }));
      mesh.position.set((a.x + b.x) / 2, floorY(wall.floor) + 0.56, (a.z + b.z) / 2); mesh.rotation.y = -Math.atan2(b.z - a.z, b.x - a.x); mesh.castShadow = true; mesh.receiveShadow = true; this.objects.add(mesh);
    }
    this.makeRouter();
    for (const pin of this.pins) this.makePin(pin);
    this.addFurniture();
    const grid = new THREE.GridHelper(Math.max(this.layout.width, this.layout.depth) + 1, Math.max(this.layout.width, this.layout.depth) + 1, '#d4cec2', '#e2ded5');
    grid.position.y = -0.225; this.objects.add(grid);
  }
  private addWall(x1:number,z1:number,x2:number,z2:number,floor:number,color:string):void {
    const a=this.world(x1,z1,floor),b=this.world(x2,z2,floor),length=a.distanceTo(b);
    const mesh=new THREE.Mesh(new THREE.BoxGeometry(length,1.22,.17),new THREE.MeshStandardMaterial({color,roughness:.87}));
    mesh.position.set((a.x+b.x)/2,floor*2.6+.56,(a.z+b.z)/2);mesh.rotation.y=-Math.atan2(b.z-a.z,b.x-a.x);mesh.castShadow=true;mesh.receiveShadow=true;this.objects.add(mesh);
  }
  private makeRouter(): void {
    this.routerObject = new THREE.Group();
    const center = this.world(this.router.x, this.router.z, this.router.floor); this.routerObject.position.copy(center); this.routerObject.position.y += 0.25;
    const glow = new THREE.Mesh(new THREE.CylinderGeometry(0.57, 0.57, 0.018, 48), new THREE.MeshBasicMaterial({ color: '#568672', transparent: true, opacity: 0.13 })); glow.position.y = -0.22; this.routerObject.add(glow);
    const body = new THREE.Mesh(new THREE.BoxGeometry(0.47, 0.18, 0.3), new THREE.MeshStandardMaterial({ color: '#f9f8f4', roughness: 0.38, metalness: 0.12 })); body.castShadow = true; this.routerObject.add(body);
    const top = new THREE.Mesh(new THREE.BoxGeometry(0.35, 0.012, 0.2), new THREE.MeshStandardMaterial({ color: '#6e9a81', roughness: 0.35 })); top.position.y = 0.097; this.routerObject.add(top);
    for (let i = -1; i <= 1; i++) { const antenna = new THREE.Mesh(new THREE.CylinderGeometry(0.012, 0.018, 0.38, 8), new THREE.MeshStandardMaterial({ color: '#333c34', roughness: 0.45 })); antenna.position.set(i * 0.14, 0.25, -0.09); antenna.rotation.z = -0.08; this.routerObject.add(antenna); }
    const led = new THREE.Mesh(new THREE.SphereGeometry(0.025, 12, 8), new THREE.MeshBasicMaterial({ color: '#75c99a' })); led.position.set(0, 0.08, 0.155); this.routerObject.add(led);
    this.routerObject.traverse(o => { if (o instanceof THREE.Mesh) o.userData.drag = 'router'; }); this.objects.add(this.routerObject);
    this.addFloatingLabel('YOUR ROUTER', this.router.x, this.router.z, this.router.floor, '#496c5c');
  }
  private makePin(pin: Pin): void {
    const group = new THREE.Group(); group.position.copy(this.world(pin.x, pin.z, pin.floor)); group.position.y += 0.19;
    const color = pin.kind === 'work' ? '#d99550' : pin.kind === 'study' ? '#8c81c4' : '#df806c';
    const disk = new THREE.Mesh(new THREE.CylinderGeometry(0.22, 0.22, 0.045, 28), new THREE.MeshStandardMaterial({ color, roughness: 0.55 })); disk.castShadow = true; group.add(disk);
    const dot = new THREE.Mesh(new THREE.SphereGeometry(0.075, 16, 12), new THREE.MeshBasicMaterial({ color: '#fff9ef' })); dot.position.y = 0.08; group.add(dot);
    group.traverse(o => { if (o instanceof THREE.Mesh) o.userData.drag = pin.id; }); this.objects.add(group); this.pinObjects.set(pin.id, group);
    this.addFloatingLabel(pin.label.toUpperCase(), pin.x, pin.z, pin.floor, color);
  }
  private addFurniture(): void {
    const furniture: Array<{x:number;z:number;w:number;d:number;floor:number;color:string}> = [];
    for (const room of this.layout.rooms) {
      const cx=room.x+room.w/2, cz=room.z+room.d/2;
      if (/living/i.test(room.name)) furniture.push({x:cx,z:cz+0.32,w:Math.min(2.1,room.w*.48),d:.72,floor:room.floor,color:'#d9c6ad'});
      else if (/bedroom|bed/i.test(room.name)) furniture.push({x:cx,z:cz,w:Math.min(1.55,room.w*.48),d:Math.min(2,room.d*.52),floor:room.floor,color:'#d5c4b6'});
      else if (/kitchen/i.test(room.name)) furniture.push({x:cx,z:cz,w:Math.min(1.35,room.w*.48),d:.52,floor:room.floor,color:'#d4d8cb'});
      else if (/work|study/i.test(room.name)) furniture.push({x:cx,z:cz,w:Math.min(1.3,room.w*.52),d:.58,floor:room.floor,color:'#d6c6a8'});
    }
    for(const f of furniture){const m=new THREE.Mesh(new THREE.BoxGeometry(f.w,.38,f.d),new THREE.MeshStandardMaterial({color:f.color,roughness:.9}));m.position.copy(this.world(f.x,f.z,f.floor));m.position.y=f.floor*2.6+.12;m.castShadow=true;m.receiveShadow=true;this.objects.add(m);}
  }
  private addRoomLabel(text:string,x:number,z:number,y:number,floor:number):void {
    const canvas=document.createElement('canvas');canvas.width=512;canvas.height=96;const ctx=canvas.getContext('2d')!;ctx.fillStyle='rgba(77,75,67,.72)';ctx.font='600 35px Manrope, sans-serif';ctx.textAlign='center';ctx.fillText(text.toUpperCase(),256,58);
    const texture=new THREE.CanvasTexture(canvas);const sprite=new THREE.Sprite(new THREE.SpriteMaterial({map:texture,transparent:true,depthWrite:false,opacity:.72}));sprite.position.copy(this.world(x,z,floor));sprite.position.y=y+0.12;sprite.scale.set(2.2,.42,1);this.objects.add(sprite);
  }
  private addFloatingLabel(text:string,x:number,z:number,floor:number,color:string):void {
    const canvas=document.createElement('canvas');canvas.width=384;canvas.height=84;const ctx=canvas.getContext('2d')!;ctx.fillStyle='rgba(255,255,255,.94)';ctx.beginPath();ctx.roundRect(5,8,374,68,26);ctx.fill();ctx.fillStyle=color;ctx.font='700 27px Manrope, sans-serif';ctx.textAlign='center';ctx.fillText(text,192,52);
    const texture=new THREE.CanvasTexture(canvas);const sprite=new THREE.Sprite(new THREE.SpriteMaterial({map:texture,transparent:true,depthWrite:false}));sprite.position.copy(this.world(x,z,floor));sprite.position.y=floor*2.6+1.05;sprite.scale.set(1.75,.39,1);this.objects.add(sprite);
  }
  private signalColor(rssi:number):string { if(rssi>=-50)return '#56b889';if(rssi>=-64)return '#81c896';if(rssi>=-72)return '#e5c064';if(rssi>=-82)return '#e79a61';return '#df7468'; }
  private setPointer(e:PointerEvent):void {const rect=this.renderer.domElement.getBoundingClientRect();this.pointer.x=((e.clientX-rect.left)/rect.width)*2-1;this.pointer.y=-((e.clientY-rect.top)/rect.height)*2+1;this.raycaster.setFromCamera(this.pointer,this.camera);}
  private pointerDown=(e:PointerEvent):void=>{this.setPointer(e);const hits=this.raycaster.intersectObjects(this.objects.children,true);const target=hits.find(h=>h.object.userData['drag']);if(target){this.dragTarget=target.object.userData['drag'];this.controls.enabled=false;this.renderer.domElement.setPointerCapture(e.pointerId);e.preventDefault();return;}const floorHit=this.floorHit(e);if(floorHit)this.onSelect?.(floorHit);};
  private pointerMove=(e:PointerEvent):void=>{if(!this.dragTarget)return;const p=this.floorHit(e);if(!p)return;p.floor=this.dragTarget==='router'?this.router.floor:(this.pins.find(v=>v.id===this.dragTarget)?.floor??0);if(this.dragTarget==='router'){this.router={...p};this.routerObject.position.copy(this.world(p.x,p.z,p.floor));this.routerObject.position.y+=.25;}else{const pin=this.pins.find(v=>v.id===this.dragTarget);if(pin){pin.x=p.x;pin.z=p.z;const obj=this.pinObjects.get(pin.id);if(obj){obj.position.copy(this.world(p.x,p.z,p.floor));obj.position.y+=.19;}}}this.onMove?.(p,this.dragTarget==='router'?undefined:this.dragTarget);};
  private pointerUp=():void=>{if(this.dragTarget){this.dragTarget=null;this.controls.enabled=true;}};
  private floorHit(e:PointerEvent):Point|null{this.setPointer(e);const floor=this.dragTarget==='router'?this.router.floor:(this.dragTarget?this.pins.find(p=>p.id===this.dragTarget)?.floor:this.activeFloor);this.floorPlane.constant=-(floor??0)*2.6;const result=this.raycaster.ray.intersectPlane(this.floorPlane,this.intersection);if(!result)return null;return{x:THREE.MathUtils.clamp(result.x+this.layout.width/2,.25,this.layout.width-.25),z:THREE.MathUtils.clamp(result.z+this.layout.depth/2,.25,this.layout.depth-.25),floor:floor??0};}
  private resize():void{const w=this.host.clientWidth,h=this.host.clientHeight;if(!w||!h)return;this.camera.aspect=w/h;this.camera.updateProjectionMatrix();this.renderer.setSize(w,h,false);}
  private animate=():void=>{this.frame=requestAnimationFrame(this.animate);this.controls.update();this.renderer.render(this.scene,this.camera);};
}
