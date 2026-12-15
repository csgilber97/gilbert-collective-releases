'use strict';
const el=id=>document.getElementById(id), say=t=>el('notice').textContent=t;
let inventory=[],categories=[],item=null,limit=40,requestId,device;
const fields=['name','brand','model','serial','capacity','condition','contents','notes','location','category'];
function page(id){
 for(const k of ['home','editor','join'])el(k).hidden=k!==id;
 el('logout').hidden=id==='join';window.scrollTo(0,0)
}
async function api(path,data){
 const r=await fetch('/'+path,data?{method:'POST',headers:{'Content-Type':'application/json','X-Family':'1'},body:JSON.stringify(data)}:{cache:'no-store'});
 const result=await r.json();
 if(r.status===401){inventory=[];item=null;el('list').replaceChildren();el('gallery').replaceChildren();el('editor').reset();page('join')}
 if(!r.ok)throw Error(result.error||'Request failed');
 return result
}
const run=fn=>async e=>{e?.preventDefault();say('');try{await fn(e)}catch(err){say(err.message)}};
async function refresh(){
 const d=await api('inventory');inventory=d.items;categories=d.categories;device=d.name;draw()
}
async function home(){await refresh();page('home')}
function image(id){
 const im=document.createElement('img');im.src='/photo/'+Number(id);im.loading='lazy';im.alt='Inventory photo';return im
}
function draw(){
 const q=el('search').value.trim().toLowerCase(),names=new Map(inventory.map(i=>[i.id,i.name]));
 const found=inventory.filter(i=>[i.name,i.id,i.category,i.brand,i.model,i.location,names.get(i.location)].join(' ').toLowerCase().includes(q));
 el('summary').textContent=device+'  ·  '+found.length+' items';
 el('list').replaceChildren();el('more').hidden=found.length<=limit;
 for(const i of found.slice(0,limit)){
  const b=document.createElement('button'),t=document.createElement('span'),s=document.createElement('small'),icon=document.createElement('span');
  icon.className='thumb';icon.textContent=i.id.split('-')[0];b.className='item';t.textContent=i.name;s.textContent=i.id+' · '+(names.get(i.location)||i.category);t.append(s);
  b.append(i.photo?image(i.photo):icon,t);b.onclick=run(()=>edit(i.id));el('list').append(b)
 }
}
async function edit(id){
 const d=id?await api('item/'+encodeURIComponent(id)):{item:{category:'Household item'},photos:[]};
 item=d.item;requestId=crypto.randomUUID();el('editor').reset();
 el('title').textContent=id||'New item';
 el('category').replaceChildren(...categories.map(c=>new Option(c,c)));el('category').disabled=!!id;
 el('location').replaceChildren(new Option('Unassigned',''),...inventory.filter(i=>i.id!==id&&['Location','Storage tote'].includes(i.category)).map(i=>new Option(i.name,i.id)));
 for(const k of fields)el(k).value=item[k]||'';
 el('gallery').replaceChildren(...d.photos.map(p=>image(p.id)));page('editor')
}
async function picture(f){
 const img=await createImageBitmap(f),c=document.createElement('canvas'),scale=Math.min(1,1800/Math.max(img.width,img.height));
 c.width=img.width*scale;c.height=img.height*scale;c.getContext('2d').drawImage(img,0,0,c.width,c.height);img.close();
 return c.toDataURL('image/jpeg',.88).split(',')[1]
}
el('join').onsubmit=run(async()=>{await api('join',{code:el('code').value});el('code').value='';await home()});
el('logout').onclick=run(async()=>{await api('logout',{});location.reload()});
el('search').oninput=()=>{limit=40;draw()};el('more').onclick=()=>{limit+=40;draw()};
el('add').onclick=run(()=>edit());el('cancel').onclick=run(home);
el('scan').onclick=()=>el('qr').click();
el('qr').onchange=run(async()=>{
 const f=el('qr').files[0];if(!f)return;el('qr').value='';
 const {code}=await api('qr',{image:await picture(f)});
 const match=inventory.find(i=>i.id===code||i.qr===code);
 if(match)await edit(match.id);else say('No matching inventory label')
});
el('editor').onsubmit=run(async()=>{
 el('save').disabled=true;
 try{
 const d=Object.fromEntries(fields.map(k=>[k,el(k).value]));const f=el('photo').files[0];
 const r=await api('save',{...d,id:item.id,revision:item.revision,request:requestId,photos:f?[await picture(f)]:[]});
 el('search').value='';await home();say('Saved '+r.id)
 }finally{el('save').disabled=false}
});
setInterval(()=>{if(!document.hidden&&!el('home').hidden)refresh().catch(e=>say(e.message))},20000);
if('serviceWorker' in navigator)navigator.serviceWorker.register('/sw.js');
home().catch(e=>say(e.message));
