'use strict';
const byId = id => document.getElementById(id);
const money = x => '€' + Number(x).toFixed(3);
let mode = 'paper', state, notice = '', requestNumber = 0;
const signed = x => (Number(x)>0 ? '+' : '') + money(x);
function element(tag, value) {
  const node=document.createElement(tag); node.textContent=value; return node;
}
function rows(id, values, placeholder, columns) {
  const body=byId(id); body.replaceChildren();
  if (!values.length) {
    const row=body.insertRow(), cell=row.insertCell(); cell.colSpan=columns; cell.textContent=placeholder; return;
  }
  for(const a of values) {
    const row=body.insertRow(); for(const v of a) row.insertCell().textContent=v;
  }
}
function draw(days) {
  const c=byId('chart'), rect=c.getBoundingClientRect(), d=window.devicePixelRatio || 1;
  c.width=rect.width*d; c.height=rect.height*d;
  const g=c.getContext('2d'); g.scale(d,d);
  const w=rect.width,h=rect.height, vals=Object.entries(days).slice(-20);
  g.font='12px system-ui'; g.fillStyle='#53695f';
  if(!vals.length){g.fillText('Daily P&L will appear after the first observed session.',8,h/2);return;}
  const max=Math.max(.001,...vals.map(([,r])=>Math.abs(Number(r.net))));
  const zero=h/2-5, left=48, span=(w-left)/vals.length;
  for(const sign of [-1,0,1]){
    const y=zero-sign*(h/2-28); g.strokeStyle='#e2e8de';g.beginPath();g.moveTo(left,y);g.lineTo(w,y);g.stroke();
    g.fillText((sign*max).toFixed(3),2,y+4);
  }
  vals.forEach(([date,r],i)=>{
    const x=left+(i+.5)*span,v=Number(r.net),height=v/max*(h/2-28),width=Math.min(span*.58,36);
    g.fillStyle=v<0?'#ab6049':'#3e7959';g.fillRect(x-width/2,Math.min(zero,zero-height),width,Math.max(1,Math.abs(height)));
    if(vals.length<=7 || i%4===0){g.fillStyle='#53695f';g.fillText(date.slice(5),x-15,h-3);}
  });
}
function render(s) {
  state=s;const sample=s.mode==='example', dayList=Object.entries(s.days).reverse(), now=Date.now()/1000;
  byId('paper').setAttribute('aria-pressed',String(!sample));byId('example').setAttribute('aria-pressed',String(sample));
  byId('title').textContent=sample?'Example week':'Paper desk';
  const stale=!sample && s.ts && now-s.ts>2 && s.status==='Receiving IEX quotes';
  byId('source').textContent=stale?'Quote stale · entries waiting':s.status;
  byId('message').textContent=notice || (sample?'Synthetic prices and simulated fills. This example tests behaviour and has no forecasting value.':'');
  byId('net').textContent=signed(s.net);byId('deposits').textContent=money(s.deposits);
  byId('worst').textContent=s.completed?signed(s.worst):'—';
  byId('win').textContent=s.completed?Math.round(s.wins/s.completed*100)+'%':'—';
  byId('sample').textContent=s.wins+' wins / '+s.completed+' complete · '+s.flat+' flat · 90% target';
  const complete=r=>r.observed_close && r.first_elapsed<=120 && !r.gap && r.close_ts<=now;
  rows('days',dayList.slice(0,20).map(([k,r])=>[k,money(r.spent),signed(r.net),complete(r)?'Complete':'Partial / open']),
    'Waiting for first session',4);
  const details=byId('details');details.replaceChildren();
  const values=[['Bid / ask (USD)',s.bid?'$'+Number(s.bid).toFixed(2)+' / $'+Number(s.ask).toFixed(2):'—'],
    ['Free paper cash',money(s.cash)],['Peak-to-trough loss',money(s.drawdown)],['Shares held',Number(s.qty).toFixed(3)],['Entries',s.armed?'Enabled':'Paused'],
    ['Working order',s.pending?s.pending.side:'None'],['Last quote',s.ts?new Date(s.ts*1000).toLocaleTimeString():'—']];
  for(const [k,v] of values){const row=document.createElement('div');row.append(element('dt',k),element('dd',v));details.append(row);}
  byId('actions').hidden=sample;byId('actions').style.display=sample?'none':'';
  byId('arm').textContent=s.armed?'Pause entries':'Enable entries';
  byId('arm').dataset.action=s.armed?'pause':'start';
  document.querySelector('[data-action="buy"]').disabled=!s.armed || !!s.pending || Number(s.qty)>0 || !s.ts || now-s.ts>2;
  document.querySelector('[data-action="sell"]').disabled=Number(s.qty)<=0;
  byId('decision').textContent=s.note;byId('export').hidden=sample;
  const weeks=byId('weeks');weeks.replaceChildren();
  Object.entries(s.weeks).reverse().forEach(([k,v])=>{const row=element('div','');row.className='week';row.append(element('span',k+' · observed sessions'),element('strong',signed(v)));weeks.append(row);});
  if(!weeks.children.length)weeks.textContent='Weekly totals appear after the first session.';
  rows('orders',s.orders.map(o=>[o.day,o.side,o.qty,o.status,o.eur?money(o.eur):'—',o.detail||o.reason]),'No orders recorded',6);
  draw(s.days);
}
async function refresh(){
  const req=++requestNumber;
  try {
    const response=await fetch(mode==='paper'?'/api/state':'/api/example');
    if(!response.ok)throw Error('Dashboard is unavailable.');
    const data=await response.json();if(req===requestNumber)render(data);
  }catch(error){if(req===requestNumber)byId('message').textContent=error.message;}
}
for(const name of ['paper','example'])byId(name).onclick=()=>{mode=name;notice='';refresh();};
byId('actions').onclick=async e=>{
  if(!e.target.dataset.action || mode!=='paper' || !state)return;
  try {
    const r=await fetch('/api/control',{method:'POST',headers:{'Content-Type':'application/json','X-Pilot-Token':state.token},
      body:JSON.stringify({action:e.target.dataset.action})}), result=await r.json();
    notice=r.ok?'Control applied.':result.error||'Control rejected.';
  }catch{notice='Control could not be confirmed.';}
  refresh();
};
window.addEventListener('resize',()=>{if(state)draw(state.days);});
refresh();setInterval(()=>{if(mode==='paper')refresh();},2000);
