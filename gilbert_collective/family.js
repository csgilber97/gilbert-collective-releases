'use strict';
const el=id=>document.getElementById(id), say=t=>el('notice').textContent=t;
let inventory=[],categories=[],computers=[],item=null,limit=40,requestId,device;const pcOpen=new Set(),volumeOpen=new Set();
let pendingPhotos=[],photoBusy=false,saving=false,photoVersion=0,savedPhotoCount=0;
const fields=['name','brand','model','serial','capacity','condition','contents','notes','location','category'];
function page(id){
 for(const k of ['home','computers','editor','join'])el(k).hidden=k!==id;
 el('logout').hidden=id==='join';el('familyNav').hidden=!['home','computers'].includes(id);for(const [k,v] of [['inventoryTab','home'],['computersTab','computers']])el(k).setAttribute('aria-current',id===v?'page':'false');window.scrollTo(0,0)
}
async function api(path,data){
 const r=await fetch('/'+path,data?{method:'POST',headers:{'Content-Type':'application/json','X-Family':'1'},body:JSON.stringify(data)}:{cache:'no-store'});
 const result=await r.json();
 if(r.status===401){inventory=[];computers=[];pcOpen.clear();volumeOpen.clear();el('computerList').replaceChildren();item=null;photoVersion++;pendingPhotos=[];savedPhotoCount=0;renderPendingPhotos();el('list').replaceChildren();el('gallery').replaceChildren();el('editor').reset();page('join')}
 if(!r.ok)throw Error(result.error||'Request failed');
 return result
}
const run=fn=>async e=>{e?.preventDefault();say('');try{await fn(e)}catch(err){say(err.message)}};
async function refresh(){
 const d=await api('inventory');inventory=d.items;categories=d.categories;computers=d.computers||[];device=d.name;draw();drawComputers()
}
async function home(){await refresh();page('home')}
function image(id){
 const im=document.createElement('img');im.src='/photo/'+Number(id);im.loading='lazy';im.alt='Inventory photo';return im
}
function driveStats(r){
 const make=(tag,value,cls)=>{const e=document.createElement(tag);if(value!==undefined)e.textContent=value;if(cls)e.className=cls;return e};
 const box=make('span',undefined,'drive-summary');
 if(!r){box.append(make('small','No accepted scan yet · synchronize from Windows'));return box}
 const c=r.counts||{},fmt=n=>Number.isFinite(n)?(n>=1e12?(n/1e12).toFixed(2)+' TB':(n/1e9).toFixed(1)+' GB'):'—';
 box.append(make('small','OS health: '+(r.health||'Unknown')+' · '+(r.status==='partial'?'Partial index':'Scan saved')));
 const stats=make('span',undefined,'stats');for(const [label,n] of [['Photos',c.photos],['Videos',c.videos],['Documents',c.documents],['Files',c.files],['Folders',c.folders],['Errors',c.errors]]){const m=make('span');m.append(make('strong',Number.isFinite(n)?n.toLocaleString():'—'),make('small',label));stats.append(m)}box.append(stats);
 const t=r.volume_total_bytes,f=r.volume_free_bytes;
 if(Number.isFinite(t)&&t>0&&Number.isFinite(f)&&f>=0&&f<=t){const bar=make('span',undefined,'storagebar'),fill=make('i');fill.style.width=(100*f/t)+'%';bar.append(fill);box.append(make('small',fmt(f)+' free · '+fmt(t-f)+' used · scanned volume'),bar)}else box.append(make('small','Free space not measured'));
 const stamp=new Date(r.created);box.append(make('small','Last scan: '+(Number.isNaN(stamp.getTime())?'Unknown':stamp.toLocaleString())),make('small',[r.bus,r.model,Number.isFinite(r.capacity_bytes)?fmt(r.capacity_bytes):''].filter(Boolean).join(' · ')));return box
}
function drawComputers(){
 const out=el('computerList');out.replaceChildren();
 const make=(tag,t,cls)=>{const e=document.createElement(tag);if(t!==undefined)e.textContent=t;if(cls)e.className=cls;return e};
 for(const pc of computers){
  const box=make('details',undefined,'family-pc');box.open=pcOpen.has(pc.id);box.ontoggle=()=>box.open?pcOpen.add(pc.id):pcOpen.delete(pc.id);
  const head=make('summary');head.append(make('strong',pc.id,'pc-id'),make('span',pc.name||pc.model||'Workstation'),make('small',(pc.online?'Online':pc.seen?'Offline':'Not checked in')+' · '+pc.volumes.length+' saved volumes'));box.append(head);
  if(pc.seen)box.append(make('small','Last seen: '+new Date(pc.seen*1000).toLocaleString()));
  for(const v of pc.volumes){
   const key=pc.id+'/'+v.asset_id+'/'+v.volume_letter,d=make('details',undefined,'family-volume');d.open=volumeOpen.has(key);d.ontoggle=()=>d.open?volumeOpen.add(key):volumeOpen.delete(key);
   const summary=make('summary'),label=(v.asset_id===pc.id?'':v.asset_id+' · ')+(v.volume_letter?v.volume_letter+':':'Volume unknown');summary.append(make('strong',label),make('small',(v.counts?.files??'—')+' files · '+(v.status==='partial'?'Partial index':'Saved index')));d.append(summary,driveStats(v));
   if(v.asset_id!==pc.id){const b=make('button','Drive inventory record');b.type='button';b.onclick=run(()=>edit(v.asset_id));d.append(b)}
   box.append(d)
  }
  if(!pc.volumes.length)box.append(make('small','No accepted storage catalogs yet.'));
  const b=make('button','Computer inventory record');b.type='button';b.onclick=run(()=>edit(pc.id));box.append(b);out.append(box)
 }
 if(!computers.length)out.append(make('p','No registered computers yet.'));
}
el('inventoryTab').onclick=run(home);
el('computersTab').onclick=run(async()=>{await refresh();page('computers')});
function draw(){
 const q=el('search').value.trim().toLowerCase(),names=new Map(inventory.map(i=>[i.id,i.name]));
 const found=inventory.filter(i=>[i.name,i.id,i.category,i.brand,i.model,i.location,names.get(i.location)].join(' ').toLowerCase().includes(q));
 el('summary').textContent=device+'  ·  '+found.length+' items';
 el('list').replaceChildren();el('more').hidden=found.length<=limit;
 for(const i of found.slice(0,limit)){
  const b=document.createElement('button'),t=document.createElement('span'),s=document.createElement('small'),icon=document.createElement('span');
  icon.className='thumb';icon.textContent=i.id.split('-')[0];b.className='item';t.textContent=i.name;s.textContent=i.id+' · '+(names.get(i.location)||i.category);t.append(s);if(i.category==='Hard drive'){b.classList.add('drive');s.classList.add('asset-id');t.append(driveStats(i.latest_scan))}
  b.append(i.photo?image(i.photo):icon,t);b.onclick=run(()=>edit(i.id));el('list').append(b)
 }
}
async function edit(id){
 const d=id?await api('item/'+encodeURIComponent(id)):{item:{category:'Household item'},photos:[]};
 item=d.item;requestId=crypto.randomUUID();photoVersion++;pendingPhotos=[];savedPhotoCount=d.photos.length;el('editor').reset();renderPendingPhotos();
 el('title').textContent=id||'New item';
 el('category').replaceChildren(...categories.map(c=>new Option(c,c)));el('category').disabled=!!id;
 el('location').replaceChildren(new Option('Unassigned',''),...inventory.filter(i=>i.id!==id&&['Location','Storage tote'].includes(i.category)).map(i=>new Option(i.name,i.id)));
 for(const k of fields)el(k).value=item[k]||'';
 el('gallery').replaceChildren(...d.photos.map(p=>image(p.id)));const panel=el('driveSummary');panel.hidden=item.category!=='Hard drive'||!id;panel.replaceChildren();if(!panel.hidden){const heading=document.createElement('strong');heading.textContent='Latest drive diagnostics';panel.append(heading,driveStats(d.drive_scans?.[0]));const note=document.createElement('small');note.textContent='Windows-reported health, not a SMART self-test.';panel.append(note)}page('editor')
}
async function picture(f){
 const img=await createImageBitmap(f),c=document.createElement('canvas'),scale=Math.min(1,1800/Math.max(img.width,img.height));
 c.width=img.width*scale;c.height=img.height*scale;c.getContext('2d').drawImage(img,0,0,c.width,c.height);img.close();
 return c.toDataURL('image/jpeg',.88).split(',')[1]
}
function renderPendingPhotos(){
 el('photoCount').textContent=pendingPhotos.length+' of 12 new photos'+(savedPhotoCount?' · '+savedPhotoCount+' already saved':'')+(photoBusy?' · Preparing…':'');
 el('pendingPhotos').replaceChildren();
 pendingPhotos.forEach((p,i)=>{const box=document.createElement('div'),im=document.createElement('img'),b=document.createElement('button');im.src='data:image/jpeg;base64,'+p;im.alt='New photograph '+(i+1);b.type='button';b.textContent='Remove';b.disabled=saving;b.onclick=()=>{pendingPhotos.splice(i,1);renderPendingPhotos()};box.append(im,b);el('pendingPhotos').append(box)});
 for(const k of ['photo','library'])el(k).disabled=photoBusy||saving||pendingPhotos.length>=12;
 el('clearPending').disabled=saving||!pendingPhotos.length;
 el('save').disabled=photoBusy||saving;
}
async function inventoryPicture(file){
 const img=await createImageBitmap(file);
 try{
  const c=document.createElement('canvas');
  for(const side of [1800,1500,1200,1000,800]){
   const scale=Math.min(1,side/Math.max(img.width,img.height));
   c.width=Math.max(1,Math.round(img.width*scale));c.height=Math.max(1,Math.round(img.height*scale));c.getContext('2d').drawImage(img,0,0,c.width,c.height);
   for(const quality of [.88,.78,.68]){const p=c.toDataURL('image/jpeg',quality).split(',')[1];if(p&&p.length<=600000)return p}
  }
  throw Error('Photo could not be compressed enough for upload.')
 }finally{img.close()}
}
async function addInventoryPhotos(files){
 if(photoBusy||saving)return;
 const selected=Array.from(files),version=photoVersion,errors=[];photoBusy=true;renderPendingPhotos();
 try{for(const f of selected){
  if(version!==photoVersion)break;
  if(pendingPhotos.length>=12){errors.push('12-photo limit reached. Save the item, then reopen to add more.');break}
  try{const p=await inventoryPicture(f);if(version!==photoVersion)break;pendingPhotos.push(p);renderPendingPhotos()}catch(e){errors.push((f.name||'Photo')+': '+e.message)}
 }}finally{photoBusy=false;el('photo').value=el('library').value='';renderPendingPhotos();if(version===photoVersion&&errors.length)say(errors.join(' · '))}
}
el('photo').onchange=e=>addInventoryPhotos(e.target.files);
el('library').onchange=e=>addInventoryPhotos(e.target.files);
el('clearPending').onclick=()=>{if(saving)return;photoVersion++;pendingPhotos=[];renderPendingPhotos()};
el('join').onsubmit=run(async()=>{await api('join',{code:el('code').value});el('code').value='';location.replace('/')});
el('logout').onclick=run(async()=>{await api('logout',{});location.reload()});
el('search').oninput=()=>{limit=40;draw()};el('more').onclick=()=>{limit+=40;draw()};
el('add').onclick=run(()=>edit());el('cancel').onclick=run(async()=>{if(saving)return;if((pendingPhotos.length||photoBusy)&&!confirm('Discard unsaved photographs?'))return;photoVersion++;pendingPhotos=[];renderPendingPhotos();await home()});
el('scan').onclick=()=>el('qr').click();
el('qr').onchange=run(async()=>{
 const f=el('qr').files[0];if(!f)return;el('qr').value='';
 const {code}=await api('qr',{image:await picture(f)});
 const match=inventory.find(i=>i.id===code||i.qr===code);
 if(match)await edit(match.id);else say('No matching inventory label')
});
el('editor').onsubmit=run(async()=>{
 if(saving||photoBusy)return;
 saving=true;renderPendingPhotos();
 try{
 const d=Object.fromEntries(fields.map(k=>[k,el(k).value]));
 const r=await api('save',{...d,id:item.id,revision:item.revision,request:requestId,photos:pendingPhotos.slice()});
 photoVersion++;pendingPhotos=[];el('search').value='';await home();say('Saved '+r.id)
 }finally{saving=false;renderPendingPhotos()}
});
setInterval(()=>{if(!document.hidden&&(!el('home').hidden||!el('computers').hidden))refresh().catch(e=>say(e.message))},20000);
if('serviceWorker' in navigator)navigator.serviceWorker.register('/sw.js');
home().catch(e=>say(e.message));
