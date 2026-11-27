'use strict';

/* ══ State ═════════════════════════════════════════════════════════ */
const S = {
  token:null, view:'overview',
  developers:[], activity:[], sparklines:{},
  status:{online_devs:[],total_devs:0,total_artifacts:0,artifacts_today:0},
  liveProbes:{},   // devId → ProbeResponse
  prevArtifactIds: new Set(),  // for new-artifact toast detection
};
const WT = {
  envelopes: [],         // ring in-page: last 500
  es: null,              // EventSource
  paused: false,
  filter: new Set(['all']),  // intent filter
  openId: null,
  stats: {total:0, denied:0, offers:0, pushes:0},
  pulseEl: null,
};
const WT_CAP = 500;
const WT_INTENT_LABEL = {
  intent_discovery: 'discover',
  context_negotiation: 'negotiate',
  policy_challenge: 'policy',
  policy_counter_offer: 'offer',
  synthesis_ack: 'synth',
  probe_request: 'probe→',
  probe_response: 'probe←',
  artifact_push: 'push',
  redaction_report: 'redact',
  session_open: 'open',
  session_close: 'close',
};
let CUR_TL = [];          // current timeline items (index → item)
const STORE = new Map();  // approval_id → full item with payload
let RING_TIMER = null;

/* ══ Utilities ═════════════════════════════════════════════════════ */
function h(s){return String(s??'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;')}
function ini(n){if(!n)return'?';const p=n.trim().split(/\s+/);return p.length>=2?(p[0][0]+p[p.length-1][0]).toUpperCase():n.slice(0,2).toUpperCase()}
function ago(iso){
  if(!iso)return'Never';
  const s=Math.floor((Date.now()-new Date(iso.endsWith('Z')?iso:iso+'Z'))/1000);
  if(s<60)return'Just now';if(s<3600)return Math.floor(s/60)+'m ago';
  if(s<86400)return Math.floor(s/3600)+'h ago';return Math.floor(s/86400)+'d ago';
}
function fmt(iso){
  if(!iso)return'–';
  return new Date(iso.endsWith('Z')?iso:iso+'Z')
    .toLocaleString(undefined,{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'});
}
function fmtDate(iso){
  if(!iso)return'–';
  return new Date(iso.endsWith('Z')?iso:iso+'Z')
    .toLocaleDateString(undefined,{month:'short',day:'numeric'});
}

/* ══ Channel config ════════════════════════════════════════════════ */
const CH={
  commit_report: {label:'Commit', cls:'b-commit', color:'var(--em)',  acls:'ch-commit'},
  weekly_digest: {label:'Digest', cls:'b-digest', color:'var(--p2)',  acls:'ch-digest'},
  standup:       {label:'Standup',cls:'b-standup',color:'var(--am)',  acls:'ch-standup'},
  pr_draft:      {label:'PR',     cls:'b-pr',     color:'var(--vi)',  acls:'ch-pr'},
  live_probe:    {label:'Probe',  cls:'b-probe',  color:'var(--te)',  acls:'ch-probe'},
  github_event:  {label:'GitHub', cls:'b-github', color:'var(--te)',  acls:'ch-github'},
};
function chCfg(ch){return CH[(ch||'').toLowerCase()]||{label:(ch||'').toUpperCase(),cls:'b-default',color:'var(--tx2)',acls:''}}
function badge(ch){const c=chCfg(ch);return`<span class="badge ${c.cls}">${c.label}</span>`}
function chLabel(ch){return chCfg(ch).label}
function chColor(ch){return chCfg(ch).color}

/* ══ SVG Charts ════════════════════════════════════════════════════ */
function sparklineSVG(counts, color, w=120, h=28){
  const max=Math.max(...counts,1);
  const barW=Math.floor((w-(counts.length-1)*2)/counts.length);
  const bars=counts.map((v,i)=>{
    if(v===0)return`<rect x="${i*(barW+2)}" y="${h}" width="${barW}" height="0" rx="2" fill="${color}" opacity="0.15"/>`;
    const bh=Math.max(3,Math.round((v/max)*(h-4)));
    const y=h-bh;
    const op=(0.3+(v/max)*0.7).toFixed(2);
    return`<rect x="${i*(barW+2)}" y="${y}" width="${barW}" height="${bh}" rx="2" fill="${color}" opacity="${op}"/>`;
  }).join('');
  return`<svg viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" xmlns="http://www.w3.org/2000/svg" style="display:block;overflow:visible">${bars}</svg>`;
}

function activityChartSVG(counts){
  // Full-width responsive chart for the developer detail page
  const max=Math.max(...counts,1);
  const h=48;const padT=4;const padB=16;const innerH=h-padT-padB;
  const days=counts.length;
  const total=counts.reduce((a,b)=>a+b,0);
  const bars=counts.map((v,i)=>{
    const x=(i/(days-1||1)*90).toFixed(1)+'%';
    const barH=v===0?2:Math.max(4,Math.round((v/max)*innerH));
    const y=padT+(innerH-barH);
    const op=v===0?'0.12':(0.3+(v/max)*0.7).toFixed(2);
    const col=v===0?'var(--bd2)':'var(--p2)';
    return`<rect x="${x}" y="${y}" width="2.5%" height="${barH}" rx="2" fill="${col}" opacity="${op}"/>`;
  }).join('');
  const labels=counts.map((v,i)=>{
    if(i===0||i===Math.floor(days/2)||i===days-1){
      const x=(i/(days-1||1)*100).toFixed(1)+'%';
      return`<text x="${x}" y="${h}" text-anchor="middle" fill="var(--tx3)" font-size="9" font-family="Geist,system-ui">${fmtDate(relDay(i-(days-1)))}</text>`;
    }
    return'';
  }).join('');
  return{svg:`<svg viewBox="0 0 400 ${h}" width="100%" height="${h}" xmlns="http://www.w3.org/2000/svg" class="act-chart-svg" preserveAspectRatio="none">${bars}${labels}</svg>`,total};
}

function relDay(offset){
  const d=new Date();d.setDate(d.getDate()+offset);
  return d.toISOString().slice(0,10);
}

/* ══ API ════════════════════════════════════════════════════════════ */
async function api(method,path,body){
  try{
    const r=await fetch('/ui/api'+path,{
      method,
      headers:{'Authorization':'Bearer '+S.token,'Content-Type':'application/json'},
      body:body!=null?JSON.stringify(body):undefined,
    });
    if(r.status===401){logout();return null}
    if(!r.ok){console.error('API',path,r.status);return null}
    return await r.json();
  }catch(e){console.error('API',path,e);return null}
}

/* ══ Auth ═══════════════════════════════════════════════════════════ */
async function doLogin(){
  const tok=document.getElementById('tok-in').value.trim();
  if(!tok){lgErr('Please enter your manager token');return}
  S.token=tok;
  const ok=await api('GET','/status');
  if(!ok){S.token=null;lgErr('Invalid token — check and try again');return}
  sessionStorage.setItem('vt',tok);
  launchApp();
}
function lgErr(msg){
  const el=document.getElementById('lg-err');el.textContent=msg;
  el.animate([{opacity:0,transform:'translateY(-4px)'},{opacity:1,transform:'none'}],{duration:200,fill:'forwards'});
  setTimeout(()=>el.textContent='',3500);
}
function logout(){
  S.token=null;sessionStorage.removeItem('vt');
  document.getElementById('app').hidden=true;
  document.getElementById('login').hidden=false;
  document.getElementById('tok-in').value='';
  hideAgentFab();
}

/* ══ Init ═══════════════════════════════════════════════════════════ */
async function init(){
  document.getElementById('tok-in').addEventListener('keydown',e=>{if(e.key==='Enter')doLogin()});
  document.addEventListener('keydown',e=>{
    const agentOpen=document.getElementById('ag-float')?.classList.contains('open');
    if(e.key==='Escape'){closeModal();closeQuery()}
    if(e.key==='/'&&!agentOpen&&document.activeElement.tagName!=='TEXTAREA'&&document.activeElement.tagName!=='INPUT'){e.preventDefault();openQuery()}
    if(e.key==='r'&&!agentOpen&&document.activeElement.tagName!=='TEXTAREA'&&document.activeElement.tagName!=='INPUT')manualRefresh();
  });
  const saved=sessionStorage.getItem('vt');
  if(saved){
    S.token=saved;
    const ok=await api('GET','/status');
    if(ok){launchApp();return}
    S.token=null;
  }
  document.getElementById('login').hidden=false;
}

async function launchApp(){
  document.getElementById('login').hidden=true;
  document.getElementById('app').hidden=false;
  tickClock();setInterval(tickClock,15000);
  await loadAll();
  probeOnlineDevelopers();   // fire-and-forget, updates Working Now
  nav('overview');
  startRing();
  setInterval(autoRefresh,30000);
  wtConnect();  // open wiretap SSE eagerly so the sidebar pulse goes live
  inLoad().catch(()=>{});  // populate initiatives in the background for Swarm tinting
  showAgentFab();
}

function tickClock(){
  document.getElementById('t-clock').textContent=
    new Date().toLocaleTimeString(undefined,{hour:'2-digit',minute:'2-digit'});
}

/* ══ Refresh ring ═══════════════════════════════════════════════════ */
const RING_CIRCUMFERENCE=75.4; // 2π×12
function startRing(){
  clearTimeout(RING_TIMER);
  const prog=document.getElementById('ring-prog');
  if(!prog)return;
  prog.style.transition='none';
  prog.style.strokeDashoffset=RING_CIRCUMFERENCE;
  requestAnimationFrame(()=>{
    requestAnimationFrame(()=>{
      prog.style.transition=`stroke-dashoffset 30s linear`;
      prog.style.strokeDashoffset='0';
    });
  });
}
async function autoRefresh(){
  await loadAll();
  probeOnlineDevelopers();
  if(S.view==='overview')renderOverview();
  else if(S.view==='swarm')swRenderStage();
  startRing();
}
async function manualRefresh(){
  startRing();
  await loadAll();
  probeOnlineDevelopers();
  if(S.view==='overview')renderOverview();
  else if(S.view==='swarm')swRenderStage();
  else if(S.view!=='overview')loadDev(S.view);
  toast('Dashboard refreshed','success');
}

/* ══ Data loading ═══════════════════════════════════════════════════ */
async function loadAll(){
  const prevTotal=S.status.total_artifacts;
  const [st,devs,act,sparks]=await Promise.all([
    api('GET','/status'),
    api('GET','/developers'),
    api('GET','/activity?limit=50'),
    api('GET','/sparklines?days=14'),
  ]);
  if(st)   S.status=st;
  if(devs) S.developers=devs;
  if(act){
    // Detect new artifacts
    const newIds=new Set((act||[]).map(i=>i.approval_id));
    if(S.prevArtifactIds.size>0){
      const fresh=(act||[]).filter(i=>!S.prevArtifactIds.has(i.approval_id));
      if(fresh.length>0){
        toast(`${fresh.length} new artifact${fresh.length>1?'s':''} received from ${fresh.map(f=>f.developer_name).join(', ')}`, 'info');
      }
    }
    S.prevArtifactIds=newIds;
    S.activity=act;
  }
  if(sparks)S.sparklines=sparks;
  updateLiveBadge();
  renderSidebar();
  fillDevSel();
  reposLoad().catch(()=>{});
}

async function probeOnlineDevelopers(){
  const online=S.status.online_devs||[];
  if(!online.length)return;
  // Show skeleton cards in "Working Now" section if on overview
  if(S.view==='overview'){
    const wnWrap=document.getElementById('wn-cards');
    if(wnWrap&&!wnWrap.dataset.loaded){
      wnWrap.innerHTML=online.map(()=>`
        <div class="wn-skeleton">
          <div class="sk-line med"></div><div class="sk-line short"></div>
          <div class="sk-line"></div><div class="sk-line med"></div>
        </div>`).join('');
    }
  }
  const probes=online.map(devId=>
    api('POST',`/probe/${encodeURIComponent(devId)}`,{}).then(r=>{
      if(r){S.liveProbes[devId]=r;updateWorkingNow(devId,r)}
    })
  );
  await Promise.all(probes);
}

function updateLiveBadge(){
  const n=(S.status.online_devs||[]).length;
  const el=document.getElementById('live-badge');
  if(n>0){el.hidden=false;document.getElementById('live-txt').textContent=n+' online'}
  else el.hidden=true;
}

/* ══ Navigation (View Transitions) ══════════════════════════════════ */
function nav(view){
  if(view==='agent'){openAgentFloat();return;}
  S.view=view;
  document.querySelectorAll('.sb-item,.sb-action').forEach(e=>e.classList.remove('active'));
  if(view==='overview')document.getElementById('nav-ov')?.classList.add('active');
  else if(view==='insights')document.getElementById('nav-insights')?.classList.add('active');
  else if(view==='activity')document.getElementById('nav-activity')?.classList.add('active');
  else if(view==='perf')document.getElementById('nav-perf')?.classList.add('active');
  else if(view==='wiretap')document.getElementById('nav-wiretap')?.classList.add('active');
  else document.querySelector(`[data-did="${view}"]`)?.classList.add('active');

  const go=()=>{
    if(view==='overview')renderOverview();
    else if(view==='insights')renderInsights();
    else if(view==='activity')renderActivity();
    else if(view==='perf')renderPerf();
    else if(view==='wiretap')renderWiretap();
    else loadDev(view);
  };
  if(document.startViewTransition)document.startViewTransition(go);
  else go();
}

/* ══ Sidebar ════════════════════════════════════════════════════════ */
function renderSidebar(){
  const online=new Set(S.status.online_devs||[]);
  document.getElementById('sb-devs').innerHTML=S.developers.map(d=>`
    <div class="sb-item" data-did="${h(d.developer_id)}" onclick="nav('${h(d.developer_id)}')">
      <div class="sb-av ${online.has(d.developer_id)?'on':''}">${h(ini(d.name))}</div>
      <span class="sb-name">${h(d.name)}</span>
      <span class="sb-n">${d.artifact_count}</span>
    </div>`).join('');
}
function fillDevSel(){
  document.getElementById('qp-dev').innerHTML=
    '<option value="">All developers</option>'+
    S.developers.map(d=>`<option value="${h(d.developer_id)}">${h(d.name)}</option>`).join('');
}

/* ══ Overview ════════════════════════════════════════════════════════ */
function renderOverview(){
  const online=new Set(S.status.online_devs||[]);
  const st=S.status;

  /* Stat cards */
  const yesterday=new Date();yesterday.setDate(yesterday.getDate()-1);
  const statsHtml=`<div class="stat-row">
    ${statCard('Developers',st.total_devs,'','flat','')}
    ${statCard('Total Artifacts',st.total_artifacts,'','flat','')}
    ${statCard('Today',st.artifacts_today,'','flat','')}
    ${statCard('Online Now',`${(st.online_devs||[]).length}<sub> / ${st.total_devs}</sub>`,
      (st.online_devs||[]).length>0?'green':'','flat','')}
  </div>`;

  /* Working Now */
  const onlineDevs=S.developers.filter(d=>online.has(d.developer_id));
  // Only show the section when there's at least one dev to render AND at
  // least one dev has opted in to live_probe. If no one is online we don't
  // render anything here — the Team section below already explains who is
  // paired and the live-badge in the toolbar handles the "0 online" state.
  const wnHtml=onlineDevs.length?`
    <div class="wn-section">
      <div class="wn-hdr">
        <div class="wn-title">Working Now</div>
        <div class="wn-live">Live</div>
      </div>
      <div class="wn-grid" id="wn-cards">
        ${onlineDevs.map(d=>{
          const probe=S.liveProbes[d.developer_id];
          return probe?wnCard(d,probe):wnSkeleton(d);
        }).join('')}
      </div>
    </div>`:(S.developers.length?`
    <div class="wn-section" style="opacity:0.7">
      <div class="wn-hdr">
        <div class="wn-title">Working Now</div>
        <div class="wn-live" style="background:transparent;color:var(--tx3);border:1px solid var(--bd)">Idle</div>
      </div>
      <div style="padding:14px 4px;color:var(--tx3);font-size:12.5px;line-height:1.5">
        None of your developers have a live session open right now.
        This section fills in as soon as a paired developer opens their editor with Vantage running.
      </div>
    </div>`:'');

  /* Dev grid */
  const devGridHtml=S.developers.length?`
    <div class="sec-hdr mb16" style="display:flex;align-items:center;justify-content:space-between">
      <span>Team</span>
      <span style="display:flex;align-items:center;gap:12px">
        <span class="muted">${S.developers.length} developer${S.developers.length===1?'':'s'}</span>
        <button type="button" onclick="openAddDev()" style="background:var(--pbg);color:var(--p2);border:1px solid var(--pbd);border-radius:8px;padding:6px 12px;font-size:12px;font-weight:600;cursor:pointer">+ Add developer</button>
      </span>
    </div>
    <div class="dev-grid">${S.developers.map(d=>devCard(d,online.has(d.developer_id))).join('')}</div>`:`
    <div class="empty">
      <div class="empty-ico">👥</div>
      <div class="empty-ttl">No developers yet</div>
      <div class="empty-txt">Ask each developer to run <code>vantage-ghost pair &lt;your-dashboard-url&gt;</code> and paste the code they give you.</div>
      <div style="margin-top:14px"><button type="button" onclick="openAddDev()" style="background:var(--p);color:var(--bg);border:none;border-radius:8px;padding:10px 20px;font-size:13px;font-weight:600;cursor:pointer">+ Add first developer</button></div>
    </div>`;

  /* Activity feed */
  const actHtml=S.activity.length?`
    <div class="sec-hdr">
      <span>Recent Activity</span>
      <span class="muted">${S.activity.length} items</span>
    </div>
    <div class="act-list" id="act-list">
      ${S.activity.slice(0,30).map(it=>`
        <div class="act-item ${chCfg(it.channel).acls}" onclick="openFromAct('${h(it.developer_id)}','${h(it.approval_id)}')">
          <div class="act-av">${h(ini(it.developer_name))}</div>
          ${badge(it.channel)}
          <div class="act-name">${h(it.developer_name)}</div>
          <div class="act-sum">${h(it.summary||'—')}</div>
          <div class="act-time">${ago(it.received_at)}</div>
        </div>`).join('')}
    </div>`:(S.developers.length?`
    <div class="sec-hdr"><span>Recent Activity</span></div>
    <div class="empty" style="padding:28px 16px">
      <div class="empty-ico">📭</div>
      <div class="empty-ttl">No activity yet</div>
      <div class="empty-txt">
        Commits, standups, and PR drafts your developers approve will stream in here.
        Nothing shows up until each developer clicks “Approve” on their side — Vantage never pulls raw session content.
      </div>
    </div>`:'');

  const el=document.getElementById('content');
  el.innerHTML=`
    <div class="ph"><div class="ph-title">Team Overview</div><div class="ph-sub">Live view of your engineering team</div></div>
    ${statsHtml}${wnHtml}${devGridHtml}${actHtml}`;
  document.getElementById('init-load').hidden=true;

  /* Animate stat numbers */
  el.querySelectorAll('.sc-val').forEach(sv=>animNum(sv));
  /* Stagger activity rows */
  staggerIn(el.querySelectorAll('.act-item'));
}

function statCard(lbl,val,extra,trend,trendTxt){
  const trendHtml=trendTxt?`<div class="sc-trend ${trend}">
    ${trend==='up'?'↑':trend==='dn'?'↓':''}${trendTxt}
  </div>`:'';
  return`<div class="stat-card"><div class="sc-lbl">${lbl}</div><div class="sc-val${extra?' '+extra:''}" data-target="${typeof val==='number'?val:''}">${val}</div>${trendHtml}</div>`;
}

function wnSkeleton(d){
  return`<div class="wn-skeleton" id="wn-${h(d.developer_id)}">
    <div class="sk-line med"></div><div class="sk-line short"></div>
    <div class="sk-line"></div><div class="sk-line med"></div>
  </div>`;
}

function wnCard(dev,probe){
  const sn=probe.snapshot;
  const decision=(probe.policy_decision||'').toLowerCase();
  const allowed=decision.includes('allow');
  const snap=allowed&&sn?sn:null;
  const as=snap?.activity_signals;
  const turns=snap?.last_turns||[];
  const lastTurn=turns[turns.length-1];
  const cwd=snap?.cwd||'';
  const cwdShort=cwd?cwd.split(/[\\/]/).slice(-2).join('/'):'';
  const agentKind=snap?.agent_kind||'';
  const excerpt=lastTurn?.content_excerpt||probe.fallback_summary||'';

  // Prefer activity signals rows over raw turn data
  const actRow=as?.primary_activity&&as.primary_activity!=='unknown'
    ?`<div class="wn-row"><span class="wn-row-lbl">Activity</span><span class="wn-row-val plain"><span class="act-badge act-${as.primary_activity}" style="font-size:10px;padding:1px 6px">${h(as.primary_activity)}</span>${as.inferred_branch?` <code style="font-family:var(--mono);font-size:11px;color:var(--te)">${h(as.inferred_branch)}</code>`:''}</span></div>`
    :'';
  const filesRow=as?.files_recently_touched?.length
    ?`<div class="wn-row"><span class="wn-row-lbl">Files</span><span class="wn-row-val plain" style="font-family:var(--mono);font-size:11.5px;color:var(--tx2)">${h(as.files_recently_touched.slice(0,3).join(', '))}</span></div>`
    :(cwdShort?`<div class="wn-row"><span class="wn-row-lbl">Dir</span><span class="wn-row-val">${h(cwdShort)}</span></div>`:'');
  const intentRow=as?.last_user_intent
    ?`<div class="wn-row"><span class="wn-row-lbl">Intent</span><span class="wn-row-val plain" style="color:var(--tx3);font-style:italic">"${h(as.last_user_intent.slice(0,80))}${as.last_user_intent.length>80?'…':''}"</span></div>`
    :(excerpt?`<div class="wn-row"><span class="wn-row-lbl">Last</span><span class="wn-row-val plain" style="color:var(--tx2)">${h(excerpt.slice(0,80))}${excerpt.length>80?'…':''}</span></div>`:'');

  return`<div class="wn-card" id="wn-${h(dev.developer_id)}">
    <div class="wn-top">
      <div class="wn-av">${h(ini(dev.name))}</div>
      <div><div class="wn-name">${h(dev.name)}</div><div class="wn-status">● Active session</div></div>
    </div>
    <div class="wn-rows">
      ${agentKind?`<div class="wn-row"><span class="wn-row-lbl">Agent</span><span class="wn-row-val plain">${h(agentKind)}</span></div>`:''}
      ${actRow}
      ${filesRow}
      ${intentRow}
    </div>
    <div class="wn-footer">
      <button class="wn-prob-btn" onclick="openProbeModal('${h(dev.developer_id)}');event.stopPropagation()">
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><polygon points="13,2 3,14 12,14 11,22 21,10 12,10"/></svg>
        View Full Session
      </button>
    </div>
  </div>`;
}

function updateWorkingNow(devId,probe){
  const el=document.getElementById('wn-'+devId);
  if(!el)return;
  const dev=S.developers.find(d=>d.developer_id===devId);
  if(!dev)return;
  el.outerHTML=wnCard(dev,probe);
}

/* ══ Dev card ════════════════════════════════════════════════════════ */
function devCard(d,isOn){
  const spark=S.sparklines[d.developer_id]||new Array(14).fill(0);
  const sparkSvg=sparklineSVG(spark,isOn?'var(--em)':'var(--p2)',120,24);
  const total=d.artifact_count||1;
  const counts=d.channel_counts||{};
  const distRows=Object.entries(counts).sort((a,b)=>b[1]-a[1]).slice(0,3).map(([ch,cnt])=>{
    const pct=Math.round((cnt/total)*100);
    const cfg=chCfg(ch);
    return`<div class="ch-dist-row">
      <span class="badge ${cfg.cls}" style="font-size:10px;padding:1px 6px">${cfg.label}</span>
      <div class="ch-dist-bar-wrap"><div class="ch-dist-bar" style="width:${pct}%;background:${cfg.color}"></div></div>
      <span class="ch-dist-pct">${pct}%</span>
    </div>`;
  }).join('');
  const last=d.last_received_at?ago(d.last_received_at):'No activity';

  return`<div class="dev-card" onclick="nav('${h(d.developer_id)}')">
    <div class="dc-top">
      <div class="dc-av ${isOn?'on':''}">${h(ini(d.name))}</div>
      <div>
        <div class="dc-name">${h(d.name)}</div>
        <div class="dc-status ${isOn?'on':''}">${isOn?'● Online now':'○ '+last}</div>
      </div>
    </div>
    <div class="dc-spark">
      <div class="dc-spark-lbl">Activity · last 14 days</div>
      ${sparkSvg}
    </div>
    ${distRows?`<div class="ch-dist">${distRows}</div>`:''}
    <div class="dc-actions" onclick="event.stopPropagation()">
      <button class="btn-sm" onclick="nav('${h(d.developer_id)}')">Timeline</button>
      ${isOn
        ?`<button class="btn-sm teal" onclick="openProbeModal('${h(d.developer_id)}')">⚡ Probe</button>`
        :`<button class="btn-sm" disabled>Offline</button>`}
      <button class="btn-sm" title="Remove this developer" onclick="removeDev('${h(d.developer_id)}','${h(d.name)}')" style="margin-left:auto;color:var(--re);border-color:var(--rebd)">Remove</button>
    </div>
  </div>`;
}

/* ══ Developer detail ════════════════════════════════════════════════ */
async function loadDev(devId){
  const online=new Set(S.status.online_devs||[]);
  const el=document.getElementById('content');
  el.innerHTML=`
    <div class="back-btn" onclick="nav('overview')">
      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><polyline points="15,18 9,12 15,6"/></svg>
      Overview
    </div>
    <div id="dev-inner"><div class="loading"><div class="spinner"></div> Loading…</div></div>`;

  const data=await api('GET',`/timeline/${encodeURIComponent(devId)}?limit=60`);
  if(!data){
    document.getElementById('dev-inner').innerHTML='<div class="empty"><div class="empty-ttl">Could not load data</div></div>';
    return;
  }

  CUR_TL=data.items||[];
  CUR_TL.forEach(it=>STORE.set(it.approval_id,it));

  const isOn=data.is_online||online.has(devId);
  const name=data.developer_name||devId;

  /* Activity chart */
  const spark=S.sparklines[devId]||new Array(14).fill(0);
  const{svg:chartSvg,total:chartTotal}=activityChartSVG(spark);
  const chartDays=spark.filter(v=>v>0).length;

  /* Channel distribution */
  const devObj=S.developers.find(d=>d.developer_id===devId);
  const counts=devObj?.channel_counts||{};
  const countTotal=Object.values(counts).reduce((a,b)=>a+b,0)||1;
  const chDistRows=Object.entries(counts).sort((a,b)=>b[1]-a[1]).map(([ch,cnt])=>{
    const pct=Math.round((cnt/countTotal)*100);
    const cfg=chCfg(ch);
    return`<div class="ch-dist-full-row">
      <span class="badge ${cfg.cls}" style="min-width:70px;justify-content:center">${cfg.label}</span>
      <div class="ch-dist-full-bar-wrap"><div class="ch-dist-full-bar" style="width:${pct}%;background:${cfg.color}"></div></div>
      <span class="ch-dist-full-pct">${pct}%</span>
      <span class="ch-dist-full-count">${cnt}</span>
    </div>`;
  }).join('');

  /* Channel tabs */
  const channels=['all',...new Set(CUR_TL.map(i=>i.channel.toLowerCase()))];
  const tabsHtml=channels.map(ch=>
    `<div class="ch-tab${ch==='all'?' active':''}" data-ch="${h(ch)}" onclick="switchTab('${h(ch)}',this)">
       ${ch==='all'?`All (${CUR_TL.length})`:chLabel(ch)}
     </div>`).join('');

  const probeResult=S.liveProbes[devId];
  const currentActivity=probeResult?.snapshot?.cwd?
    `<span style="font-size:12px;color:var(--em);font-family:var(--mono)"> · ${h(probeResult.snapshot.cwd.split(/[\\/]/).slice(-2).join('/'))}</span>`:'';

  document.getElementById('dev-inner').innerHTML=`
    <div class="dev-hdr">
      <div class="dev-av-xl ${isOn?'on':''}">${h(ini(name))}</div>
      <div class="dev-hdr-info">
        <div class="dn">${h(name)}</div>
        <div class="dm ${isOn?'on':''}">
          ${isOn?`● Online now${currentActivity}`:`○ Last: ${CUR_TL[0]?.received_at?ago(CUR_TL[0].received_at):'No activity'}`}
        </div>
      </div>
      <div class="dev-hdr-right">
        <button class="probe-btn${isOn?'':' disabled'}" onclick="openProbeModal('${h(devId)}')" ${isOn?'':'disabled'}>
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><polygon points="13,2 3,14 12,14 11,22 21,10 12,10"/></svg>
          ${isOn?'Probe Live Session':'Developer Offline'}
        </button>
      </div>
    </div>

    <div class="act-chart">
      <div class="act-chart-hdr">
        <span>Activity · last 14 days</span>
        <span style="color:var(--tx2)">${chartTotal} artifacts · ${chartDays} active days</span>
      </div>
      ${chartSvg}
    </div>

    ${chDistRows?`<div class="ch-dist-full"><div class="ch-dist-full-hdr">Channel Breakdown</div>${chDistRows}</div>`:''}

    <div class="ch-tabs">${tabsHtml}</div>
    <div id="tl" class="tl-list">${renderTL(CUR_TL)}</div>`;

  staggerIn(document.querySelectorAll('.tl-item'));

  // Animate channel distribution bars (delay for smooth entrance)
  setTimeout(()=>{
    document.querySelectorAll('.ch-dist-full-bar').forEach(b=>{
      const w=b.style.width;b.style.width='0';
      requestAnimationFrame(()=>requestAnimationFrame(()=>b.style.width=w));
    });
  },150);
}

function renderTL(items){
  if(!items.length)return`<div class="empty"><div class="empty-ico">📭</div><div class="empty-ttl">No artifacts yet</div><div class="empty-txt">Artifacts appear here once the developer shares work.</div></div>`;
  return items.map((it,idx)=>`
    <div class="tl-item ${chCfg(it.channel).acls}" onclick="openTLItem(${idx})">
      <div class="tl-hdr">${badge(it.channel)}<div class="tl-type">${h(it.artifact_type)}</div><div class="tl-time">${ago(it.received_at)}</div></div>
      <div class="tl-sum">${h(it.summary||'—')}</div>
    </div>`).join('');
}

function switchTab(ch,tabEl){
  document.querySelectorAll('.ch-tab').forEach(t=>t.classList.remove('active'));
  tabEl.classList.add('active');
  const filtered=ch==='all'?CUR_TL:CUR_TL.filter(i=>i.channel.toLowerCase()===ch);
  document.getElementById('tl').innerHTML=renderTL(filtered);
  staggerIn(document.querySelectorAll('.tl-item'));
}

/* ══ Artifacts ═══════════════════════════════════════════════════════ */
function openTLItem(idx){const it=CUR_TL[idx];if(it)showArtifact(it)}

async function openFromAct(devId,approvalId){
  if(STORE.has(approvalId)){showArtifact(STORE.get(approvalId));return}
  showModal(badge(''),'Loading…','<div class="loading"><div class="spinner"></div> Fetching…</div>');
  const data=await api('GET',`/timeline/${encodeURIComponent(devId)}?limit=100`);
  if(data){
    data.items.forEach(it=>STORE.set(it.approval_id,it));
    const found=STORE.get(approvalId);
    if(found){showArtifact(found);return}
  }
  document.getElementById('m-body').innerHTML='<div class="empty"><div class="empty-ttl">Not found</div></div>';
}

function showArtifact(item){
  const ch=(item.channel||'').toLowerCase();
  showModal(badge(ch),item.artifact_type||chLabel(ch),buildArtifactHtml(ch,item.payload||{},item));
}

/* ══ Artifact HTML builder ══════════════════════════════════════════ */
function codeBlock(code,id){
  return`<div class="a-code-block" id="cb-${id}"><pre style="margin:0;white-space:pre-wrap;word-break:break-all">${h(code)}</pre>
    <button class="copy-btn" onclick="copyBlock('${id}','${h(code.slice(0,200))}',this)">Copy</button>
  </div>`;
}
function copyBlock(id,text,btn){
  navigator.clipboard?.writeText(text).then(()=>{
    btn.textContent='Copied!';btn.classList.add('copied');
    setTimeout(()=>{btn.textContent='Copy';btn.classList.remove('copied')},2000);
  });
}
function sec(lbl,body,cls){return`<div class="a-sec"><div class="a-lbl${cls?' '+cls:''}">${lbl}</div>${body}</div>`}
function blist(arr,itemCls){
  if(!arr?.length)return'';
  return`<ul class="a-list">${arr.map(x=>`<li${itemCls?' class="'+itemCls+'"':''}>${h(x)}</li>`).join('')}</ul>`;
}
function fileTags(files){
  if(!files?.length)return'';
  return`<div class="file-tags">${files.map(f=>`<span class="file-tag">${h(f)}</span>`).join('')}</div>`;
}
function metaRow(item){
  return`<div class="a-meta">
    <div class="a-mi"><div class="a-ml">Received</div><div class="a-mv">${fmt(item.received_at)}</div></div>
    <div class="a-mi"><div class="a-ml">Approved</div><div class="a-mv">${fmt(item.approved_at)}</div></div>
    <div class="a-mi"><div class="a-ml">ID</div><div class="a-mv"><code>${h((item.approval_id||'').slice(0,14))}…</code></div></div>
  </div>`;
}

function buildArtifactHtml(ch,p,meta){
  let body='';
  const uid=Math.random().toString(36).slice(2,8);

  if(ch==='commit_report'){
    body=[
      p.generated_summary&&sec('AI Summary',`<div class="a-text">${h(p.generated_summary)}</div>`),
      p.author_msg&&sec('Commit Message',`<div class="a-text" style="font-size:14px;font-weight:500;color:var(--tx)">${h(p.author_msg)}</div>`),
      p.commit_sha&&sec('SHA',codeBlock(p.commit_sha,uid+'sha')),
      (p.repo||p.branch)&&sec('Branch',`
        <div style="display:flex;gap:10px;flex-wrap:wrap">
          ${p.repo?`<span class="file-tag">${h(p.repo)}</span>`:''}
          ${p.branch?`<span class="file-tag" style="border-color:var(--pbd);color:var(--p2)">${h(p.branch)}</span>`:''}
        </div>`),
      p.diff_stat&&sec('Diff Stat',codeBlock(p.diff_stat,uid+'diff')),
      p.files_touched?.length&&sec(`Files Changed (${p.files_touched.length})`,fileTags(p.files_touched)),
      p.open_questions?.length&&sec('Open Questions',blist(p.open_questions)),
    ].filter(Boolean).join('');
  }else if(ch==='weekly_digest'){
    const period=p.period_start?`${fmtDate(p.period_start)} – ${fmtDate(p.period_end)}`:'';
    body=[
      period&&sec('Period',`<div style="display:inline-flex;align-items:center;background:var(--pbg);border:1px solid var(--pbd);border-radius:6px;padding:4px 12px;font-size:13px;color:var(--p2)">${h(period)}</div>`),
      p.highlights?.length&&sec('Highlights',blist(p.highlights)),
      p.commits?.length&&sec(`Commits (${p.commits.length})`,blist(p.commits)),
      p.open_threads?.length&&sec('Open Threads',blist(p.open_threads)),
      p.blockers?.length&&sec('Blockers',blist(p.blockers,'danger'),'danger'),
      p.next_week?.length&&sec('Next Week',blist(p.next_week)),
    ].filter(Boolean).join('');
  }else if(ch==='standup'){
    body=[
      p.yesterday?.length&&sec('Yesterday',blist(p.yesterday)),
      p.today?.length&&sec('Today',blist(p.today)),
      sec('Blockers',p.blockers?.length?blist(p.blockers,'warn'):`<div class="a-text" style="color:var(--tx3)">None 🎉</div>`,p.blockers?.length?'warn':''),
    ].filter(Boolean).join('');
  }else if(ch==='pr_draft'){
    body=[
      p.title&&sec('Title',`<div class="a-title">${h(p.title)}</div>`),
      (p.branch||p.base)&&sec('Branch',
        `<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
          <span class="file-tag" style="border-color:var(--embd);color:var(--em)">${h(p.branch||'?')}</span>
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="var(--tx3)" stroke-width="2"><line x1="5" y1="12" x2="19" y2="12"/><polyline points="12,5 19,12 12,19"/></svg>
          <span class="file-tag" style="border-color:var(--ambd);color:var(--am)">${h(p.base||'main')}</span>
        </div>`),
      p.summary&&sec('Summary',`<div class="a-text">${h(p.summary)}</div>`),
      p.rationale&&sec('Rationale',`<div class="a-text">${h(p.rationale)}</div>`),
      p.test_notes&&sec('Testing Notes',`<div class="a-text">${h(p.test_notes)}</div>`),
      p.risk_notes&&sec('Risk Notes',`<div class="a-text">${h(p.risk_notes)}</div>`,'warn'),
    ].filter(Boolean).join('');
  }else if(ch==='live_probe'){
    body=buildProbeHtml(p);
  }else{
    body=sec('Payload',codeBlock(JSON.stringify(p,null,2),uid+'raw'));
  }
  return body+metaRow(meta);
}

/* ══ Probe ═══════════════════════════════════════════════════════════ */
async function openProbeModal(devId){
  const dev=S.developers.find(d=>d.developer_id===devId);
  const name=dev?.name||devId;
  showModal(badge('probe'),`Live Session · ${h(name)}`,
    '<div class="loading"><div class="spinner"></div> Probing developer session…</div>');

  const r=await api('POST',`/probe/${encodeURIComponent(devId)}`,{});
  if(!r){
    document.getElementById('m-body').innerHTML='<div class="empty"><div class="empty-ttl">Probe failed</div><div class="empty-txt">Could not reach the developer session.</div></div>';
    return;
  }
  S.liveProbes[devId]=r;
  if(S.view==='overview')updateWorkingNow(devId,r);
  document.getElementById('m-body').innerHTML=buildProbeHtml(r);
}

function buildProbeHtml(p){
  const dec=(p.policy_decision||'unknown').toLowerCase().replace(/_/g,' ');
  const ok=dec.includes('allow');const no=dec.includes('deny');
  const cls=ok?'ps-ok':no?'ps-no':'ps-off';
  const icon=ok?'✓':no?'✗':'○';
  let html=`<div class="probe-status ${cls}">
    <strong>${icon} ${dec}</strong>
    ${p.staleness_seconds>0?`<span style="font-size:12px;opacity:.7;margin-left:8px">${Math.round(p.staleness_seconds/60)}m stale</span>`:''}
  </div>`;
  if(p.fallback_summary)html+=sec('Summary',`<div class="a-text">${h(p.fallback_summary)}</div>`);
  const sn=p.snapshot;
  if(sn){
    const as=sn.activity_signals;
    if(as&&(as.primary_activity!=='unknown'||as.files_recently_touched?.length||as.last_user_intent)){
      const act=as.primary_activity||'unknown';
      const actCls=`act-${act.toLowerCase()}`;
      const filesHtml=(as.files_recently_touched||[]).slice(0,6).map(f=>`<span class="file-tag">${h(f)}</span>`).join('');
      const branchHtml=as.inferred_branch?`<code style="font-family:var(--mono);font-size:11.5px;background:var(--bg);padding:2px 7px;border-radius:4px;color:var(--te);margin-left:6px">${h(as.inferred_branch)}</code>`:'';
      html+=sec('Current Activity',`<div class="probe-act">
        <div class="probe-act-row"><span class="pa-lbl">Status</span><span class="act-badge ${actCls}">${h(act)}</span>${branchHtml}</div>
        ${filesHtml?`<div class="probe-act-row"><span class="pa-lbl">Files</span><div class="file-tags pa-val">${filesHtml}</div></div>`:''}
        ${as.active_repo?`<div class="probe-act-row"><span class="pa-lbl">Repo</span><span class="pa-val" style="font-family:var(--mono);font-size:12px">${h(as.active_repo)}</span></div>`:''}
        ${as.last_user_intent?`<div class="probe-act-row"><span class="pa-lbl">Intent</span><span class="pa-intent">"${h(as.last_user_intent.slice(0,120))}"</span></div>`:''}
      </div>`);
    }
    if(sn.cwd)html+=sec('Working Directory',`<div class="a-code-block"><pre style="margin:0">${h(sn.cwd)}</pre></div>`);
    if(sn.last_turns?.length){
      const turns=sn.last_turns.map((t,i)=>{
        const rc=t.role==='user'?'tr-user':t.role==='assistant'?'tr-assistant':'tr-tool';
        const lbl=t.tool_name?`Tool: ${t.tool_name}`:t.role;
        return`<div class="turn" style="animation-delay:${i*50}ms">
          <div class="turn-role ${rc}">${h(lbl)}</div>
          <div class="turn-body">${h(t.content_excerpt||'')}</div>
          ${t.timestamp?`<div class="turn-ts">${fmt(t.timestamp)}</div>`:''}
        </div>`;
      }).join('');
      html+=sec(`Session Turns (${sn.last_turns.length})`,`<div class="turn-list">${turns}</div>`);
    }
  }
  return html;
}

/* ══ Modal ═══════════════════════════════════════════════════════════ */
function showModal(badgeHtml,title,bodyHtml){
  document.getElementById('m-badge').innerHTML=badgeHtml;
  document.getElementById('m-title').textContent=title;
  document.getElementById('m-body').innerHTML=bodyHtml;
  document.getElementById('modal').hidden=false;
}
function closeModal(){document.getElementById('modal').hidden=true}
function handleMClick(e){if(e.target===document.getElementById('modal'))closeModal()}

/* ══ Query panel ═════════════════════════════════════════════════════ */
function openQuery() {document.getElementById('qpanel').classList.add('open');document.getElementById('qp-in').focus()}
function closeQuery(){document.getElementById('qpanel').classList.remove('open')}
function qKey(e){if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();sendQ()}}

async function sendQ(){
  const ta=document.getElementById('qp-in');
  const q=ta.value.trim();if(!q)return;
  const devId=document.getElementById('qp-dev').value||null;
  ta.value='';
  appendQ('you',q);
  const lid='ql'+Date.now();
  document.getElementById('qp-msgs').insertAdjacentHTML('beforeend',
    `<div id="${lid}" class="qmsg ai"><div class="qmsg-role">Assistant</div><div class="qbubble" style="color:var(--tx3)"><div class="spinner" style="width:14px;height:14px;display:inline-block;vertical-align:middle"></div></div></div>`);
  scrollQ();
  document.getElementById('qp-send').disabled=true;
  const r=await api('POST','/query',{query:q,developer_id:devId});
  document.getElementById(lid)?.remove();
  document.getElementById('qp-send').disabled=false;
  const ans=r?.answer||r?.response||(r?JSON.stringify(r):'Sorry, could not process that query.');
  appendQ('ai',ans);
}
function appendQ(role,text){
  const lbl=role==='you'?'You':'Assistant';
  document.getElementById('qp-msgs').insertAdjacentHTML('beforeend',
    `<div class="qmsg ${role}"><div class="qmsg-role">${lbl}</div><div class="qbubble">${h(text)}</div></div>`);
  scrollQ();
}
function scrollQ(){const el=document.getElementById('qp-msgs');el.scrollTo({top:el.scrollHeight,behavior:'smooth'})}

/* ══ Toasts ══════════════════════════════════════════════════════════ */
function toast(msg,type='info'){
  const el=document.createElement('div');
  el.className=`toast ${type}`;
  el.textContent=msg;
  document.getElementById('toasts').appendChild(el);
  el.animate([{opacity:0,transform:'translateX(12px)'},{opacity:1,transform:'none'}],{duration:250,fill:'forwards'});
  setTimeout(()=>{
    el.animate([{opacity:1},{opacity:0,transform:'translateX(12px)'}],{duration:200,fill:'forwards'}).onfinish=()=>el.remove();
  },4000);
}

/* ══ Animations ══════════════════════════════════════════════════════ */
function animNum(el){
  const raw=el.dataset.target||el.textContent;
  const target=parseInt(raw,10);
  if(isNaN(target)||target===0)return;
  const sub=el.querySelector('sub');
  const subHtml=sub?sub.outerHTML:'';
  const dur=Math.min(900,target*12);
  const start=performance.now();
  const step=now=>{
    const p=Math.min((now-start)/dur,1);
    const eased=1-Math.pow(1-p,3);
    el.textContent=Math.round(eased*target);
    if(subHtml)el.insertAdjacentHTML('beforeend',subHtml);
    if(p<1)requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

function staggerIn(items){
  if(!items.length)return;
  const obs=new IntersectionObserver(entries=>{
    entries.forEach(entry=>{
      if(entry.isIntersecting){
        const el=entry.target;
        const idx=Array.from(items).indexOf(el);
        el.animate(
          [{opacity:0,transform:'translateY(10px)'},{opacity:1,transform:'none'}],
          {duration:260,delay:idx*35,fill:'forwards',easing:'cubic-bezier(.16,1,.3,1)'}
        );
        obs.unobserve(el);
      }
    });
  },{threshold:.05});
  items.forEach(el=>obs.observe(el));
}

/* ══ Semantic Search View ════════════════════════════════════════════ */
function renderSearch(){
  const el=document.getElementById('content');
  el.innerHTML=`
<div style="max-width:800px;margin:0 auto;padding:24px 20px">
  <div style="margin-bottom:24px">
    <h2 style="font-size:20px;font-weight:700;margin-bottom:4px">Semantic Search</h2>
    <p style="color:var(--tx3);font-size:13px">Search across all approved artifacts using natural language. Powered by Qdrant vector search.</p>
  </div>
  <div style="display:flex;gap:8px;margin-bottom:16px">
    <input id="srch-q" type="text" placeholder="e.g. authentication refactor last week…"
      style="flex:1;padding:10px 14px;background:var(--sf);border:1px solid var(--bd);border-radius:var(--r);color:var(--tx);font-size:14px"
      onkeydown="if(event.key==='Enter')runSearch()"/>
    <select id="srch-dev" style="padding:10px 12px;background:var(--sf);border:1px solid var(--bd);border-radius:var(--r);color:var(--tx);font-size:13px">
      <option value="">All developers</option>
      ${S.developers.map(d=>`<option value="${h(d.developer_id)}">${h(d.name)}</option>`).join('')}
    </select>
    <button onclick="runSearch()" style="padding:10px 20px;background:linear-gradient(135deg,var(--p),oklch(58% .200 280));color:#fff;border-radius:var(--r);font-size:14px;font-weight:600">Search</button>
  </div>
  <div id="srch-results" style="display:flex;flex-direction:column;gap:12px"></div>
</div>`;
  document.getElementById('srch-q').focus();
}

async function runSearch(){
  const q=document.getElementById('srch-q')?.value?.trim();
  const devId=document.getElementById('srch-dev')?.value||'';
  if(!q)return;

  const el=document.getElementById('srch-results');
  el.innerHTML='<div class="loading" style="padding:20px 0"><div class="spinner"></div> Searching…</div>';

  const params=new URLSearchParams({q,limit:12});
  if(devId)params.set('developer_id',devId);

  const data=await api('GET',`/search?${params}`);
  if(!data||data.error){el.innerHTML=`<div style="color:var(--re);padding:16px">${data?.error||'Search failed'}</div>`;return;}

  const results=data.results||[];
  if(!results.length){el.innerHTML='<div style="color:var(--tx3);padding:16px">No matching artifacts found.</div>';return;}

  el.innerHTML=results.map(r=>{
    const score=r.score!=null?`<span style="font-size:11px;color:var(--tx3);margin-left:8px">${(r.score*100).toFixed(1)}% match</span>`:'';
    const ts=(r.received_at||'').slice(0,19).replace('T',' ');
    const summary=r.summary||r.artifact_type;
    const badge=`<span style="font-size:11px;padding:2px 8px;border-radius:20px;background:var(--pbg);color:var(--p)">${h(r.channel||r.artifact_type)}</span>`;
    return `<div style="padding:16px;background:var(--sf);border:1px solid var(--bd);border-radius:var(--rl)">
      <div style="display:flex;align-items:center;gap:8px;margin-bottom:8px">
        ${badge}
        <span style="font-size:12px;color:var(--tx3)">${h(r.developer_name||r.developer_id)}</span>
        ${score}
        <span style="margin-left:auto;font-size:11px;color:var(--tx3)">${ts}</span>
      </div>
      <div style="font-size:14px">${h(summary)}</div>
    </div>`;
  }).join('');
}

/* ══ Wiretap View ════════════════════════════════════════════════════ */
function wtIntentLabel(i){return WT_INTENT_LABEL[i]||i}
function wtIntentCls(i){return 'i-'+String(i).replace(/_/g,'-')}
function wtAgentKindCls(a){
  const k=(a&&a.kind)||'';
  if(k==='ghost-daemon')return 'k-ghost';
  if(k==='shadow-replica')return 'k-replica';
  if(k==='manager-ui')return 'k-manager';
  if(k==='subscriber-agent')return 'k-subscriber-agent';
  return '';
}
function wtAgentLabel(a){
  if(!a)return '?';
  return a.label||a.developer_id||a.kind||'?';
}
function wtLatCls(ms){
  if(ms==null)return '';
  if(ms<150)return 'fast';
  if(ms<800)return '';
  if(ms<2000)return 'slow';
  return 'v-slow';
}
function wtFmtTs(iso){
  if(!iso)return'';
  const d=new Date(iso.endsWith('Z')?iso:iso+'Z');
  const hh=String(d.getHours()).padStart(2,'0');
  const mm=String(d.getMinutes()).padStart(2,'0');
  const ss=String(d.getSeconds()).padStart(2,'0');
  const ms=String(d.getMilliseconds()).padStart(3,'0');
  return `${hh}:${mm}:${ss}.${ms}`;
}
function wtSummaryHtml(env){
  let txt=h(env.summary||'');
  // Highlight any inline [REDACTED:...] placeholders
  txt=txt.replace(/\[REDACTED:[^\]]+\]/g,m=>`<span class="wt-redact">${m}</span>`);
  if(env.redaction_count){
    txt+=` <span class="wt-redact">${env.redaction_count} redacted</span>`;
  }
  return txt;
}
function wtPassFilter(env){
  if(WT.filter.has('all'))return true;
  return WT.filter.has(env.intent);
}
function wtRowHtml(env, isNew){
  const intent=env.intent||'';
  const status=env.status||'ok';
  const lat=env.latency_ms;
  const latTxt=(lat==null)?'':`${lat}ms`;
  return `<div class="wt-row${isNew?' recent':''}" data-turn="${h(env.turn_id)}"
            data-intent="${h(intent)}" data-status="${h(status)}" onclick="wtToggle('${h(env.turn_id)}')">
    <div class="wt-ts">${h(wtFmtTs(env.created_at))}</div>
    <div><span class="wt-intent ${wtIntentCls(intent)}">${h(wtIntentLabel(intent))}</span></div>
    <div class="wt-flow">
      <span class="wt-agent ${wtAgentKindCls(env.from_agent)}"><span class="wt-ad"></span>${h(wtAgentLabel(env.from_agent))}</span>
      <span class="wt-arrow">→</span>
      <span class="wt-agent ${wtAgentKindCls(env.to_agent)}"><span class="wt-ad"></span>${h(wtAgentLabel(env.to_agent))}</span>
      <span class="wt-sum">${wtSummaryHtml(env)}</span>
    </div>
    <div class="wt-lat ${wtLatCls(lat)}">${h(latTxt)}</div>
    <div class="wt-status s-${h(status)}">${h(status)}</div>
  </div>`;
}
function wtDetailHtml(env){
  const kv=(k,v)=>`<dt>${h(k)}</dt><dd>${v??''}</dd>`;
  const agent=(a)=>`${h(a.label||'')} <span style="color:var(--tx3)">· ${h(a.kind)}${a.developer_id?' · '+h(a.developer_id):''}</span>`;
  return `<div class="wt-detail">
    ${kv('turn id',`<code>${h(env.turn_id)}</code>`)}
    ${env.parent_turn_id?kv('parent',`<code>${h(env.parent_turn_id)}</code>`):''}
    ${env.session_id?kv('session',`<code>${h(env.session_id)}</code>`):''}
    ${kv('from', agent(env.from_agent||{}))}
    ${kv('to', agent(env.to_agent||{}))}
    ${kv('created', h(env.created_at))}
    ${env.latency_ms!=null?kv('latency', `${env.latency_ms} ms`):''}
    ${kv('status', `<span class="wt-status s-${h(env.status||'ok')}">${h(env.status||'ok')}</span>`)}
    ${env.payload && Object.keys(env.payload).length ? `<pre class="wt-json">${h(JSON.stringify(env.payload,null,2))}</pre>` : ''}
  </div>`;
}
function wtToggle(turnId){
  WT.openId = (WT.openId===turnId)?null:turnId;
  wtPaintList();
}
function wtVisible(){
  return WT.envelopes.filter(wtPassFilter);
}
function wtPaintList(){
  const el=document.getElementById('wt-list');
  if(!el)return;
  const visible=wtVisible();
  if(!visible.length){
    el.innerHTML=`<div class="wt-empty"><div class="em-icon">⟐</div>Waiting for agent traffic…<br><span style="font-size:11px">Probes, pushes, and policy challenges will appear here live.</span></div>`;
    return;
  }
  // Render newest-first
  const parts=[];
  const nowBase=Date.now();
  for(let i=visible.length-1;i>=0;i--){
    const env=visible[i];
    const t=new Date((env.created_at||'').endsWith('Z')?env.created_at:env.created_at+'Z').getTime();
    const isNew=(nowBase-t)<1500;
    const open=(env.turn_id===WT.openId);
    parts.push(`<div class="wt-row-group">`);
    parts.push(wtRowHtml(env,isNew));
    if(open)parts.push(wtDetailHtml(env));
    parts.push(`</div>`);
  }
  // Preserve approximate scroll
  const prevTop=el.scrollTop;
  el.innerHTML=parts.join('');
  if(prevTop<40) el.scrollTop=0; // follow live when at top
  else el.scrollTop=prevTop;
}
function wtPaintStats(){
  const stats=WT.stats;
  const live=S.status?.online_devs?.length||0;
  const el=document.getElementById('wt-stats');
  if(el){
    el.innerHTML=`
      <span class="wt-stat"><b>${stats.total}</b>envelopes</span>
      <span class="wt-stat"><b>${stats.pushes}</b>pushes</span>
      <span class="wt-stat"><b>${stats.denied}</b>denied</span>
      <span class="wt-stat"><b>${stats.offers}</b>offers</span>
      <span class="wt-stat"><b>${live}</b>live ghosts</span>`;
  }
}
function wtIngest(env){
  WT.envelopes.push(env);
  if(WT.envelopes.length>WT_CAP)WT.envelopes.shift();
  WT.stats.total++;
  if(env.intent==='artifact_push')WT.stats.pushes++;
  if(env.intent==='policy_challenge'||env.status==='denied_by_policy')WT.stats.denied++;
  if(env.intent==='policy_counter_offer')WT.stats.offers++;
  if(WT.view===undefined && S.view==='wiretap' && !WT.paused){
    wtPaintList();wtPaintStats();
  }else if(S.view==='wiretap' && !WT.paused){
    wtPaintList();wtPaintStats();
  }
}
function wtTogglePause(){
  WT.paused=!WT.paused;
  const btn=document.getElementById('wt-pause');
  if(btn){btn.classList.toggle('on',WT.paused);btn.textContent=WT.paused?'Resume':'Pause';}
  if(!WT.paused){wtPaintList();wtPaintStats();}
}
function wtClear(){
  WT.envelopes=[];WT.stats={total:0,denied:0,offers:0,pushes:0};WT.openId=null;
  wtPaintList();wtPaintStats();
}
function wtSetFilter(intent){
  if(intent==='all'){WT.filter=new Set(['all'])}
  else{
    WT.filter.delete('all');
    if(WT.filter.has(intent))WT.filter.delete(intent);
    else WT.filter.add(intent);
    if(!WT.filter.size)WT.filter=new Set(['all']);
  }
  document.querySelectorAll('.wt-chip').forEach(c=>{
    c.classList.toggle('on', WT.filter.has(c.dataset.intent));
  });
  wtPaintList();
}
function wtConnect(){
  if(!S.token)return;
  if(WT.es){try{WT.es.close()}catch{}WT.es=null}
  // fetch() + Authorization header rather than EventSource: EventSource can't
  // send headers, which forced the manager token into the URL — and from
  // there into access logs, proxy logs and browser history.
  const ctrl=new AbortController();
  const handle={closed:false,close(){this.closed=true;ctrl.abort()}};
  WT.es=handle;
  const pulse=(ok)=>{
    const p=document.getElementById('wt-pulse');if(p){p.classList.toggle('live',ok);p.classList.toggle('err',!ok)}
  };
  const retry=()=>{
    pulse(false);
    // EventSource used to reconnect on its own; keep that behaviour.
    setTimeout(()=>{if(!handle.closed&&WT.es===handle){WT.es=null;wtConnect()}},3000);
  };
  (async()=>{
    try{
      const resp=await fetch('/ui/api/wiretap/stream',{
        headers:{'Authorization':'Bearer '+S.token,'Accept':'text/event-stream'},
        signal:ctrl.signal,cache:'no-store',
      });
      if(resp.status===401){handle.close();WT.es=null;logout();return}
      if(!resp.ok||!resp.body){retry();return}
      pulse(true);
      const reader=resp.body.getReader();
      const decoder=new TextDecoder();
      let buf='';
      while(true){
        const {value,done}=await reader.read();
        if(done)break;
        buf+=decoder.decode(value,{stream:true});
        let idx;
        while((idx=buf.indexOf('\n\n'))!==-1){
          const frame=buf.slice(0,idx);buf=buf.slice(idx+2);
          const data=frame.split('\n').filter(l=>l.startsWith('data:')).map(l=>l.slice(5).replace(/^ /,'')).join('\n');
          if(!data)continue;
          try{wtIngest(JSON.parse(data))}catch{}
        }
      }
      retry();
    }catch(e){if(!handle.closed)retry()}
  })();
}
function renderWiretap(){
  const el=document.getElementById('content');
  const intents=['all','probe_request','probe_response','policy_challenge','policy_counter_offer','artifact_push','intent_discovery','synthesis_ack','session_open'];
  const chips=intents.map(i=>`<span class="wt-chip ${WT.filter.has(i)?'on':''}" data-intent="${i}" onclick="wtSetFilter('${i}')">${i==='all'?'all':wtIntentLabel(i)}</span>`).join('');
  el.innerHTML=`
<div class="wt-wrap">
  <div class="wt-head">
    <div>
      <div class="wt-title">Agent Activity</div>
      <div class="wt-sub">Live stream of messages passing between the ghost, the replica, and the manager agent</div>
    </div>
    <div class="wt-stats" id="wt-stats"></div>
  </div>
  <div class="wt-filterbar">
    ${chips}
    <button class="wt-pause ${WT.paused?'on':''}" id="wt-pause" onclick="wtTogglePause()">${WT.paused?'Resume':'Pause'}</button>
    <button class="wt-clear" onclick="wtClear()">Clear</button>
  </div>
  <div class="wt-list" id="wt-list"></div>
</div>`;
  wtPaintList();wtPaintStats();
  if(!WT.es)wtConnect();
}

/* ══ Swarm Topology View ═══════════════════════════════════════════════ */
const SW = {
  nodes: {},        // id → {id, kind, label, x, y, meta}
  nodeOrder: [],    // stable render order
  edges: {},        // "fromId→toId" → {count, lastTs, el}
  selected: null,   // nodeId
  stageSize: {w: 1000, h: 640},
  recent: {},       // nodeId → [envelope, ...] (last 20)
  totals: {envs:0, pulses:0},
  pulseCounter: 0,
  viewOpen: false,
};
const SW_MAX_RECENT = 20;

function swKindForAgent(a){
  if(!a)return 'replica';
  if(a.kind==='manager-ui')return 'manager';
  if(a.kind==='shadow-replica')return 'replica';
  if(a.kind==='subscriber-agent')return 'replica';   // co-located
  if(a.kind==='ghost-daemon')return 'ghost';
  return 'replica';
}
function swNodeIdFor(a){
  const k=swKindForAgent(a);
  if(k==='manager')return 'manager';
  if(k==='replica')return 'replica';
  // ghost: identify by developer_id
  return 'ghost:'+(a.developer_id||a.label||'unknown');
}

function swLayout(){
  // Compute positions based on current developers.
  const w=SW.stageSize.w, h=SW.stageSize.h;
  const cx=w/2;
  const nodes={};
  nodes['manager']={id:'manager',kind:'manager',label:'Manager',sub:'you',x:cx,y:85};
  nodes['replica']={id:'replica',kind:'replica',label:'Shadow Replica',sub:'synthesizer',x:cx,y:270};
  // ghosts in an arc below
  const devs = (S.developers && S.developers.length)
    ? S.developers
    : [{developer_id:'(no ghosts)', name:'(no devs)'}];
  const n = devs.length;
  const online = new Set(S.status?.online_devs||[]);
  // arc: y=510, x range padded
  const padX=120, baseY=510;
  const span=w-padX*2;
  const arcDepth=50;
  for(let i=0;i<n;i++){
    const t = n===1 ? 0.5 : i/(n-1);
    const x = padX + t*span;
    // slight arc for aesthetics
    const y = baseY + Math.sin(t*Math.PI)*(-arcDepth);
    const dev = devs[i];
    const id='ghost:'+dev.developer_id;
    nodes[id]={
      id, kind:'ghost',
      label: dev.name || dev.developer_id,
      sub: dev.developer_id.slice(0,10),
      x, y,
      meta:{developer_id:dev.developer_id, online: online.has(dev.developer_id)}
    };
  }
  SW.nodes=nodes;
  SW.nodeOrder=Object.keys(nodes);
}

function swEdgesForNodes(){
  // Logical edges: manager↔replica, and replica↔each ghost.
  const edges=[];
  edges.push(['manager','replica']);
  for(const id of SW.nodeOrder){
    if(id.startsWith('ghost:'))edges.push(['replica',id]);
  }
  return edges;
}

function swPathBetween(a,b){
  // Smooth cubic bezier for aesthetics
  const dx=b.x-a.x, dy=b.y-a.y;
  const mx=(a.x+b.x)/2, my=(a.y+b.y)/2;
  // offset control point slightly perpendicular for visual curve on diagonals
  const cx = mx;
  const cy = my - (Math.abs(dx) * 0.08);
  return `M ${a.x} ${a.y} Q ${cx} ${cy} ${b.x} ${b.y}`;
}

function swRenderStage(){
  const stage=document.getElementById('sw-stage');
  if(!stage)return;
  const rect=stage.getBoundingClientRect();
  SW.stageSize={w:Math.max(600,rect.width||1000), h:Math.max(400,rect.height||640)};
  swLayout();
  const w=SW.stageSize.w, h=SW.stageSize.h;
  const edges=swEdgesForNodes();
  let svg = `<svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="xMidYMid meet">
    <defs>
      <filter id="glow" x="-200%" y="-200%" width="500%" height="500%">
        <feGaussianBlur stdDeviation="2.6" result="b"/>
        <feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>
      </filter>
    </defs>
    <g id="sw-edges">`;
  for(const [fromId,toId] of edges){
    const a=SW.nodes[fromId], b=SW.nodes[toId];
    if(!a||!b)continue;
    const d=swPathBetween(a,b);
    const key=`${fromId}->${toId}`;
    svg += `<path class="sw-edge" id="edge-${h_id(key)}" d="${d}"></path>`;
  }
  svg += `</g><g id="sw-pulses"></g><g id="sw-nodes">`;
  for(const id of SW.nodeOrder){
    const n=SW.nodes[id];
    const kcls='k-'+n.kind;
    const onlineCls=(n.kind==='ghost' && n.meta?.online)?' online':'';
    const selCls=(SW.selected===id)?' sel':'';
    const r = (n.kind==='manager' || n.kind==='replica') ? 32 : 24;
    svg += `<g class="sw-node ${kcls}${onlineCls}${selCls}" data-id="${h(id)}" transform="translate(${n.x} ${n.y})" onclick="swSelectNode('${h_id(id)}')">
      ${n.kind==='ghost' && n.meta?.online ? `<circle class="sw-ring" r="${r+2}"/>` : ''}
      <circle class="sw-disk" r="${r}"/>
      <text class="sw-label" y="${r+16}">${h(n.label)}</text>
      ${n.sub?`<text class="sw-sub" y="${r+30}">${h(n.sub)}</text>`:''}
    </g>`;
  }
  svg += `</g></svg>`;
  stage.innerHTML = svg;
  swApplyEdgeHeat();
}
function h_id(s){return String(s).replace(/[^a-zA-Z0-9_]/g,'_')}

function swApplyEdgeHeat(){
  // Compute "heat" from recent-pulse counts stored in SW.edges
  const now=Date.now();
  for(const key in SW.edges){
    const info=SW.edges[key];
    const age=(now - (info.lastTs||0))/1000;
    const decay = Math.max(0, 1 - age/30);  // 30s decay window
    const el=document.getElementById(`edge-${h_id(key)}`);
    if(!el)continue;
    if(decay<=0){el.classList.remove('hot');el.classList.add('dim');continue}
    el.classList.add('hot');el.classList.remove('dim');
    const w = 1.0 + Math.min(3, Math.log(1+info.count*decay));
    el.setAttribute('stroke-width', w.toFixed(2));
  }
}
setInterval(()=>{if(S.view==='swarm')swApplyEdgeHeat()}, 2000);

function swSelectNode(id){
  // Reverse of h_id — scan nodes for matching sanitized id
  let found=null;
  for(const k of SW.nodeOrder){
    if(h_id(k)===id){found=k;break}
  }
  SW.selected=found||null;
  document.querySelectorAll('.sw-node').forEach(e=>e.classList.remove('sel'));
  if(SW.selected){
    const el=document.querySelector(`.sw-node[data-id="${CSS.escape(SW.selected)}"]`);
    if(el)el.classList.add('sel');
  }
  swRenderDetail();
}
function swRenderDetail(){
  const d=document.getElementById('sw-detail');
  if(!d)return;
  if(!SW.selected){d.classList.add('hidden');return}
  d.classList.remove('hidden');
  const node=SW.nodes[SW.selected];
  const recent=SW.recent[SW.selected]||[];
  const head=document.getElementById('sw-det-head');
  const body=document.getElementById('sw-det-body');
  if(head){
    const subTxt = node.kind==='ghost'
      ? (node.meta?.online?'· online':'· offline')
      : '';
    head.innerHTML = `
      <b>${h(node.label)}</b>
      <span style="color:var(--tx3);font-family:var(--mono);font-size:11px">${h(node.kind)} ${subTxt}</span>
      <span style="margin-left:auto;color:var(--tx3);font-family:var(--mono);font-size:11px">${recent.length} recent envelope${recent.length===1?'':'s'}</span>
      <span class="sw-close" onclick="swSelectNode('')">×</span>
    `;
  }
  if(body){
    if(!recent.length){
      body.innerHTML=`<div class="sw-det-empty">No traffic yet. Trigger a probe or push.</div>`;
    }else{
      body.innerHTML = recent.map(env=>{
        const ts=wtFmtTs(env.created_at);
        const lat=env.latency_ms!=null?`${env.latency_ms}ms`:'';
        return `<div class="sw-det-row">
          <span class="wt-ts">${h(ts)}</span>
          <span class="wt-intent ${wtIntentCls(env.intent)}">${h(wtIntentLabel(env.intent))}</span>
          <span class="wt-sum" style="font-family:var(--font)">${wtSummaryHtml(env)}</span>
          <span class="wt-lat ${wtLatCls(env.latency_ms)}" style="text-align:right">${h(lat)}</span>
        </div>`;
      }).join('');
    }
  }
}

function swPulseFor(env){
  if(!env)return;
  const fromId = swNodeIdFor(env.from_agent);
  const toId   = swNodeIdFor(env.to_agent);
  if(!SW.nodes[fromId] || !SW.nodes[toId])return;  // ghost not yet in dev list
  const key=`${fromId}->${toId}`;
  const info=SW.edges[key]||{count:0,lastTs:0};
  info.count++;info.lastTs=Date.now();SW.edges[key]=info;

  // record envelope on both endpoints' recent lists
  for(const nid of [fromId, toId]){
    if(!SW.recent[nid])SW.recent[nid]=[];
    SW.recent[nid].unshift(env);
    if(SW.recent[nid].length>SW_MAX_RECENT)SW.recent[nid].pop();
  }

  const pulsesG=document.getElementById('sw-pulses');
  if(!pulsesG)return;
  const edgeEl=document.getElementById(`edge-${h_id(key)}`);
  const reversedKey=`${toId}->${fromId}`;
  const edgeElRev=document.getElementById(`edge-${h_id(reversedKey)}`);

  // Determine the edge path to animate on. If the UI only drew one direction
  // (manager↔replica, replica↔ghost), reuse it and run the pulse backward if needed.
  let targetEl=edgeEl, reverse=false;
  if(!targetEl && edgeElRev){ targetEl=edgeElRev; reverse=true; }
  if(!targetEl)return;

  // Latency → duration (clamped)
  const latMs = env.latency_ms;
  const dur = latMs==null ? 650
    : Math.max(260, Math.min(1500, 260 + latMs*0.6));
  const intentCls = 'i-'+env.intent;
  const statusCls = (env.status==='timeout'||env.status==='error'||env.status==='offline'||env.status==='denied_by_policy')?' err':'';
  const id=`pulse-${++SW.pulseCounter}`;
  const svgNS='http://www.w3.org/2000/svg';
  const g=document.createElementNS(svgNS,'g');
  g.setAttribute('class', `sw-pulse ${intentCls}${statusCls}`);
  g.setAttribute('id', id);
  const circ=document.createElementNS(svgNS,'circle');
  g.appendChild(circ);
  const anim=document.createElementNS(svgNS,'animateMotion');
  anim.setAttribute('dur', `${dur}ms`);
  anim.setAttribute('fill', 'freeze');
  anim.setAttribute('begin', '0s');
  if(reverse){
    anim.setAttribute('calcMode','linear');
    anim.setAttribute('keyTimes','0;1');
    anim.setAttribute('keyPoints','1;0');
  }
  const mpath=document.createElementNS(svgNS,'mpath');
  mpath.setAttributeNS('http://www.w3.org/1999/xlink', 'xlink:href', `#${targetEl.id}`);
  mpath.setAttribute('href', `#${targetEl.id}`);
  anim.appendChild(mpath);
  g.appendChild(anim);
  pulsesG.appendChild(g);
  // Explicitly start the animation (needed in some browsers that don't autostart SMIL added via DOM)
  try{ anim.beginElement && anim.beginElement(); }catch{}
  setTimeout(()=>{try{g.remove()}catch{}}, dur+150);

  SW.totals.pulses++;
  if(S.view==='swarm'){
    swApplyEdgeHeat();
    if(SW.selected===fromId||SW.selected===toId)swRenderDetail();
    swUpdateStats();
  }
}
function swUpdateStats(){
  const el=document.getElementById('sw-stats');
  if(!el)return;
  const online=S.status?.online_devs?.length||0;
  const total=S.developers?.length||0;
  const envs=SW.totals.envs;
  const pulses=SW.totals.pulses;
  el.innerHTML=`
    <span class="sw-stat"><b>${online}</b>/${total} live</span>
    <span class="sw-stat"><b>${envs}</b>envelopes</span>
    <span class="sw-stat"><b>${pulses}</b>pulses</span>`;
}

// Hook into wiretap ingest so pulses fire regardless of which view is open.
const _origWtIngest = wtIngest;
wtIngest = function(env){
  SW.totals.envs++;
  try{ swPulseFor(env); }catch(e){ /* non-fatal */ }
  _origWtIngest(env);
};

function renderSwarm(){
  const el=document.getElementById('content');
  el.innerHTML = `
<div class="sw-wrap">
  <div class="sw-head">
    <div>
      <div class="wt-title">Team Map</div>
      <div class="wt-sub">Live view of each developer's agents · pulses show activity · faster pulses mean faster responses</div>
    </div>
    <div class="sw-stats" id="sw-stats"></div>
  </div>
  <div class="sw-stage" id="sw-stage"></div>
  <div class="sw-detail hidden" id="sw-detail">
    <div class="sw-det-head" id="sw-det-head"></div>
    <div class="sw-det-body" id="sw-det-body"></div>
  </div>
  <div class="sw-legend">
    <div class="ll"><span class="d probe"></span>probe / discover</div>
    <div class="ll"><span class="d resp"></span>probe response</div>
    <div class="ll"><span class="d policy"></span>policy challenge</div>
    <div class="ll"><span class="d offer"></span>counter-offer</div>
    <div class="ll"><span class="d push"></span>artifact push</div>
    <div class="ll"><span class="d synth"></span>synthesis ack</div>
  </div>
</div>`;
  SW.viewOpen=true;
  swRenderStage();
  swUpdateStats();
  swApplyInitiativeTint();
  if(SW.selected)swRenderDetail();
  // Re-layout on window resize
  if(!SW._resize){
    SW._resize = ()=>{if(S.view==='swarm')swRenderStage()};
    window.addEventListener('resize', SW._resize);
  }
}

/* ══ Converse (broadcast) ══════════════════════════════════════════════ */
const CV = { selected: new Set(), running: false };

function openConverse(){
  const panel=document.getElementById('cvpanel');
  if(!panel)return;
  panel.classList.add('open');
  cvRenderDevs();
  document.getElementById('cv-in')?.focus();
}
function closeConverse(){document.getElementById('cvpanel')?.classList.remove('open')}
function cvKey(e){
  if(e.key==='Enter' && !e.shiftKey){e.preventDefault();cvSend()}
  if(e.key==='Escape')closeConverse();
}
function cvRenderDevs(){
  const el=document.getElementById('cv-devs');
  if(!el)return;
  const online=new Set(S.status?.online_devs||[]);
  const devs=S.developers||[];
  // Default to all online selected
  if(!CV.selected.size){
    for(const d of devs){if(online.has(d.developer_id))CV.selected.add(d.developer_id)}
  }
  el.innerHTML = devs.map(d=>{
    const on=online.has(d.developer_id);
    const sel=CV.selected.has(d.developer_id);
    const cls=`cv-chip ${on?'online':'off'} ${sel?'on':''}`;
    return `<span class="${cls}" onclick="cvToggleDev('${h(d.developer_id)}')"><span class="dot"></span>${h(d.name)}</span>`;
  }).join('') || `<span style="color:var(--tx3);font-size:12px">No developers in roster.</span>`;
}
function cvToggleDev(id){
  if(CV.selected.has(id))CV.selected.delete(id);
  else CV.selected.add(id);
  cvRenderDevs();
}
async function cvSend(){
  if(CV.running)return;
  const prompt=document.getElementById('cv-in').value.trim();
  if(!prompt)return;
  const dev_ids=[...CV.selected];
  if(!dev_ids.length){toast('No ghosts selected','warn');return}
  CV.running=true;
  const btn=document.getElementById('cv-send');btn.textContent='…';btn.disabled=true;
  const body=document.getElementById('cv-body');
  body.innerHTML = `<div style="text-align:center;color:var(--tx3);padding:14px;font-size:12px">
    Fanning to ${dev_ids.length} ghost${dev_ids.length===1?'':'s'}…
  </div>`;
  try{
    const data=await api('POST','/converse',{prompt, developer_ids:dev_ids});
    const results=(data&&data.results)||[];
    const dev_name_map=Object.fromEntries((S.developers||[]).map(d=>[d.developer_id,d.name]));
    body.innerHTML = results.map(r=>{
      const name=dev_name_map[r.developer_id]||r.developer_id;
      const latTxt=r.latency_ms!=null?`${r.latency_ms}ms`:'';
      const status=r.status||'ok';
      return `<div class="cv-item status-${h(status)}">
        <span class="cv-meta">${h(status)} ${h(latTxt)}</span>
        <span class="cv-who">${h(name)}</span>
        <div class="cv-ans">${h(r.answer||'(no answer)')}</div>
      </div>`;
    }).join('') || `<div class="br-empty">No answers.</div>`;
  }catch(e){
    body.innerHTML = `<div class="br-empty" style="color:var(--re)">Error: ${h(e.message||e)}</div>`;
  }finally{
    CV.running=false;btn.textContent='Fan';btn.disabled=false;
    document.getElementById('cv-in').value='';
  }
}

/* ══ Friction overlay on Swarm ═════════════════════════════════════════ */
const FR = { reports: {} };  // devId → report
function frictionCls(score){
  if(score==null)return '';
  if(score>=0.6)return 'friction-hi';
  if(score>=0.3)return 'friction-md';
  return '';
}
async function frictionRefresh(){
  const data=await api('GET','/friction');
  if(!data)return;
  FR.reports=data;
  if(S.view==='swarm')frictionApply();
}
function frictionApply(){
  for(const did in FR.reports){
    const score=FR.reports[did]?.score;
    const cls=frictionCls(score);
    const el=document.querySelector(`.sw-node[data-id="${CSS.escape('ghost:'+did)}"]`);
    if(!el)continue;
    el.classList.remove('friction-hi','friction-md');
    if(cls)el.classList.add(cls);
  }
}
// Also feed friction into Wiretap ingest hook
const _origSwPulse = swPulseFor;
swPulseFor = function(env){
  // Capture friction reports from the SSE stream so we don't have to poll
  if(env && env.intent==='friction_report' && env.payload){
    const did=env.payload.developer_id;
    if(did){
      FR.reports[did]=env.payload;
      if(S.view==='swarm')frictionApply();
    }
  }
  // Collision alert → flash both edges + both nodes red
  if(env && env.intent==='collision_alert' && env.payload){
    const a='ghost:'+env.payload.developer_a;
    const b='ghost:'+env.payload.developer_b;
    for(const id of [a,b]){
      const node=document.querySelector(`.sw-node[data-id="${CSS.escape(id)}"]`);
      if(node){node.classList.add('collide');setTimeout(()=>node.classList.remove('collide'),4000)}
      const edgeKey = `replica->${id}`;
      const edge=document.getElementById(`edge-${h_id(edgeKey)}`);
      if(edge){edge.classList.add('collide');setTimeout(()=>edge.classList.remove('collide'),4000)}
    }
    toast(`Collision: ${env.payload.developer_a} ↔ ${env.payload.developer_b} on ${env.payload.repo} (${env.payload.overlapping_files?.length||0} files)`, 'warn');
  }
  return _origSwPulse(env);
};
setInterval(()=>{if(S.token)frictionRefresh()}, 60000);

/* ══ Daily Brief View ══════════════════════════════════════════════════ */
async function renderBrief(){
  const el=document.getElementById('content');
  el.innerHTML = `<div class="br-wrap">
    <div class="br-head">
      <h1>Daily Executive Brief</h1>
      <div class="sub">Last 24h · synthesized across the whole team</div>
    </div>
    <div id="br-content"><div class="loading"><div class="spinner"></div> Synthesizing…</div></div>
  </div>`;
  try{
    const data=await api('GET','/brief?hours=24');
    renderBriefContent(data);
  }catch(e){
    document.getElementById('br-content').innerHTML=`<div style="color:var(--re);padding:16px">Failed to load: ${h(e.message||e)}</div>`;
  }
}
function renderBriefContent(d){
  if(!d||d.error){
    document.getElementById('br-content').innerHTML=`<div style="color:var(--re);padding:16px">${h(d?.error||'No data')}</div>`;
    return;
  }
  const row=(items)=>items&&items.length
    ? `<div class="br-list">${items.map(i=>`<div class="br-item">${h(i)}</div>`).join('')}</div>`
    : `<div class="br-empty">Nothing to report.</div>`;
  const collisions = d.collisions || [];
  const colHtml = collisions.length
    ? `<div class="br-section" style="border-color:var(--rebd);background:linear-gradient(180deg, var(--rebg), transparent 40%)">
         <header style="color:var(--re)">
           <span class="dot" style="background:var(--re);animation:pulse 1.5s ease-in-out infinite"></span>
           Collision Warnings
           <span class="n">${collisions.length}</span>
         </header>
         <div class="br-list">
           ${collisions.map(c => {
             const sev = (c.severity||'medium').toLowerCase();
             const sevColor = sev==='high'?'var(--re)':sev==='low'?'var(--am)':'var(--p2)';
             const files = (c.file_overlap||[]).slice(0,3).map(f=>`<code style="font-size:11px">${h(f)}</code>`).join(' ');
             const terms = (c.shared_terms||[]).slice(0,4).map(t=>`<span style="color:var(--te)">#${h(t)}</span>`).join(' ');
             return `<div class="br-item" style="display:flex;flex-direction:column;gap:4px;padding:10px 12px;border-left:3px solid ${sevColor}">
               <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap">
                 <span style="font-weight:600">${h(c.developer_a_name)} ↔ ${h(c.developer_b_name)}</span>
                 <span style="font-family:var(--mono);font-size:11px;color:var(--tx2)">cos=${(c.cosine_similarity||0).toFixed(2)}</span>
                 <span style="background:${sevColor};color:var(--bg);padding:1px 6px;border-radius:4px;font-size:10px;font-weight:700;text-transform:uppercase">${h(sev)}</span>
               </div>
               <div style="font-size:12px;color:var(--tx2);line-height:1.5">
                 <span style="color:var(--tx3)">${h(c.artifact_a_type)}:</span> ${h(c.artifact_a_summary || '—')}<br>
                 <span style="color:var(--tx3)">${h(c.artifact_b_type)}:</span> ${h(c.artifact_b_summary || '—')}
               </div>
               ${files||terms ? `<div style="font-size:11px;color:var(--tx3);display:flex;gap:12px;flex-wrap:wrap">${files}${terms}</div>` : ''}
             </div>`;
           }).join('')}
         </div>
       </div>`
    : '';

  document.getElementById('br-content').innerHTML = `
    ${d.headline?`<div class="br-headline">${h(d.headline)}</div>`:''}
    <div class="br-stat-row">
      <span class="br-stat"><b>${d.developer_count||0}</b>devs active</span>
      <span class="br-stat"><b>${d.artifact_count||0}</b>artifacts</span>
      <span class="br-stat"><b>${(d.shipped||[]).length}</b>shipped</span>
      <span class="br-stat"><b>${(d.in_flight||[]).length}</b>in flight</span>
      <span class="br-stat"><b>${(d.bottlenecks||[]).length}</b>blockers</span>
      ${collisions.length?`<span class="br-stat" style="color:var(--re)"><b>${collisions.length}</b>collisions</span>`:''}
      <span class="br-refresh" onclick="renderBrief()">↻ refresh</span>
    </div>
    ${colHtml}
    <div class="br-section shipped">
      <header><span class="dot"></span>Shipped<span class="n">${(d.shipped||[]).length}</span></header>
      ${row(d.shipped)}
    </div>
    <div class="br-section inflight">
      <header><span class="dot"></span>In Flight<span class="n">${(d.in_flight||[]).length}</span></header>
      ${row(d.in_flight)}
    </div>
    <div class="br-section bottlenecks">
      <header><span class="dot"></span>Bottlenecks<span class="n">${(d.bottlenecks||[]).length}</span></header>
      ${row(d.bottlenecks)}
    </div>
    <div class="br-section unresolved">
      <header><span class="dot"></span>Unresolved Questions<span class="n">${(d.unresolved_questions||[]).length}</span></header>
      ${row(d.unresolved_questions)}
    </div>`;
}

/* ══ Initiatives View ══════════════════════════════════════════════════ */
const IN = { items: [], meta: null, days: 7 };
// Stable palette for initiative coloring (consumed by Swarm too)
const IN_PALETTE = [
  'oklch(72% .175 165)', 'oklch(70% .200 280)', 'oklch(78% .160 75)',
  'oklch(72% .195 300)', 'oklch(80% .145 195)', 'oklch(65% .195 25)',
  'oklch(74% .160 110)', 'oklch(70% .180 320)',
];
function inColorFor(id){
  if(!id)return 'var(--tx3)';
  let hash=0;for(const c of id)hash=((hash<<5)-hash)+c.charCodeAt(0)|0;
  return IN_PALETTE[Math.abs(hash)%IN_PALETTE.length];
}

async function renderInitiatives(){
  const el=document.getElementById('content');
  el.innerHTML = `<div class="in-wrap">
    <div class="in-head">
      <h1>Initiatives</h1>
      <span class="sub">Team-level themes clustered from recent commits, standups, PRs</span>
      <span class="in-ctl">
        <label style="color:var(--tx3);font-size:11px">window</label>
        <select id="in-days" onchange="IN.days=parseInt(this.value);inLoad()">
          <option value="3" ${IN.days===3?'selected':''}>3d</option>
          <option value="7" ${IN.days===7?'selected':''}>7d</option>
          <option value="14" ${IN.days===14?'selected':''}>14d</option>
          <option value="30" ${IN.days===30?'selected':''}>30d</option>
        </select>
        <button onclick="inLoad()">↻</button>
      </span>
    </div>
    <div id="in-content"><div class="loading"><div class="spinner"></div> Clustering…</div></div>
  </div>`;
  await inLoad();
}
async function inLoad(){
  const el=document.getElementById('in-content');
  if(el)el.innerHTML=`<div class="loading"><div class="spinner"></div> Clustering…</div>`;
  try{
    const data=await api('GET',`/initiatives?days=${IN.days}`);
    IN.items = (data&&data.initiatives)||[];
    IN.meta = {
      period_start: data?.period_start,
      period_end: data?.period_end,
      artifact_count: data?.artifact_count||0,
    };
    inPaint();
    // Also refresh Swarm coloring if visible
    if(S.view==='swarm')swApplyInitiativeTint();
  }catch(e){
    if(el)el.innerHTML=`<div class="in-empty" style="color:var(--re)">Error: ${h(e.message||e)}</div>`;
  }
}
function inPaint(){
  const el=document.getElementById('in-content');
  if(!el)return;
  if(!IN.items.length){
    el.innerHTML=`<div class="in-empty">
      <div class="em-icon">◇</div>
      No initiatives yet. Approve some commits, standups, or PRs to build the team's picture.
    </div>`;
    return;
  }
  const stats = IN.meta || {};
  const totShipped = IN.items.reduce((s,i)=>s+(i.shipped||[]).length,0);
  const totFlight = IN.items.reduce((s,i)=>s+(i.in_flight||[]).length,0);
  const totBlock  = IN.items.reduce((s,i)=>s+(i.blockers||[]).length,0);
  el.innerHTML = `
    <div class="in-stat-row">
      <span class="in-stat"><b>${IN.items.length}</b>initiatives</span>
      <span class="in-stat"><b>${stats.artifact_count||0}</b>artifacts clustered</span>
      <span class="in-stat"><b>${totShipped}</b>shipped</span>
      <span class="in-stat"><b>${totFlight}</b>in flight</span>
      <span class="in-stat"><b>${totBlock}</b>blockers</span>
    </div>
    <div class="in-grid">
      ${IN.items.map(inCardHtml).join('')}
    </div>`;
}
function inCardHtml(it){
  const mom=it.momentum_score||0;
  const cls = it.risk_flag ? 'risk' : (mom>=0.4 ? 'hot' : (mom<0.15 ? 'cold':''));
  const color=inColorFor(it.initiative_id);
  const contribs=(it.contributor_names||[]).map(n=>`
    <span class="in-contrib"><span class="ini">${h(ini(n))}</span>${h(n)}</span>`).join('');
  const shipped=(it.shipped||[]).slice(0,4).map(s=>`<li>${h(s)}</li>`).join('');
  const inflight=(it.in_flight||[]).slice(0,4).map(s=>`<li>${h(s)}</li>`).join('');
  const blockers=(it.blockers||[]).slice(0,3).map(s=>`<li>${h(s)}</li>`).join('');
  const terms=(it.top_terms||[]).slice(0,3).map(t=>`<span class="in-term">${h(t)}</span>`).join('');
  return `<div class="in-card ${cls}" onclick="inOpenDetail('${h(it.initiative_id)}')"
      style="border-left-color:${color}">
    <header>
      <h3>${h(it.label)}</h3>
      <span class="in-mom" title="momentum ${mom.toFixed(2)}">${mom>=0.4?'HOT':(mom<0.15?'COLD':'ACTIVE')}</span>
    </header>
    <div class="in-meta">
      <span>${it.commit_count||0} commits</span>
      <span>${(it.contributors||[]).length} contributors</span>
      <span class="in-contribs">${contribs}</span>
    </div>
    ${shipped?`<div class="in-sec"><h4 class="shipped"><span class="dot"></span>Shipped<span class="n">${(it.shipped||[]).length}</span></h4><ul>${shipped}</ul></div>`:''}
    ${inflight?`<div class="in-sec"><h4 class="inflight"><span class="dot"></span>In Flight<span class="n">${(it.in_flight||[]).length}</span></h4><ul>${inflight}</ul></div>`:''}
    ${blockers?`<div class="in-sec blocker"><h4 class="blocker"><span class="dot"></span>Blocker<span class="n">${(it.blockers||[]).length}</span></h4><ul>${blockers}</ul></div>`:''}
    <footer>${terms}<span style="margin-left:auto">momentum ${(mom*100).toFixed(0)}%</span></footer>
  </div>`;
}
function inOpenDetail(id){
  const it=IN.items.find(x=>x.initiative_id===id);
  if(!it)return;
  const timelineHtml = (it.timeline||[]).slice(-30).reverse().map(ev=>{
    const ts = fmt(ev.at||'');
    return `<div class="in-tl-row">
      <span class="in-tl-ts">${h(ts)}</span>
      <span class="in-tl-kind ${h(ev.kind)}">${h(ev.kind.replace('_',' '))}</span>
      <span class="in-tl-text"><b>${h(ev.developer_name||ev.developer_id)}</b>${h(ev.text)}</span>
    </div>`;
  }).join('') || '<div style="color:var(--tx3);padding:14px">No timeline events.</div>';
  showMBasic('Initiative', it.label, `
    <div class="in-detail">
      <div class="in-contribs">
        ${(it.contributor_names||[]).map(n=>`<span class="in-contrib"><span class="ini">${h(ini(n))}</span>${h(n)}</span>`).join('')}
      </div>
      <div style="color:var(--tx3);font-size:11.5px;font-family:var(--mono);margin-bottom:8px">
        ${h(it.commit_count||0)} commits · momentum ${((it.momentum_score||0)*100).toFixed(0)}% · ${(it.artifact_count||0)} artifacts
        ${it.top_terms?.length?' · '+it.top_terms.map(h).join(' '):''}
      </div>
      <div class="in-timeline">${timelineHtml}</div>
    </div>
  `);
}

// Lightweight modal helper that uses the existing modal structure
function showMBasic(badge, title, bodyHtml){
  const modal=document.getElementById('modal');
  if(!modal)return;
  document.getElementById('m-badge').textContent = badge;
  document.getElementById('m-title').textContent = title;
  document.getElementById('m-body').innerHTML = bodyHtml;
  modal.hidden = false;
}

/* ══ Add developer ═════════════════════════════════════════════════════ */
function openAddDev(){
  showMBasic('team','Add Developer',`
    <div style="display:flex;flex-direction:column;gap:16px;max-width:620px">
      <div style="color:var(--tx2);font-size:13px;line-height:1.55">
        Ask the developer to run this on their machine:<br>
        <code style="display:inline-block;margin-top:6px;background:var(--sf2);border:1px solid var(--bd);border-radius:6px;padding:6px 10px;font-family:var(--mono);font-size:12px;color:var(--te)">vantage-ghost pair ${location.origin}</code><br>
        <span style="color:var(--tx3);font-size:12px">They'll get a one-line pairing code — paste it below.</span>
      </div>

      <label style="display:block;color:var(--tx2);font-size:12px;font-weight:600;letter-spacing:.3px;text-transform:uppercase">Pairing code</label>
      <textarea id="adv-code" rows="4" placeholder="Paste the base64 code the developer gave you…"
        style="width:100%;background:var(--sf2);border:1px solid var(--bd);border-radius:8px;padding:12px;font-family:var(--mono);font-size:12px;color:var(--tx);resize:vertical;outline:none"
        oninput="advPreview()"></textarea>

      <div id="adv-preview" style="display:none;background:var(--sf2);border:1px solid var(--bd);border-radius:8px;padding:12px"></div>
      <div id="adv-err" style="color:var(--re);font-size:12px;min-height:16px"></div>

      <label style="display:block;color:var(--tx2);font-size:12px;font-weight:600;letter-spacing:.3px;text-transform:uppercase;margin-top:4px">GitHub login <span style="color:var(--tx3);text-transform:none;font-weight:400">(optional — attributes PR events to this dev)</span></label>
      <input id="adv-gh" placeholder="e.g. alice-dev" style="background:var(--sf2);border:1px solid var(--bd);border-radius:6px;padding:8px 10px;font-family:var(--mono);font-size:12px;color:var(--tx);outline:none">

      <details style="color:var(--tx3);font-size:12px">
        <summary style="cursor:pointer;user-select:none;padding:6px 0">Advanced · enter fields manually</summary>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:10px">
          <input id="adv-name" placeholder="Display name (e.g. Alice)" style="background:var(--sf2);border:1px solid var(--bd);border-radius:6px;padding:8px 10px;font-size:13px;color:var(--tx);outline:none">
          <input id="adv-did" placeholder="Developer ID" style="background:var(--sf2);border:1px solid var(--bd);border-radius:6px;padding:8px 10px;font-size:13px;color:var(--tx);outline:none">
          <input id="adv-tok" placeholder="vsub_… token" style="grid-column:1/-1;background:var(--sf2);border:1px solid var(--bd);border-radius:6px;padding:8px 10px;font-family:var(--mono);font-size:12px;color:var(--tx);outline:none">
          <input id="adv-sid" placeholder="Subscriber ID (optional, for live-probe)" style="grid-column:1/-1;background:var(--sf2);border:1px solid var(--bd);border-radius:6px;padding:8px 10px;font-family:var(--mono);font-size:12px;color:var(--tx);outline:none">
        </div>
      </details>

      <div style="display:flex;justify-content:flex-end;gap:10px;margin-top:4px">
        <button type="button" onclick="closeModal()" style="background:transparent;color:var(--tx2);border:1px solid var(--bd);border-radius:8px;padding:8px 16px;font-size:13px;cursor:pointer">Cancel</button>
        <button type="button" id="adv-submit" onclick="submitAddDev()" style="background:var(--p);color:var(--bg);border:none;border-radius:8px;padding:8px 20px;font-size:13px;font-weight:600;cursor:pointer">Add developer</button>
      </div>
    </div>`);
  setTimeout(()=>document.getElementById('adv-code')?.focus(),30);
}

let _advPreviewTimer=null;
function advPreview(){
  clearTimeout(_advPreviewTimer);
  _advPreviewTimer=setTimeout(async()=>{
    const code=document.getElementById('adv-code')?.value.trim();
    const prev=document.getElementById('adv-preview');
    const err=document.getElementById('adv-err');
    if(!prev||!err)return;
    err.textContent='';
    if(!code){prev.style.display='none';prev.innerHTML='';return}
    try{
      const r=await fetch('/ui/api/pair/decode',{
        method:'POST',
        headers:{'Authorization':'Bearer '+S.token,'Content-Type':'application/json'},
        body:JSON.stringify({pairing_code:code}),
      });
      if(!r.ok){
        const j=await r.json().catch(()=>({}));
        prev.style.display='none';
        err.textContent=j.detail||'Could not decode this code';
        return;
      }
      const data=await r.json();
      prev.style.display='block';
      prev.innerHTML=`
        <div style="color:var(--em);font-size:12px;font-weight:600;letter-spacing:.3px;text-transform:uppercase;margin-bottom:8px">✓ Valid code</div>
        <div style="display:grid;grid-template-columns:auto 1fr;gap:6px 14px;font-size:13px;color:var(--tx2)">
          <span style="color:var(--tx3)">Name</span><span style="color:var(--tx)">${h(data.name||'(unspecified)')}</span>
          <span style="color:var(--tx3)">Developer ID</span><span style="font-family:var(--mono);font-size:12px;color:var(--tx)">${h(data.developer_id)}</span>
          ${data.github_login?`<span style="color:var(--tx3)">GitHub</span><span style="font-family:var(--mono);font-size:12px;color:var(--te)">${h(data.github_login)}</span>`:''}
          ${data.receive_url?`<span style="color:var(--tx3)">From</span><span style="font-family:var(--mono);font-size:12px;color:var(--tx2)">${h(data.receive_url)}</span>`:''}
        </div>`;
      // Prefill the gh input if the pairing code carried a login.
      const ghIn=document.getElementById('adv-gh');
      if(ghIn && !ghIn.value && data.github_login)ghIn.value=data.github_login;
    }catch(e){
      prev.style.display='none';
      err.textContent='Network error — try again';
    }
  },250);
}

async function submitAddDev(){
  const code=document.getElementById('adv-code')?.value.trim();
  const name=document.getElementById('adv-name')?.value.trim();
  const did=document.getElementById('adv-did')?.value.trim();
  const tok=document.getElementById('adv-tok')?.value.trim();
  const sid=document.getElementById('adv-sid')?.value.trim();
  const gh=document.getElementById('adv-gh')?.value.trim();
  const err=document.getElementById('adv-err');
  const btn=document.getElementById('adv-submit');
  if(err)err.textContent='';

  let body;
  if(code){body={pairing_code:code, name:name||undefined, github_login:gh||undefined}}
  else if(did&&tok){body={developer_id:did, name:name||did, token:tok, subscriber_id:sid||'', github_login:gh||''}}
  else{if(err)err.textContent='Paste a pairing code, or fill in Developer ID + token.';return}

  if(btn){btn.disabled=true;btn.textContent='Adding…'}
  try{
    const r=await fetch('/ui/api/developers/add',{
      method:'POST',
      headers:{'Authorization':'Bearer '+S.token,'Content-Type':'application/json'},
      body:JSON.stringify(body),
    });
    if(!r.ok){
      const j=await r.json().catch(()=>({}));
      if(err)err.textContent=j.detail||'Failed to add developer';
      if(btn){btn.disabled=false;btn.textContent='Add developer'}
      return;
    }
    const j=await r.json().catch(()=>({}));
    closeModal();
    await refreshAfterDevChange();
    if(j.reassigned_artifacts>0){
      toast?.(`${j.reassigned_artifacts} prior GitHub event(s) reassigned to this developer.`);
    }
  }catch(e){
    if(err)err.textContent='Network error';
    if(btn){btn.disabled=false;btn.textContent='Add developer'}
  }
}

async function removeDev(devId, devName){
  if(!confirm(`Remove ${devName} from your dashboard?\n\nTheir stored artifacts will be kept — this only revokes trust for new pushes.`))return;
  try{
    const r=await fetch('/ui/api/developers/'+encodeURIComponent(devId),{
      method:'DELETE',
      headers:{'Authorization':'Bearer '+S.token},
    });
    if(!r.ok){alert('Failed to remove developer');return}
    await refreshAfterDevChange();
  }catch(e){alert('Network error')}
}

async function refreshAfterDevChange(){
  const [st, devs] = await Promise.all([api('GET','/status'), api('GET','/developers')]);
  if(st)S.status=st;
  if(devs)S.developers=devs;
  renderSidebar();
  fillDevSel();
  if(S.view==='overview')renderOverview();
}

/* ══ Add repo (GitHub webhook) ═════════════════════════════════════════ */
let REPOS=[];
async function reposLoad(){
  const list=await api('GET','/repos');
  REPOS=list||[];
  renderReposSidebar();
}
function renderReposSidebar(){
  const el=document.getElementById('sb-repos');
  if(!el)return;
  if(!REPOS.length){
    el.innerHTML=`<div style="color:var(--tx3);font-size:11px;padding:4px 2px">No repos watched yet.</div>`;
    return;
  }
  el.innerHTML=REPOS.map(r=>{
    const last=r.last_event_at?ago(r.last_event_at):'never';
    const live=r.last_event_at && (Date.now()-new Date(r.last_event_at.endsWith('Z')?r.last_event_at:r.last_event_at+'Z').getTime()) < 86400_000;
    return `<div class="sb-item" title="${h(r.slug)} · ${r.event_count} events · last ${h(last)}" style="cursor:default">
      <div class="sb-av ${live?'on':''}" style="font-size:9px">GH</div>
      <span class="sb-name" style="font-family:var(--mono);font-size:12px">${h(r.slug)}</span>
      <span class="sb-n">${r.event_count}</span>
      <button type="button" title="Stop watching" onclick="removeRepo('${h(r.slug)}');event.stopPropagation()" style="background:transparent;border:none;color:var(--tx3);cursor:pointer;padding:0 4px;font-size:14px">×</button>
    </div>`;
  }).join('');
}

function openAddRepo(){
  showMBasic('github','Watch a GitHub Repo',`
    <div style="display:flex;flex-direction:column;gap:14px;max-width:620px">
      <div style="color:var(--tx2);font-size:13px;line-height:1.55">
        Enter a repo like <code style="font-family:var(--mono);color:var(--te)">owner/name</code>.
        We'll generate a webhook secret you paste into GitHub — no org token needed.
      </div>
      <input id="rpo-slug" placeholder="acme/payments" style="background:var(--sf2);border:1px solid var(--bd);border-radius:8px;padding:10px 12px;font-family:var(--mono);font-size:13px;color:var(--tx);outline:none">
      <div id="rpo-err" style="color:var(--re);font-size:12px;min-height:16px"></div>
      <div id="rpo-result" style="display:none"></div>
      <div style="display:flex;justify-content:flex-end;gap:10px">
        <button type="button" onclick="closeModal()" style="background:transparent;color:var(--tx2);border:1px solid var(--bd);border-radius:8px;padding:8px 16px;font-size:13px;cursor:pointer">Cancel</button>
        <button type="button" id="rpo-go" onclick="submitAddRepo()" style="background:var(--te);color:var(--bg);border:none;border-radius:8px;padding:8px 20px;font-size:13px;font-weight:600;cursor:pointer">Generate webhook</button>
      </div>
    </div>`);
  setTimeout(()=>document.getElementById('rpo-slug')?.focus(),30);
}

async function submitAddRepo(){
  const slug=document.getElementById('rpo-slug')?.value.trim();
  const err=document.getElementById('rpo-err');
  const btn=document.getElementById('rpo-go');
  if(err)err.textContent='';
  if(!slug){if(err)err.textContent='Enter owner/repo';return}
  if(btn){btn.disabled=true;btn.textContent='Generating…'}
  try{
    const r=await fetch('/ui/api/repos/add',{
      method:'POST',
      headers:{'Authorization':'Bearer '+S.token,'Content-Type':'application/json'},
      body:JSON.stringify({slug}),
    });
    if(!r.ok){
      const j=await r.json().catch(()=>({}));
      if(err)err.textContent=j.detail||'Failed to register repo';
      if(btn){btn.disabled=false;btn.textContent='Generate webhook'}
      return;
    }
    const d=await r.json();
    const result=document.getElementById('rpo-result');
    if(result){
      result.style.display='block';
      result.innerHTML=`
        <div style="background:var(--sf2);border:1px solid var(--embd);border-radius:8px;padding:16px;display:flex;flex-direction:column;gap:12px">
          <div style="color:var(--em);font-size:12px;font-weight:600;letter-spacing:.3px;text-transform:uppercase">✓ Webhook ready — paste into GitHub Settings</div>
          <div style="display:grid;grid-template-columns:auto 1fr;gap:8px 14px;font-size:13px;color:var(--tx2);align-items:center">
            <span style="color:var(--tx3)">Payload URL</span>
            <code style="font-family:var(--mono);font-size:12px;color:var(--tx);background:var(--sf3);padding:4px 8px;border-radius:4px;word-break:break-all">${h(d.webhook_url)}</code>
            <span style="color:var(--tx3)">Content type</span>
            <code style="font-family:var(--mono);font-size:12px;color:var(--tx)">${h(d.content_type)}</code>
            <span style="color:var(--tx3)">Secret</span>
            <code style="font-family:var(--mono);font-size:12px;color:var(--te);background:var(--sf3);padding:4px 8px;border-radius:4px;word-break:break-all;user-select:all">${h(d.secret)}</code>
            <span style="color:var(--tx3)">Events</span>
            <span style="font-size:12px;color:var(--tx2)">${d.recommended_events.join(', ')}</span>
          </div>
          <div style="font-size:12px;color:var(--tx3);line-height:1.5">
            <strong style="color:var(--am)">Save the secret now</strong> — it won't be shown again. Open the GitHub Settings page below, click <em>Add webhook</em>, and paste the three fields above. Choose "Let me select individual events" and tick the listed ones.
          </div>
          <div style="display:flex;gap:10px;flex-wrap:wrap">
            <a href="${h(d.settings_url)}" target="_blank" rel="noopener" style="background:var(--te);color:var(--bg);text-decoration:none;border-radius:6px;padding:8px 14px;font-size:12px;font-weight:600">Open GitHub Settings →</a>
            <button type="button" onclick="copyToClipboard('${h(d.secret)}',this)" style="background:transparent;color:var(--tx2);border:1px solid var(--bd);border-radius:6px;padding:8px 14px;font-size:12px;cursor:pointer">Copy secret</button>
            <button type="button" onclick="copyToClipboard('${h(d.webhook_url)}',this)" style="background:transparent;color:var(--tx2);border:1px solid var(--bd);border-radius:6px;padding:8px 14px;font-size:12px;cursor:pointer">Copy URL</button>
            <button type="button" onclick="closeModal();reposLoad()" style="background:var(--pbg);color:var(--p2);border:1px solid var(--pbd);border-radius:6px;padding:8px 14px;font-size:12px;cursor:pointer;margin-left:auto">Done</button>
          </div>
        </div>`;
    }
    if(btn)btn.style.display='none';
    await reposLoad();
  }catch(e){
    if(err)err.textContent='Network error';
    if(btn){btn.disabled=false;btn.textContent='Generate webhook'}
  }
}

async function removeRepo(slug){
  if(!confirm(`Stop watching ${slug}?\n\nRemember to also delete the webhook on GitHub's side (Settings → Webhooks).`))return;
  try{
    const r=await fetch('/ui/api/repos/'+slug.split('/').map(encodeURIComponent).join('/'),{
      method:'DELETE',
      headers:{'Authorization':'Bearer '+S.token},
    });
    if(!r.ok){alert('Failed to remove repo');return}
    await reposLoad();
  }catch(e){alert('Network error')}
}

function copyToClipboard(text, btn){
  navigator.clipboard?.writeText(text).then(()=>{
    if(btn){const old=btn.textContent;btn.textContent='Copied ✓';setTimeout(()=>{btn.textContent=old},1200)}
  }).catch(()=>{});
}

// ── Swarm initiative tint overlay ────────────────────────────────────────
function swApplyInitiativeTint(){
  // Build dev → initiative mapping from IN.items (first-match wins per dev)
  const devInit = {};
  for(const i of (IN.items||[])){
    for(const d of (i.contributors||[])){
      if(!devInit[d])devInit[d]=i.initiative_id;
    }
  }
  for(const did in devInit){
    const node=document.querySelector(`.sw-node[data-id="${CSS.escape('ghost:'+did)}"]`);
    if(!node)continue;
    const ring=node.querySelector('.sw-ring');
    const color=inColorFor(devInit[did]);
    if(ring){ring.style.stroke=color}
    // Also tint the disk border subtly if the ghost is not online (otherwise online pulse wins)
    const disk=node.querySelector('.sw-disk');
    if(disk && !node.classList.contains('online')){disk.style.stroke=color}
  }
}

// Refresh initiatives + Swarm tint periodically so coloring stays fresh
setInterval(()=>{if(S.token)inLoad().catch(()=>{})}, 180_000);

/* ══ Shared Resolutions View ═══════════════════════════════════════════ */
const RZ = { items: [], openId: null, query: '' };

/* ══ Engineering Threads View ══════════════════════════════════════════ */
const TH = { items: [], hours: 72, openKey: null };

async function renderThreads(){
  const el=document.getElementById('content');
  el.innerHTML = `
    <div class="ph">
      <div class="ph-title">Engineering Threads</div>
      <div class="ph-sub">PRs, AI reasoning, and CI threaded by branch · commit</div>
    </div>
    <div style="display:flex;gap:12px;margin:0 0 16px;align-items:center">
      <label style="color:var(--tx3);font-size:12px">Window:</label>
      <select onchange="TH.hours=parseInt(this.value);thLoad()" style="background:var(--sf2);border:1px solid var(--bd);border-radius:6px;padding:6px 10px;color:var(--tx);font-size:12px">
        <option value="24" ${TH.hours===24?'selected':''}>24 hours</option>
        <option value="72" ${TH.hours===72?'selected':''}>3 days</option>
        <option value="168" ${TH.hours===168?'selected':''}>1 week</option>
        <option value="720" ${TH.hours===720?'selected':''}>30 days</option>
      </select>
      <button onclick="thLoad()" style="background:transparent;color:var(--tx2);border:1px solid var(--bd);border-radius:6px;padding:6px 12px;font-size:12px;cursor:pointer">Refresh</button>
    </div>
    <div id="th-list" class="loading"><div class="spinner"></div> Threading…</div>`;
  document.getElementById('init-load').hidden=true;
  await thLoad();
}

async function thLoad(){
  const data=await api('GET',`/threads?hours=${TH.hours}&limit=50`);
  TH.items=(data&&data.threads)||[];
  renderThreadsList();
}

function renderThreadsList(){
  const el=document.getElementById('th-list');
  if(!el)return;
  if(!TH.items.length){
    el.className='';
    el.innerHTML=`<div class="empty"><div class="empty-ico">🧵</div><div class="empty-ttl">No engineering threads in this window</div><div class="empty-txt">Threads appear when a PR, commit report, or draft shares a branch or commit SHA.</div></div>`;
    return;
  }
  el.className='';
  el.innerHTML=TH.items.map(t=>thCard(t)).join('');
}

function thCard(t){
  const kinds=t.artifact_types||[];
  const kindBadges=kinds.map(k=>badge(k)).join(' ');
  const open=TH.openKey===t.thread_key;
  const items=t.items||[];
  const latestFollowup=(items.find(i=>i.followup_summary)||{});
  const followupHtml=latestFollowup.followup_summary?`
    <div style="margin-top:10px;padding:10px 12px;background:var(--tebg);border-left:3px solid var(--te);border-radius:6px;font-size:12px;color:var(--tx);line-height:1.5">
      <span style="color:var(--te);font-weight:600;letter-spacing:.3px;text-transform:uppercase;font-size:10px">● Live context</span><br>
      ${h(latestFollowup.followup_summary)}
    </div>`:'';
  const bodyHtml=open?`
    <div style="margin-top:12px;border-top:1px solid var(--bd);padding-top:12px;display:flex;flex-direction:column;gap:8px">
      ${items.map(it=>`
        <div style="display:flex;align-items:flex-start;gap:12px;padding:8px 10px;border-radius:6px;background:var(--sf2);cursor:${it.approval_id?'pointer':'default'}"
             ${it.approval_id?`onclick="openFromAct('${h(it.developer_id)}','${h(it.approval_id)}')"`:''}>
          <div style="width:36px;flex-shrink:0;text-align:center">${badge(it.channel||it.artifact_type)}</div>
          <div style="flex:1;min-width:0">
            <div style="font-size:13px;color:var(--tx);margin-bottom:2px">${h(it.summary||'(no summary)')}</div>
            <div style="font-size:11px;color:var(--tx3);display:flex;gap:10px;flex-wrap:wrap">
              <span>${h(it.developer_name)}</span>
              <span>${ago(it.received_at)}</span>
              ${it.pr_number?`<span>PR #${it.pr_number}</span>`:''}
              ${it.url?`<a href="${h(it.url)}" target="_blank" rel="noopener" style="color:var(--te);text-decoration:none" onclick="event.stopPropagation()">↗ GitHub</a>`:''}
            </div>
            ${it.followup_summary?`<div style="font-size:11px;color:var(--te);margin-top:4px">● ${h(it.followup_summary)}</div>`:''}
          </div>
        </div>`).join('')}
    </div>`:'';
  return `
    <div style="background:var(--sf);border:1px solid var(--bd);border-radius:12px;padding:16px 18px;margin-bottom:12px;transition:border-color .2s" onclick="thToggle('${h(t.thread_key)}')" style="cursor:pointer">
      <div style="display:flex;align-items:center;gap:12px;cursor:pointer">
        <div style="flex:1;min-width:0">
          <div style="font-size:14px;font-weight:600;color:var(--tx);line-height:1.4">${h(t.label)}</div>
          <div style="font-size:11px;color:var(--tx3);margin-top:4px;display:flex;gap:14px;flex-wrap:wrap;font-family:var(--mono)">
            ${t.branch?`<span>⎇ ${h(t.branch)}</span>`:''}
            ${t.commit_sha?`<span>${h(t.commit_sha.slice(0,10))}</span>`:''}
            ${t.repos.length?`<span>${h(t.repos.join(', '))}</span>`:''}
            <span style="color:var(--tx2)">${t.contributors.length} dev${t.contributors.length===1?'':'s'}</span>
            <span>${ago(t.latest_at)}</span>
          </div>
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap">${kindBadges}</div>
        <div style="color:var(--tx3);font-size:16px;transform:${open?'rotate(90deg)':'none'};transition:transform .2s">›</div>
      </div>
      ${followupHtml}
      ${bodyHtml}
    </div>`;
}

function thToggle(key){
  TH.openKey = (TH.openKey===key?null:key);
  renderThreadsList();
}

/* ══ Performance ═════════════════════════════════════════════════════ */
/* Reads /ui/api/perf (manager-token gated JSON summary of the live
   Prometheus registry) and renders a card per subsystem with p50/p95/p99
   plus relevant counters. Auto-refreshes every 10s while the view is open.
   Explicitly NOT trying to replace Grafana — this is the "is anything on
   fire right now" at-a-glance surface. */
let PERF_TIMER=null;
const PERF_LABELS={
  http:{title:'HTTP requests',sub:'All FastAPI endpoints (replica)'},
  probe:{title:'Live probes',sub:'Replica → ghost WS round-trip'},
  llm:{title:'LLM calls',sub:'Manager-agent + subscriber-agent'},
  qdrant:{title:'Qdrant ops',sub:'Vector search + upserts'},
  embedder:{title:'Embedder',sub:'Text → vector (Ollama / OpenAI)'},
  tool_call:{title:'Agent tool calls',sub:'Manager-agent ≤12 tools'},
};

async function renderPerf(){
  const el=document.getElementById('content');
  el.innerHTML=`
    <div class="ph">
      <div class="ph-title">Performance</div>
      <div class="ph-sub">p50/p95/p99 across the replica hot paths · auto-refresh 10s</div>
    </div>
    <div style="display:flex;gap:12px;margin:0 0 16px;align-items:center">
      <button onclick="perfLoad()" style="background:transparent;color:var(--tx2);border:1px solid var(--bd);border-radius:6px;padding:6px 12px;font-size:12px;cursor:pointer">↻ Refresh</button>
      <span id="perf-stale" style="color:var(--tx3);font-size:11px"></span>
    </div>
    <div id="perf-grid" class="loading"><div class="spinner"></div> Reading registry…</div>`;
  document.getElementById('init-load').hidden=true;
  await perfLoad();
  if(PERF_TIMER)clearInterval(PERF_TIMER);
  PERF_TIMER=setInterval(()=>{
    if(S.view==='perf')perfLoad();
    else{clearInterval(PERF_TIMER);PERF_TIMER=null;}
  },10000);
}

async function perfLoad(){
  const data=await api('GET','/perf');
  const grid=document.getElementById('perf-grid');
  if(!grid)return;
  if(!data){
    grid.className='';
    grid.innerHTML=`<div class="empty"><div class="empty-ico">⚠</div><div class="empty-ttl">No perf data</div><div class="empty-txt">The /ui/api/perf endpoint returned nothing. Check that the manager token is valid.</div></div>`;
    return;
  }
  grid.className='';
  const stamp=document.getElementById('perf-stale');
  if(stamp)stamp.textContent='updated '+new Date().toLocaleTimeString();
  const cards=Object.keys(PERF_LABELS).map(k=>perfCard(k,data[k]||{})).join('');
  grid.innerHTML=`
    <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:14px">${cards}</div>
    <div style="margin-top:28px">
      <div style="font-size:13px;font-weight:600;color:var(--tx);margin-bottom:10px;letter-spacing:.3px">Total counters</div>
      ${perfCountersBlock(data.counters||{})}
    </div>`;
}

function perfCard(key,stats){
  const meta=PERF_LABELS[key]||{title:key,sub:''};
  const hasData=Number.isFinite(stats.count)&&stats.count>0;
  const fmt=v=>v==null?'—':(v>=1000?(v/1000).toFixed(2)+'s':Math.round(v)+'ms');
  const p50Class=_perfBand(stats.p50,key);
  const p95Class=_perfBand(stats.p95,key);
  const p99Class=_perfBand(stats.p99,key);
  return `
    <div style="background:var(--sf);border:1px solid var(--bd);border-radius:12px;padding:16px 18px">
      <div style="display:flex;align-items:baseline;justify-content:space-between;margin-bottom:10px">
        <div>
          <div style="font-size:13px;font-weight:600;color:var(--tx)">${h(meta.title)}</div>
          <div style="font-size:11px;color:var(--tx3);margin-top:2px">${h(meta.sub)}</div>
        </div>
        <div style="font-size:11px;color:var(--tx3);font-family:var(--mono)">${hasData?(stats.count+' obs'):'no data'}</div>
      </div>
      <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:8px">
        ${_perfQuantileBox('p50',fmt(stats.p50),p50Class)}
        ${_perfQuantileBox('p95',fmt(stats.p95),p95Class)}
        ${_perfQuantileBox('p99',fmt(stats.p99),p99Class)}
      </div>
      ${stats.avg!=null?`<div style="margin-top:8px;font-size:11px;color:var(--tx3);font-family:var(--mono)">avg ${fmt(stats.avg)}</div>`:''}
    </div>`;
}

function _perfQuantileBox(label,val,band){
  const color=band==='slow'?'var(--re)':band==='warn'?'var(--am)':'var(--tx)';
  return `<div style="background:var(--sf2);border-radius:8px;padding:8px 10px;text-align:center">
    <div style="font-size:10px;color:var(--tx3);letter-spacing:.3px;text-transform:uppercase">${label}</div>
    <div style="font-size:15px;font-weight:600;font-family:var(--mono);color:${color};margin-top:2px">${val}</div>
  </div>`;
}

/* Rough per-subsystem warn/slow thresholds in ms. Deliberately coarse —
   operators tune via Grafana; this is only a visual nudge in the SPA. */
const _PERF_THRESHOLDS={
  http:{warn:250,slow:1000},
  probe:{warn:1000,slow:2500},
  llm:{warn:3000,slow:10000},
  qdrant:{warn:100,slow:500},
  embedder:{warn:250,slow:1000},
  tool_call:{warn:500,slow:2000},
};
function _perfBand(ms,key){
  if(ms==null)return'';
  const t=_PERF_THRESHOLDS[key];if(!t)return'';
  if(ms>=t.slow)return'slow';
  if(ms>=t.warn)return'warn';
  return'';
}

function perfCountersBlock(c){
  const row=(lbl,v)=>`
    <div style="display:flex;justify-content:space-between;padding:8px 12px;border-bottom:1px solid var(--bd)">
      <span style="font-size:12px;color:var(--tx2)">${h(lbl)}</span>
      <span style="font-size:12px;font-family:var(--mono);color:var(--tx)">${Number(v||0).toLocaleString()}</span>
    </div>`;
  return `<div style="background:var(--sf);border:1px solid var(--bd);border-radius:10px;overflow:hidden">
    ${row('HTTP requests',c.http_requests)}
    ${row('Artifacts received',c.artifacts_received)}
    ${row('Probe requests',c.probe_requests)}
    ${row('Timeline requests',c.timeline_requests)}
    ${row('Dashboard requests',c.dashboard_requests)}
    ${row('LLM calls',c.llm_calls)}
    ${row('Agent tool calls',c.agent_tool_calls)}
  </div>`;
}

async function renderResolutions(){
  const el=document.getElementById('content');
  el.innerHTML = `<div class="rz-wrap">
    <div class="rz-head">
      <h1>Shared Resolutions</h1>
      <span class="sub">Struggle-then-success patterns pooled across the team</span>
    </div>
    <div class="rz-searchbar">
      <input id="rz-q" type="text" placeholder="search error signatures, fixes…" value="${h(RZ.query)}" onkeydown="if(event.key==='Enter')rzLoad()"/>
      <button onclick="rzLoad()">Search</button>
    </div>
    <div id="rz-list"></div>
  </div>`;
  await rzLoad();
  document.getElementById('rz-q')?.focus();
}
async function rzLoad(){
  const qEl=document.getElementById('rz-q');
  RZ.query = qEl?qEl.value.trim():'';
  const listEl=document.getElementById('rz-list');
  listEl.innerHTML = `<div class="loading"><div class="spinner"></div> Loading…</div>`;
  try{
    const params = new URLSearchParams({limit:'60'});
    if(RZ.query)params.set('q', RZ.query);
    const data=await api('GET',`/resolutions?${params}`);
    RZ.items = (data&&data.items)||[];
    rzPaint();
  }catch(e){
    listEl.innerHTML=`<div class="rz-empty" style="color:var(--re)">Error: ${h(e.message||e)}</div>`;
  }
}
function rzPaint(){
  const el=document.getElementById('rz-list');
  if(!el)return;
  if(!RZ.items.length){
    el.innerHTML = `<div class="rz-empty">
      <div class="em-icon">⟐</div>
      No resolutions yet. When a dev's agent fights an error and wins, Vantage will capture the fix here.
      ${RZ.query?`<br><br>No matches for "${h(RZ.query)}".`:''}
    </div>`;
    return;
  }
  el.innerHTML = RZ.items.map((it,i)=>{
    const r = it.resolution||{};
    const open = (RZ.openId===it.approval_id);
    const files = (r.files_touched||[]).map(f=>`<span class="rz-chip">${h(f)}</span>`).join('');
    const tools = (r.tools_used||[]).map(t=>`<span class="rz-chip">${h(t)}</span>`).join('');
    const scoreTxt = it.score!=null?`<span class="rz-chip">${(it.score*100).toFixed(0)}% match</span>`:'';
    return `<div class="rz-card ${open?'open':''}" onclick="rzToggle('${h(it.approval_id||i)}')">
      <header>
        <span class="rz-attempts">×${r.attempt_count||'?'}</span>
        <span class="rz-sig">${h(r.error_signature||'(no signature)')}</span>
        <span class="rz-who"><span class="rz-dot"></span>${h(it.developer_name||it.developer_id||'?')}</span>
        <span class="rz-ts">${h(fmt(it.received_at))}</span>
      </header>
      ${open?`<div class="rz-body">
        <div class="rz-fix"><b>FIX</b>${h(r.fix_summary||'(no summary)')}</div>
        ${r.fix_details?`<div class="rz-sample">${h(r.fix_details)}</div>`:''}
        ${r.error_sample?`<div style="margin-top:10px"><div style="font-size:11px;color:var(--tx3);text-transform:uppercase;letter-spacing:.05em;margin-bottom:4px">failing output sample</div><div class="rz-sample">${h(r.error_sample)}</div></div>`:''}
        <div class="rz-meta">
          ${scoreTxt}
          ${r.repo?`<span><b>repo:</b>${h(r.repo)}</span>`:''}
          ${files?`<span><b>files:</b>${files}</span>`:''}
          ${tools?`<span><b>tools:</b>${tools}</span>`:''}
        </div>
      </div>`:''}
    </div>`;
  }).join('');
}
function rzToggle(id){
  RZ.openId = (RZ.openId===id)?null:id;
  rzPaint();
}

/* ══ Consolidated Views ═════════════════════════════════════════════ */

async function renderInsights(){
  const el = document.getElementById('content');
  el.innerHTML = '<div class="ph"><div class="ph-title">Insights</div><div class="ph-sub">Daily brief, initiatives, resolutions & threads</div></div><div id="ins-tabs" class="ins-tabs"></div><div id="ins-panel" class="ins-panel"></div>';
  const tabs = ['brief','initiatives','resolutions','threads'];
  const labels = {brief:'Daily Brief', initiatives:'Initiatives', resolutions:'Resolutions', threads:'Threads'};
  const icons = {brief:'📑', initiatives:'◇', resolutions:'◇', threads:'⎋'};
  document.getElementById('ins-tabs').innerHTML = tabs.map(t=>`<button class="ins-tab ${INS.t===t?'active':''}" data-tab="${t}"><span>${icons[t]}</span>${labels[t]}</button>`).join('');
  tabs.forEach(t=>document.querySelector(`[data-tab="${t}"]`)?.addEventListener('click',()=>{INS.t=t; renderInsightsTab(t); document.querySelectorAll('.ins-tab').forEach(b=>b.classList.toggle('active',b.dataset.tab===t));}));
  renderInsightsTab(INS.t||'brief');
}

const INS = { t:'brief' };

async function renderInsightsTab(t){
  const panel = document.getElementById('ins-panel');
  if(t==='brief'){ await renderBrief(); return; }
  if(t==='initiatives'){ await renderInitiatives(); return; }
  if(t==='resolutions'){ await renderResolutions(); return; }
  if(t==='threads'){ await renderThreads(); return; }
  panel.innerHTML = '<div class="ph"><div class="ph-sub">Unknown tab</div></div>';
}

async function renderActivity(){
  const el = document.getElementById('content');
  el.innerHTML = '<div class="ph"><div class="ph-title">Activity</div><div class="ph-sub">Team map + live agent activity</div></div><div id="act-tabs" class="ins-tabs"></div><div id="act-panel" class="ins-panel"></div>';
  const tabs = ['swarm','wiretap'];
  const labels = {swarm:'Team Map', wiretap:'Agent Activity'};
  const icons = {swarm:'⬡', wiretap:'≡'};
  document.getElementById('act-tabs').innerHTML = tabs.map(t=>`<button class="ins-tab ${ACT.t===t?'active':''}" data-tab="${t}"><span>${icons[t]}</span>${labels[t]}</button>`).join('');
  tabs.forEach(t=>document.querySelector(`[data-tab="${t}"]`)?.addEventListener('click',()=>{ACT.t=t; renderActivityTab(t); document.querySelectorAll('#act-tabs .ins-tab').forEach(b=>b.classList.toggle('active',b.dataset.tab===t));}));
  renderActivityTab(ACT.t||'swarm');
}

const ACT = { t:'swarm' };

async function renderActivityTab(t){
  const panel = document.getElementById('act-panel');
  if(t==='swarm'){ await renderSwarm(); return; }
  if(t==='wiretap'){ await renderWiretap(); return; }
  panel.innerHTML = '<div class="ph"><div class="ph-sub">Unknown tab</div></div>';
}

/* ══ Cmd+K Command Palette ═════════════════════════════════════════════ */
const PAL = { items: [], filtered: [], sel: 0, query: '' };

function palItems(){
  const base = [
    {label:'Overview', cat:'view', ico:'◫', run:()=>nav('overview')},
    {label:'Insights', cat:'view', ico:'◇', run:()=>nav('insights')},
    {label:'Activity', cat:'view', ico:'≡', run:()=>nav('activity')},
    {label:'Performance', cat:'view', ico:'꩜', run:()=>nav('perf')},
    {label:'Semantic Search', cat:'view', ico:'⌕', run:()=>nav('search')},
    {label:'Broadcast to Ghosts', cat:'action', ico:'📡', run:()=>{closePalette();openConverse()}},
    {label:'Ask AI', cat:'action', ico:'🤖', run:()=>{closePalette();openQuery()}},
    {label:'Refresh dashboard', cat:'action', ico:'↻', run:()=>manualRefresh()},
    {label:'Sign out', cat:'action', ico:'⎋', run:()=>logout()},
  ];
  for(const d of (S.developers||[])){
    base.push({label:d.name||d.developer_id, cat:'dev · '+d.developer_id, ico:ini(d.name), run:()=>nav(d.developer_id)});
  }
  return base;
}
function openPalette(){
  const el=document.getElementById('palette');
  if(!el)return;
  PAL.items = palItems();
  PAL.query='';PAL.sel=0;
  palFilter('');
  el.classList.add('open');
  setTimeout(()=>document.getElementById('pal-in')?.focus(),20);
}
function closePalette(){document.getElementById('palette')?.classList.remove('open')}
function palFilter(q){
  PAL.query=q;
  const lo=q.toLowerCase().trim();
  if(!lo)PAL.filtered=PAL.items.slice(0,30);
  else{
    PAL.filtered=PAL.items.filter(it=>{
      return it.label.toLowerCase().includes(lo) || (it.cat||'').toLowerCase().includes(lo);
    }).slice(0,30);
  }
  if(PAL.sel>=PAL.filtered.length)PAL.sel=0;
  palPaint();
}
function palPaint(){
  const el=document.getElementById('pal-list');
  if(!el)return;
  if(!PAL.filtered.length){
    el.innerHTML = `<div class="pal-empty">No matches</div>`;
    return;
  }
  el.innerHTML = PAL.filtered.map((it,i)=>`
    <div class="pal-item ${i===PAL.sel?'sel':''}" data-i="${i}"
         onmouseenter="PAL.sel=${i};palPaint()"
         onclick="palRun(${i})">
      <span class="pal-ico">${h(it.ico)}</span>
      <span class="pal-main">${h(it.label)}</span>
      <span class="pal-cat">${h(it.cat)}</span>
    </div>`).join('');
}
function palRun(i){
  const it=PAL.filtered[i];
  if(!it)return;
  closePalette();
  try{ it.run() }catch(e){ console.error(e) }
}
function palKey(e){
  if(e.key==='Escape'){e.preventDefault();closePalette();return}
  if(e.key==='ArrowDown'){e.preventDefault();PAL.sel=Math.min(PAL.filtered.length-1,PAL.sel+1);palPaint();return}
  if(e.key==='ArrowUp'){e.preventDefault();PAL.sel=Math.max(0,PAL.sel-1);palPaint();return}
  if(e.key==='Enter'){e.preventDefault();palRun(PAL.sel);return}
}

/* Global shortcut: Cmd/Ctrl+K opens the palette */
document.addEventListener('keydown', (e)=>{
  if((e.metaKey||e.ctrlKey) && (e.key==='k'||e.key==='K')){
    if(!S.token)return;
    e.preventDefault();
    openPalette();
  }
});

/* ══ Floating Manager-AI (FAB + persistent chat panel) ═══════════════ */
function showAgentFab(){
  const fab = document.getElementById('ag-fab');
  if(fab)fab.classList.remove('hidden');
}
function hideAgentFab(){
  const fab = document.getElementById('ag-fab');
  if(fab)fab.classList.add('hidden');
  closeAgentFloat();
}
function openAgentFloat(){
  const p = document.getElementById('ag-float');
  const body = document.getElementById('ag-float-body');
  if(!p || !body)return;
  p.classList.add('open');
  p.setAttribute('aria-hidden', 'false');
  if(!body.dataset.rendered){
    renderAgent();
    body.dataset.rendered = '1';
  }
  setTimeout(()=>{ document.getElementById('ag-input')?.focus(); }, 180);
}
function closeAgentFloat(){
  const p = document.getElementById('ag-float');
  if(!p)return;
  p.classList.remove('open');
  p.setAttribute('aria-hidden', 'true');
}
function toggleAgentFloat(){
  const p = document.getElementById('ag-float');
  if(!p)return;
  if(p.classList.contains('open'))closeAgentFloat();
  else openAgentFloat();
}
/* Alt+A toggles the panel; Esc closes it when input isn't the target. */
document.addEventListener('keydown', (e)=>{
  if(e.altKey && (e.key==='a' || e.key==='A')){
    if(!S.token)return;
    e.preventDefault();
    toggleAgentFloat();
    return;
  }
  if(e.key==='Escape'){
    const p = document.getElementById('ag-float');
    if(p && p.classList.contains('open')){
      const tag = (document.activeElement?.tagName || '').toLowerCase();
      if(tag !== 'textarea' && tag !== 'input'){
        closeAgentFloat();
      }
    }
  }
});

/* ══ AGENT (M13 Phase 3 — chat UI) ══════════════════════════════════ */
const AG = {
  conversation_id: null,       // currently loaded thread, or null for a fresh one
  conversations: [],           // list of {conversation_id,title,created_at,last_turn_at,turn_count}
  turns: [],                   // messages in the active thread (role, content, [tool_name, tool_call_id])
  streaming: false,            // true while an in-flight run_turn_stream is active
  streamCtrl: null,            // AbortController for the active fetch
  pending: new Map(),          // tool_use_id → DOM node of the running tool-call card
};

async function renderAgent(){
  const el = document.getElementById('ag-float-body');
  if(!el)return;
  el.innerHTML = `
    <div class="ag-wrap">
      <aside class="ag-side">
        <div class="ag-side-hd">
          <button class="ag-new-btn" id="ag-new" onclick="agNewConversation()" title="Start a new thread">
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>
            <span>New thread</span>
          </button>
        </div>
        <div class="ag-side-list" id="ag-side-list">
          <div class="ag-side-empty">Loading…</div>
        </div>
      </aside>
      <section class="ag-main">
        <header class="ag-head">
          <h1 id="ag-title">New conversation</h1>
          <span class="sub" id="ag-sub"></span>
          <button class="ag-help-btn" onclick="agHelpOpen()" title="Keyboard shortcuts">?</button>
        </header>
        <div class="ag-feed" id="ag-feed">
          ${agEmptyHtml()}
        </div>
        <div class="ag-footer">
          <div class="ag-input-row">
            <textarea class="ag-input" id="ag-input" rows="1" placeholder="Ask about the team — e.g. &quot;what's blocking Alice today?&quot;"></textarea>
            <button class="ag-send" id="ag-send" onclick="agSend()" title="Send (Enter)">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/></svg>
            </button>
          </div>
          <div class="ag-footer-sub">
            <span><kbd>Enter</kbd> send · <kbd>Shift+Enter</kbd> newline · <kbd>/</kbd> focus · <kbd>Esc</kbd> blur</span>
            <span id="ag-model"></span>
          </div>
        </div>
      </section>
    </div>
    <div class="ag-help-modal" id="ag-help" onclick="if(event.target.id==='ag-help')agHelpClose()">
      <div class="ag-help-box">
        <h3>Keyboard shortcuts</h3>
        <dl>
          <dt>/</dt><dd>Focus the input</dd>
          <dt>Esc</dt><dd>Blur the input / cancel streaming</dd>
          <dt>Enter</dt><dd>Send message</dd>
          <dt>Shift+Enter</dt><dd>Newline</dd>
          <dt>?</dt><dd>This panel</dd>
          <dt>Ctrl/⌘+K</dt><dd>Command palette</dd>
        </dl>
        <button class="ag-help-close" onclick="agHelpClose()">Got it</button>
      </div>
    </div>
  `;

  const ta = document.getElementById('ag-input');
  ta.addEventListener('input', agAutoResize);
  ta.addEventListener('keydown', agInputKey);
  setTimeout(()=>ta.focus(), 50);

  await agLoadConversations();
}

function agEmptyHtml(){
  return `
    <div class="ag-empty">
      <div class="big">Ask about your team.</div>
      <div style="font-size:12.5px;line-height:1.6;margin-bottom:14px">
        Grounded in the commits, standups, and PR drafts each developer has
        approved. Ask in plain English.
      </div>
      <div class="ex" onclick="agPrefill(this)"><code>→</code> what did Alice ship this week?</div>
      <div class="ex" onclick="agPrefill(this)"><code>→</code> who's working on payments right now?</div>
      <div class="ex" onclick="agPrefill(this)"><code>→</code> summarize the last three commits on the auth repo</div>
      <div class="ex" onclick="agPrefill(this)"><code>→</code> which standups mention being blocked?</div>
    </div>
  `;
}

function agPrefill(div){
  const text = (div.textContent || '').replace(/^→\s*/,'').trim();
  const ta = document.getElementById('ag-input');
  if(!ta)return;
  ta.value = text;
  ta.focus();
  agAutoResize({target:ta});
}

function agAutoResize(e){
  const ta = e.target;
  ta.style.height = 'auto';
  ta.style.height = Math.min(ta.scrollHeight, 140) + 'px';
}

function agInputKey(e){
  if(e.key === 'Enter' && !e.shiftKey){
    e.preventDefault();
    agSend();
  }
}

async function agLoadConversations(){
  const r = await api('GET', '/chat/conversations?limit=20');
  AG.conversations = (r && r.conversations) || [];
  agRenderSidebar();
}

function agRenderSidebar(){
  const el = document.getElementById('ag-side-list');
  if(!el)return;
  if(!AG.conversations.length){
    el.innerHTML = `<div class="ag-side-empty">No conversations yet.<br>Ask something below.</div>`;
    return;
  }
  el.innerHTML = AG.conversations.map(c => {
    const ts = (c.last_turn_at || c.created_at || '').slice(0,16).replace('T',' ');
    const active = c.conversation_id === AG.conversation_id ? ' active' : '';
    return `
      <div class="ag-side-item${active}" onclick="agLoadConversation('${h(c.conversation_id)}')">
        <div class="ag-ti">${h(c.title || 'Untitled')}</div>
        <div class="ag-ts">
          <span>${h(ts)}</span>
          <span>· ${c.turn_count||0} turns</span>
          <span class="ag-del" onclick="event.stopPropagation();agDeleteConversation('${h(c.conversation_id)}')" title="Delete">×</span>
        </div>
      </div>
    `;
  }).join('');
}

async function agLoadConversation(id){
  if(AG.streaming)return;
  AG.conversation_id = id;
  const r = await api('GET', `/chat/conversations/${encodeURIComponent(id)}`);
  AG.turns = (r && r.turns) || [];
  agRenderSidebar();
  agRenderFeed();
  const t = AG.conversations.find(c => c.conversation_id === id);
  document.getElementById('ag-title').textContent = (t && t.title) || 'Conversation';
  document.getElementById('ag-sub').textContent = (t ? `${t.turn_count||0} turns` : '');
  const ta = document.getElementById('ag-input');
  if(ta)ta.focus();
}

async function agDeleteConversation(id){
  if(!confirm('Delete this conversation? This cannot be undone.'))return;
  await api('DELETE', `/chat/conversations/${encodeURIComponent(id)}`);
  if(AG.conversation_id === id){
    AG.conversation_id = null;
    AG.turns = [];
    document.getElementById('ag-title').textContent = 'New conversation';
    document.getElementById('ag-sub').textContent = '';
    const feed = document.getElementById('ag-feed');
    if(feed)feed.innerHTML = agEmptyHtml();
  }
  await agLoadConversations();
}

function agNewConversation(){
  if(AG.streaming)return;
  AG.conversation_id = null;
  AG.turns = [];
  document.getElementById('ag-title').textContent = 'New conversation';
  document.getElementById('ag-sub').textContent = '';
  const feed = document.getElementById('ag-feed');
  if(feed)feed.innerHTML = agEmptyHtml();
  agRenderSidebar();
  const ta = document.getElementById('ag-input');
  if(ta)ta.focus();
}

function agRenderFeed(){
  const feed = document.getElementById('ag-feed');
  if(!feed)return;
  if(!AG.turns.length){ feed.innerHTML = agEmptyHtml(); return; }
  feed.innerHTML = '';
  // Group tool-result turns with their preceding tool_use so each tool renders
  // as one combined card.
  const toolResultById = {};
  for(const t of AG.turns){
    if(t.role === 'tool' && t.tool_call_id)toolResultById[t.tool_call_id] = t;
  }
  for(const t of AG.turns){
    if(t.role === 'user'){
      feed.appendChild(agBubble('user', t.content));
    }else if(t.role === 'assistant'){
      feed.appendChild(agBubble('assistant', t.content));
    }
    // Historical tool turns are hidden from the feed (they'd clutter replays);
    // the agent's assistant message summarises what the tool returned.
  }
  agScrollBottom();
}

function agBubble(role, content){
  const d = document.createElement('div');
  d.className = `ag-bubble ${role}`;
  d.textContent = content || '';
  return d;
}

function agScrollBottom(){
  const feed = document.getElementById('ag-feed');
  if(feed)feed.scrollTop = feed.scrollHeight;
}

async function agSend(){
  if(AG.streaming)return;
  const ta = document.getElementById('ag-input');
  const msg = (ta.value || '').trim();
  if(!msg)return;
  ta.value = '';
  agAutoResize({target: ta});

  const feed = document.getElementById('ag-feed');
  // Clear the empty-state placeholder on the first send.
  if(feed && feed.querySelector('.ag-empty'))feed.innerHTML = '';

  feed.appendChild(agBubble('user', msg));
  const assistantBubble = agBubble('assistant', '');
  assistantBubble.classList.add('streaming');
  feed.appendChild(assistantBubble);
  agScrollBottom();

  AG.streaming = true;
  const sendBtn = document.getElementById('ag-send');
  if(sendBtn)sendBtn.disabled = true;
  const navDot = document.getElementById('ag-fab-dot');
  if(navDot)navDot.style.display = 'inline-block';
  AG.pending.clear();
  AG.feed = feed;
  AG.assistantBubble = assistantBubble;

  await agConsumeStream('/ui/api/chat/stream', {
    message: msg,
    conversation_id: AG.conversation_id || undefined,
  }, assistantBubble, feed, sendBtn, navDot);
}

async function agConsumeStream(url, body, assistantBubble, feed, sendBtn, navDot){
  try{
    AG.streamCtrl = new AbortController();
    const resp = await fetch(url, {
      method: 'POST',
      headers: {
        'Authorization': 'Bearer ' + S.token,
        'Content-Type': 'application/json',
        'Accept': 'text/event-stream',
      },
      body: JSON.stringify(body),
      signal: AG.streamCtrl.signal,
    });

    if(resp.status === 401){logout();return}
    if(!resp.ok){
      assistantBubble.classList.remove('streaming');
      // Try to surface the server's own error detail — it's much more useful
      // than "HTTP 503". Common case in demo mode: "Manager agent not
      // configured. Set [llm] provider=anthropic …".
      let detail = '';
      try {
        const body = await resp.json();
        if (body && typeof body.detail === 'string') detail = body.detail;
      } catch { /* non-JSON response body */ }
      if (resp.status === 503 && detail) {
        assistantBubble.textContent = detail;
      } else if (resp.status === 503) {
        assistantBubble.textContent = 'The chat agent isn’t available on this server.';
      } else {
        assistantBubble.textContent = detail
          ? `Couldn’t send: ${detail}`
          : `Couldn’t send (HTTP ${resp.status}). Check the server log.`;
      }
      return;
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buf = '';
    let streamedText = '';
    let paused = false;

    while(true){
      const {value, done} = await reader.read();
      if(done)break;
      buf += decoder.decode(value, {stream:true});
      let idx;
      while((idx = buf.indexOf('\n\n')) !== -1){
        const chunk = buf.slice(0, idx);
        buf = buf.slice(idx + 2);
        const ev = agParseSSE(chunk);
        if(!ev)continue;
        if(ev.event === 'started'){
          if(ev.data.conversation_id)AG.conversation_id = ev.data.conversation_id;
        }else if(ev.event === 'tool_call'){
          const card = agMakeToolCard(ev.data);
          AG.pending.set(ev.data.id, card);
          feed.insertBefore(card, assistantBubble);
          if(ev.data.requires_confirmation){
            agAddConfirmControls(card, ev.data, assistantBubble, feed);
          }
          agScrollBottom();
        }else if(ev.event === 'tool_result'){
          const card = AG.pending.get(ev.data.id);
          if(card)agFinishToolCard(card, ev.data);
          agScrollBottom();
        }else if(ev.event === 'message_delta'){
          streamedText = ev.data.content || '';
          assistantBubble.textContent = streamedText;
          agScrollBottom();
        }else if(ev.event === 'done'){
          if(ev.data.pending_approval){
            // Streaming paused — tool-call card has Approve/Deny buttons.
            // Hide the still-empty streaming bubble; a fresh one will appear
            // when the manager clicks Do it / Skip.
            assistantBubble.classList.remove('streaming');
            assistantBubble.style.display = 'none';
            if(ev.data.model){
              document.getElementById('ag-model').textContent =
                ev.data.model + ' · ' + (ev.data.loops||0) + ' loop' +
                ((ev.data.loops||0)===1?'':'s') + ' · awaiting approval';
            }
            paused = true;
            break; // exit the stream reader; approval button opens a new one.
          }
          assistantBubble.classList.remove('streaming');
          if(ev.data.budget_exhausted){
            const warn = document.createElement('div');
            warn.className = 'ag-footer-sub';
            warn.style.color = 'var(--am)';
            warn.textContent = `⚠ budget exhausted at ${ev.data.loops} loops`;
            feed.insertBefore(warn, assistantBubble.nextSibling);
          }
          if(ev.data.model)document.getElementById('ag-model').textContent = ev.data.model + ' · ' + (ev.data.loops||0) + ' loop' + ((ev.data.loops||0)===1?'':'s');
        }else if(ev.event === 'error'){
          assistantBubble.classList.remove('streaming');
          assistantBubble.textContent = `(agent error: ${ev.data.detail || 'unknown'})`;
        }
      }
      if(paused)break;
    }
  }catch(err){
    if(err.name !== 'AbortError'){
      assistantBubble.classList.remove('streaming');
      assistantBubble.textContent = `(network error: ${err.message||err})`;
    }
  }finally{
    AG.streaming = false;
    AG.streamCtrl = null;
    if(sendBtn)sendBtn.disabled = false;
    if(navDot)navDot.style.display = 'none';
    if(!assistantBubble.classList.contains('awaiting-approval')){
      assistantBubble.classList.remove('streaming');
    }
    await agLoadConversations();
  }
}

function agAddConfirmControls(card, data, assistantBubble, feed){
  const wrap = document.createElement('div');
  wrap.className = 'ag-tc-confirm';
  wrap.innerHTML = `
    <div class="ag-tc-confirm-msg">
      <strong>Needs approval.</strong>
      Running <code>${h(data.tool || '')}</code> will touch a developer's live
      session. The agent won't see any result until you decide.
    </div>
    <div class="ag-tc-confirm-btns">
      <button class="ag-btn-deny" data-id="${h(data.id)}">Skip</button>
      <button class="ag-btn-approve" data-id="${h(data.id)}">Do it</button>
    </div>
  `;
  card.appendChild(wrap);
  wrap.querySelector('.ag-btn-approve').addEventListener('click', ()=>agResolveApproval(data.id, true, card, feed));
  wrap.querySelector('.ag-btn-deny').addEventListener('click', ()=>agResolveApproval(data.id, false, card, feed));
}

async function agResolveApproval(tool_use_id, approved, card, feed){
  // Disable both buttons immediately; show which one was chosen.
  const btns = card.querySelectorAll('.ag-tc-confirm-btns button');
  btns.forEach(b=>b.disabled=true);
  const chosen = card.querySelector(approved ? '.ag-btn-approve' : '.ag-btn-deny');
  if(chosen)chosen.textContent = approved ? 'Approved…' : 'Skipped…';

  // Create a fresh assistant bubble for the resumed output.
  const bubble = agBubble('assistant', '');
  bubble.classList.add('streaming');
  feed.appendChild(bubble);
  agScrollBottom();
  AG.streaming = true;
  const sendBtn = document.getElementById('ag-send');
  if(sendBtn)sendBtn.disabled = true;
  const navDot = document.getElementById('ag-fab-dot');
  if(navDot)navDot.style.display = 'inline-block';

  await agConsumeStream('/ui/api/chat/approve', {
    tool_use_id,
    approved,
    conversation_id: AG.conversation_id || undefined,
  }, bubble, feed, sendBtn, navDot);

  // Remove the confirm controls (keeping the tool-result readout intact).
  const confirmWrap = card.querySelector('.ag-tc-confirm');
  if(confirmWrap)confirmWrap.remove();
}

function agMakeToolCard(data){
  const d = document.createElement('div');
  d.className = 'ag-tc running';
  d.dataset.id = data.id || '';
  const argStr = agShortArgs(data.args||{});
  d.innerHTML = `
    <div class="ag-tc-head" onclick="this.parentElement.classList.toggle('expanded')">
      <span class="ag-tc-icon">
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5">
          <path d="M4 4v16" style="animation:blink 1.2s steps(2) infinite"/><path d="M20 4v16" style="animation:blink 1.2s steps(2) infinite .3s"/>
        </svg>
      </span>
      <span class="ag-tc-tool">${h(data.tool || '?')}</span>
      <span style="color:var(--tx3)">${h(argStr)}</span>
      <span class="ag-tc-ms">running…</span>
      <span class="ag-tc-caret">▸</span>
    </div>
    <div class="ag-tc-body" data-slot="body"><em>Waiting for result…</em></div>
  `;
  return d;
}

function agFinishToolCard(card, data){
  card.classList.remove('running');
  card.classList.add('done');
  const ms = card.querySelector('.ag-tc-ms');
  if(ms)ms.textContent = (data.latency_ms||0) + ' ms';
  const body = card.querySelector('[data-slot="body"]');
  if(body){
    let preview = data.preview || '';
    // Try to pretty-print if it looks like JSON
    try{
      const parsed = JSON.parse(preview);
      preview = JSON.stringify(parsed, null, 2);
    }catch(_){/*leave as-is*/}
    body.textContent = preview;
  }
  // Swap running icon for check
  const icon = card.querySelector('.ag-tc-icon');
  if(icon){
    icon.innerHTML = `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="var(--em)" stroke-width="2.5"><polyline points="20 6 9 17 4 12"/></svg>`;
  }
}

function agShortArgs(args){
  try{
    const parts = [];
    for(const [k,v] of Object.entries(args||{})){
      let s = typeof v === 'string' ? v : JSON.stringify(v);
      if(s && s.length > 24)s = s.slice(0,21) + '…';
      parts.push(`${k}=${s}`);
    }
    return parts.join(', ').slice(0,100);
  }catch(_){ return ''; }
}

function agParseSSE(chunk){
  let event = null;
  const dataLines = [];
  for(const line of chunk.split('\n')){
    if(line.startsWith('event: '))event = line.slice(7).trim();
    else if(line.startsWith('data: '))dataLines.push(line.slice(6));
  }
  if(!event)return null;
  let data = {};
  try{ data = JSON.parse(dataLines.join('')); }catch(_){/* leave empty */}
  return {event, data};
}

function agHelpOpen(){document.getElementById('ag-help')?.classList.add('open')}
function agHelpClose(){document.getElementById('ag-help')?.classList.remove('open')}

/* Global shortcuts for the Agent view (while the floating panel is open) */
document.addEventListener('keydown', (e)=>{
  if(!S.token)return;
  const p = document.getElementById('ag-float');
  if(!p || !p.classList.contains('open'))return;
  const inInput = /^(INPUT|TEXTAREA)$/.test(document.activeElement?.tagName || '');
  if(e.key === '/' && !inInput){
    e.preventDefault();
    document.getElementById('ag-input')?.focus();
    return;
  }
  if(e.key === 'Escape'){
    if(AG.streaming && AG.streamCtrl){ AG.streamCtrl.abort(); }
    else document.getElementById('ag-input')?.blur();
    agHelpClose();
    return;
  }
  if(e.key === '?' && !inInput){
    e.preventDefault();
    agHelpOpen();
    return;
  }
});

/* ══ Boot ════════════════════════════════════════════════════════════ */
init();
