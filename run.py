"""AirOrder supervisor. Start with python run.py, manage demo with python run.py --help."""
import argparse
import contextlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import traceback
import zipfile

import store
from store import DATA, ROOT, db
import payments
import server
from public_assets import ASSETS, copy_interface


@contextlib.contextmanager
def single_instance():
    lock=(DATA/'private'/'supervisor.lock').open('a+b')
    lock.seek(0)
    try:
        if os.name=='nt':
            import msvcrt
            if not lock.read(1):
                lock.write(b'1')
                lock.flush()
            lock.seek(0)
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except OSError:
        lock.close()
        raise SystemExit("An AirOrder supervisor is already running for this data directory.")
    try:
        yield
    finally:
        lock.close()


def private_links():
    with db() as conn:
        return {role:f'http://127.0.0.1:{server.PORT}/access/{role}#token='+store.config(conn,role) for role in store.ROLES}


def supervisor():
    server.prepare()
    url=server.LOCAL_STREAM
    stream=os.environ.get('AIRORDER_STREAM',url)
    allow=Path(os.environ.get('AIRORDER_ALLOWLIST',DATA/'private'/'streams.json'))
    if not allow.exists() and stream==url:
        allow.write_text(json.dumps([url]),encoding='utf-8')
    with single_instance():
        (DATA/'private'/'desk-links.json').write_text(json.dumps(private_links(),indent=2),encoding='utf-8')
        commands={'web':['server.py'],'payments':['payments.py'],'matcher':['run.py','match'],
                  'listener':['audio_engine.py','listen','--url',stream,'--allowlist',str(allow),'--archive',str(DATA/'monitor')]}
        if stream==url:
            commands['station']=['audio_engine.py','station','--spool',str(DATA/'playout.sqlite'),'--port',str(server.STATION_PORT)]
        print(f'AirOrder at http://127.0.0.1:{server.PORT}/judge',flush=True)
        print(f'Private desk links: {DATA / "private" / "desk-links.json"}',flush=True)
        jobs={}
        logfiles={k:(DATA/'logs'/(k+'.log')).open('ab',buffering=0) for k in commands}
        try:
            while True:
                for key,args in commands.items():
                    paused=(DATA/'private'/('pause-'+key)).exists()
                    p=jobs.get(key)
                    restart=DATA/'private'/('restart-'+key)
                    if p and p.poll() is None and (paused or restart.exists()):
                        p.terminate()
                        p.wait(timeout=8)
                    restart.unlink(missing_ok=True)
                    if not paused and (not p or p.poll() is not None):
                        jobs[key]=subprocess.Popen([sys.executable,'-u',*args],cwd=ROOT,stdout=logfiles[key],stderr=subprocess.STDOUT,
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
                (DATA/'private'/'pids.tmp').write_text(json.dumps({k:v.pid for k,v in jobs.items()}))
                (DATA/'private'/'pids.tmp').replace(DATA/'private'/'pids.json')
                if (DATA/'private'/'stop').exists():
                    (DATA/'private'/'stop').unlink()
                    break
                time.sleep(1)
        finally:
            for p in jobs.values():
                if p.poll() is None:
                    p.terminate()
            for p in jobs.values():
                p.wait(timeout=8)
            for log in logfiles.values():
                log.close()


def match():
    f=payments.Fiber()
    probe=0
    while True:
        try:
            server.monitor_tick()
            if time.monotonic()>=probe:
                probe=time.monotonic()+15
                try:
                    nodes=f.identify()
                    liquid=f.capacity(nodes)
                    whole,parts=divmod(liquid,10**8)
                    amount=f'{whole}.{parts:08d}'.rstrip('0').rstrip('.')
                    status=f'Two nodes connected · {amount} CKB outbound'
                except Exception as exc:
                    nodes=None
                    status=str(exc)
                with db(True) as conn:
                    store.setting(conn,'fiberStatus',status)
                    store.setting(conn,'nodes',json.dumps(nodes))
                    if nodes:
                        conn.execute("INSERT OR IGNORE INTO settings VALUES (?,?)",('identity.'+f.network,json.dumps(nodes)))
        except Exception:
            traceback.print_exc()
        time.sleep(.7)


def feature(oid):
    with db(True) as conn:
        if not conn.execute("SELECT 1 FROM orders WHERE id=?",(oid,)).fetchone():
            raise SystemExit('Unknown campaign')
        conn.execute("UPDATE orders SET featured=(id=?)",(oid,))


def stop_running():
    if not (DATA/'private').exists():
        return
    signal=DATA/'private'/'stop'
    deadline=time.monotonic()+25
    while time.monotonic()<deadline:
        try:
            with single_instance():
                signal.unlink(missing_ok=True)
                return
        except SystemExit:
            signal.touch()
            time.sleep(.3)
    raise SystemExit("The existing AirOrder supervisor did not stop within 25 seconds.")


def export(dest, proof=None):
    with db() as conn:
        content=server.state(conn,'judge',None)
    if len(content['campaigns'])!=1:
        raise SystemExit('Select a campaign using the feature command first.')
    dest.mkdir(exist_ok=True,parents=True)
    copy_interface(dest)
    content.update(recorded=True,selfBooking=False,exportedAt=store.utc(time.time()),role='judge')
    order=content['campaigns'][0]
    content['network']='Local devnet' if order['network']=='devnet' else 'Public testnet'
    content['monitor']={'mode':'Recorded observation'}
    receipts=[s['receipt'] for s in order['slots'] if s['receipt']]
    if receipts:
        content['nodes']={side:receipts[0][side] for side in ('buyer','station')}
    content['fiberStatus']='Recorded Fiber results · '+str(sum(s['payment']=='paid' for s in order['slots']))+' settled'
    if proof:
        journal=json.loads(proof.read_text(encoding='utf-8'))
        if journal['campaign']!=order['id'] or not journal.get('finishedUTC'):
            raise SystemExit("The acceptance journal must belong to this completed campaign.")
        content['reconciliation']={k:journal[k] for k in ('before','after','repeatedEvidenceSHA256','tests','finishedUTC')}
        content['reconciliation']['stationDeltaShannons']=int(journal['after']['station']['local_balance'],16)-int(journal['before']['station']['local_balance'],16)
        content['reconciliation']['outstandingHolds']=journal['after']['buyer']['pending_tlcs']
    order['creative']['url']='creative.wav'
    shutil.copyfile(DATA/'media'/(order['creative']['id']+'.wav'),dest/'creative.wav')
    for s in order['slots']:
        if s['clip']:
            name='airing-'+str(s['number'])+'.wav'
            shutil.copyfile(DATA/'clips'/(s['id']+'.wav'),dest/name)
            s['clip']=name
    order['csv']='receipts.csv'
    (dest/'receipts.csv').write_bytes(server.as_csv(order))
    (dest/'evidence.json').write_text(json.dumps(content,indent=2,ensure_ascii=False),encoding='utf-8')
    files=['index.html',*ASSETS,'evidence.json','receipts.csv','creative.wav']
    files.extend(s['clip'] for s in order['slots'] if s['clip'])
    with zipfile.ZipFile(dest.with_suffix('.zip'),'w',zipfile.ZIP_DEFLATED) as z:
        for name in files:
            z.write(dest/name,name)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='cmd')
    for cmd in ('start','links','match','stop'):
        sub.add_parser(cmd)
    sub.add_parser('feature').add_argument('order')
    exporter=sub.add_parser('export')
    exporter.add_argument('directory',type=Path)
    exporter.add_argument('--proof',type=Path)
    sub.add_parser('restart-worker').add_argument('worker',choices=['payments','matcher','listener','station','web'])
    a=parser.parse_args()
    if a.cmd in (None,'start'):
        supervisor()
    elif a.cmd=='match':
        match()
    elif a.cmd=='feature':
        feature(a.order)
    elif a.cmd=='links':
        print(json.dumps(private_links(),indent=2))
    elif a.cmd=='export':
        export(a.directory,a.proof)
    elif a.cmd=='stop':
        stop_running()
    else:
        (DATA/'private'/('restart-'+a.worker)).touch()
