"""Loopback campaign API and web desk. Public evidence is an explicit operator selection."""
import csv
import hashlib
import hmac
import io
import json
import os
from pathlib import Path
import re
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie, CookieError
from urllib.parse import parse_qs, unquote, urlsplit

import audio_engine as audio
import payments
from public_assets import ASSETS, WEB
import store
from store import DATA, ROOT, Problem, db, utc

PORT = int(os.environ.get("AIRORDER_PORT",8765))
DEMO = DATA/'media'/'demo.wav'
BOOKING_COOKIE = f'airorder_bookings_{PORT}'
STATION_PORT = int(os.environ.get("AIRORDER_STATION_PORT", 8787))
LOCAL_STREAM = f'http://127.0.0.1:{STATION_PORT}/live.wav'
# Existing ledgers store 1 for the original three-slot demonstration.
PLAYOUT_MODES = {'demo':1, 'full':2}


def prepare():
    store.init()
    if not DEMO.is_file():
        audio.ensure_creative(DEMO)
    with db(True) as conn:
        conn.execute("INSERT OR IGNORE INTO creatives VALUES ('demo','northline','Northline Coffee',30,?)",
                     (hashlib.sha256(DEMO.read_bytes()).hexdigest(),))


def capabilities(conn, token):
    for role,person in store.ROLES.items():
        if token and hmac.compare_digest(token,store.config(conn,role)):
            return role, person
    return 'judge',None


def signature(conn,path):
    return hmac.new(store.config(conn,'signing').encode(),path.encode(),'sha256').hexdigest()

def self_booking_enabled():
    return payments.network()=='devnet' and os.environ.get('AIRORDER_STREAM',LOCAL_STREAM)==LOCAL_STREAM


def booking_owner(conn, header):
    cookies=SimpleCookie()
    try:
        cookies.load(header or '')
    except CookieError:
        return None
    item=cookies.get(BOOKING_COOKIE)
    match=re.fullmatch(r'(guest-[a-f0-9]{24})\.([a-f0-9]{64})',item.value) if item else None
    if match and hmac.compare_digest(match[2],signature(conn,'booking-owner/'+match[1])):
        return match[1]
    return None


def media_url(conn,path):
    return path+"?access="+signature(conn,path)


def as_creative(conn,row):
    path = '/media/'+row['id']+'.wav'
    return dict(id=row['id'],name=row['name'],duration=row['duration'],digest=row['digest'],
                url=path if row['id']=='demo' else media_url(conn,path))


def present(conn, order):
    creative = conn.execute("SELECT * FROM creatives WHERE id=?",(order['creative'],)).fetchone()
    values = []
    earned = fees = held = reserved = 0
    for s in conn.execute("SELECT * FROM slots WHERE order_id=? ORDER BY number",(order['id'],)):
        e = json.loads(s['evidence'] or '{}')
        receipt = json.loads(s['receipt'] or 'null')
        clip = media_url(conn,'/clips/'+s['id']+'.wav') if e.get('digest') else None
        if s['payment']=='paid':
            earned+=order['price']
            fees+=s['fee']
        if s['payment']=='held':
            held+=order['price']
        reserved+=s['reserved']
        values.append(dict(id=s['id'],number=s['number'],start=utc(s['start']),end=utc(s['end']),
            outcome=s['outcome'],payment=s['payment'],reason=e.get('reason',''),paymentNote=s['payment_note'],
            amount=order['price'],fee=s['fee'],clip=clip,digest=e.get('digest'),confidence=e.get('confidence'),
            matchedSeconds=e.get('matched_seconds'),coverage=e.get('coverage'),matchStart=utc(e['match_start_epoch']) if e.get('match_start_epoch') else None,
            referenceSeconds=e.get('reference_seconds'),canConfirm=bool(e.get('matched_in_window') and s['payment']=='held'
                and min(s['expires'] or 0,s['end']+300)>time.time()),
            matchAlgorithm=e.get('algorithm'),longestGapSeconds=e.get('longest_gap_seconds'),
            beginsWithMatch=e.get('begins_with_match'),endsWithMatch=e.get('ends_with_match'),referenceSHA256=e.get('reference_sha256'),
            paymentHash=s['hash'] if s['address'] else None,
            receipt=receipt,heldAt=utc(s['held_at']) if s['held_at'] else None,reviewDecision=s['decision'],reviewReason=s['review_reason'],
            reviewer=s['review_by'],reviewedAt=utc(s['reviewed_at']) if s['reviewed_at'] else None,
            events=[dict(at=utc(r['at']),kind=r['kind'],detail=r['detail']) for r in
                    conn.execute("SELECT * FROM events WHERE slot=? ORDER BY seq",(s['id'],))]))
    station=store.BOOKABLE_STATIONS.get(order['station'],{})
    advertiser='Northline Studio' if order['advertiser']=='northline' else 'Local advertiser'
    return dict(id=order['id'],name=order['name'],stationId=order['station'],station=station.get('name',order['station']),advertiser=advertiser,
                creative=as_creative(conn,creative),terms=store.TERMS,version=order['version'],status=order['status'],createdUTC=utc(order['created']),
                authorized=bool(order['authorized']),broadcastScheduled=bool(order['broadcast']),
                broadcastMode=next((mode for mode,flag in PLAYOUT_MODES.items() if flag==order['broadcast']),None),
                broadcastAvailable=os.environ.get('AIRORDER_STREAM',LOCAL_STREAM)==LOCAL_STREAM,
                price=order['price'],cap=order['cap'],
                feeCap=order['fee_cap'],asset='CKB',slots=values,csv=media_url(conn,'/api/orders/'+order['id']+'/csv'),
                network=order['network'],totals=dict(earned=earned,fees=fees,held=held,reserved=reserved-held,
                available=order['cap']-earned-fees-reserved))


def state(conn, role, person):
    filters = {'judge':'featured=1','advertiser':'advertiser=?','station':'station=?','reviewer':"status='accepted'"}
    rows = conn.execute("SELECT * FROM orders WHERE "+filters[role]+" ORDER BY created DESC",
                        (person,) if role in ('advertiser','station') else ()).fetchall()
    return dict(role=role,recorded=False,network="Local devnet" if payments.network()=="devnet" else "Public testnet",
                fiberStatus=store.config(conn,'fiberStatus','Awaiting two-node verification'),stations=list(store.BOOKABLE_STATIONS.values()),selfBooking=self_booking_enabled(),
                nodes=json.loads(store.config(conn,'nodes','null')),monitor=audio.monitor_status(DATA/'monitor'),
                campaigns=[present(conn,o) for o in rows])


def schedule_broadcast(conn, oid, role, person, mode=None):
    order=conn.execute("SELECT * FROM orders WHERE id=?",(oid,)).fetchone()
    if role!='station' or not order or order['station']!=person or order['status']!='accepted' or not order['authorized']:
        raise Problem("Station playout requires a capped, accepted order.",403)
    if os.environ.get('AIRORDER_STREAM',LOCAL_STREAM)!=LOCAL_STREAM:
        raise Problem("The playout control is for the bundled station.",409)
    if mode is not None and (not isinstance(mode,str) or mode not in PLAYOUT_MODES):
        raise Problem("Choose a valid playback mode.")
    if order['broadcast']:
        if mode and PLAYOUT_MODES[mode]!=order['broadcast']:
            raise Problem("These airings already have a different schedule.",409)
        return
    slots=conn.execute("SELECT start FROM slots WHERE order_id=? ORDER BY number",(oid,)).fetchall()
    # Older three-slot station clients requested the demonstration with an empty body.
    mode=mode or ('demo' if len(slots)==3 else 'full')
    if mode=='demo' and len(slots)!=3:
        raise Problem("The playback test requires exactly three airings.",409)
    lengths=(30,12) if mode=='demo' else (None,)*len(slots)
    plays=[(slot['start']+2,seconds) for slot,seconds in zip(slots,lengths)]
    try:
        audio.queue_plays(DATA/'playout.sqlite',DATA/'media'/(order['creative']+'.wav'),plays,allow_new=slots[0]['start']>time.time())
    except ValueError as exc:
        raise Problem(str(exc),409) from exc
    conn.execute("UPDATE orders SET broadcast=? WHERE id=?",(PLAYOUT_MODES[mode],oid))


def as_csv(order):
    out = io.StringIO(newline='')
    w = csv.writer(out)
    w.writerow(['Campaign','Slot','Start UTC','End UTC','Monitoring','Payment','Price shannons','Station earnings shannons',
                'Fee shannons','Payment hash','Evidence SHA-256','Review decision','Review reason','Station','Station ID'])
    def cell(x):
        return "'"+x if isinstance(x,str) and x.startswith(('=','+','-','@','\t','\r')) else x
    for s in order['slots']:
        w.writerow(map(cell,[order['name'],s['number'],s['start'],s['end'],s['outcome'],s['payment'],s['amount'],
                   s['amount'] if s['payment']=='paid' else 0,s['fee'],s['paymentHash'],s['digest'],s['reviewDecision'],s['reviewReason'],
                   order['station'],order['stationId']]))
    return out.getvalue().encode('utf-8-sig')


def publish_observation(sid, evidence):
    with db(True) as conn:
        row = conn.execute("SELECT * FROM slots WHERE id=?",(sid,)).fetchone()
        if not row or row['outcome']!='scheduled':
            return False
        if evidence['outcome'] not in ('heard','shortened','missed','review','unverified'):
            raise ValueError("Unsupported observation")
        conn.execute("UPDATE slots SET outcome=?,evidence=? WHERE id=?",
                     (evidence['outcome'],json.dumps(evidence),sid))
        store.record(conn,sid,evidence['outcome'],evidence['reason'])
        return True


def monitor_tick():
    with db() as conn:
        slots = conn.execute("""SELECT s.*,o.creative,c.digest AS approved_digest FROM slots s JOIN orders o ON o.id=s.order_id
            JOIN creatives c ON c.id=o.creative
            WHERE o.status='accepted' AND s.outcome='scheduled' AND s.end<=? ORDER BY s.start""",(time.time()-4,)).fetchall()
    for s in slots:
        result = audio.analyze_slot(DATA/'monitor',DATA/'media'/(s['creative']+'.wav'),s['start'],s['end'],DATA/'clips'/(s['id']+'.wav'))
        if result.get('reference_sha256')!=s['approved_digest']:
            result.update(outcome='review',reason='The reference file differs from the accepted recording.',
                          matched_in_window=False,full_in_window=False)
        publish_observation(s['id'],result)


class Handler(BaseHTTPRequestHandler):
    server_version = "AirOrder"

    def log_message(self, fmt, *args):
        # Signed media URLs and role credentials never appear in access logs.
        pass

    def output(self, data, mime='application/json', code=200, extra=None):
        if not isinstance(data, bytes):
            data = json.dumps(data,ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type',mime)
        self.send_header('Cache-Control','no-store')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('X-Frame-Options','DENY')
        for key,value in (extra or {}).items():
            self.send_header(key,value)
        self.send_header('Content-Length',str(len(data)))
        self.end_headers()
        if self.command!='HEAD':
            self.wfile.write(data)

    def file(self,path,mime):
        if not path.is_file():
            raise Problem("File unavailable.",404)
        data = path.read_bytes()
        request = self.headers.get('Range','')
        if request and mime=='audio/wav':
            match = re.fullmatch(r'bytes=(\d*)-(\d*)',request)
            if not match or not any(match.groups()):
                raise Problem("Invalid byte range.",416)
            first,last=match.groups()
            lo=int(first) if first else max(0,len(data)-int(last))
            hi=min(len(data)-1,int(last)) if last and first else len(data)-1
            if lo>hi:
                raise Problem("Byte range outside recording.",416)
            return self.output(data[lo:hi+1],mime,206,{'Content-Range':f'bytes {lo}-{hi}/{len(data)}','Accept-Ranges':'bytes'})
        self.output(data,mime,extra={'Accept-Ranges':'bytes'} if mime=='audio/wav' else {})

    def check(self):
        host = self.headers.get('Host','').split(':')[0].lower()
        if host not in ('localhost','127.0.0.1'):
            raise Problem("Use the local AirOrder address.",403)
        origin=self.headers.get('Origin')
        if origin and origin not in (f'http://localhost:{PORT}',f'http://127.0.0.1:{PORT}'):
            raise Problem("Cross-origin requests are disabled.",403)

    def handle_request(self):
        try:
            self.check()
            parsed=urlsplit(self.path)
            path=parsed.path
            with db() as conn:
                token=self.headers.get('Authorization','').removeprefix('Bearer ')
                role,person=capabilities(conn,token)
                if token and role=='judge':
                    raise Problem("This desk link is invalid.",403)
                if not token and self.headers.get('X-AirOrder-Desk')=='booking':
                    if not self_booking_enabled():
                        raise Problem("Visitor bookings are available on the local demo station and development network.",403)
                    person=booking_owner(conn,self.headers.get('Cookie'))
                    if path=='/api/booking-session' and self.command=='POST':
                        self.body()
                        person=person or 'guest-'+store.uid()
                        value=person+'.'+signature(conn,'booking-owner/'+person)
                        return self.output({'role':'advertiser'},extra={'Set-Cookie':
                            f'{BOOKING_COOKIE}={value}; Path=/api/; HttpOnly; SameSite=Strict; Max-Age=31536000'})
                    if person is None:
                        raise Problem("Open the booking workspace with cookies enabled in this browser.",403)
                    role='advertiser'
                signed=hmac.compare_digest(parse_qs(parsed.query).get('access',[''])[0],signature(conn,path))
            if self.command in ('GET','HEAD'):
                if path=='/api/state':
                    with db() as conn:
                        return self.output(state(conn,role,person))
                if path=='/health':
                    return self.output({'service':'AirOrder','ready':True})
                if path=='/media/demo.wav':
                    return self.file(DEMO,'audio/wav')
                m=re.fullmatch(r'/(media|clips)/([0-9a-f]{24})\.wav',path)
                if m and signed:
                    return self.file(DATA/m[1]/(m[2]+'.wav'),'audio/wav')
                m=re.fullmatch(r'/api/orders/([0-9a-f]{24})/csv',path)
                if m and signed:
                    with db() as conn:
                        row=conn.execute("SELECT * FROM orders WHERE id=?",(m[1],)).fetchone()
                        if row:
                            return self.output(as_csv(present(conn,row)),'text/csv; charset=utf-8',extra={'Content-Disposition':'attachment; filename=airorder.csv'})
                if path in ('/','/index.html','/judge','/book','/my-ads') or re.fullmatch(r'/(access|desk)/(station|advertiser|reviewer)',path):
                    return self.file(ROOT/'web'/'index.html','text/html; charset=utf-8')
                if path[1:] in ASSETS:
                    return self.file(WEB/path[1:],ASSETS[path[1:]])
                raise Problem("Resource unavailable.",404)
            if path=='/api/session':
                data=self.body()
                with db() as conn:
                    desk,_=capabilities(conn,data.get('token',''))
                if desk=='judge':
                    raise Problem("Invalid desk token.",403)
                return self.output({'role':desk})
            if role=='judge':
                raise Problem("A private desk link is required for this action.",403)
            if path=='/api/upload' and role=='advertiser':
                return self.upload(person)
            data=self.body()
            with db(True) as conn:
                if path=='/api/orders' and role=='advertiser':
                    oid=store.new_order(conn,data,person,payments.network())
                    conn.commit()
                    return self.output({'id':oid},code=201)
                m=re.fullmatch(r'/api/orders/([0-9a-f]{24})/(accept|decline|authorize|broadcast)',path)
                if m:
                    if m[2]=='broadcast':
                        schedule_broadcast(conn,m[1],role,person,data.get('mode'))
                    else:
                        store.order_action(conn,m[1],m[2],role,person)
                    conn.commit()
                    return self.output({'id':m[1],'ok':True})
                m=re.fullmatch(r'/api/slots/([0-9a-f]{24})/review',path)
                if m and role=='reviewer':
                    store.review(conn,m[1],person,data.get('decision'),data.get('reason'))
                    conn.commit()
                    return self.output({'ok':True})
                raise Problem("This action is unavailable for this desk.",403)
        except Problem as exc:
            self.output({'error':str(exc)},code=exc.status)
        except (ValueError,TypeError) as exc:
            self.output({'error':str(exc)[:200]},code=400)
        except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):
            pass
        except Exception:
            import traceback
            traceback.print_exc()
            self.output({'error':'Unable to finish this operation. See the local service log.'},code=500)

    def read_bytes(self, limit):
        length=int(self.headers.get('Content-Length','0'))
        if not 0<length<=limit:
            raise Problem("The request is empty or exceeds the upload limit.",413)
        self.connection.settimeout(15)
        return self.rfile.read(length)

    def body(self):
        data=json.loads(self.read_bytes(32000))
        if not isinstance(data,dict):
            raise Problem("Expected a JSON object.")
        return data

    def upload(self,person):
        raw=self.read_bytes(10*1024*1024)
        name=Path(unquote(self.headers.get('X-Filename','Uploaded ad'))).name[:100]
        cid=store.uid()
        target=DATA/'media'/(cid+'.wav')
        with tempfile.TemporaryDirectory(dir=DATA) as tmp:
            src=Path(tmp)/'upload'
            src.write_bytes(raw)
            try:
                duration=audio.normalize_upload(src,target)
                if not 29.95<=duration<=30.05:
                    raise ValueError("Upload a 30-second recording.")
            except Exception:
                target.unlink(missing_ok=True)
                raise Problem("Upload a decodable 30-second audio recording of up to 10 MiB.")
        with db(True) as conn:
            conn.execute("INSERT INTO creatives VALUES (?,?,?,?,?)",(cid,person,name,duration,hashlib.sha256(target.read_bytes()).hexdigest()))
            conn.commit()
            return self.output(as_creative(conn,conn.execute("SELECT * FROM creatives WHERE id=?",(cid,)).fetchone()),code=201)

    do_GET=do_POST=do_HEAD=handle_request


if __name__=='__main__':
    prepare()
    ThreadingHTTPServer(('127.0.0.1',PORT),Handler).serve_forever()
