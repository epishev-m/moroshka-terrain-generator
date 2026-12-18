'use strict';
(() => {
  const canvas=el('panelView'), ctx=canvas.getContext('2d');
  const seed=el('seed'), depth=el('depth'), save=el('savePanel'), status=el('panelStatus');
  let mesh, angle=.38, revision=0, timer, params, ai=true;
  const prompt=el('aiPrompt'), generate=el('generateAI');

  // Orthographic projection with a depth buffer for pockets and overlapping faces.
  function draw(){
    if(!mesh) return;
    const w=canvas.width, h=canvas.height, pixels=ctx.createImageData(w,h);
    const zbuf=new Float32Array(w*h).fill(-Infinity);
    const deep=ai || params.depth>=18;
    const c=Math.cos(angle), s=Math.sin(angle), scale=deep?8.2:8.8;
    function point(i){
      const x=mesh[i]-25,y=mesh[i+1]-25,z=mesh[i+2]-(deep?4.874:.874), v=x*s+y*c;
      return [w/2+scale*(x*c-y*s), h/2-scale*(.78*v+.626*z), .78*z-.626*v];
    }
    for(let i=0;i<mesh.length;i+=9){
      const [x,y,z]=point(i), [a,b,d]=point(i+3), [e,f,g]=point(i+6);
      const det=(a-x)*(f-y)-(b-y)*(e-x);
      if(det>=-1e-8) continue;
      const nx=((b-y)*(g-z)-(d-z)*(f-y))*scale;
      const ny=((d-z)*(e-x)-(a-x)*(g-z))*scale;
      const light=(.3*nx+.65*ny-.7*det)/Math.hypot(nx,ny,det);
      const tone=65+115*Math.max(0,light)+28*Math.max(0,Math.min(mesh[i+2],mesh[i+5],mesh[i+8])-(deep?8:0));
      for(let j=Math.max(0,Math.ceil(Math.min(y,b,f)));j<h && j<=Math.max(y,b,f);j++){
        for(let k=Math.max(0,Math.ceil(Math.min(x,a,e)));k<w && k<=Math.max(x,a,e);k++){
          const u=((k-x)*(f-y)-(j-y)*(e-x))/det;
          const v=((j-y)*(a-x)-(k-x)*(b-y))/det;
          if(u<0 || v<0 || u+v>1) continue;
          const idx=j*w+k, distance=z+u*(d-z)+v*(g-z);
          if(distance<=zbuf[idx]) continue;
          zbuf[idx]=distance;
          pixels.data.set([tone*.83,tone*.94,tone,255],idx*4);
        }
      }
    }
    ctx.putImageData(pixels,0,0);
  }
  async function request(url, data){
    const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
    if(!r.ok) throw Error((await r.json()).error);
    return r;
  }
  const fields=el('panelFields'), gallery=el('gallery'), mode=el('mode');
  const suggest=el('suggestPrompt'), undo=el('undoPrompt');
  let previous='', concepts=[];
  function tab(decor){
    el('tiles').hidden=decor;
    el('panel').hidden=!decor;
    el('tilesTab').setAttribute('aria-pressed',String(!decor));
    el('decorTab').setAttribute('aria-pressed',String(decor));
  }
  el('tilesTab').onclick=()=>tab(false);
  el('decorTab').onclick=()=>tab(true);

  function showMesh(visible){
    canvas.hidden=el('actions').hidden=el('turnPanel').hidden=!visible;
    gallery.classList.toggle('compact',visible);
    el('empty').hidden=visible || !gallery.hidden || !ai;
    el('panelTitle').textContent=visible || !ai?'Предпросмотр 3D':'Эскизы';
  }
  async function busy(message,work){
    fields.disabled=gallery.disabled=save.disabled=true;
    status.className='busy';
    status.textContent=message;
    try{
      await work();
      status.textContent='';
    }catch(err){
      status.className='';
      status.textContent=err.message;
    }finally{
      fields.disabled=gallery.disabled=save.disabled=false;
    }
  }
  async function preview(candidate,id){
    const data=await (await request('/panel',candidate)).arrayBuffer();
    if(id!==revision)return;
    params=candidate;
    mesh=new Float32Array(data);
    draw();
    showMesh(true);
    status.textContent='';
  }
  function update(){
    const id=++revision;
    clearTimeout(timer);
    showMesh(false);
    el('depthValue').textContent=(depth.value/10).toFixed(1).replace('.',',');
    if(!seed.validity.valid){status.textContent='Введите целое число от 0 до 999999';return}
    const candidate={seed:+seed.value,style:el('panelStyle').selectedIndex,depth:+depth.value};
    timer=setTimeout(()=>preview(candidate,id).catch(err=>{
      if(id===revision) status.textContent=err.message;
    }),140);
  }
  function shuffle(){seed.value=Math.floor(Math.random()*1000000);update()}
  function renderGallery(){
    gallery.replaceChildren();
    for(const [i,item] of concepts.entries()){
      const button=document.createElement('button'), img=new Image();
      img.src='data:image/png;base64,'+item.preview;
      img.alt='Эскиз '+(i+1)+' · открыть в 3D';
      button.append(img);
      button.setAttribute('aria-pressed','false');
      button.onclick=()=>busy('Строим рельеф…',async()=>{
        await preview({concept:item.recipe},++revision);
        for(const b of gallery.children) b.setAttribute('aria-pressed',String(b===button));
      });
      gallery.append(button);
    }
    gallery.hidden=mode.value!=='concept' || !concepts.length;
    showMesh(false);
  }
  mode.onchange=()=>{
    revision++;
    clearTimeout(timer);
    status.textContent='';
    ai=mode.value!=='manual';
    el('manualFields').hidden=ai;
    el('aiFields').hidden=!ai;
    generate.textContent=mode.value==='concept'?'Создать 4 эскиза':'Создать панель';
    el('empty').textContent=mode.value==='concept'?'Выберите один из четырёх эскизов для просмотра в 3D.':'Здесь появится объёмная модель панели.';
    renderGallery();
    if(!ai) seed.value?update():shuffle();
  };
  undo.onclick=()=>{prompt.value=previous;undo.hidden=true;prompt.focus()};
  suggest.onclick=()=>busy('Codex придумывает промт…',async()=>{
    const result=await (await request('/panel/prompt',{prompt:prompt.value.trim()})).json();
    previous=prompt.value;
    prompt.value=result.prompt;
    undo.hidden=false;
  });
  generate.onclick=()=>busy('Codex создаёт декор…',async()=>{
    const text=prompt.value.trim();
    if(!text) throw Error('Введите описание или нажмите «Придумать промт»');
    if(mode.value==='concept'){
      const result=await (await request('/panel/concepts',{prompt:text})).json();
      concepts=result.concepts;
      renderGallery();
    }else{
      const result=await (await request('/panel/ai',{prompt:text})).json();
      await preview({recipe:result.recipe},++revision);
    }
  });
  el('shufflePanel').onclick=shuffle;
  el('manualFields').oninput=update;
  el('turnPanel').onclick=()=>{angle+=Math.PI/8;draw()};
  save.onclick=()=>busy('Сохраняем декор…',async()=>{
    const item=await (await request('/panel/save',params)).json();
    previews.set(item.id,item);
    el('brush').add(new Option('Свой · '+item.name,String(item.id)));
    el('brush').value=String(item.id);
    refresh();
    tab(false);
    el('hint').textContent='Панель №'+item.id+' сохранена. Нажмите на занятую клетку, чтобы применить её.';
    el('grid').scrollIntoView({block:'nearest'});
  });
})();
