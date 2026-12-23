'use strict';
const form=document.getElementById('join'),code=document.getElementById('code'),pair=document.getElementById('pair'),notice=document.getElementById('notice');
form.addEventListener('submit',async event=>{
 event.preventDefault();
 if(pair.disabled)return;
 pair.disabled=true;notice.textContent='Connecting…';
 try{
  const r=await fetch('/join',{method:'POST',headers:{'Content-Type':'application/json','X-Family':'1'},body:JSON.stringify({code:code.value.trim()})});
  const d=await r.json();
  if(!r.ok)throw Error(d.error||'Unable to sign in.');
  code.value='';location.replace('/');
 }catch(e){notice.textContent=e.message||'Unable to connect. Try again.';pair.disabled=false;code.focus()}
});
if('serviceWorker' in navigator)navigator.serviceWorker.register('/sw.js').catch(()=>{});
