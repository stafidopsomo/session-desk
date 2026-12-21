function inPolygon(points,x,y) {
  let hit=false; for(let i=0,j=points.length-1;i<points.length;j=i++) {
    const [xi,yi]=points[i], [xj,yj]=points[j];
    if ((yi>y)!==(yj>y) && x < (xj-xi)*(y-yi)/(yj-yi)+xi) hit=!hit;
  } return hit;
}
export class MapStage {
  constructor(root,player,state,actions) {
    this.state=state;this.actions=actions;
    this.root=root; this.canvas=root.querySelector('canvas'); this.ctx=this.canvas.getContext('2d'); this.player=player;
    this.image=null; this.media=null; this.scale=1; this.x=0; this.y=0; this.space=false; this.drag=null; this.ink=[];
    this.pointer=null;this.cursor=document.createElement('div');this.cursor.className='brush-cursor';this.cursor.hidden=true;this.cursor.setAttribute('aria-hidden','true');root.append(this.cursor);
    this.fog=document.createElement('canvas');this.previewFog=document.createElement('canvas');this.fogTexture=this.makeFogTexture();this.previewActive=false;this.pendingFog=false; this.fogKey=''; this.dead=false;
    this.resize=new ResizeObserver(() => { this.size(); this.paint(); }); this.resize.observe(root); this.size();
    this.keydown=e=>{ if(e.key==='Escape'){this.placement=null;this.updateCursor();} if(e.code==='Space' && !['INPUT','TEXTAREA','SELECT'].includes(document.activeElement.tagName)) { e.preventDefault(); this.space=true;this.updateCursor(); } };
    this.keyup=e=>{if(e.code==='Space'){if(this.space)e.preventDefault();this.space=false;this.updateCursor();}}; this.blur=()=>{this.space=false;this.drag=null;this.previewActive=false;this.pointer=null;this.updateCursor();this.paint();};
    window.addEventListener('keydown',this.keydown);window.addEventListener('keyup',this.keyup);window.addEventListener('blur',this.blur);
    this.canvas.onpointerdown=e=>this.down(e);this.canvas.onpointermove=e=>this.move(e);this.canvas.onpointerup=e=>this.up(e);this.canvas.onpointercancel=()=>{this.drag=null;this.previewActive=false;this.pointer=null;this.updateCursor();this.paint();};
    this.canvas.onpointerleave=()=>{if(!this.drag){this.pointer=null;this.updateCursor();}};
    this.canvas.onwheel=e=>{e.preventDefault();this.zoom(e.deltaY<0?1.12:1/1.12);};
  }
  dispose(){this.dead=true;this.cursor.remove();this.resize.disconnect();window.removeEventListener('keydown',this.keydown);window.removeEventListener('keyup',this.keyup);window.removeEventListener('blur',this.blur);}
  size(){const w=this.root.clientWidth,h=this.root.clientHeight;if(this.w&&this.image){this.x+=(w-this.w)/2;this.y+=(h-this.h)/2;}this.w=w;this.h=h;this.dpr=Math.min(devicePixelRatio||1,2);this.canvas.width=this.w*this.dpr;this.canvas.height=this.h*this.dpr;}
  async load(media){
    if(!media){this.media=null;this.image=null;this.placement=null;this.paint();return;}
    if(this.media?.id===media.id&&this.media.asset===media.asset&&this.media.width===media.width&&this.media.height===media.height){this.media=media;return;}
    this.media=media;this.image=null;this.placement=null;this.drag=null;this.coverage=null;this.fogKey='';this.previewActive=false;this.ink=[];const image=new Image();
    image.onload=()=>{if(this.dead||this.media?.id!==media.id||this.media.asset!==media.asset)return;this.image=image;this.fit();};
    image.onerror=()=>this.actions.toast('Image could not be decoded. Check the imported file.');image.src=this.actions.asset(media);
  }
  fit(){if(!this.media)return;this.scale=Math.min(this.w/this.media.width,this.h/this.media.height)*.95;this.x=(this.w-this.media.width*this.scale)/2;this.y=(this.h-this.media.height*this.scale)/2;this.paint();}
  zoom(factor){if(!this.media)return;const before=this.scale;this.scale=Math.max(.02,Math.min(15,this.scale*factor));const ratio=this.scale/before;this.x=this.w/2-(this.w/2-this.x)*ratio;this.y=this.h/2-(this.h/2-this.y)*ratio;this.paint();}
  point(e){const r=this.canvas.getBoundingClientRect();return [(e.clientX-r.left-this.x)/this.scale,(e.clientY-r.top-this.y)/this.scale];}
  rememberPointer(e){const rect=this.canvas.getBoundingClientRect();this.pointer=[e.clientX-rect.left,e.clientY-rect.top];}
  updateCursor(){
    const brush=!this.player&&this.media?.kind==='map'&&this.image&&['reveal','hide'].includes(this.state.mode)&&!this.space&&!this.drag?.pan;
    const p=this.pointer,inside=p&&this.media&&p[0]>=this.x&&p[1]>=this.y&&p[0]<=this.x+this.media.width*this.scale&&p[1]<=this.y+this.media.height*this.scale;
    this.cursor.hidden=!(brush&&inside);
    if(!this.cursor.hidden){const diameter=this.state.radius*this.scale*2;Object.assign(this.cursor.style,{left:p[0]+'px',top:p[1]+'px',width:diameter+'px',height:diameter+'px'});this.cursor.classList.toggle('hide-brush',this.state.mode==='hide');}
    this.canvas.style.cursor=this.placement&&!this.space?'crosshair':this.space||this.state.mode==='pan'||this.drag?.pan?(this.drag?.pan?'grabbing':'grab'):!this.cursor.hidden?'none':'crosshair';
  }
  clamp(p){return [Math.max(0,Math.min(this.media.width,p[0])),Math.max(0,Math.min(this.media.height,p[1]))];}
  down(e){
    if(!this.media||!this.image||![0,1].includes(e.button))return; const pan=this.space||e.button===1||this.state.mode==='pan';const p=this.point(e);
    if(e.button===0&&!this.space&&this.placement){
      const xy=this.clamp(p);
      if(xy[0]!==p[0]||xy[1]!==p[1])return;
      const placement=this.placement;this.placement=null;
      this.updateCursor();
      this.actions.sessionAction('token_add',{media:this.media.id,...placement,x:p[0],y:p[1]}).then(()=>{
        if(this.dead||this.player)return;
        this.actions.renderInspector();
        const controls=document.querySelector('.token-controls');
        if(controls){
          controls.open=true;
          controls.querySelector('[data-token-kind]').value=placement.kind;
        }
      }).catch(e=>this.actions.toast(e.message));
      return;
    }
    if(e.button===0&&!this.space&&this.state.mode==='pan'){
      const token=[...(this.state.session?.tokens?.[this.media.id]||[])].reverse().find(t=>
        (!this.player||t.kind==='party')&&Math.hypot(t.x-p[0],t.y-p[1])*this.scale<=16);
      if(token){
        this.canvas.setPointerCapture(e.pointerId);
        this.drag={token:token.id,position:[token.x,token.y],offset:[token.x-p[0],token.y-p[1]]};return;
      }
    }
    if(!pan&&(p[0]<0||p[1]<0||p[0]>this.media.width||p[1]>this.media.height))return;
    if(this.pendingFog&&!pan)return;
    this.canvas.setPointerCapture(e.pointerId);this.drag={pan,x:e.clientX,y:e.clientY,start:[e.clientX,e.clientY],points:[this.clamp(p)],mode:this.state.mode};
    this.rememberPointer(e);this.updateCursor();
    if(!pan&&this.state.mode==='boundary')this.state.boundary=this.drag.points;
    if(!pan&&!this.player&&['reveal','hide'].includes(this.state.mode)){this.startFogPreview();this.paint();}
  }
  move(e){
    this.rememberPointer(e);
    if(!this.drag){this.updateCursor();return;}
    if(this.drag.token){
      const [x,y]=this.point(e);
      this.drag.position=this.clamp([x+this.drag.offset[0],y+this.drag.offset[1]]);this.paint();return;
    }
    if(this.drag.pan){this.x+=e.clientX-this.drag.x;this.y+=e.clientY-this.drag.y;this.drag.x=e.clientX;this.drag.y=e.clientY;}
    else if(this.drag.points.length<(this.drag.mode==='boundary'?2000:1000)){
      this.drag.points.push(this.clamp(this.point(e)));if(this.drag.mode==='boundary')this.state.boundary=this.drag.points;
      if(this.previewActive)this.extendFogPreview(this.drag.points.slice(-2));
    }
    this.paint();
  }
  async up(e){
    const drag=this.drag;if(!drag)return;this.drag=null;this.rememberPointer(e);this.updateCursor();
    if(this.canvas.hasPointerCapture(e.pointerId))this.canvas.releasePointerCapture(e.pointerId);
    try {
      if(drag.token){
        const [x,y]=drag.position;await this.actions.sessionAction('token_move',{token:drag.token,x,y});return;
      }
      if(drag.pan){
        if(!this.player&&Math.hypot(e.clientX-drag.start[0],e.clientY-drag.start[1])<5){
          const p=this.point(e);const r=this.media.regions.find(r=>inPolygon(r.points,...p));
          if(r)this.actions.selectRegion(r.id);
        }return;
      }
      if(drag.mode==='boundary'&&!this.player){this.state.boundary=drag.points;this.paint();return;}
      if(drag.mode==='pen'){const out=await this.actions.request('ink',{media:this.media.id,action:'draw',points:drag.points,color:this.state.color});this.ink=out.strokes;this.paint();return;}
      if(!this.player&&['reveal','hide'].includes(drag.mode)){this.pendingFog=true;try{await this.actions.sessionAction('fog',{media:this.media.id,mode:drag.mode,points:drag.points,radius:this.state.radius});}finally{this.pendingFog=false;this.previewActive=false;this.fogKey='';this.paint();}}
    }catch(error){this.actions.toast(error.message);}
  }
  path(ctx,points){ctx.beginPath();points.forEach((p,i)=>i?ctx.lineTo(...p):ctx.moveTo(...p));}
  stroke(ctx,stroke,radius){ctx.lineWidth=radius*2;ctx.lineCap='round';ctx.lineJoin='round';this.path(ctx,stroke.points);ctx.stroke();for(const p of [stroke.points[0],stroke.points.at(-1)]){ctx.beginPath();ctx.arc(...p,radius,0,Math.PI*2);ctx.fill();}}
  makeFogTexture(){
    const tile=document.createElement('canvas');tile.width=tile.height=192;const f=tile.getContext('2d');
    f.fillStyle='#111823';f.fillRect(0,0,192,192);
    const cloud=f.createRadialGradient(76,63,2,98,96,137);cloud.addColorStop(0,'#293342');cloud.addColorStop(.5,'#1b2532');cloud.addColorStop(1,'#111823');f.fillStyle=cloud;f.fillRect(0,0,192,192);
    let seed=7351;for(let i=0;i<500;i++){seed=(seed*1664525+1013904223)>>>0;const x=seed%192;seed=(seed*1664525+1013904223)>>>0;const y=seed%192;f.fillStyle=i%2?'#b0c3d006':'#0000000a';f.fillRect(x,y,2,2);}
    f.strokeStyle='#8da4bd08';f.lineWidth=1;for(let x=-192;x<384;x+=24){f.beginPath();f.moveTo(x,0);f.lineTo(x+192,192);f.stroke();}return tile;
  }
  buildFog(){
    if(this.media?.kind!=='map')return;const ops=this.state.session?.fog[this.media.id]||[],key=JSON.stringify(ops);
    if(key===this.fogKey)return;
    const factor=Math.min(1,4096/Math.max(this.media.width,this.media.height));this.fog.width=Math.ceil(this.media.width*factor);this.fog.height=Math.ceil(this.media.height*factor);
    const f=this.fog.getContext('2d');f.fillStyle=f.createPattern(this.fogTexture,'repeat');f.fillRect(0,0,this.fog.width,this.fog.height);f.scale(factor,factor);
    for(const op of ops){f.globalCompositeOperation=op.mode==='reveal'?'destination-out':'source-over';f.fillStyle=f.strokeStyle=f.createPattern(this.fogTexture,'repeat');if(op.polygon){this.path(f,op.polygon);f.closePath();f.fill();}else this.stroke(f,op,op.radius);}
    f.setTransform(1,0,0,1,0,0);f.globalCompositeOperation='source-over';this.fogKey=key;
  }
  roomCoverage(region){
    if(this.coverage?.region===region&&this.coverage.key===this.fogKey)return this.coverage.label;
    const points=region.points.map(([x,y])=>[x*this.fog.width/this.media.width,y*this.fog.height/this.media.height]);
    const xs=points.map(p=>p[0]),ys=points.map(p=>p[1]);
    const left=Math.max(0,Math.floor(Math.min(...xs))),top=Math.max(0,Math.floor(Math.min(...ys)));
    const width=Math.min(this.fog.width,Math.ceil(Math.max(...xs)))-left;
    const height=Math.min(this.fog.height,Math.ceil(Math.max(...ys)))-top;
    let covered=false, revealed=false;
    if(width>0&&height>0){
      const pixels=this.fog.getContext('2d').getImageData(left,top,width,height).data;
      for(let y=0;y<height&&!(covered&&revealed);y++){
        const scan=top+y+.5,cuts=[];
        for(let i=0,j=points.length-1;i<points.length;j=i++){
          const [x1,y1]=points[j],[x2,y2]=points[i];
          if((y1>scan)!==(y2>scan))cuts.push(x1+(scan-y1)*(x2-x1)/(y2-y1));
        }
        cuts.sort((a,b)=>a-b);
        for(let k=0;k+1<cuts.length;k+=2){
          for(let x=Math.max(left,Math.ceil(cuts[k]-.5));x<Math.min(left+width,cuts[k+1]-.5);x++){
            const alpha=pixels[(y*width+x-left)*4+3];
            if(alpha>=128)covered=true;else revealed=true;
            if(covered&&revealed)break;
          }
        }
      }
    }
    const label=covered&&revealed?'partly revealed':revealed?'fully revealed':covered?'fully covered':'coverage unavailable';
    this.coverage={region,key:this.fogKey,label};return label;
  }
  startFogPreview(){
    this.buildFog();this.previewFog.width=this.fog.width;this.previewFog.height=this.fog.height;
    this.previewFog.getContext('2d').drawImage(this.fog,0,0);this.previewActive=true;this.extendFogPreview(this.drag.points);
  }
  extendFogPreview(points){
    const f=this.previewFog.getContext('2d'),factor=this.previewFog.width/this.media.width;
    f.save();f.scale(factor,factor);f.globalCompositeOperation=this.drag.mode==='reveal'?'destination-out':'source-over';f.fillStyle=f.strokeStyle=f.createPattern(this.fogTexture,'repeat');this.stroke(f,{points},this.state.radius);f.restore();
  }
  drawTokens(ctx,kind){
    for(const token of this.state.session?.tokens?.[this.media.id]||[]){
      if(token.kind!==kind)continue;
      const [x,y]=this.drag?.token===token.id?this.drag.position:[token.x,token.y];
      ctx.save();ctx.translate(x,y);ctx.scale(1/this.scale,1/this.scale);
      ctx.beginPath();ctx.arc(0,0,14,0,Math.PI*2);
      ctx.fillStyle=kind==='foe'?'#933d3b':'#276575';ctx.fill();
      ctx.strokeStyle='white';ctx.lineWidth=2;ctx.stroke();
      ctx.font='bold 12px system-ui';ctx.textAlign='center';ctx.textBaseline='middle';
      ctx.fillStyle='white';ctx.fillText(Array.from(token.name)[0],0,0);
      const width=Math.min(160,ctx.measureText(token.name).width)+8;
      ctx.fillStyle='#111c';ctx.fillRect(-width/2,-34,width,17);
      ctx.fillStyle='white';ctx.fillText(token.name,0,-25,152);ctx.restore();
    }
  }
  paint(){
    this.updateCursor();
    const c=this.ctx;c.setTransform(this.dpr,0,0,this.dpr,0,0);c.clearRect(0,0,this.w,this.h);
    if(!this.media||!this.image){c.fillStyle='#a4adba';c.font='16px Segoe UI';c.textAlign='center';c.fillText(this.media?'Loading image…':'Waiting for the DM to present something.',this.w/2,this.h/2);return;}
    c.save();c.translate(this.x,this.y);c.scale(this.scale,this.scale);c.drawImage(this.image,0,0,this.media.width,this.media.height);
    if(this.media.kind==='map'){
      if(this.player)this.drawTokens(c,'foe');
      this.buildFog();
      c.globalAlpha=this.player?1:.64;c.drawImage(this.previewActive?this.previewFog:this.fog,0,0,this.media.width,this.media.height);c.globalAlpha=1;
      if(!this.player){
        for(const region of this.media.regions){if(!region.points.length)continue;this.path(c,region.points);c.closePath();c.lineWidth=(region.id===this.state.region?3:1)/this.scale;c.strokeStyle=region.id===this.state.region?'#f3c76a':'#78a7be88';c.stroke();}
        if(this.state.mode==='boundary'&&this.state.boundary.length){this.path(c,this.state.boundary);if(!this.drag)c.closePath();c.strokeStyle='#f3c76a';c.fillStyle='#f3c76a22';c.lineWidth=2/this.scale;c.fill();c.stroke();}
      }
    }
    if(!this.player)this.drawTokens(c,'foe');
    this.drawTokens(c,'party');
    for(const stroke of this.ink){c.strokeStyle=stroke.color;c.fillStyle=stroke.color;this.stroke(c,stroke,3/this.scale);}
    if(this.drag&&!this.drag.pan&&this.drag.mode==='pen'){c.strokeStyle=this.state.color;c.fillStyle=this.state.color;this.stroke(c,this.drag,3/this.scale);}
    c.restore();if(!this.player)this.actions.visibilityStatus();
  }
}
