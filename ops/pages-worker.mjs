// Cloudflare Pages advanced mode. No account or inbox read endpoint is exposed.
function reply(status, body) {
  return Response.json(body,{status,headers:{'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'}});
}
async function hash(value) {
  const digest=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(value));
  return Array.from(new Uint8Array(digest),n=>n.toString(16).padStart(2,'0')).join('');
}
async function enquiry(request, db, url) {
  if (request.method!=='POST') return reply(405,{error:'Use the enquiry form.'});
  if (request.headers.get('Origin')!==url.origin) return reply(403,{error:'Open this form on AirOrder.'});
  if (!db) return reply(503,{error:'The pilot inbox is temporarily unavailable.'});
  if (!/^application\/json(?:;|$)/i.test(request.headers.get('Content-Type')||'')) return reply(415,{error:'Expected JSON.'});
  const length=Number(request.headers.get('Content-Length'));
  if (!length || length>4096) return reply(413,{error:'Keep your enquiry under 4 KB.'});
  const data=await request.json().catch(()=>null);
  const valid=(v,n)=>typeof v==='string'&&v.length<=n&&!/[\x00-\x1F\x7F]/.test(v);
  if (!data||typeof data.id!=='string'||!/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(data.id)||
      !['advertiser','station'].includes(data.role)||!valid(data.email,254)||!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(data.email)||
      !valid(data.station,100)||!valid(data.schedule,120)||!valid(data.budget,60)||data.website||
      (data.role==='station'&&!data.station.trim())) return reply(400,{error:'Check your contact and campaign details.'});
  const values=[data.role,data.email.toLowerCase(),data.station.trim(),data.schedule.trim(),data.budget.trim()];
  const dayKey=await hash(new Date().toISOString().slice(0,10)+'/'+(request.headers.get('CF-Connecting-IP')||'local'));
  const fingerprint=await hash(JSON.stringify(values));
  const res=await db.prepare('INSERT INTO enquiries(id,role,email,station,schedule,budget,request_hash,day_key) '+
    'SELECT ?,?,?,?,?,?,?,? WHERE (SELECT count(*) FROM enquiries WHERE day_key=?)<8 ON CONFLICT(id) DO NOTHING')
    .bind(data.id,...values,fingerprint,dayKey,dayKey).run();
  if (res.meta.changes===1) return reply(201,{received:true,id:data.id});
  const prior=await db.prepare('SELECT request_hash FROM enquiries WHERE id=?').bind(data.id).first();
  if (prior?.request_hash===fingerprint) return reply(200,{received:true,id:data.id});
  if (prior) return reply(409,{error:'The original enquiry was already received.'});
  return reply(429,{error:'Daily limit reached. Try again tomorrow.'});
}
export default {
  async fetch(request,env) {
    const url=new URL(request.url);
    if (url.pathname==='/api/pilot') {
      try { return await enquiry(request,env.PILOTS,url); }
      catch { return reply(503,{error:'Could not confirm receipt. Please try again.'}); }
    }
    if (url.pathname.startsWith('/api/')) return reply(404,{error:'Unknown path.'});
    if (url.pathname==='/book'||url.pathname==='/my-ads'||url.pathname==='/pilot') {
      url.pathname='/';
      return env.ASSETS.fetch(new Request(url,request));
    }
    return env.ASSETS.fetch(request);
  }
};
