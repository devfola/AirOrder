// node ops/test-pilots.mjs (Node 22+). Exercise the actual handler against in-memory SQLite.
import assert from 'node:assert/strict';
import { DatabaseSync } from 'node:sqlite';
import { readFileSync } from 'node:fs';
import worker from './pages-worker.mjs';

const db=new DatabaseSync(':memory:');
db.exec(readFileSync(new URL('pilots.sql',import.meta.url),'utf8'));
const env={
  PILOTS:{prepare(sql){return {bind(...args){return {
    run:()=>({meta:db.prepare(sql).run(...args)}),
    first:()=>db.prepare(sql).get(...args)
  };}};}},
  ASSETS:{fetch:req=>new Response(new URL(req.url).pathname)}
};
const origin='https://airorder.pages.dev';
const data={role:'station',id:crypto.randomUUID(),station:'Studio test',schedule:'Weekends',budget:'',email:'test@example.invalid'};
async function send(details,options={},vars=env) {
  const body=JSON.stringify(details);
  const req=new Request(origin+'/api/pilot',{method:'POST',headers:{
    'Content-Type':'application/json',Origin:origin,'Content-Length':Buffer.byteLength(body),...options},body});
  return worker.fetch(req,vars);
}
const result=await send(data);
assert.equal(result.status,201);
assert.deepEqual(await result.json(),{received:true,id:data.id});
assert.equal((await send(data)).status,200);
assert.equal((await send({...data,station:'different'})).status,409);
assert.equal(db.prepare('SELECT count(*) n FROM enquiries').get().n,1);
for (const invalid of [{role:'operator'},{email:'fake'},{station:' '},{website:'spam'},{id:'x'},{budget:'4\n5'}])
  assert.equal((await send({...data,...invalid})).status,400);
assert.equal((await send(data,{Origin:'https://elsewhere.example'})).status,403);
assert.equal((await send(data,{'Content-Length':'6000'})).status,413);
assert.equal((await send(data,{'Content-Type':'text/plain'})).status,415);
assert.equal((await send(data,{},{PILOTS:null})).status,503);
assert.equal((await send(data,{},{PILOTS:{prepare(){throw Error('failed');}}})).status,503);
assert.equal((await worker.fetch(new Request(origin+'/api/pilot'),env)).status,405);
for (let n=1;n<=7;n++) assert.equal((await send({...data,id:crypto.randomUUID(),role:'advertiser',station:''})).status,201);
assert.equal((await send({...data,id:crypto.randomUUID()})).status,429);
assert.equal((await send(data)).status,200);
for(const p of ['/book','/my-ads','/pilot']) assert.equal(await (await worker.fetch(new Request(origin+p),env)).text(),'/');
console.log('Pilot form passed. Both roles, private storage, idempotency, rate limits, bad requests, storage faults and deep links.');
db.close();
