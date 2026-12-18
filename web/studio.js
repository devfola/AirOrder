'use strict';

// Only loaded by the portable site. The featured run is immutable. Practice
// orders have their own data store and use no RPC, invoice or wallet APIs.
const studio = (() => {
  const rate = 8000;
  const urls = new Set();
  const sessionKey = 'airorder.selected';
  let database, example;

  function asURL(blob) {
    const url = URL.createObjectURL(blob);
    urls.add(url);
    return url;
  }

  function remember(id) {
    try { sessionStorage.setItem(sessionKey, id); } catch {}
  }

  function hydrate(record) {
    const c = structuredClone(record);
    // Earlier browser bookings stored the display label in the currency field.
    if (c.trial && c.asset === 'demo CKB') c.asset = 'CKB';
    if (c.creative.blob) c.creative.url = asURL(c.creative.blob);
    for (const slot of c.slots) if (slot.audio) slot.clip = asURL(slot.audio);
    return c;
  }

  async function load(snapshot) {
    example = snapshot.campaigns[0];
    try {
      database = await new Promise((resolve, reject) => {
        const req = indexedDB.open('airorder-practice', 1);
        req.onupgradeneeded = () => req.result.createObjectStore('orders', {keyPath:'id'});
        req.onerror = () => reject(req.error);
        req.onsuccess = () => resolve(req.result);
      });
      const records = await new Promise((resolve, reject) => {
        const req = database.transaction('orders').objectStore('orders').getAll();
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => reject(req.error);
      });
      records.sort((a,b) => b.createdUTC.localeCompare(a.createdUTC));
      snapshot.campaigns.push(...records.map(hydrate));
    } catch {
      database = null;
    }
    try { activeId = history.state?.campaign || sessionStorage.getItem(sessionKey); } catch {}
  }

  function allocation(c) {
    let earned = 0, held = 0;
    for (const slot of c.slots) {
      if (slot.payment === 'paid') earned += slot.amount;
      if (slot.payment === 'held') held += slot.amount;
    }
    return {earned, held, reserved:0, fees:0, available:c.cap - earned - held};
  }

  async function commit(record) {
    const previous = record.revision;
    record.revision++;
    record.totals = allocation(record);
    if (database) {
      await new Promise((resolve, reject) => {
        const tx = database.transaction('orders','readwrite');
        const store = tx.objectStore('orders');
        const lookup = store.get(record.id);
        let conflict = false;
        lookup.onsuccess = () => {
          if ((lookup.result?.revision || 0) !== previous) {
            conflict = true;
            tx.abort();
          } else store.put(record);
        };
        tx.oncomplete = () => resolve();
        tx.onabort = () => reject(new Error(conflict ?
          'This booking changed in another tab. Reload to see its latest status.' :
          'This browser could not save the booking. Check available storage and retry.'));
      });
    }
    const old = state.campaigns.find(c => c.id === record.id);
    if (old) {
      for (const url of [old.creative.url,...old.slots.map(s => s.clip)]) {
        if (urls.delete(url)) URL.revokeObjectURL(url);
      }
      state.campaigns[state.campaigns.indexOf(old)] = hydrate(record);
    } else state.campaigns.splice(1, 0, hydrate(record));
    select(record.id);
  }

  function select(id, screen = 'campaigns') {
    if (dlg.open) dlg.close();
    const changing = activeId !== id;
    activeId = id;
    remember(id);
    selectedSlot = getCampaign().slots[0]?.id;
    currentScreen = screen;
    if (changing) history.pushState({campaign:id}, '', viewURL(screen));
    else history.replaceState({campaign:id}, '', viewURL(screen));
    render();
    window.scrollTo({top:0});
    byId('main').focus({preventScroll:true});
  }

  async function digest(blob) {
    const bytes = await crypto.subtle.digest('SHA-256', await blob.arrayBuffer());
    return [...new Uint8Array(bytes)].map(n => n.toString(16).padStart(2,'0')).join('');
  }

  async function getAudio(path) {
    const response = await fetch(path, {credentials:'omit'});
    if (!response.ok) throw new Error('The recording could not be loaded. Check your connection and retry.');
    return response.blob();
  }

  async function decode(blob) {
    const ctx = new OfflineAudioContext(1, 1, rate);
    let audio;
    try { audio = await ctx.decodeAudioData(await blob.arrayBuffer()); }
    catch { throw new Error('Choose a playable WAV or MP3 recording.'); }
    const samples = new Float32Array(audio.length);
    for (let channel = 0; channel < audio.numberOfChannels; channel++) {
      const source = audio.getChannelData(channel);
      for (let i = 0; i < source.length; i++) samples[i] += source[i] / audio.numberOfChannels;
    }
    return samples;
  }

  function wav(samples) {
    const buffer = new ArrayBuffer(44 + samples.length * 2);
    const view = new DataView(buffer);
    const tag = (at, text) => [...text].forEach((ch,i) => view.setUint8(at + i, ch.charCodeAt(0)));
    tag(0,'RIFF');
    view.setUint32(4, buffer.byteLength - 8, true);
    tag(8,'WAVEfmt ');
    view.setUint32(16,16,true);
    view.setUint16(20,1,true);
    view.setUint16(22,1,true);
    view.setUint32(24,rate,true);
    view.setUint32(28,rate * 2,true);
    view.setUint16(32,2,true);
    view.setUint16(34,16,true);
    tag(36,'data');
    view.setUint32(40,samples.length * 2,true);
    for (let i = 0; i < samples.length; i++) {
      view.setInt16(44 + i * 2, Math.round(Math.max(-1,Math.min(1,samples[i])) * 32767), true);
    }
    return new Blob([buffer],{type:'audio/wav'});
  }

  async function upload(file) {
    if (!file.size || file.size > 10 * 1024 * 1024) throw new Error('Choose a file up to 10 MiB.');
    const samples = await decode(file);
    if (Math.abs(samples.length / rate - 30) > 0.25) throw new Error('The ad must be 30 seconds long.');
    if (!samples.some(v => Math.abs(v) > 0.003)) throw new Error('This file sounds silent.');
    const normalized = new Float32Array(rate * 30);
    normalized.set(samples.subarray(0, normalized.length));
    const blob = wav(normalized);
    return {id:crypto.randomUUID(), name:file.name, blob, duration:30, digest:await digest(blob)};
  }

  async function create(order, ad) {
    const station = state.stations.find(s => s.id === order.stationId && s.id === 'relay');
    if (!station) throw new Error('Choose Relay FM to preview a booking.');
    const id = crypto.randomUUID();
    const creative = ad.id === 'demo' ? {...example.creative} : {...ad};
    delete creative.localURL;
    const version = await digest(new Blob([JSON.stringify({...order, recording:creative.digest})]));
    const slots = order.starts.map((start,i) => ({
      id:id+'-'+(i+1), number:i+1, start, end:new Date(Date.parse(start)+36000).toISOString(),
      amount:order.price, fee:0, payment:'scheduled', outcome:'scheduled'
    }));
    await commit({...order, id, version, creative, trial:true, revision:0, slots,
      station:station.name, asset:'CKB', createdUTC:new Date().toISOString(),
      status:'offered', authorized:false, terms:'Only a complete match earns the booked price. A partial or interrupted recording stays on hold for review.'});
  }

  function modeAt(mode, i) {
    if (mode === 'outage') return i === 0 ? 'outage' : 'full';
    if (mode === 'mixed') return ['full','short','silence'][i % 3];
    return 'full';
  }

  async function recording(c, reference, kind) {
    // For the bundled ad, replay the actual captured windows from the node run.
    if (!c.creative.blob && kind !== 'outage') {
      const original = example.slots[{full:0,short:1,silence:2}[kind]];
      if (example.slots.length === 3 && original?.clip &&
          original.outcome === ({full:'heard',short:'shortened',silence:'missed'})[kind]) {
        return getAudio(original.clip);
      }
    }
    const samples = new Float32Array((kind === 'outage' ? 10 : 36) * rate);
    const duration = {full:30,short:12,silence:0,outage:8}[kind];
    samples.set(reference.subarray(0,duration * rate), 2 * rate);
    return wav(samples);
  }

  function inspect(worker, reference, samples) {
    return new Promise((resolve,reject) => {
      const timer = setTimeout(() => reject(new Error('Audio check timed out. Run it again.')),15000);
      worker.onmessage = e => { clearTimeout(timer); resolve(e.data); };
      worker.onerror = () => { clearTimeout(timer); reject(new Error('The audio check could not start. Reload and retry.')); };
      worker.postMessage({reference, recording:samples});
    });
  }

  async function run(c, mode) {
    const creative = c.creative.blob || await getAudio(c.creative.url);
    if (await digest(creative) !== c.creative.digest) throw new Error('The ad changed. Start a new booking.');
    const reference = await decode(creative);
    const worker = new Worker('./listener.js');
    const checks = new Map();
    try {
      for (const [i,slot] of c.slots.entries()) {
        const kind = modeAt(mode,i);
        if (!checks.has(kind)) {
          const audio = await recording(c, reference, kind);
          const result = await inspect(worker,reference,await decode(audio));
          checks.set(kind, {...result, audio, digest:await digest(audio)});
        }
        const result = checks.get(kind);
        Object.assign(slot,result,{matchAlgorithm:'Browser waveform comparison · 125 ms frames'});
        if (result.offset != null) slot.matchStart = new Date(Date.parse(slot.start)+result.offset*1000).toISOString();
        if (result.outcome === 'heard') slot.payment = 'paid';
        if (result.outcome === 'missed') slot.payment = 'released';
      }
      c.finished = true;
    } finally { worker.terminate(); }
  }

  function pending(c) {
    return c.slots.find(s => s.payment === 'held' && ['shortened','unverified'].includes(s.outcome));
  }

  function banner(c) {
    let title, line, controls;
    const action = (id, label, style='primary') => button('practice',label,'',style,id);
    if (c.status === 'offered') {
      title = 'Station review · '+c.station;
      line = 'Listen to the ad and check the '+c.slots.length+' booked time'+(c.slots.length===1?'':'s')+'. Each full airing earns '+units(c.price)+' CKB.';
      controls = action('decline','Decline','') + action('accept','Accept booking');
    } else if (c.status === 'declined') {
      title = 'Booking declined';
      line = 'The station declined these times. No funds were held. You can book another time.';
      controls = '';
    } else if (!c.authorized) {
      title = 'Advertiser approval';
      line = c.station+' accepted. Approve up to '+units(c.cap)+' CKB. We’ll hold '+units(c.price)+' CKB per airing until the audio is checked.';
      controls = action('approve','Approve budget');
    } else if (!c.finished) {
      title = 'Check what the listener heard';
      line = 'Choose how the station plays your ad. The listener compares each recording with the original.';
      const mixed = c.slots.length === 2 ? 'Full, then shortened' : 'Full, shortened, then silent';
      controls = '<select class="select" id="trial-mode" aria-label="Playback test">'+
        (c.slots.length > 1 ? '<option value="mixed">'+mixed+'</option>' : '')+
        '<option value="full">All airings in full</option><option value="outage">Listener drops out on airing 1</option></select>'+
        action('run','Run audio check');
    } else if (pending(c)) {
      const slot = pending(c);
      title = 'Review airing '+slot.number;
      line = slot.outcome === 'unverified' ? 'The listener disconnected. Review the incomplete recording before releasing the hold.' :
        'The listener heard only part of the ad. Listen before releasing the hold.';
      controls = button('inspect','Review recording','','primary',slot.id);
    } else {
      const count = c.slots.filter(s => s.payment === 'paid').length;
      title = 'Campaign complete';
      line = count+' of '+c.slots.length+' airings earned payment. '+units(c.totals.available)+' CKB remains available.';
      controls = '<a class="button primary" href="'+esc(viewURL('receipts'))+'">View breakdown</a>';
    }
    return '<section class="state-banner practice-step"><div><strong>'+esc(title)+'</strong><p>'+esc(line)+'</p></div><div class="actions">'+controls+'</div></section>';
  }

  async function change(action, btn, reason) {
    const current = getCampaign();
    if (!current?.trial) return;
    const c = structuredClone(current);
    if (action === 'accept' && c.status === 'offered') c.status = 'accepted';
    else if (action === 'decline' && c.status === 'offered') {
      c.status = 'declined';
      for (const slot of c.slots) { slot.payment = 'void'; slot.outcome = 'cancelled'; }
    } else if (action === 'approve' && c.status === 'accepted' && !c.authorized) {
      c.authorized = true;
      for (const slot of c.slots) slot.payment = 'held';
    } else if (action === 'run' && c.authorized && !c.finished) {
      btn.textContent = 'Checking audio…';
      await run(c,byId('trial-mode').value);
    } else if (action === 'release' && c.finished) {
      const slot = getSlot(c,btn.dataset.id);
      if (slot?.payment !== 'held') return;
      if (reason.length < 4) throw new Error('Add a short reason for your decision.');
      slot.reviewDecision = 'cancel';
      slot.reviewReason = reason;
      slot.payment = 'released';
    } else return;
    await commit(c);
  }

  function reviewForm(slot) {
    if (slot.payment !== 'held' || !['shortened','unverified'].includes(slot.outcome)) return '';
    return '<form id="practice-review" data-id="'+esc(slot.id)+'"><h3>Release this hold</h3>'+
      '<p>A full airing could not be verified. The reserved amount will return to your budget.</p>'+
      '<label class="field">Reason<textarea name="reason" rows="2" minlength="4" maxlength="500" required>'+
      (slot.outcome==='unverified'?'Listener disconnected during the airing.':'Only part of the approved ad played.')+
      '</textarea></label><p class="form-error" id="form-error" role="alert" hidden></p>'+
      '<button class="button primary" type="submit">Release hold</button></form>';
  }

  function exportCSV(c) {
    const rows = [['Mode','Station','Airing','UTC','Recording','Seconds matched','Status','Price (CKB)','Earned (CKB)','Held (CKB)','Recording SHA-256','Review decision','Review reason','Campaign','Cap (CKB)']];
    for (const s of c.slots) rows.push(['Simulation',c.station,s.number,s.start,s.outcome,s.matchedSeconds ?? '',s.payment,
      s.amount/1e8,s.payment==='paid'?s.amount/1e8:0,s.payment==='held'?s.amount/1e8:0,s.digest || '',
      s.reviewDecision || '',s.reviewReason || '',c.name,c.cap/1e8]);
    function cell(value) {
      let text = String(value);
      if (/^\s*[=+@-]/.test(text)) text = "'"+text;
      return /[",\n\r]/.test(text) ? '"'+text.replaceAll('"','""')+'"' : text;
    }
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob([rows.map(row => row.map(cell).join(',')).join('\r\n')],{type:'text/csv'}));
    link.download = 'airorder-practice.csv';
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href),30000);
  }

  // Reconcile the published artifacts only. This check never contacts an FNN.
  async function checkEvidence() {
    const proof = state.reconciliation;
    const order = example;
    const hashes = new Set();
    let earned = 0, fees = 0, paid = 0;
    const files = [order.creative, ...order.slots];
    await Promise.all(files.map(async file => {
      const source = safeURL(file.clip || file.url);
      if (!source || await digest(await getAudio(source)) !== file.digest) {
        throw new Error('A recording does not match the published SHA-256 digest.');
      }
    }));
    for (const slot of order.slots) {
      const r = slot.receipt;
      const settled = slot.payment === 'paid';
      if (!r || !slot.paymentHash || hashes.has(slot.paymentHash) || slot.paymentHash !== r.paymentHash ||
          r.amountShannons !== slot.amount || slot.amount !== order.price || r.feeShannons !== slot.fee ||
          r.asset !== order.asset || r.buyer.pubkey === r.station.pubkey ||
          r.buyer.pubkey !== state.nodes.buyer.pubkey || r.station.pubkey !== state.nodes.station.pubkey ||
          r.buyer.chain_hash !== r.station.chain_hash || slot.referenceSHA256 !== order.creative.digest ||
          r.stationStatus !== (settled?'Paid':'Cancelled') || r.buyerStatus !== (settled?'Success':'Failed') ||
          (settled ? slot.outcome !== 'heard' : slot.payment !== 'released')) {
        throw new Error('The recorded invoices and airing results do not agree.');
      }
      hashes.add(slot.paymentHash);
      if (settled) { earned += slot.amount; paid++; }
      fees += slot.fee;
    }
    const delta = side => BigInt(proof.after[side].local_balance) - BigInt(proof.before[side].local_balance);
    const totals = order.totals;
    if (delta('station') !== BigInt(earned) || delta('buyer') !== -BigInt(earned+fees) ||
        totals.held || totals.reserved || totals.earned !== earned || totals.fees !== fees ||
        earned + fees + totals.available !== order.cap || proof.after.station.pending_tlcs ||
        proof.after.buyer.pending_tlcs || proof.outstandingHolds !== 0) {
      throw new Error('The recorded balances do not reconcile with this budget.');
    }
    dialogView('Recorded evidence matches',
      '<div class="dialog-body"><p>Both Fiber nodes confirm the same payment. The recordings and balances match the receipts.</p>'+
      '<dl class="facts">'+fact('Audio files checked',files.length+' SHA-256 matches')+
      fact('Unique invoices',hashes.size)+fact('Payments settled',paid)+
      fact('Buyer spent',units(earned+fees)+' CKB')+fact('Station earned',units(earned)+' CKB')+
      fact('Open holds','0')+fact('Unused budget',units(totals.available)+' CKB')+'</dl>'+
      '<a class="text-link" href="./evidence.json" download>Download evidence (JSON)</a></div>',button('close','Done'));
  }

  document.addEventListener('click',async e => {
    const btn = e.target.closest('[data-action="practice"]');
    if (!btn||btn.disabled) return;
    const action = btn.dataset.id;
    if (action === 'example') return select(example.id,'receipts');
    if (action === 'export') return exportCSV(getCampaign());
    const label = btn.innerHTML;
    btn.disabled = true;
    try {
      if (action === 'verify') {
        btn.textContent = 'Checking files…';
        await checkEvidence();
      } else await change(action,btn);
    }
    catch (error) { say(error.message); }
    finally { btn.disabled=false; btn.innerHTML=label; }
  });

  document.addEventListener('submit',async e => {
    if (e.target.id !== 'practice-review') return;
    e.preventDefault();
    const submit = e.target.querySelector('button');
    if (submit.disabled) return;
    submit.disabled = true;
    try { await change('release',e.target,e.target.elements.reason.value.trim()); }
    catch (error) { errorInForm(error.message); submit.disabled=false; }
  });
  return {load, upload, create, banner, reviewForm, remember, owns:url => urls.has(url),
    storageNote:() => database ? 'Saved in this browser' : 'Saved for this visit only'};
})();
