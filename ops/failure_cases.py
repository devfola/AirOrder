"""Independent devnet diagnostics: insufficient liquidity and a real listener disconnect."""
import argparse
import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from urllib.request import Request,urlopen

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('folder',type=Path)
args=parser.parse_args()
folder=args.folder.resolve()
folder.mkdir(parents=True,exist_ok=True)
if (folder/'ledger.sqlite').exists():
    raise SystemExit('Use a fresh diagnostic directory.')
os.environ.update(AIRORDER_DATA=str(folder),AIRORDER_NETWORK='devnet',AIRORDER_PORT='8769')
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import audio_engine
import payments
import server
import store
from prove import snapshot

server.prepare()
f=payments.Fiber()
nodes=f.identify()
baseline=snapshot(nodes,f)
url=server.LOCAL_STREAM
allow=folder/'private'/'allowlist.json'
allow.write_text(json.dumps([url]))
def listen():
    return subprocess.Popen([sys.executable,str(ROOT/'audio_engine.py'),'listen','--allowlist',str(allow),
                             '--url',url,'--archive',str(folder/'monitor')],creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)

def order(name,start,price):
    with store.db(True) as c:
        store.setting(c,'identity.devnet',json.dumps(nodes))
        oid=store.new_order(c,dict(name=name,creativeId='demo',stationId='relay',starts=[store.utc(start)],
                            price=price,cap=price,feeCap=0),'northline','devnet')
        store.order_action(c,oid,'accept','station','relay')
        store.order_action(c,oid,'authorize','advertiser','northline')
        return c.execute("SELECT id FROM slots WHERE order_id=?",(oid,)).fetchone()[0]

def until(predicate, timeout):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        payments.tick(f)
        if predicate():
            return
        time.sleep(.25)
    raise RuntimeError('Fault check timed out.')

app=server.ThreadingHTTPServer(('127.0.0.1',8769),server.Handler)
threading.Thread(target=app.serve_forever,daemon=True).start()
listener=listen()
report={}
try:
    start=time.time()+14
    outage=order('Interrupted monitor diagnostic',start,10000)
    failed=order('Insufficient channel liquidity diagnostic',start+42,100000*10**8)
    until(lambda:payments.read_slot(outage)['payment']=='held' and payments.read_slot(failed)['payment']=='failed',12)
    with store.db() as c:
        token=store.config(c,'station')
    req=Request('http://127.0.0.1:8769/api/state',headers={'Authorization':'Bearer '+token})
    with urlopen(req,timeout=3) as response:
        station=json.load(response)
    failed_view=next(s for o in station['campaigns'] for s in o['slots'] if s['id']==failed)
    assert 'liquidity' in failed_view['paymentNote'] and failed_view['payment']=='failed' and time.time()<start+42
    report['failedHold']={'observedByStationUTC':store.utc(time.time()),'windowUTC':failed_view['start'],
                          'payment':failed_view['payment'],'reason':failed_view['paymentNote']}
    print('Failed hold visible to station before airtime',flush=True)
    time.sleep(max(0,start+6-time.time()))
    listener.terminate()
    listener.wait(timeout=8)
    time.sleep(5)
    assert not audio_engine.monitor_status(folder/'monitor')['online']
    listener=listen()
    time.sleep(max(0,start+41-time.time()))
    server.monitor_tick()
    s=payments.read_slot(outage)
    evidence=json.loads(s['evidence'])
    assert s['outcome']=='unverified' and 0<evidence['coverage']<1 and s['payment']=='held'
    with store.db(True) as c:
        try:
            store.review(c,outage,'editor','confirm','Interrupted capture cannot verify the complete airing.')
        except store.Problem:
            pass
        else:
            raise AssertionError('Reviewer could confirm incomplete capture.')
        store.review(c,outage,'editor','cancel','Monitor disconnected during the window. Cancel this hold.')
    until(lambda:payments.read_slot(outage)['payment']=='released',20)
    final=payments.read_slot(outage)
    report['outage']={'outcome':final['outcome'],'coverage':evidence['coverage'],'longestGapSeconds':evidence['longest_gap_seconds'],
                      'evidenceSHA256':evidence['digest'],'payment':final['payment'],'receipt':json.loads(final['receipt'])}
    until(lambda:all(c['pending_tlcs']==0 for c in snapshot(nodes,f).values()),15)
    after=snapshot(nodes,f)
    for name in nodes:
        assert after[name]['local_balance']==baseline[name]['local_balance']
    report['stationNetShannons']=0
    report['outstandingHolds']=0
    report['checkedUTC']=store.utc(time.time())
    (folder/'fault-results.json').write_text(json.dumps(report,indent=2))
    print('Disconnected capture unverified, both nodes reconciled cancellation, station net zero',flush=True)
finally:
    if listener.poll() is None:
        listener.terminate()
        listener.wait(timeout=8)
    app.shutdown()
    app.server_close()
