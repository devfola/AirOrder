'use strict';

// Playback is independent of settlement. A cue is only available if the
// recording itself corroborates the match recorded by the listener.
let sourceMode='listener', playerKey='', frame=0;
const decodedAudio=new Map();

function samplesFor(url) {
  if (decodedAudio.has(url)) return decodedAudio.get(url);
  const task=(async()=>{
    const response=await fetch(url,{credentials:rolePath==='judge'?'omit':'same-origin'});
    if (!response.ok) throw Error('Missing recording');
    const bytes=await response.arrayBuffer();
    if (bytes.byteLength>16*1024*1024) throw Error('Recording too large');
    const Context=window.OfflineAudioContext||window.webkitOfflineAudioContext;
    const audio=await new Context(1,1,8000).decodeAudioData(bytes);
    return audio.getChannelData(0);
  })().catch(()=>{ decodedAudio.delete(url); return null; });
  if (decodedAudio.size>=8) decodedAudio.delete(decodedAudio.keys().next().value);
  decodedAudio.set(url,task);
  return task;
}

function alignment(s,clip,ad) {
  if (!clip||!ad||!s.matchStart||!['shortened','heard'].includes(s.outcome)) return null;
  const delay=(Date.parse(s.matchStart)-Date.parse(s.start))/1000;
  const start=Math.round(delay*8000), count=Math.round(s.matchedSeconds*8000);
  if (!(start>=0&&count>0&&count<=ad.length&&start+count<=clip.length)) return null;
  for (let i=0;i<count;i++) if (clip[start+i]!==ad[i]) return null;
  if (!ad.subarray(0,count).some(Boolean)) return null;
  if (s.outcome==='heard') return count===ad.length?{delay}:null;
  if (count>=ad.length||!ad.subarray(count).some(Boolean)||clip.subarray(start+count).some(Boolean)) return null;
  return {delay,cut:count/8000};
}

function configureRows(c) {
  const rows=document.querySelectorAll('.air-row');
  c.slots.forEach(async (slot,i)=>{
    const row=rows[i], clip=safeURL(slot.clip);
    if (!row||!clip) return;
    if (slot.outcome==='missed'&&slot.digest&&slot.coverage===1) {
      const data=await samplesFor(clip);
      if (data?.length&&!data.some(Boolean)&&row.isConnected) {
        silentClips.add(slot.digest);
        row.querySelector('.outcome strong').textContent='Silence';
      }
    }
    const cue=row.querySelector('.jump-row'), master=safeURL(c.creative?.url);
    if (slot.outcome!=='shortened'||!master) return;
    const [samples,ad]=await Promise.all([samplesFor(clip),samplesFor(master)]);
    const match=alignment(slot,samples,ad);
    if (!row.isConnected||!match?.cut) return;
    if (slot.digest) {
      verifiedCuts.add(slot.digest);
      row.querySelector('.outcome strong').textContent=decision(slot).result;
    }
    if (!cue||slot.id===selectedSlot) return;
    cue.hidden=false;
    cue.onclick=()=>{
      player?.pause();
      selectedSlot=slot.id;
      sourceMode='listener';
      render(Math.max(0,match.delay+match.cut-2));
      byId('play-audio').focus({preventScroll:true});
      document.querySelector('.transport').scrollIntoView({block:'nearest'});
    };
  });
}

function monitor(c) {
  const slot=getSlot(c), listener=safeURL(slot?.clip), master=safeURL(c.creative?.url);
  const pending=!listener&&c.slots.every(s=>['scheduled','cancelled'].includes(s.outcome));
  const key=JSON.stringify([c.id,slot?.id,listener,master]);
  if (playerKey!==key) {
    if (player) { player.pause(); player.currentTime=0; }
    playerKey=key;
    sourceMode=pending?'approved':'listener';
  }
  const approved=sourceMode==='approved', url=approved?master:listener;
  const label=pending?'Ad preview':'Airing '+slot?.number;
  const source=(id,name,kind,available)=>'<button type="button" data-source="'+id+'" aria-pressed="'+(sourceMode===id)+'"'+(available?'':' disabled')+'>'+icon(kind,17)+name+'</button>';
  return '<section class="transport" aria-label="Audio player"><div class="transport-head"><div class="sources" role="group" aria-label="Recording source">'+
    (pending?'':source('listener','Listener recording','radio',listener))+source('approved',pending?'Original ad':'Approved ad','evidence',master)+'</div>'+
    '<span class="track-title">'+esc(label)+' <span>·</span> '+seconds(c.creative?.duration)+' booked</span></div>'+
    (url?'<div id="player-line" class="player-line" data-src="'+esc(url)+'"><div class="console"><button type="button" class="play" id="play-audio" aria-label="Play audio">'+icon('play',25)+'</button>'+
      '<span class="counter" id="player-time">0:00</span></div><div class="wave" id="wave-wrap"><canvas id="wave" aria-hidden="true"></canvas><div id="ruler" aria-hidden="true"></div><span id="cut-marker" hidden></span><span id="playhead"></span><input type="range" id="seek" aria-label="Audio position" min="0" max="1000" value="0" step="1" disabled></div></div>':
      '<p class="player-empty">No listener recording is available for this window.</p>')+
    '<div class="cue" id="cue" hidden><span id="cue-label"></span><button type="button" id="jump-cut">'+icon('cut',16)+'Jump to cut</button></div>'+
    '<p id="player-error" class="monitor-error" role="status"></p></section>';
}

function paintWave(data,duration) {
  const wrap=byId('wave-wrap'), canvas=byId('wave');
  if (!canvas||!Number.isFinite(duration)) return;
  const w=canvas.clientWidth,h=canvas.clientHeight,pixel=Math.min(3,window.devicePixelRatio||1);
  canvas.width=w*pixel; canvas.height=h*pixel;
  const ctx=canvas.getContext('2d');
  ctx.scale(pixel,pixel);
  const ticks=w<420?3:6;
  const labels=[];
  for (let i=0;i<=ticks*5;i++) {
    const x=w*i/(ticks*5), major=i%5===0;
    ctx.fillStyle=major?'#627284':'#445368';
    ctx.fillRect(Math.min(w-1,Math.floor(x)),h-(major?7:3),1,major?7:3);
    if (major) labels.push('<span style="left:'+100*i/(ticks*5)+'%">'+elapsed(Math.round(duration*i/(ticks*5)))+'</span>');
  }
  byId('ruler').innerHTML=labels.join('');
  if (!data) return;
  const mid=(h-10)/2;
  ctx.fillStyle='#637687'; ctx.fillRect(0,mid,w,1);
  const bins=Math.ceil(w/3), step=w/bins;
  const peaks=new Float32Array(bins);
  let peak=0;
  for (let i=0;i<data.length;i++) {
    const bin=Math.floor(i*bins/data.length);
    peaks[bin]=Math.max(peaks[bin],Math.abs(data[i]));
    peak=Math.max(peak,peaks[bin]);
  }
  if (!peak) return;
  ctx.fillStyle='#b9dacf';
  peaks.forEach((value,i)=>{
    const height=(h-12)*value/peak;
    if (height) ctx.fillRect(i*step,mid-height/2,step*.69,height);
  });
}

function positionHead() {
  if (!player||!byId('playhead')||!Number.isFinite(player.duration)) return;
  byId('playhead').style.left=100*player.currentTime/player.duration+'%';
  if (!player.paused&&!matchMedia('(prefers-reduced-motion: reduce)').matches) frame=requestAnimationFrame(positionHead);
}
function syncPlayer() {
  const btn=byId('play-audio'), seek=byId('seek'), time=byId('player-time');
  const playing=!!(btn&&player&&!player.paused);
  document.body.classList.toggle('listening',playing);
  if (!btn||!player) return;
  const label=playing?'Pause audio':'Play audio';
  if (btn.getAttribute('aria-label')!==label) {
    btn.innerHTML=icon(playing?'pause':'play',25);
    btn.setAttribute('aria-label',label);
  }
  for (const row of document.querySelectorAll('[data-action=listen]')) {
    const active=playing&&sourceMode==='listener'&&row.dataset.id===String(selectedSlot);
    const slot=getSlot(getCampaign(),row.dataset.id);
    if (!slot) continue;
    const rowLabel=(active?'Pause':'Play')+' airing '+slot.number;
    if (row.getAttribute('aria-label')!==rowLabel) {
      row.innerHTML=icon(active?'pause':'play',16);
      row.setAttribute('aria-label',rowLabel);
    }
  }
  const duration=player.duration, t=player.currentTime||0;
  seek.disabled=!Number.isFinite(duration);
  seek.value=duration?Math.round(t/duration*1000):0;
  seek.setAttribute('aria-valuetext',elapsed(t)+' of '+elapsed(duration));
  time.textContent=elapsed(t)+' / '+(seek.disabled?'…':elapsed(duration));
  cancelAnimationFrame(frame);
  positionHead();
}

function setupPlayer(seekTo=0) {
  const gen=++playerGeneration, line=byId('player-line');
  const c=getCampaign(), slot=getSlot(c);
  let link=null, wave=null;
  const fresh=()=>gen===playerGeneration;
  if (player&&(!line||player.src!==line.dataset.src)) {
    const old=player;
    player=null;
    old.pause(); old.removeAttribute('src'); old.load();
  }
  const panel=document.querySelector('.transport');
  if (panel) {
    panel.querySelectorAll('[data-source]').forEach(btn=>btn.onclick=()=>{
      if (sourceMode===btn.dataset.source) return;
      const t=player?.currentTime||0;
      const aligned=link?Math.max(0,sourceMode==='listener'?t-link.delay:t+link.delay):0;
      if (player) player.pause();
      document.querySelectorAll('audio').forEach(a=>a.pause());
      sourceMode=btn.dataset.source;
      panel.outerHTML=monitor(c);
      setupPlayer(aligned);
      document.querySelector('[data-source="'+sourceMode+'"]').focus({preventScroll:true});
    });
  }
  if (!line) { syncPlayer(); window.onresize=null; return; }
  if (!player) {
    player=new Audio();
    player.preload='metadata';
    player.src=line.dataset.src;
  }
  const audio=player, status=byId('player-error');
  function draw() { if (fresh()) paintWave(wave,audio.duration); }
  function reportFailure() {
    if (!fresh()) return;
    status.innerHTML='Recording unavailable. <button type="button">Retry audio</button>';
    status.querySelector('button').onclick=()=>{
      panel.querySelector('.play').focus();
      audio.load();
      setupPlayer();
    };
  }
  function ready() {
    if (!fresh()) return;
    if (seekTo) { audio.currentTime=Math.min(audio.duration,seekTo); seekTo=0; }
    status.textContent='';
    draw(); syncPlayer();
  }
  audio.onloadedmetadata=ready;
  audio.onwaiting=()=>{ if (fresh()) status.textContent='Buffering audio…'; };
  audio.onplaying=()=>{ if (fresh()) status.textContent=''; };
  audio.oncanplay=()=>{ if (fresh()&&!audio.error) status.textContent=''; };
  audio.onerror=reportFailure;
  audio.ontimeupdate=audio.onplay=audio.onpause=audio.onended=()=>{ if (fresh()) syncPlayer(); };
  if (audio.error) reportFailure();
  else if (audio.readyState>=1) ready();
  else status.textContent='Loading audio…';
  byId('play-audio').onclick=async()=>{
    try {
      if (audio.paused) {
        document.querySelectorAll('audio').forEach(a=>a.pause());
        await audio.play();
      } else audio.pause();
    } catch (err) { if (err.name!=='AbortError') reportFailure(); }
  };
  const seek=byId('seek');
  seek.oninput=()=>{ audio.currentTime=Number(seek.value)/1000*audio.duration; syncPlayer(); };
  seek.onkeydown=e=>{
    if (!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(e.key)) return;
    e.preventDefault();
    audio.currentTime=Math.max(0,Math.min(audio.duration,audio.currentTime+(['ArrowLeft','ArrowDown'].includes(e.key)?-1:1)));
    syncPlayer();
  };
  syncPlayer();
  window.onresize=draw;
  samplesFor(audio.src).then(samples=>{
    if (!fresh()) return;
    wave=samples;
    draw();
    byId('wave-wrap').classList.toggle('no-wave',!wave&&!audio.error);
  });
  const listener=safeURL(slot?.clip), approved=safeURL(c.creative?.url);
  if (!listener||!approved) return;
  Promise.all([samplesFor(listener),samplesFor(approved)]).then(([clip,ad])=>{
    if (!fresh()) return;
    link=alignment(slot,clip,ad);
    if (!link) {
      if (sourceMode==='approved') {
        byId('cue-label').textContent='No verified alignment. Each recording starts separately.';
        byId('jump-cut').hidden=true;
        byId('cue').hidden=false;
      }
      return;
    }
    if (!link.cut) return;
    const cut=link.cut+(sourceMode==='listener'?link.delay:0);
    const marker=byId('cut-marker');
    marker.style.left=100*cut*8000/(sourceMode==='listener'?clip:ad).length+'%';
    marker.hidden=false;
    byId('cue-label').textContent='Cut at '+elapsed(cut)+' · '+seconds(link.cut)+' of the ad played';
    byId('cue').hidden=false;
    byId('jump-cut').onclick=()=>{
      audio.pause();
      seekTo=Math.max(0,cut-2);
      if (audio.readyState>=1) ready();
      byId('play-audio').focus({preventScroll:true});
    };
  });
}
