'use strict';
const el = id => document.getElementById(id);
const presets = {'1×1':'X','2×2':'XX/XX','3×3':'XXX/XXX/XXX','Угол':'X../X../XXX','Крест':'.X./XXX/.X.','Рамка':'XXX/X.X/XXX'};
let mask = [], turns = 0, recipes = {}, shape = '';
let paint=[], decor=[], patterns=[[]];
let retained=[], top_ports=[];
const previews=new Map();
let defaults=[];
function offsets(){
  const saved=el('saved').value;
  const values=recipes[saved]?.offsets || defaults;
  return saved && saved===el('name').value ? values : defaults;
}
function section(k,project){
  const loops=previews.get(k)?.loops;
  if(!loops) return '';
  const d=loops.map(loop=>'M'+loop.map(project).join('L')+'Z').join('');
  return '<path fill="#d0edff" fill-rule="evenodd" stroke="#286394" stroke-width=".35" d="'+d+'"/>';
}
const brush=()=>Number(el('brush').value);
function outline([dx,dy,w,h,c]){
  const a=w/2,b=h/2;
  return [[-a+c,-b],[a-c,-b],[a,-b+c],[a,b-c],[a-c,b],[-a+c,b],[-a,b-c],[-a,-b+c]]
    .map(([u,v])=>[25.4+dx+u,25.4-dy+v]);
}
const occupied = (x,y) => x>=0 && x<3 && y>=0 && y<3 && mask[3*y+x];
const directions = [[1,0],[0,1],[-1,0],[0,-1]];

function sideOffsets(i){
  return offsets().filter(u=>!retained[i] || u!==defaults[0]);
}
function draw(points) {
  let tiles = points.map(([x,y])=>[x,y,paint[3*y+x],sideOffsets(3*y+x)]);
  for(let i=0;i<turns;i++) tiles = tiles.map(([x,y,k,slots])=>[2-y,x,k,slots]);
  const has = (x,y)=>tiles.some(([a,b])=>x===a && y===b);
  const mid = i => (Math.min(...tiles.map(p=>p[i]))+Math.max(...tiles.map(p=>p[i]))+1)/2;
  const cx=mid(0), cy=mid(1);
  const project = ([x,y,z])=>[(x-cx-y+cy)*94,(x-cx+y-cy)*51+9-z*2.35].join(',');
  const poly = (pts,color,line=color)=>'<polygon points="'+pts.map(project).join(' ')+'" fill="'+color+'" stroke="'+line+'" stroke-linejoin="round"/>';
  let svg='';
  tiles.sort(([x,y],[a,b])=>x+y-a-b);
  for(const [x,y,k,slots] of tiles) {
    for(const [dx,dy] of [[1,0],[0,1]]) {
      if(has(x+dx,y+dy)) continue;
      const at=(u,z)=>[x+dx+u*dy,y+dy+u*dx,z];
      svg+=poly([at(0,0),at(1,0),at(1,8),at(0,8)],dx?'#204f83':'#3476b5','#204f83');
      for(const offset of slots){
        // CAD Y points up, screen Y points down. Rotate the offsets with the tile.
        const center=(dx?[true,false,false,true]:[false,false,true,true])[turns]?50.8-offset:offset;
        const a=(center-5.883)/50.8, b=(center+5.883)/50.8;
        svg+=poly([at(a,1.4),at(b,1.4),at(b,6.8),at(a,6.8)],'#0a253f');
      }
    }
    svg+=poly([[x,y,8],[x+1,y,8],[x+1,y+1,8],[x,y+1,8]],'#78b6ec','#cfeaff');
    svg+=section(k,([u,v])=>{
      for(let i=0;i<turns;i++) [u,v]=[50.8-v,u];
      return project([x+u/50.8,y+v/50.8,previews.get(k).height]);
    });
    for(const part of patterns[k]||[]){
      const top=outline(part).map(([u,v])=>{
        for(let i=0;i<turns;i++) [u,v]=[50.8-v,u];
        return [x+u/50.8,y+v/50.8,8+1.748*part[5]];
      });
      svg+=poly(top.map(([a,b])=>[a,b,8]),'#275885')+poly(top,'#bde6ff','#467fae');
    }
  }
  el('model').innerHTML=svg;
}

function refresh(){
  el('result').hidden=true;
  el('hint').textContent=brush()<0?'Нажмите на клетку, чтобы добавить или убрать её.':'Нажмите на занятые клетки, чтобы применить выбранный декор.';
  const points=[];
  let ports=0, error='';
  mask.forEach((on,i)=>{
    const x=i%3, y=Math.floor(i/3), cell=el('grid').children[i];
    cell.setAttribute('aria-pressed',String(on));
    cell.disabled=!on && brush()>=0;
    const option=Array.from(el('brush').options).find(o=>Number(o.value)===paint[i]);
    cell.title=on?(option?.text||'Нет STL в библиотеке'):'Пусто';
    if(on && !option) error='В библиотеке отсутствует декор '+paint[i];
    cell.textContent=on?'':'+';
    if(!on) return;
    cell.innerHTML='<svg viewBox="0 0 50.8 50.8" aria-hidden="true">'+section(paint[i],p=>p)+(patterns[paint[i]]||[]).map(part=>
      '<polygon fill="#cfeaff" points="'+outline(part).join(' ')+'"/>').join('')+'</svg>';
    points.push([x,y]);
    for(const [dx,dy] of directions) if(!occupied(x+dx,y+dy)) ports+=sideOffsets(i).length;
    for(const dx of [-1,1]) if(occupied(x+dx,y+1)&&!occupied(x+dx,y)&&!occupied(x,y+1))
      error='Уберите касание клеток только углами.';
  });
  const seen=new Set(), queue=points.slice(0,1);
  for(const [x,y] of queue){
    if(seen.has(x+3*y)) continue;
    seen.add(x+3*y);
    for(const [dx,dy] of directions) if(occupied(x+dx,y+dy)) queue.push([x+dx,y+dy]);
  }
  if(!points.length) error='Выберите хотя бы одну клетку.';
  else if(seen.size!==points.length) error='Соедините все клетки сторонами.';
  const indices=[0,1,2], xs=indices.filter(x=>indices.some(y=>occupied(x,y)));
  const ys=indices.filter(y=>indices.some(x=>occupied(x,y)));
  shape=ys.map(y=>xs.map(x=>occupied(x,y)?'X':'.').join('')).join('/');
  const mm=n=>(50.8*n).toLocaleString('ru-RU');
  decor=ys.map(y=>xs.map(x=>paint[3*y+x]));
  top_ports=ys.flatMap((y,r)=>xs.flatMap((x,c)=>retained[3*y+x] && paint[3*y+x]!==8?[[r,c]]:[]));
  const height=Math.max(...paint.map(k=>previews.get(k)?.height??(k?9.748:8)));
  el('size').textContent=points.length?[mm(xs.length),mm(ys.length),height.toLocaleString('ru-RU',{maximumFractionDigits:4})].join(' × '):'—';
  el('cells').textContent=points.length;
  el('random').disabled=!mask.some((on,i)=>on && paint[i]!==8);
  const top=(paint.filter(k=>k===8).length+top_ports.length)*4;
  el('ports').textContent=top?ports+' + '+top:ports;
  el('ports').title='Боковые + верхние';
  el('surfaceNote').hidden=!top && !paint.some(k=>k>=4);
  el('message').textContent=error;
  el('build').disabled=!!error;
  draw(points);
}

function setShape(pattern, saved, ports=[]){
  const rows=pattern.split('/');
  mask=Array.from({length:9},(_,i)=>rows[Math.floor(i/3)]?.[i%3]==='X');
  paint=mask.map((on,i)=>on?(saved?.[Math.floor(i/3)]?.[i%3]??0):0);
  retained=paint.map((k,i)=>k===8 || ports.some(([r,c])=>r*3+c===i));
  el('brush').value='-1';
  refresh();
}
for(let i=0;i<9;i++){
  const b=document.createElement('button');
  b.type='button';
  b.setAttribute('aria-label','Ряд '+(1+Math.floor(i/3))+', столбец '+(1+i%3));
  b.onclick=()=>{
    if(brush()<0) mask[i]=!mask[i];
    paint[i]=Math.max(0,brush());
    retained[i]=mask[i] && (retained[i] || paint[i]===8);
    refresh();
  };
  el('grid').append(b);
}
for(const [title,pattern] of Object.entries(presets)){
  const b=document.createElement('button');
  b.type='button'; b.textContent=title;
  b.onclick=()=>setShape(pattern);
  el('presets').append(b);
}
el('brush').onchange=refresh;
el('random').onclick=()=>{
  const choices=[...patterns.keys(),...previews.keys()].filter(k=>k && k!==8);
  const next=mask.map((on,i)=>on && paint[i]!==8?choices[Math.floor(Math.random()*choices.length)]:paint[i]);
  if(next.every((kind,i)=>kind===paint[i])){
    const i=next.findIndex(k=>k && k!==8);
    if(i>=0) next[i]=choices[(choices.indexOf(next[i])+1)%choices.length];
  }
  paint=next;
  refresh();
};
el('clear').onclick=()=>setShape('');
el('rotate').onclick=()=>{
  turns=(turns+1)%4;
  draw(mask.flatMap((on,i)=>on?[[i%3,Math.floor(i/3)]]:[]));
};
function suggest(){
  let i=1;
  while(Object.hasOwn(recipes,'tile_'+i)) i++;
  return 'tile_'+i;
}
el('saved').onchange=()=>{
  const base=el('saved').value;
  el('name').value=base||suggest();
  setShape(base?recipes[base].rows.map(row=>row.map(v=>v?'X':'.').join('')).join('/') : presets['Угол'],recipes[base]?.decor,recipes[base]?.top_ports);
};
el('name').oninput=()=>refresh();
function register(name,rows){
  if(!Object.hasOwn(recipes,name)) el('saved').add(new Option(name,name));
  recipes[name]=rows;
}
el('editor').onsubmit=async e=>{
  e.preventDefault();
  const base=el('saved').value||null, name=el('name').value;
  el('controls').disabled=true;
  el('result').hidden=true;
  el('message').textContent='Строим модель и проверяем STL…';
  try {
    const response=await fetch('/build',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name,shape,base,decor,top_ports})});
    const result=await response.json();
    if(!response.ok) throw Error(result.error);
    register(name,{rows:shape.split('/').map(row=>[...row].map(c=>Number(c==='X'))),decor,top_ports,offsets:offsets()});
    el('saved').value=name;
    for(const ext of ['stl','step','json']) el(ext).href=result.url+ext;
    el('summary').textContent=name+' · CAD и STL проверены · гнёзд '+result.qa.sockets;
    el('step').textContent=result.qa.step_base_only?'STEP основы':'STEP';
    if(result.qa.step_base_only) el('summary').textContent=name+' · STL проверен · боковых гнёзд '+result.qa.sockets+' · верхних '+result.qa.top_sockets;
    el('result').hidden=false;
    el('message').textContent='';
    el('result').scrollIntoView({block:'nearest'});
  } catch(err){el('message').textContent=err.message}
  finally {el('controls').disabled=false}
};
setShape(presets['Угол']);
el('controls').disabled=true;
Promise.all(['/recipes','/patterns'].map(url=>fetch(url).then(r=>r.json()))).then(([data,parts])=>{
  patterns=parts.parts;
  defaults=parts.offsets;
  parts.previews.forEach(item=>{
    if(item.error){
      el('libraryErrors').textContent+=(item.name||'')+' '+item.error+' ';
      return;
    }
    previews.set(item.id,item);
    const title=(item.id>=100?'Свой · ':'Оригинал · ')+item.name+(item.id===8?' · 4 гнезда':'');
    el('brush').add(new Option(title,String(item.id)));
  });
  if([4,5,6,7,8,9,10,11,12].every(k=>previews.has(k))){
    el('original').hidden=false;
    el('original').onclick=()=>setShape(presets['3×3'],[[4,5,6],[7,8,9],[10,11,12]]);
  }
  for(const [name,rows] of Object.entries(data)) register(name,rows);
  el('name').value=suggest();
  el('controls').disabled=false;
}).catch(()=>el('message').textContent='Сервер недоступен. Запустите floor_web.cmd.');
