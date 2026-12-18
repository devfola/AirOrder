'use strict';

const byId = id => document.getElementById(id);
const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
const svgPaths = {
  arrow:'<path d="M4 12h16m-7-7 7 7-7 7"/>',
  cut:'<circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="m8 8 12 12M8 16 20 4"/>',
  copy:'<rect x="8" y="8" width="12" height="13" rx="2"/><path d="M15 5V3H4v13h1"/>',
  campaigns:'<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M3 9h18M8 14h4"/>',
  evidence:'<path d="M3 10v4m4-7v10m5-14v18m5-14v10m4-7v4"/>',
  receipts:'<path d="M6 3l2 1 2-1 2 1 2-1 2 1 2-1v18l-3-2-3 2-3-2-3 2zM9 8h6m-6 4h6"/>',
  radio:'<path d="M5.5 5.5a9 9 0 0 0 0 13m13-13a9 9 0 0 1 0 13M8.5 8.5a5 5 0 0 0 0 7m7-7a5 5 0 0 1 0 7"/><circle cx="12" cy="12" r="1.7"/>',
  plus:'<path d="M12 5v14M5 12h14"/>', close:'<path d="m6 6 12 12m0-12L6 18"/>',
  record:'<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="2.2"/>',
  play:'<path fill="currentColor" stroke="none" d="m8 4 12 8-12 8z"/>',
  pause:'<path d="M8 5v14m8-14v14" stroke-width="4"/>',
  down:'<path d="M12 3v12m-5-5 5 5 5-5M4 17v4h16v-4"/>',
  inspect:'<circle cx="10" cy="10" r="6"/><path d="m15 15 5 5"/>',
  clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  shield:'<path d="m12 3 8 3v5c0 5-4 8-8 10-4-2-8-5-8-10V6zM8 12l3 3 5-6"/>',
  check:'<path d="m5 12 4 4L19 6"/>', minus:'<path d="M5 12h14"/>'
};
function icon(name, size=18) {
  return '<svg class="small-icon" width="'+size+'" height="'+size+'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'+(svgPaths[name] || '')+'</svg>';
}
const screens = {campaigns:'Airings',receipts:'Payments',stations:'Stations'};
const desks = {advertiser:'Advertiser desk',station:'Station desk',reviewer:'Reviewer desk'};
const outcomeLabels = {scheduled:'Scheduled',heard:'Heard in full',shortened:'Played in part',missed:'Ad not heard',unverified:'Recording incomplete',review:'Needs review',cancelled:'Cancelled'};
const paymentLabels = {scheduled:'Awaiting hold',reserving:'Setting funds aside',held:'Funds on hold',paid:'Paid',released:'Returned to budget',failed:'Hold failed',pending:'Checking payment',void:'No charge'};
const stateLabels = {offered:'Awaiting station',accepted:'Accepted',declined:'Declined'};
let state, activeId, selectedSlot, token='', rolePath='judge', currentScreen='campaigns', pollTimer=0;
let refreshPromise=null, lastRender='', noticeTimer=0, player=null, playerGeneration=0, stale=false;
let bookingCreative=null, bookingUpload=0;
const practiceSite=document.body.dataset.mode==='replay' && typeof studio!=='undefined';
const visitorDesk=document.body.dataset.mode!=='replay' && ['/book','/my-ads'].includes(location.pathname);
let visitorReady=false, startBooking=visitorDesk && location.pathname==='/book';
let requestedStation=new URLSearchParams(location.search).get('station');
let catalog=null, catalogTask=null, catalogError='', stationSearch='', stationFilter='all', stationLimit=12;

const dlg=byId('dialog');

function safeURL(value) {
  if (!value) return '';
  if (practiceSite && studio.owns(value)) return value;
  try {
    const url=new URL(value,document.baseURI);
    return url.origin === location.origin && ['http:','https:'].includes(url.protocol) ? url.href : '';
  } catch { return ''; }
}
function units(value) {
  if (!Number.isSafeInteger(value)) return 'Unavailable';
  const abs=Math.abs(value), fractions=String(abs % 100000000).padStart(8,'0').replace(/0+$/,'');
  return (value<0? '−':'')+Math.floor(abs/100000000).toLocaleString('en-US')+(fractions?'.'+fractions:'');
}
function readAmount(value) {
  const match=/^(\d{1,10})(?:\.(\d{1,8}))?$/.exec(value.trim());
  if (!match) throw new Error('Enter a CKB amount with up to eight decimal places.');
  const raw=BigInt(match[1])*100000000n+BigInt((match[2] || '').padEnd(8,'0'));
  if (raw > BigInt(Number.MAX_SAFE_INTEGER)) throw new Error('The amount exceeds the supported range.');
  return Number(raw);
}
function dateValue(value) { if (value==null||value==='') return null; const date=new Date(value); return Number.isFinite(date.valueOf()) ? date : null; }
function utc(value, full=false) { const d=dateValue(value); return d ? (full?d.toISOString().slice(0,19).replace('T',' '):d.toISOString().slice(11,19))+' UTC':'Unavailable'; }
function localDate(value) {
  const d=dateValue(value);
  return d? d.toLocaleString(undefined,{month:'short',day:'numeric',hour:'numeric',minute:'2-digit',second:'2-digit',timeZoneName:'short'}):'';
}
function shortDate(value) {
  const d=dateValue(value);
  return d?d.toLocaleDateString('en-GB',{timeZone:'UTC',day:'numeric',month:'short',year:'numeric'}):'';
}
function pct(value) {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return 'Unavailable';
  return (Number(value)*100).toLocaleString(undefined,{maximumFractionDigits:1})+'%';
}
function seconds(value) { return value==null?'Unavailable':Number(value).toLocaleString(undefined,{maximumFractionDigits:1})+' s'; }
function elapsed(value) {
  if (!Number.isFinite(value)) return '0:00';
  const n=Math.max(0,Math.floor(value));
  return Math.floor(n/60)+':'+String(n%60).padStart(2,'0');
}
function chip(value, labels) {
  const style={heard:'good',paid:'good',accepted:'good',held:'blue',shortened:'warn',review:'warn',offered:'warn',unverified:'warn',reserving:'blue',pending:'blue',failed:'bad',missed:'bad',declined:'bad'}[value] || '';
  return '<span class="chip '+style+'">'+esc(labels[value]||value||'Unknown')+'</span>';
}
function button(action,label,glyph='',style='',id='') {
  return '<button type="button" class="button '+esc(style)+'" data-action="'+esc(action)+'" data-id="'+esc(id)+'">'+(glyph?icon(glyph,16):'')+esc(label)+'</button>';
}
function fact(label,markup) { return '<div><dt>'+esc(label)+'</dt><dd>'+markup+'</dd></div>'; }
function audioTag(source,label) {
  const url=safeURL(source);
  return url?'<audio controls preload="metadata" aria-label="'+esc(label)+'" src="'+esc(url)+'"></audio>':'';
}
function getCampaign() { return state?.campaigns?.find(c=>String(c.id)===String(activeId)); }
function getSlot(c,id=selectedSlot) { return c?.slots?.find(s=>String(s.id)===String(id)); }
function say(msg) {
  clearTimeout(noticeTimer); byId('notice').textContent=msg;
  noticeTimer=setTimeout(()=>byId('notice').textContent='',6000);
}
function errorText(detail) { return typeof detail==='string'?detail:detail?.message||'The request could not be completed.'; }
async function api(path, options={}) {
  const headers=new Headers(options.headers||{});
  if (rolePath!=='judge') {
    headers.set('X-AirOrder-Desk',visitorDesk?'booking':rolePath);
    if (token) headers.set('Authorization','Bearer '+token);
  }
  const response=await fetch(path,{...options,headers,credentials:rolePath==='judge'?'omit':'same-origin',cache:'no-store'});
  if (!response.ok) {
    const body=await response.json().catch(()=>({}));
    throw Object.assign(new Error(errorText(body.error||body.message||('Request failed ('+response.status+').'))),{status:response.status});
  }
  return response.json();
}
function post(path,body) { return api(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}); }
async function getSnapshot() {
  const data=await fetch('./evidence.json',{cache:'no-store',credentials:'omit'});
  if (!data.ok) throw new Error('The saved campaign file is unavailable.');
  const raw=await data.json();
  const snapshot=Array.isArray(raw.campaigns)?raw:raw.campaign?{...raw,campaigns:[raw.campaign]}:null;
  if (!snapshot) throw new Error('The saved campaign file does not contain a campaign.');
  if (practiceSite) await studio.load(snapshot);
  return {...snapshot,role:'judge',recorded:true,selfBooking:false};
}
async function refresh(force=false) {
  if (refreshPromise) {
    await refreshPromise;
    if (!force) return;
  }
  refreshPromise=loadState(force);
  try { await refreshPromise; } finally { refreshPromise=null; }
}
async function loadState(force) {
  try {
    let next;
    if (state?.recorded) return;
    if (visitorDesk&&!visitorReady) {
      await post('/api/booking-session',{});
      visitorReady=true;
    }
    try { next=document.body.dataset.mode==='replay'?await getSnapshot():await api('/api/state'); }
    catch (err) {
      if (rolePath!=='judge'||state||practiceSite) throw err;
      next=await getSnapshot();
    }
    if (!Array.isArray(next.campaigns)) throw new Error('Campaign records could not be read.');
    if (rolePath!=='judge' && next.role!==rolePath) throw new Error('Open the role link from the local operator launcher to access this desk.');
    if (rolePath==='judge') next.role='judge';
    state=next; stale=false;
    if (practiceSite && location.pathname.endsWith('/my-ads') && !history.state?.campaign && !getCampaign()?.trial) {
      activeId=state.campaigns.find(c=>c.trial)?.id;
      if (!activeId) say('No saved bookings yet. Choose Try a booking to get started.');
    }
    if (!getCampaign()) {
      activeId=state.campaigns[0]?.id;
      selectedSlot=null;
    }
    const c=getCampaign();
    if (!getSlot(c)) selectedSlot=(c?.slots?.find(s=>s.clip)||c?.slots?.[0])?.id;
    const signature=JSON.stringify([state.campaigns,state.stations,state.selfBooking,state.network,state.fiberStatus,state.role,state.recorded]);
    const listening=(player&&!player.paused)||[...byId('main').querySelectorAll('audio')].some(a=>!a.paused);
    if (force || (signature!==lastRender && !listening && !dlg.open)) {
      lastRender=signature;
      if (!force && currentScreen==='stations' && byId('station-results')) updateStationList();
      else render();
    }
    if (practiceSite && location.pathname.endsWith('/pilot')) {
      history.replaceState(history.state,'','./#airings');
      render();
      pilotDialog();
    }
    if (practiceSite && location.pathname.endsWith('/book')) {
      const unknown=requestedStation&&!state.stations.some(s=>s.id===requestedStation);
      currentScreen=unknown?'stations':'campaigns';
      history.replaceState(null,'','./#'+screens[currentScreen].toLowerCase());
      document.querySelector('.brand').href=viewURL('campaigns');
      render();
      if (unknown) say('That station is unavailable. Choose an available station to book.');
      else openBooking(requestedStation);
    }
    if (startBooking) {
      startBooking=false;
      const chosen=requestedStation;
      requestedStation=null;
      if (chosen && !state.stations.some(s=>s.id===chosen)) {
        currentScreen='stations';
        history.replaceState(null,'','/my-ads#stations');
        render();
        say('That station is unavailable. Choose an available station to book.');
      } else {
        history.replaceState(null,'','/my-ads#airings');
        document.querySelector('.brand').href='/#airings';
        renderNav();
        openBooking(chosen);
      }
    }
  } catch (err) {
    if (!state) {
      byId('main').innerHTML='<section class="empty-panel panel"><h1>Couldn’t open AirOrder</h1><p>'+esc(err.message)+'</p>'+button('refresh','Try again')+'</section>';
      byId('main').setAttribute('aria-busy','false');
    } else if (!stale) { stale=true; say('Connection interrupted. Showing the last loaded records.'); }
  }
}
async function boot() {
  if (visitorDesk) rolePath='advertiser';
  const match=/^\/(access|desk)\/(advertiser|station|reviewer)\/?$/.exec(location.pathname);
  if (match && document.body.dataset.mode!=='replay') {
    rolePath=match[2];
    const key='airorder.desk.'+rolePath;
    const incoming=new URLSearchParams(location.hash.slice(1)).get('token');
    if (incoming) {
      token=incoming;
      sessionStorage.setItem(key,incoming);
      history.replaceState(null,'','/desk/'+rolePath);
      await post('/api/session',{token:incoming}).catch(()=>{ /* Bearer authentication also works without a cookie. */ });
    } else { token=sessionStorage.getItem(key)||''; }
  }
  currentScreen=screenFromURL();
  document.querySelector('.brand').href=visitorDesk?'/#airings':viewURL('campaigns');
  document.querySelector('.skip').onclick=event=>{ event.preventDefault(); byId('main').focus(); };
  await refresh(true);

  if (!state?.recorded) pollTimer=setInterval(()=>{ if (!document.hidden) refresh(); },3000);
}
function renderNav() {
  if (!byId('nav').children.length) byId('nav').innerHTML=Object.entries(screens).map(([key,name])=>'<a class="nav-item" data-action="screen" data-id="'+key+'">'+name+'</a>').join('');
  for (const link of byId('nav').children) {
    link.href=viewURL(link.dataset.id);
    if (link.dataset.id===currentScreen) link.setAttribute('aria-current','page');
    else link.removeAttribute('aria-current');
  }
}
function screenFromURL() {
  return Object.keys(screens).find(key=>'#'+screens[key].toLowerCase()===location.hash)||'campaigns';
}
function viewURL(key) {
  return location.pathname+location.search+'#'+screens[key].toLowerCase();
}
window.addEventListener('popstate',event=>{
  const id=event.state?.campaign;
  if (!practiceSite||!id||activeId===id||!state?.campaigns.some(c=>c.id===id)) return;
  if (dlg.open) dlg.close();
  activeId=id;
  studio.remember(id);
  selectedSlot=getCampaign().slots[0]?.id;
  currentScreen=screenFromURL();
  render();
});
window.addEventListener('hashchange',()=>{
  if (!state) return;
  const next=screenFromURL();
  if (dlg.open) dlg.close();
  if (currentScreen===next) return;
  currentScreen=next;
  render();
  byId('main').focus({preventScroll:true});
  window.scrollTo({top:0});
  if (!matchMedia('(prefers-reduced-motion: reduce)').matches) byId('main').animate([{opacity:.65},{opacity:1}],{duration:160});
});
function bookLink(stationId='') {
  if (practiceSite) return button('trial-book',stationId?'Book station':'Book an ad','','primary',stationId);
  if (state.role==='advertiser') return button('book',stationId?'Book station':'Book an ad','','primary',stationId);
  if (state.role!=='judge') return '';
  if (state.recorded || !state.selfBooking) return button('booking-help','How to book');
  return '<a class="button primary" href="/book'+(stationId?'?station='+encodeURIComponent(stationId):'')+'">'+(stationId?'Book station':'Book an ad')+'</a>';
}
function hasBookings() {
  try { return localStorage.getItem('airorder.hasBookings')==='yes'; } catch { return false; }
}
function welcome() {
  if (practiceSite) {
    const video=document.body.dataset.video?'<a class="watch-link" href="./watch.html">'+icon('play',17)+'Watch the demo <span>'+esc(document.body.dataset.duration)+'</span></a>':'';
    return '<section class="welcome"><div><h1>Pay only for radio ads <em>that play in full.</em></h1><p>Book a spot, listen back to what aired and see what the station earned.</p><div class="heading-actions"><button class="button primary" data-action="trial-book">Try a booking '+icon('arrow',17)+'</button>'+video+'</div></div><img class="swift" src="./listener.webp" alt="" width="720" height="360"></section>';
  }
  const replay=state.recorded;
  const title=replay?'Replay a radio campaign':'Book radio airtime';
  const line=replay?'Listen to each airing and follow the advertiser’s budget from booking to payment.':'Choose a station and book a time for your ad. The station gets paid when an independent listener hears it in full.';
  const action=replay?'<a class="button primary" href="'+viewURL('stations')+'">Browse stations</a>':bookLink();
  const next=replay?button('booking-help','How to book','','subtle'):state.selfBooking&&hasBookings()?'<a class="text-link" href="/my-ads">My bookings</a>':'';
  return '<section class="welcome"><div><h1>'+title+'</h1><p>'+line+'</p><div class="heading-actions">'+action+next+'</div></div><img class="swift" src="./listener.webp" alt="" width="720" height="360"></section>';
}
function intro(c) {
  const publicView=state.role==='judge', airings=currentScreen==='campaigns';
  const showWelcome=publicView&&airings&&!c?.trial;
  let controls='';
  if (state.campaigns.length>1) {
    controls='<label class="campaign-switch"><span class="sr-only">Select campaign</span><select id="campaign-select" class="select">'+state.campaigns.map(x=>'<option value="'+esc(x.id)+'"'+(String(x.id)===String(activeId)?' selected':'')+'>'+esc(practiceSite?(x.trial?'My booking · ':'Recorded · '):'')+esc(x.name)+'</option>').join('')+'</select></label>';
  }
  if (c&&!showWelcome) controls+=bookLink();
  if (!c) return showWelcome?welcome():'<header class="folio"><h1>'+esc(airings&&state.role==='advertiser'?'My bookings':screens[currentScreen])+'</h1></header>';
  const parts=c.name.split(' · '), title=airings?parts[0]:'Payments';
  const date=c.slots?.length?shortDate(c.slots[0].start):'';
  const context=[airings?parts.slice(1).join(' · '):c.name,c.station,date].filter(Boolean).join(' · ');
  const note=c.trial?'Booking preview':publicView?'Recorded campaign':visitorDesk?'My bookings':desks[state.role];
  if (showWelcome && state.recorded) {
    const count=c.slots.filter(s=>s.outcome==='heard').length;
    const summary=c.slots.length===3&&count===1?'Three spots booked. One played in full.':count+' of '+c.slots.length+' spots played in full.';
    return welcome()+'<header class="example"><div><p class="dateline">Recorded campaign</p><h2>'+esc(title)+'</h2></div>'+
      '<div class="caption"><strong>'+esc(c.station)+'</strong> · '+esc(date)+'<p>'+esc(summary)+'</p></div>'+
      (controls?'<div class="actions">'+controls+'</div>':'')+'</header>';
  }
  const tag=showWelcome?'h2':'h1';
  return (showWelcome?welcome():'')+'<header class="folio"><div><p class="dateline">'+esc(note)+'</p><'+tag+'>'+esc(title)+'</'+tag+'><p class="byline">'+esc(context)+'</p></div>'+(controls?'<div class="actions">'+controls+'</div>':'')+'</header>';
}
function foldText(value) {
  return String(value||'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
}
function loadCatalog() {
  if (catalog || catalogTask || catalogError) return;
  catalogTask=fetch('./stations.json',{credentials:'omit'}).then(async response=>{
    if (!response.ok) throw Error();
    const data=await response.json();
    if (!Array.isArray(data.stations)||!Array.isArray(data.sources)) throw Error();
    catalog=data;
  }).catch(()=>{catalogError='The public station list could not be loaded.';}).finally(()=>{catalogTask=null;updateStationList();});
}
function directory() {
  return '<header class="directory-head"><h1>Stations</h1><p>'+(practiceSite?'Try a booking with Relay FM or listen live to Power 181.':'Choose where your ad will air. Each booking goes to one available station.')+'</p>'+pilotLink()+'</header>'+
    '<div class="directory-tools"><label class="search-field">'+icon('inspect',18)+'<input type="search" id="station-search" aria-label="Search stations" placeholder="Search by station, city or province" value="'+esc(stationSearch)+'"></label>'+
    '<label class="filter-field"><span class="sr-only">Station availability</span><select id="station-filter" class="select">'+[['all','All stations'],['available','Available'],['unavailable','Unavailable']].map(([value,label])=>'<option value="'+value+'"'+(stationFilter===value?' selected':'')+'>'+label+'</option>').join('')+'</select></label></div>'+
    '<p id="station-count" aria-live="polite"></p><ul id="station-results" class="station-list"></ul><div id="station-more"></div><p id="station-source"></p>';
}
function updateStationList() {
  const list=byId('station-results');
  if (!list) return;
  const offered=(state.stations||[]).map(s=>({...s,available:true}));
  const bookable=new Set(offered.map(s=>s.id));
  const all=offered.concat((catalog?.stations||[]).filter(s=>!bookable.has(s.id)));
  const words=foldText(stationSearch.trim()).split(/\s+/);
  const filtered=all.filter(s=>{
    if ((stationFilter==='available'&&!s.available)||(stationFilter==='unavailable'&&s.available)) return false;
    const terms=foldText([s.name,s.callSign,s.city,s.region,s.country,s.location].filter(Boolean).join(' '));
    return words.every(word=>terms.includes(word));
  });
  const shown=filtered.slice(0,stationLimit);
  byId('station-count').textContent=catalog?((stationSearch.trim()||stationFilter!=='all')?filtered.length+' matching station'+(filtered.length===1?'':'s'):all.length+' stations · '+offered.length+' available'):catalogError||'Loading station directory…';
  list.innerHTML=shown.map(s=>{
    const place=s.available?(s.id==='relay'?'Internet radio':s.location||'Radio station'):[s.callSign,s.city,s.region].filter(Boolean).join(' · ');
    if (s.id==='power181'&&!s.available) return '<li class="station-row monitor-row"><div class="station-name"><span class="station-icon">'+icon('evidence',22)+'</span><div><strong>181.FM Power 181</strong><small>Top 40 · United States</small></div></div><span class="availability">Monitoring only</span>'+button('monitor-live','Check live audio')+'</li>';
    const status=s.available?(practiceSite?'Preview':state.recorded?'Listed':'Available'):'Unavailable';
    return '<li class="station-row'+(s.available?' bookable':'')+'"><div class="station-name">'+(s.available?'<span class="station-icon">'+icon('radio',23)+'</span>':'')+'<div><strong>'+esc(s.name)+'</strong><small>'+esc(place)+'</small></div></div><span class="availability">'+(s.available?'<i aria-hidden="true"></i>':'')+status+'</span>'+(s.available?bookLink(s.id):'')+'</li>';
  }).join('');
  if (catalog && !shown.length) list.innerHTML='<li class="no-results">No stations match. Try another name or change the availability filter.</li>';
  byId('station-more').innerHTML=filtered.length>shown.length?button('more-stations','Show more stations'):(catalogError?button('retry-stations','Reload directory'):'');
  const source=catalog?.sources.find(s=>s.id==='ncra');
  byId('station-source').innerHTML=source&&source.url.startsWith('https://')?'Canadian station listings come from <a href="'+esc(source.url)+'" target="_blank" rel="noopener noreferrer">!earshot</a>. Unavailable stations do not take bookings through AirOrder.':'';
}
function bookingHelp() {
  const text=state.recorded?'This is a recorded campaign. To make your own booking, start the AirOrder app on your computer with Start.ps1, then choose Book an ad.':'Bookings on this installation use the advertiser link supplied by its operator.';
  dialogView('How to book','<div class="dialog-body"><p>'+esc(text)+'</p></div>',button('close','Done'));
}
function actionBanner(c) {
  if (c.trial) return studio.banner(c);
  if (state.role==='judge') return '';
  let title='',body='',controls='';
  if (c.status==='offered'&&state.role==='station') {
    title='A booking is ready for your station';
    body='Check the ad, airtimes and price before you accept.';
    controls=button('decision','Accept order','check','primary','accept')+button('decision','Decline order','','','decline');
  } else if (c.status==='offered'&&state.role==='advertiser') {
    title='Sent to '+c.station;
    body='You can approve the budget here once the station accepts.';
  } else if (c.status==='accepted'&&!c.authorized&&state.role==='advertiser') {
    title='Your station accepted the booking';
    body='Approve the budget so funds can be set aside for each airing.';
    controls=button('decision','Authorize budget','shield','primary','authorize');
  } else if (c.status==='accepted'&&c.authorized&&state.role==='station' && c.slots.length && new Date(c.slots[0].start)>new Date() && c.stationId==='relay' && c.broadcastAvailable!==false) {
    if (c.broadcastScheduled) {
      title='Airings scheduled';
      body='The first booked slot starts at '+utc(c.slots[0].start)+'.';
    } else {
      title='Ready to schedule';
      body='Queue the approved ad for the booked times on '+c.station+'.';
      controls=button('decision','Schedule airings','radio','primary','broadcast');
    }
  } else if (state.role==='reviewer') {
    const pending=c.slots.filter(s=>['shortened','unverified','review'].includes(s.outcome)&&!s.reviewDecision).length;
    if (pending) { title=pending+' airing'+(pending===1?'':'s')+' to review'; body='Open the listener evidence to record a decision.'; controls=button('first-review','Review airing','inspect','primary'); }
  }
  return title?'<div class="state-banner"><div><strong>'+esc(title)+'</strong><p>'+esc(body)+'</p></div><div class="actions">'+controls+'</div></div>':'';
}

const categories=[['earned','Paid to station'],['available','Available'],['held','Held on Fiber'],['reserved','Reserved locally'],['fees','Routing fees']];
function budget(c) {
  const t=c.totals||{}, held=(t.held??0)+(t.reserved??0);
  const closed=c.slots.every(s=>['paid','released','void'].includes(s.payment));
  const items=[[c.authorized?'authorized':'proposed',c.cap],['paid',t.earned],[closed?'retained':'available',t.available],['held',held]];
  if (t.fees) items.push(['routing fees',t.fees]);
  return '<div class="budget"><strong>'+esc(c.asset)+'</strong><dl class="metrics">'+items.map(([label,amount])=>'<div><dt>'+label+'</dt><dd>'+units(amount)+'</dd></div>').join('')+'</dl></div>';
}
const silentClips=new Set(), verifiedCuts=new Set();
function decision(s) {
  const silent=s.outcome==='missed'&&s.coverage===1&&silentClips.has(s.digest);
  const result=silent?'Silence':s.outcome==='shortened'&&s.matchedSeconds!=null?
    (verifiedCuts.has(s.digest)?'Cut short after '+seconds(s.matchedSeconds):seconds(s.matchedSeconds)+' matched'):s.outcome==='heard'?'Played in full':outcomeLabels[s.outcome]||s.outcome;
  const reason=s.reviewDecision==='cancel'?'Reviewer cancelled payment':
    s.outcome==='unverified'&&s.payment==='held'?'Listener offline · Review required':
    s.payment==='released'&&s.outcome==='missed'?'Hold released automatically':
    s.payment==='paid'?seconds(s.matchedSeconds)+' matched · Paid':
    s.payment==='held'&&s.outcome!=='scheduled'?'Awaiting review':paymentLabels[s.payment]||s.payment;
  return {result,reason};
}
function airingRows(c,money=false) {
  const rows=c.slots.map(s=>{
    const playable=!!safeURL(s.clip), selected=playable&&s.id===selectedSlot&&!money;
    const {result,reason}=decision(s);
    const play=playable?'<button type="button" class="row-play" data-action="listen" data-id="'+esc(s.id)+'" aria-label="Play airing '+esc(s.number)+'">'+icon('play',16)+'</button>':'<span class="row-wait">'+icon('clock',17)+'</span>';
    const linkName=money||state.recorded&&s.receipt||c.trial&&c.finished&&s.payment!=='held'?'Receipt':'Details';
    const details='<button type="button" class="row-detail" data-action="inspect" data-id="'+esc(s.id)+'" aria-label="'+linkName+' for airing '+esc(s.number)+'">'+linkName+icon('arrow',15)+'</button>';
    const label='<strong>Airing '+esc(s.number)+'</strong><time datetime="'+esc(s.start)+'" title="'+esc(localDate(s.start))+'">'+esc(utc(s.start))+'</time>';
    const select=money||!playable?'<div>'+label+'</div>':'<button type="button" data-action="select-airing" data-id="'+esc(s.id)+'" aria-pressed="'+selected+'">'+label+'</button>';
    const tone={heard:'good',shortened:'warn',unverified:'warn'}[s.outcome]||'';
    return '<li data-payment="'+esc(s.payment)+'" class="air-row'+(selected?' selected':'')+'"><div class="track-id">'+(money?'':play)+select+'</div>'+
      '<div class="outcome '+tone+'"><strong>'+esc(result)+'</strong><small>'+esc(reason)+'</small></div>'+
      (!money&&s.outcome==='shortened'?'<button class="jump-row" type="button" hidden>'+icon('cut',15)+'Jump to cut</button>':'')+
      '<div class="settlement"><b>'+units(s.payment==='paid'?s.amount:0)+' <span>'+esc(c.asset)+'</span></b></div>'+details+'</li>';
  }).join('');
  return '<div class="register'+(money?' money-view':'')+'"><div class="row-head" aria-hidden="true"><span>Airing / UTC</span><span>What aired</span><span>Station earned</span><span></span></div><ol>'+rows+'</ol></div>';
}
function heading(title,description='',actions='') {
  return '<div class="section-heading"><div><h2>'+esc(title)+'</h2>'+(description?'<p>'+esc(description)+'</p>':'')+'</div><div class="actions">'+actions+'</div></div>';
}
function csvButton(c) {
  if (c.trial) return button('practice','Export CSV','down','','export');
  const url=safeURL(c.csv);
  const verify=practiceSite&&state.reconciliation?button('practice','Check Fiber evidence','shield','primary','verify'):'';
  return verify+(url?'<a class="button" download href="'+esc(url)+'">'+icon('down',16)+'Export CSV</a>':'');
}
function terms(c) {
  const response=state.role==='judge'?fact('Station response',chip(c.status,stateLabels)):'';
  const body='<div class="detail-grid"><div><h3>Booking terms</h3><dl class="facts">'+response+fact('Budget',c.status==='declined'?'Declined':c.authorized?'Approved':'Awaiting approval')+
    fact('Price per airing',units(c.price)+' '+esc(c.asset))+fact('Maximum routing fee per airing',units(c.feeCap)+' '+esc(c.asset))+'</dl>'+
    '<p>Your spending cap includes all airings and routing fees.</p>'+(c.terms?'<p>'+esc(c.terms)+'</p>':'')+'<details><summary>Order version</summary><p class="fact-hash">'+esc(c.version??'Unavailable')+'</p></details></div>'+
    '<div><h3>Original ad</h3><p>'+esc(c.creative?.name||'Approved recording')+' · '+seconds(c.creative?.duration)+'</p>'+audioTag(c.creative?.url,'Play the original ad')+
    '<p>One listening point checks what reached it. It cannot measure audience size. A gap in coverage needs review. Recorded silence releases the hold automatically.</p>'+'</div></div>';
  return '<details class="panel disclosure" id="booking-details"><summary>Booking terms and original ad</summary>'+body+'</details>';
}
function campaignTools(c) {
  const storage=c.trial?'<span>'+esc(studio.storageNote())+'</span>':'';
  return '<div class="campaign-tools">'+storage+'<div class="actions">'+button('copy-brief','Copy campaign brief','copy','subtle')+pilotLink()+'</div></div>';
}
async function copyBrief() {
  const c=getCampaign();
  const lines=['Campaign: '+c.name,'Station: '+c.station,'Ad length: '+seconds(c.creative?.duration),
    'Schedule (UTC):',...c.slots.map(s=>'  '+utc(s.start,true)),
    'Per full airing: '+units(c.price)+' '+c.asset,'Spending cap: '+units(c.cap)+' '+c.asset,
    'Maximum routing fee per airing: '+units(c.feeCap)+' '+c.asset,
    c.trial?'Booking preview. No airtime reserved.':'Confirm rates and availability with the station.'];
  const brief=lines.join('\n');
  try { await navigator.clipboard.writeText(brief); say('Campaign brief copied.'); }
  catch {
    dialogView('Copy campaign brief','<div class="dialog-body"><p>Select the text and copy it to your clipboard.</p><textarea id="brief" aria-label="Campaign brief" rows="12" readonly>'+esc(brief)+'</textarea></div>',button('close','Done'));
    byId('brief').select();
  }
}
function renderCampaign(c) {
  const status=state.role!=='judge'&&c.status!=='offered'?'<p class="booking-state">Station response '+chip(c.status,stateLabels)+'</p>':'';
  const title=c.status==='declined'?'Declined schedule':c.trial&&!c.finished?'Booked schedule':'Airing log';
  return actionBanner(c)+status+'<section class="log" aria-label="'+title+'">'+monitor(c)+
    '<div class="log-head"><h2>'+title+'</h2><a class="text-link" href="'+esc(viewURL('receipts'))+'">See all payments '+icon('arrow',15)+'</a></div>'+
    airingRows(c)+budget(c)+'</section>'+campaignTools(c)+terms(c);
}
function renderReceipts(c) {
  const t=c.totals||{};
  const ledger=categories.map(([k,label])=>fact(label,units(t[k])+' '+esc(c.asset))).join('');
  const fee=t.fees?'Routing fees total '+units(t.fees)+' '+c.asset+'.':'No routing fees.';
  const detail=units(c.price)+' '+c.asset+' per full airing. '+fee;
  return budget(c)+'<section class="section">'+heading(c.trial?'Budget breakdown':'Receipts by airing',detail,csvButton(c))+airingRows(c,true)+'</section>'+
    (c.trial?'<div class="state-banner"><div><strong>Northline Coffee</strong><p>Compare the station’s invoices with the advertiser’s payments.</p></div>'+button('practice','View Fiber receipts','','','example')+'</div>':
    '<details class="disclosure" id="payment-breakdown"><summary>Budget breakdown</summary><div class="detail-grid"><div><h3>Allocation</h3><dl class="facts">'+ledger+'</dl></div><div><h3>Payment network</h3><dl class="facts">'+fact('Network',esc(state.network==='Local devnet'?'Fiber · Devnet':state.network))+fact('Node status',esc(state.fiberStatus||'Awaiting confirmation'))+fact('Booked price',units(c.price)+' '+esc(c.asset)+' per airing')+'</dl></div></div></details>')+campaignTools(c);
}
function render(seekTo=0) {
  if (practiceSite&&activeId&&history.state?.campaign!==activeId) history.replaceState({campaign:activeId},'');
  renderNav();
  const c=getCampaign();
  const openDetails=[...byId('main').querySelectorAll('details[open][id]')].map(el=>el.id);
  const previousCampaign=byId('main').dataset.campaign;
  const previousScreen=byId('main').dataset.screen;
  const focused=document.activeElement?.closest('[data-action]');
  const focusKey=focused && byId('main').contains(focused)?[focused.dataset.action,focused.dataset.id]:null;
  let body='';
  if (currentScreen==='stations') {
    body=directory();
  } else if (c) {
    body=currentScreen==='campaigns'?renderCampaign(c):renderReceipts(c);
  } else {
    const hint={advertiser:visitorDesk?'Send your first ad to a station. Return to your bookings in this browser.':'Choose an available station and send your first ad.',station:'Campaign requests from advertisers will appear here.',reviewer:'Campaigns and listener evidence will appear here.',judge:'The operator has not featured a campaign yet.'};
    body='<section class="empty-panel panel"><div class="signal-icon">'+icon('radio')+'</div><h2>No campaigns yet</h2><p>'+esc(hint[state.role])+'</p>'+(state.role==='advertiser'?bookLink():'')+'</section>';
  }
  byId('main').innerHTML=(currentScreen==='stations'?'':intro(c))+body;
  byId('main').dataset.role=state.role;
  if (currentScreen==='stations') { updateStationList(); loadCatalog(); }
  byId('main').setAttribute('aria-busy','false');
  document.title=practiceSite&&!c?.trial&&currentScreen==='campaigns'?'AirOrder · Book and verify internet radio ads':
    screens[currentScreen]+(c&&currentScreen!=='stations'?' · '+c.name:'')+' · AirOrder';
  if (previousCampaign===String(activeId) && previousScreen===currentScreen) {
    for (const id of openDetails) if (byId(id)) byId(id).open=true;
  }
  byId('main').dataset.campaign=String(activeId);
  byId('main').dataset.screen=currentScreen;
  setupPlayer(seekTo);
  if (c && currentScreen!=='stations') configureRows(c);
  if (focusKey) [...byId('main').querySelectorAll('[data-action]')].find(el=>el.dataset.action===focusKey[0]&&el.dataset.id===focusKey[1])?.focus({preventScroll:true});
}


function dialogView(title,body,foot='') {
  player?.pause();
  byId('main').querySelectorAll('audio').forEach(a=>a.pause());
  byId('dialog-inner').innerHTML='<div class="dialog-head"><h2 id="dialog-title">'+esc(title)+'</h2><button type="button" class="button square subtle" data-action="close" aria-label="Close dialog">'+icon('close',17)+'</button></div>'+body+(foot?'<div class="dialog-foot">'+foot+'</div>':'');
  if (!dlg.open) dlg.showModal();
  dlg.scrollTop=0;
}
dlg.addEventListener('close',()=>{
  stopWindow?.('Stopped.');
  dlg.querySelectorAll('audio').forEach(a=>a.pause());
  if (bookingCreative?.localURL) URL.revokeObjectURL(bookingCreative.localURL);
  bookingCreative=null; bookingUpload++;
});
document.addEventListener('play',e=>{
  if (e.target instanceof HTMLMediaElement) {
    player?.pause();
    document.querySelectorAll('audio').forEach(a=>{ if (a!==e.target) a.pause(); });
  }
},true);
function openAiring(id) {
  const c=getCampaign(),s=getSlot(c,id);
  if (!s) return;
  selectedSlot=s.id; player?.pause(); render();
  const canReview=state.role==='reviewer' && ['shortened','review','unverified'].includes(s.outcome) && !s.reviewDecision;
  const confirmable=canReview && !!s.clip && s.canConfirm && s.payment==='held';
  const receipt=s.receipt?'<details><summary>View Fiber receipt</summary><pre>'+esc(JSON.stringify(s.receipt,null,2))+'</pre></details>':'';
  const history=(s.events||[]).length?'<details><summary>Event history</summary><ol class="event-log">'+s.events.map(e=>'<li><strong>'+esc(e.kind)+'</strong><time>'+esc(utc(e.at,true))+'</time>'+(e.detail?'<p>'+esc(e.detail)+'</p>':'')+'</li>').join('')+'</ol></details>':'';
  const clip=safeURL(s.clip)?audioTag(s.clip,'Play listener evidence for airing '+s.number)+(s.outcome==='unverified'?'<p>Silent gaps in this replay mark missing audio. Check listener coverage below.</p>':''):'<p>No replay clip is available for this window.</p>';
  const decisionLabel={cancel:'Payment cancelled',confirm:'Full airing confirmed'};
  const review=s.reviewDecision?'<div class="panel detail-box"><h3>'+esc(decisionLabel[s.reviewDecision]||s.reviewDecision)+'</h3><p>'+esc(s.reviewReason||'')+'</p></div>':'';
  const form=c.trial?studio.reviewForm(s):canReview?'<form id="review-form" data-id="'+esc(s.id)+'"><fieldset><legend>Review this airing</legend><p class="form-hint">Confirm only a full, in-window recording with a live hold. A cancellation releases a live hold.</p><div class="form-grid" style="margin-top:10px"><label class="field">Decision<select class="select" name="decision"><option value="cancel">Cancel payment</option>'+(confirmable?'<option value="confirm">Confirm full airing</option>':'')+'</select></label><label class="field wide">Decision reason<textarea name="reason" required minlength="4" maxlength="500" rows="2" placeholder="Describe the evidence you reviewed"></textarea></label></div><p class="form-error" id="form-error" hidden></p><button type="submit" class="button primary" style="margin-top:12px">Save review decision</button></fieldset></form>':'';
  const metrics='<details><summary>How the recording was checked</summary><dl class="facts">'+
    fact('Booked time (UTC)',esc(utc(s.start,true))+' – '+esc(utc(s.end,true)))+fact('Your local time',esc(localDate(s.start))+' – '+esc(localDate(s.end)))+
    (s.matchStart?fact('Match started',esc(utc(s.matchStart,true))):'')+fact('Match confidence',pct(s.confidence))+(s.longestGapSeconds!=null?fact('Longest gap',seconds(s.longestGapSeconds)):'')+(s.matchAlgorithm?fact('Matching method',esc(s.matchAlgorithm)):'')+
    fact('Recording SHA-256','<span class="fact-hash">'+esc(s.digest||'Awaiting recording')+'</span>')+'</dl>'+(s.reason?'<p>'+esc(s.reason)+'</p>':'')+'</details>';
  const hash=s.paymentHash?'<details><summary>Payment reference</summary><p class="fact-hash">'+esc(s.paymentHash)+'</p></details>':'';
  const audio='<div class="panel detail-box"><h3>Listener recording</h3><div class="compact-meta">'+chip(s.outcome,outcomeLabels)+'</div>'+clip+'</div><dl class="facts">'+
    fact('Audio matched',seconds(s.matchedSeconds)+' of '+seconds(c.creative?.duration))+fact('Window recorded',pct(s.coverage))+'</dl>'+metrics;
  const network=s.receipt?fact('Station invoice',esc(s.receipt.stationStatus))+fact('Buyer payment',esc(s.receipt.buyerStatus)):'';
  const payment='<div class="panel detail-box"><h3>Payment</h3><dl class="facts">'+fact('Status',chip(s.payment,paymentLabels))+fact('Paid to station',units(s.payment==='paid'?s.amount:0)+' '+esc(c.asset))+fact('Booked price',units(s.amount)+' '+esc(c.asset))+fact('Routing fee',units(s.fee)+' '+esc(c.asset))+network+
    (s.heldAt?fact('Funds held at',esc(utc(s.heldAt,true))):'')+'</dl>'+receipt+hash+history+'</div>';
  const money=currentScreen==='receipts'||state.recorded&&s.receipt||c.trial&&c.finished&&s.payment!=='held';
  const {result,reason}=decision(s);
  const summary='<p class="receipt-intro">'+esc(result)+' · '+esc(reason)+'</p>';
  dialogView('Airing '+s.number+(money?(c.trial?' receipt preview':' receipt'):' details'),'<div class="dialog-body">'+summary+(money?payment+review+audio+form:audio+form+review+payment)+'</div>',button('close','Done'));
}
function scheduleValue(offset=600) { return new Date(Date.now()+offset*1000).toISOString().slice(0,19); }
function slotInput(value) {
  return '<div class="slot-input"><input type="datetime-local" aria-label="Airing start in UTC" name="utc" step="1" value="'+esc(value)+'" required><button class="button square" type="button" data-action="remove-slot" aria-label="Remove airing">'+icon('minus',16)+'</button><small>'+esc(localDate(value+'Z'))+' locally</small></div>';
}
function openBooking(stationId='') {
  if (!practiceSite && state.role!=='advertiser') return;
  if (stationId && !state.stations.some(s=>s.id===stationId)) {
    say('That station is unavailable. Choose an available station to book.');
    return;
  }
  bookingCreative={id:'demo'};
  const stations=(state.stations||[]).map(s=>'<option value="'+esc(s.id)+'"'+(s.id===stationId?' selected':'')+'>'+esc(s.name)+'</option>').join('');
  const schedule='<fieldset class="wide"><legend>When should the ad air?</legend><p class="form-hint">Enter each start time in UTC. The listener checks the next 36 seconds.</p><div id="slot-inputs">'+[600,642,684].map(n=>slotInput(scheduleValue(n))).join('')+'</div>'+button('add-slot','Add airing','plus')+'</fieldset>';
  const name=practiceSite?'My radio ad '+state.campaigns.length:'';
  dialogView('Book an ad','<form id="book-form"><div class="dialog-body"><div class="form-grid">'+
    '<label class="field">Campaign name<input name="name" required maxlength="100" placeholder="e.g. Morning radio campaign" value="'+esc(name)+'" autocomplete="off"></label>'+
    '<label class="field">Station<select name="stationId" class="select" required>'+stations+'</select></label>'+
    '<div class="wide panel detail-box"><h3>Your ad</h3><p id="creative-label">Sample radio ad · 30 seconds</p><div id="creative-preview">'+audioTag(practiceSite?'./creative.wav':'/media/demo.wav','Play the sample ad')+'</div><label class="field" style="margin-top:10px">Choose a different ad<input name="upload" type="file" accept="audio/*"><small>Use a 30-second audio file, up to 10 MiB.</small></label><button type="button" class="button" id="use-sample" data-action="use-sample" hidden>Use sample ad</button></div>'+
    (practiceSite?'<details class="wide practice-times"><summary id="times-label"></summary>'+schedule+'</details>':schedule)+
    '<label class="field">Price per airing (CKB)<input name="price" inputmode="decimal" required value="1"></label><label class="field">Spending cap (CKB)<input name="cap" inputmode="decimal" required value="3"></label>'+
    (practiceSite?'<input type="hidden" name="feeCap" value="0"><output class="wide" id="practice-cost" aria-live="polite"></output>':
      '<label class="field">Maximum routing fee per airing (CKB)<input name="feeCap" inputmode="decimal" required value="0"></label><p class="form-hint">Approve the budget after the station accepts.</p>')+
    '</div><p class="form-error" id="form-error" role="alert" hidden></p></div><div class="dialog-foot">'+button('close','Cancel')+'<button class="button primary" id="send-order" type="submit">'+(practiceSite?'Review as station':'Send order to station')+'</button></div></form>');
  if (practiceSite) updateEstimate();
  else dlg.querySelector('[name=name]').focus();
}
function updateEstimate() {
  const form=byId('book-form');
  if (!byId('practice-cost')||!form) return;
  const times=new FormData(form).getAll('utc');
  byId('times-label').textContent=times.length+' airing'+(times.length===1?'':'s')+' · Edit schedule';
  try {
    const price=readAmount(form.elements.price.value), total=price*times.length;
    if (!Number.isSafeInteger(total)) throw Error();
    const cost=units(total).replaceAll(',','');
    if (!form.elements.cap.dataset.custom) form.elements.cap.value=cost;
    byId('practice-cost').textContent=times.length+' × '+units(price)+' = '+units(total)+' CKB if all airings play in full.';
  } catch { byId('practice-cost').textContent='Enter a valid price to see the total.'; }
}
function errorInForm(message) {
  const out=byId('form-error');
  if (out) { out.textContent=message; out.hidden=false; out.scrollIntoView({block:'nearest'}); } else say(message);
}
async function uploadCreative(input) {
  const file=input.files[0];
  if (!file) return;
  const seq=++bookingUpload;
  if (bookingCreative?.localURL) URL.revokeObjectURL(bookingCreative.localURL);
  bookingCreative=null;
  byId('creative-preview').innerHTML='';
  byId('creative-label').textContent='Checking '+file.name+'…';
  byId('use-sample').hidden=false;
  byId('send-order').disabled=true;
  const err=byId('form-error'); err.hidden=true;
  try {
    const creative=practiceSite?await studio.upload(file):await api('/api/upload',{method:'POST',headers:{'Content-Type':file.type||'application/octet-stream','X-Filename':encodeURIComponent(file.name)},body:file});
    if (seq!==bookingUpload || !dlg.open) return;
    bookingCreative=creative;
    byId('creative-label').textContent=creative.name+' · '+seconds(creative.duration);
    if (safeURL(creative.url)) byId('creative-preview').innerHTML=audioTag(creative.url,'Preview uploaded ad');
    else {
      const localURL=URL.createObjectURL(creative.blob||file),audio=document.createElement('audio'); audio.controls=true; audio.src=localURL; bookingCreative.localURL=localURL;
      byId('creative-preview').replaceChildren(audio);
    }
    byId('send-order').disabled=false;
  } catch (failure) {
    if (seq!==bookingUpload || !dlg.open) return;
    byId('creative-label').textContent='Upload could not be accepted.';
    errorInForm(failure.message+' Choose another file or use the sample ad.');
  }
}
function decisionView(action) {
  const c=getCampaign(), labels={accept:'Accept order',decline:'Decline order',authorize:'Authorize budget',broadcast:'Schedule airings'};
  if (!c||!labels[action]) return;
  const info={
    accept:'Accepting freezes the recording, price and UTC windows for this order.',
    decline:'Declining closes this offer. The advertiser can create another order.',
    authorize:'Authorize a single cap of '+units(c.cap)+' '+c.asset+' for this accepted campaign. Each scheduled airing requires its own hold.',
    broadcast:'The station will play the full ad in each booked window.'
  };
  const testOption=action==='broadcast'&&c.slots.length===3?'<label class="test-option"><input type="checkbox" id="demo-sequence"><span>Run the three-slot playback test<small>Play the full ad once, a 12-second excerpt once, and silence once.</small></span></label>':'';
  dialogView(labels[action],'<div class="dialog-body"><h3>'+esc(c.name)+'</h3><p style="margin-top:8px">'+esc(info[action])+'</p><dl class="facts">'+fact('Station',esc(c.station))+fact('Windows',esc(c.slots.length))+fact('Price per airing',units(c.price)+' '+esc(c.asset))+fact('Spending cap',units(c.cap)+' '+esc(c.asset))+fact('Version',esc(c.version))+'</dl>'+testOption+'<p class="form-error" id="form-error" hidden></p></div>',button('close','Back')+button('submit-decision',labels[action],'','primary',action));
}
async function recordOrder(form) {
  if (!bookingCreative?.id) throw new Error('Wait for an approved recording before sending the order.');
  const fields=new FormData(form);
  const starts=fields.getAll('utc').map(v=>new Date(v+'Z'));
  if (starts.some(d=>!Number.isFinite(d.valueOf())||d.valueOf()<=Date.now())) throw new Error('Select a future UTC time for every airing.');
  starts.sort((a,b)=>a-b);
  if (starts.some((d,i)=>i && d-starts[i-1]<36000)) throw new Error('Leave at least 36 seconds between airing starts.');
  const price=readAmount(fields.get('price')),cap=readAmount(fields.get('cap')),feeCap=readAmount(fields.get('feeCap'));
  if (price<=0||cap<=0) throw new Error('Price and spending cap must be greater than zero.');
  if ((BigInt(price)+BigInt(feeCap))*BigInt(starts.length)>BigInt(cap)) throw new Error('The spending cap must cover all booked airings and any routing fees. Increase it or remove an airing.');
  const name=String(fields.get('name')).trim();
  if (!name) throw new Error('Enter a campaign name.');
  const order={name,stationId:fields.get('stationId'),creativeId:bookingCreative.id,starts:starts.map(d=>d.toISOString()),price,cap,feeCap};
  if (practiceSite) {
    if (starts.length<1 || starts.length>24 || starts.at(-1).valueOf()>Date.now()+31*86400000) throw new Error('Choose 1–24 airtimes within the next 31 days.');
    return studio.create(order,bookingCreative);
  }
  const created=await post('/api/orders',order);
  activeId=created.id||created.campaign?.id||created.order?.id; selectedSlot=null; currentScreen='campaigns';
  history.replaceState(null,'',viewURL('campaigns'));
  if (visitorDesk) { try { localStorage.setItem('airorder.hasBookings','yes'); } catch {} }
  dlg.close(); await refresh(true); say('Booking sent to '+(getCampaign()?.station||'the station')+'.');
}
async function sendReview(form) {
  const field=new FormData(form);
  await post('/api/slots/'+encodeURIComponent(form.dataset.id)+'/review',{decision:field.get('decision'),reason:field.get('reason').trim()});
  dlg.close(); await refresh(true); say('Review decision recorded.');
}
async function submitDecision(action,btn) {
  const c=getCampaign();
  btn.disabled=true;
  try {
    const options=action==='broadcast'?{mode:byId('demo-sequence')?.checked?'demo':'full'}:{};
    await post('/api/orders/'+encodeURIComponent(c.id)+'/'+action,options);
    dlg.close(); await refresh(true);
    say(({accept:'Order accepted.',decline:'Order declined.',authorize:'Campaign budget authorized.',broadcast:'Airings scheduled.'})[action]);
  } catch (err) { errorInForm(err.message); btn.disabled=false; }
}
document.addEventListener('submit',async e=>{
  if (!['book-form','review-form'].includes(e.target.id)) return;
  e.preventDefault();
  const submit=e.target.querySelector('[type=submit]');
  if (submit.disabled) return;
  submit.disabled=true;
  try { if (e.target.id==='book-form') await recordOrder(e.target); else await sendReview(e.target); }
  catch (err) { errorInForm(err.message); submit.disabled=false; }
});
document.addEventListener('input',e=>{
  if (e.target.id==='station-search') { stationSearch=e.target.value; stationLimit=12; updateStationList(); }
  if (practiceSite && e.target.closest('#book-form')) {
    if (e.target.name==='cap') e.target.dataset.custom='yes';
    updateEstimate();
  }
});
document.addEventListener('change',e=>{
  if (e.target.id==='station-filter') { stationFilter=e.target.value; stationLimit=12; updateStationList(); }
  if (e.target.name==='utc') {
    const local=localDate(e.target.value+'Z');
    e.target.closest('.slot-input').querySelector('small').textContent=local?local+' locally':'';
  }
  if (e.target.id==='campaign-select') {
    activeId=e.target.value;
    if (practiceSite) {
      history.pushState({campaign:activeId},'',viewURL(currentScreen));
      studio.remember(activeId);
    }
    const c=getCampaign();
    selectedSlot=(c?.slots?.find(s=>s.clip)||c?.slots?.[0])?.id;
    render();
    byId('campaign-select')?.focus({preventScroll:true});
  }
  if (e.target.name==='upload') uploadCreative(e.target);
});
document.addEventListener('click',e=>{
  const btn=e.target.closest('[data-action]');
  if (!btn) return;
  const action=btn.dataset.action,id=btn.dataset.id;
  if (action==='refresh') { refresh(true); return; }
  if (action==='close') { dlg.close(); return; }
  if (!state) return;
  if (action==='screen') return;
  if (action==='book'||action==='trial-book') openBooking(id);
  if (action==='booking-help') bookingHelp();
  if (action==='more-stations') { const n=byId('station-results').children.length; stationLimit+=12; updateStationList(); const first=byId('station-results').children[n]; if (first) { first.tabIndex=-1; first.focus({preventScroll:true}); } }
  if (action==='retry-stations') { catalogError=''; loadCatalog(); updateStationList(); }
  if (action==='use-sample') {
    bookingUpload++;
    if (bookingCreative?.localURL) URL.revokeObjectURL(bookingCreative.localURL);
    bookingCreative={id:'demo'};
    byId('book-form').elements.upload.value='';
    byId('creative-label').textContent='Sample radio ad · 30 seconds';
    byId('creative-preview').innerHTML=audioTag(practiceSite?'./creative.wav':'/media/demo.wav','Play the sample ad');
    byId('form-error').hidden=true;
    byId('send-order').disabled=false;
    byId('book-form').elements.upload.focus();
    btn.hidden=true;
  }
  if (action==='copy-brief') copyBrief();
  if (action==='select-airing') {
    player?.pause();
    selectedSlot=id; sourceMode='listener'; render();
    if (document.querySelector('.transport')?.getBoundingClientRect().top<0) document.querySelector('.transport').scrollIntoView({block:'center'});
  }
  if (action==='listen') {
    if (String(selectedSlot)!==id||sourceMode!=='listener') { sourceMode='listener'; selectedSlot=id; render(); }
    byId('play-audio')?.click();
  }
  if (action==='inspect') openAiring(id);
  if (action==='decision') decisionView(id);
  if (action==='submit-decision') submitDecision(id,btn);
  if (action==='first-review') { const s=getCampaign()?.slots.find(s=>['review','shortened','unverified'].includes(s.outcome)&&!s.reviewDecision); if (s) openAiring(s.id); }
  if (action==='add-slot') {
    const inputs=byId('slot-inputs'), last=inputs.querySelector('.slot-input:last-child input')?.value;
    if (inputs.children.length>=24) { errorInForm('An order supports up to 24 airing windows.'); return; }
    const lastDate=last?dateValue(last+'Z'):null;
    inputs.insertAdjacentHTML('beforeend',slotInput(lastDate?new Date(lastDate.valueOf()+42000).toISOString().slice(0,19):scheduleValue()));
    inputs.lastElementChild.querySelector('input').focus();
    updateEstimate();
  }
  if (action==='remove-slot') {
    const slots=byId('slot-inputs');
    if (slots.children.length===1) { errorInForm('One airing is required.'); return; }
    btn.closest('.slot-input').remove();
    updateEstimate();
  }
});
document.addEventListener('visibilitychange',()=>{ if (!document.hidden && state && !state.recorded) refresh(); });
boot();
