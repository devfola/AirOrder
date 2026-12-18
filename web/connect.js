'use strict';

// Public monitoring is separate from the operational recorder and the ledger.
const stationStream='https://listen.181fm.com/181-power_128k.mp3';
const stationPage='https://www.181fm.com/links';
let stopWindow=null;
function liveDialog() {
  const campaign=getCampaign();
  const master=safeURL(campaign?.creative?.url);
  const title=campaign?.trial?campaign.name:'Northline Coffee';
  dialogView('181.FM Power 181','<div class="dialog-body">'+
    '<p>Listen to 36 seconds of the public stream and compare it with your selected ad. This check cannot book airtime or trigger a payment.</p>'+
    '<div class="live-box"><div><strong>Live audio check</strong><span id="live-time">0:00 / 0:36</span></div>'+
    '<meter id="live-level" min="-70" max="0" low="-58" high="-2" optimum="-18" value="-70" aria-label="Audio level"></meter>'+
    '<p id="live-state" role="status">Ready to listen</p></div>'+
    '<dl class="facts">'+fact('Compare with',esc(title))+fact('Station access','Monitoring only')+'</dl>'+
    '<p class="muted">Starting connects your browser to <a href="'+stationPage+'" rel="noopener noreferrer" target="_blank">181.FM</a>. Your ad stays here. The audio check runs in memory and saves no broadcast.</p>'+
    '</div>',button('mute-live','Mute','','','')+button('start-live','Start listening','radio','primary'));
  const start=dlg.querySelector('[data-action=start-live]'), mute=dlg.querySelector('[data-action=mute-live]');
  const stateLine=byId('live-state'), counter=byId('live-time'), meter=byId('live-level');
  mute.hidden=true;
  start.onclick=async()=>{
    if (stopWindow) { stopWindow('Stopped. Incomplete recordings cannot verify an ad.'); return; }
    let stream,ctx,node,output,worker,timer,active=true,collecting=false,position=0,reference;
    const buffer=new Float32Array(36*8000);
    function closeStream() {
      collecting=false;
      if (stream) {
        stream.onplaying=stream.onwaiting=stream.onstalled=stream.onerror=stream.onended=null;
        stream.pause(); stream.removeAttribute('src'); stream.load(); stream=null;
      }
      if (node) { node.port.onmessage=null; node.disconnect(); }
      if (ctx&&ctx.state!=='closed') ctx.close().catch(()=>{});
      mute.hidden=true;
      meter.value=-70;
    }
    function finish(message) {
      if (!active) return;
      active=false; clearTimeout(timer); closeStream(); worker?.terminate();
      buffer.fill(0);
      stopWindow=null;
      stateLine.textContent=message;
      start.textContent='Listen again';
    }
    function lost() { finish('Stream interrupted. No decision was made. Try again or open the station link.'); }
    stopWindow=finish;
    start.textContent='Stop';
    stateLine.textContent='Connecting to 181.FM…';
    counter.textContent='0:00 / 0:36';
    timer=setTimeout(lost,18000);
    try {
      ctx=new AudioContext({sampleRate:8000});
      await ctx.resume();
      if (!active) return;
      [,reference]=await Promise.all([ctx.audioWorklet.addModule('./window.js'),master?samplesFor(master):null]);
      if (!active) return;
      if (reference?.length!==240000||ctx.sampleRate!==8000) return finish('A 30-second reference ad and browser audio support are required.');
      stream=new Audio();
      stream.crossOrigin='anonymous';
      node=new AudioWorkletNode(ctx,'listen-window',{channelCount:1,channelCountMode:'explicit',outputChannelCount:[1]});
      output=ctx.createGain();
      ctx.createMediaElementSource(stream).connect(node).connect(output).connect(ctx.destination);
      mute.onclick=()=>{
        output.gain.value=output.gain.value?0:1;
        mute.textContent=output.gain.value?'Mute':'Unmute';
      };
      stream.onerror=stream.onended=lost;
      stream.onwaiting=()=>{if (collecting) lost();};
      stream.onplaying=()=>{
        collecting=true;
        mute.textContent='Mute'; mute.hidden=false;
        stateLine.textContent='Listening to Power 181';
        clearTimeout(timer); timer=setTimeout(lost,42000);
      };
      node.port.onmessage=({data})=>{
        if (!active||!collecting) return;
        buffer.set(data,position); position+=data.length;
        meter.value=Math.max(-70,10*Math.log10(data.reduce((sum,v)=>sum+v*v,0)/data.length));
        counter.textContent=elapsed(position/8000)+' / 0:36';
        if (position===buffer.length) {
          clearTimeout(timer); closeStream();
          stateLine.textContent='Comparing the recording…';
          timer=setTimeout(lost,10000);
          if (!buffer.some(v=>Math.abs(v)>.0001)) return finish('No audible signal. This check is inconclusive.');
          try {
            worker=new Worker('./listener.js');
            worker.onerror=lost;
            worker.onmessage=({data})=>finish(data.outcome==='heard'?'Full match detected. Monitoring only.':
              data.outcome==='shortened'?'Partial match. Review with the station.':'No full match in these 36 seconds.');
            worker.postMessage({reference,recording:buffer});
          } catch { lost(); }
        }
      };
      stream.src=stationStream;
      await stream.play();
    } catch { lost(); }
  };
}
function pilotLink() {
  if (!practiceSite) return '';
  if (document.body.dataset.pilot==='inbox') return button('pilot','Discuss a pilot','arrow','subtle');
  if (document.body.dataset.pilot==='link') return '<a class="button subtle" target="_blank" rel="noopener noreferrer" href="https://airorder.pages.dev/pilot">Discuss a pilot '+icon('arrow',16)+'</a>';
  return '';
}
function pilotDialog() {
  if (document.body.dataset.pilot!=='inbox') return;
  dialogView('Discuss a pilot','<form id="pilot-form"><div class="dialog-body">'+
    '<p>Ask AirOrder about a trial. No airtime is booked and no money moves.</p>'+
    '<div class="form-grid"><label class="field">I represent<select class="select" name="role"><option value="advertiser">An advertiser or agency</option><option value="station">A radio station</option></select></label>'+
    '<label class="field">Reply email<input type="email" name="email" autocomplete="email" maxlength="254" required></label>'+
    '<label class="field wide"><span id="station-label">Preferred station (optional)</span><input name="station" maxlength="100"></label>'+
    '<label class="field">Dates (optional)<input name="schedule" maxlength="120" placeholder="e.g. Weekday mornings in May"></label>'+
    '<label class="field">Budget (optional)<input name="budget" maxlength="60" placeholder="Include the currency"></label>'+
    '<input type="text" hidden name="website" autocomplete="off" tabindex="-1"></div>'+
    '<p class="form-hint">We keep your details private and use them to reply. Your audio and bookings stay here.</p>'+
    '<p role="alert" class="form-error" hidden></p></div><div class="dialog-foot">'+button('close','Cancel')+'<button type="submit" class="button primary">Send enquiry</button></div></form>');
  const form=byId('pilot-form'), submit=form.querySelector('[type=submit]'), alert=form.querySelector('[role=alert]');
  let id=crypto.randomUUID();
  form.oninput=()=>{id=crypto.randomUUID(); alert.hidden=true;};
  form.elements.role.onchange=()=>{
    const station=form.elements.role.value==='station';
    byId('station-label').textContent=station?'Station name':'Preferred station (optional)';
    form.elements.station.required=station;
  };
  form.onsubmit=async e=>{
    e.preventDefault();
    if (submit.disabled) return;
    const body=Object.fromEntries(new FormData(form).entries());
    for (const k in body) body[k]=body[k].trim();
    body.id=id;
    for (const el of form.elements) el.disabled=true;
    submit.textContent='Sending…';
    try {
      const response=await fetch('/api/pilot',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),credentials:'omit',signal:AbortSignal.timeout(15000)});
      const result=await response.json();
      if (response.status===429) { alert.textContent='Daily limit reached. Please try tomorrow.';alert.hidden=false;return; }
      if (response.status===400) { alert.textContent='Check your email address and station name.';alert.hidden=false;return; }
      if (!response.ok||!result.received||result.id!==body.id) throw Error();
      if (dlg.open&&form.isConnected) dialogView('Enquiry received','<div class="dialog-body"><p>AirOrder has your details. Save this reference for follow-up.</p><p class="fact-hash">'+esc(result.id)+'</p></div>',button('close','Done','','primary'));
      else say('Your pilot enquiry was received.');
    } catch {
      alert.textContent='We couldn’t confirm delivery. Check your connection and retry with the same details.';
      alert.hidden=false;
    } finally {
      for (const el of form.elements) el.disabled=false;
      submit.textContent='Send enquiry';
    }
  };
}
document.addEventListener('click',e=>{
  const action=e.target.closest('[data-action]')?.dataset.action;
  if (action==='pilot') pilotDialog();
  if (action==='monitor-live') liveDialog();
});
document.addEventListener('visibilitychange',()=>{if (document.hidden) stopWindow?.('Monitoring stopped when you left the tab.');});
window.addEventListener('pagehide',()=>stopWindow?.('Stopped.'));
