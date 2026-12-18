"""AirOrder's local ledger. All amounts are integer shannons (10^8 = 1 CKB)."""
import contextlib
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import time

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("AIRORDER_DATA", ROOT / ".runtime/airorder")).resolve()
WINDOW = 36
TERMS = ("One payment per full approved recording heard inside its booked UTC window. "
         "Funds must be held before the window opens. Incomplete or interrupted observations "
         "require review. Unresolved holds are cancelled after five minutes of review.")
ROLES = {"advertiser": "northline", "station": "relay", "reviewer": "editor"}
BOOKABLE_STATIONS = {"relay": {"id": "relay", "name": "Relay FM", "location": "Local demo station"}}


class Problem(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def uid():
    return secrets.token_hex(12)


def utc(epoch):
    return dt.datetime.fromtimestamp(epoch, dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def epoch(value):
    try:
        value = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        if value.utcoffset() is None:
            raise ValueError
        return value.timestamp()
    except (TypeError, ValueError, AttributeError, OverflowError):
        raise Problem("Each window needs a valid date and time with a UTC offset.")


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@contextlib.contextmanager
def db(write=False):
    conn = sqlite3.connect(DATA / "ledger.sqlite", timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def init():
    DATA.mkdir(parents=True, exist_ok=True)
    for sub in ("media", "clips", "monitor", "private", "logs"):
        (DATA / sub).mkdir(exist_ok=True)
    with contextlib.closing(sqlite3.connect(DATA / "ledger.sqlite")) as conn, conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS creatives(id TEXT PRIMARY KEY, owner TEXT, name TEXT, duration REAL, digest TEXT);
        CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY, name TEXT, advertiser TEXT, station TEXT,
            creative TEXT REFERENCES creatives, status TEXT DEFAULT 'offered', authorized INTEGER DEFAULT 0,
            price INTEGER CHECK(price>0), cap INTEGER CHECK(cap>0), fee_cap INTEGER CHECK(fee_cap>=0),
            version TEXT, created REAL, broadcast INTEGER DEFAULT 0, network TEXT, featured INTEGER DEFAULT 0, binding TEXT);
        CREATE TABLE IF NOT EXISTS slots(id TEXT PRIMARY KEY, order_id TEXT REFERENCES orders, number INTEGER,
            start REAL, end REAL, outcome TEXT DEFAULT 'scheduled', payment TEXT DEFAULT 'scheduled',
            payment_note TEXT DEFAULT '', reserved INTEGER DEFAULT 0, fee INTEGER DEFAULT 0,
            hash TEXT UNIQUE, address TEXT, send_intent INTEGER DEFAULT 0, held_at REAL,
            decision TEXT, review_reason TEXT, review_by TEXT, reviewed_at REAL,
            evidence TEXT, receipt TEXT, nodes TEXT, expires REAL, UNIQUE(order_id,number));
        CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, slot TEXT, at REAL, kind TEXT, detail TEXT);
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
        """)
        if 'binding' not in {r[1] for r in conn.execute('PRAGMA table_info(orders)')}:
            conn.execute('ALTER TABLE orders ADD COLUMN binding TEXT')
    with db(True) as conn:
        for key in (*ROLES, 'signing'):
            conn.execute("INSERT OR IGNORE INTO settings VALUES (?,?)", (key, secrets.token_urlsafe(32)))


def config(conn, key, default=None):
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def setting(conn, key, value):
    conn.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, value))


def record(conn, slot, kind, detail=""):
    conn.execute("INSERT INTO events(slot,at,kind,detail) VALUES (?,?,?,?)", (slot,time.time(),kind,detail))


def money(value, minimum):
    if type(value) is not int or not minimum <= value <= 10**14:
        raise Problem("Enter an amount within the supported range, with up to eight decimal places.")
    return value


def new_order(conn, data, owner, network):
    name = data.get("name")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
        raise Problem("Give the campaign a name of up to 100 characters.")
    creative = conn.execute("SELECT * FROM creatives WHERE id=? AND (owner=? OR id='demo')",
                            (data.get("creativeId"),owner)).fetchone()
    station=data.get("stationId")
    if not isinstance(station,str) or station not in BOOKABLE_STATIONS:
        raise Problem("This station is unavailable for booking through AirOrder.")
    if not creative:
        raise Problem("Select a recording from your own workspace.")
    price, cap, fee = (money(data.get(k), m) for k,m in [('price',1),('cap',1),('feeCap',0)])
    raw = data.get("starts")
    if not isinstance(raw, list) or not 1 <= len(raw) <= 24:
        raise Problem("Book between one and 24 windows.")
    starts = sorted(epoch(t) for t in raw)
    if starts[0] <= time.time()+2 or starts[-1] > time.time()+86400*31:
        raise Problem("Choose future windows within the next 31 days.")
    if any(b < a + WINDOW for a,b in zip(starts, starts[1:])):
        raise Problem("Booked windows overlap.")
    if len(starts)*(price+fee) > cap:
        raise Problem("The spending cap must cover every slot and its maximum routing fee.")
    oid = uid()
    conn.execute("""INSERT INTO orders(id,name,advertiser,station,creative,price,cap,fee_cap,created,network)
                    VALUES (?,?,?,?,?,?,?,?,?,?)""",(oid,name.strip(),owner,station,creative['id'],price,cap,fee,time.time(),network))
    conn.executemany("INSERT INTO slots(id,order_id,number,start,end) VALUES (?,?,?,?,?)",
                     [(uid(),oid,n,t,t+WINDOW) for n,t in enumerate(starts,1)])
    return oid


def order_action(conn, oid, action, role, person):
    order = conn.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
    if not order or role not in ('advertiser','station') or order[role] != person:
        raise Problem("Campaign unavailable for this desk.",403)
    slots = conn.execute("SELECT * FROM slots WHERE order_id=? ORDER BY number",(oid,)).fetchall()
    if action in ('accept','decline') and role == 'station':
        if order['status'] != 'offered':
            raise Problem("The station has already answered this offer.",409)
        if action == 'accept':
            if slots[0]['start'] <= time.time():
                raise Problem("The first window has already started.",409)
            for s in slots:
                conflict = conn.execute("""SELECT 1 FROM slots s JOIN orders o ON o.id=s.order_id
                    WHERE o.status='accepted' AND o.station=? AND s.start<? AND s.end>?""",
                    (person,s['end'],s['start'])).fetchone()
                if conflict:
                    raise Problem("Relay FM already has an accepted booking in this window.",409)
        asset = conn.execute("SELECT digest FROM creatives WHERE id=?", (order['creative'],)).fetchone()[0]
        binding = config(conn,'identity.'+order['network']) or config(conn,'nodes')
        version = digest([dict(order), asset, TERMS,binding,[(s['start'],s['end']) for s in slots]])
        conn.execute("UPDATE orders SET status=?,version=?,binding=? WHERE id=?",
                     ('accepted' if action=='accept' else 'declined',version,binding or 'null',oid))
    elif action == 'authorize' and role == 'advertiser':
        if order['status'] != 'accepted' or slots[0]['start'] <= time.time():
            raise Problem("Authorization requires accepted terms and a future first window.",409)
        conn.execute("UPDATE orders SET authorized=1 WHERE id=?",(oid,))
    else:
        raise Problem("This desk cannot perform that action.",403)


def review(conn, sid, actor, decision, reason):
    row = conn.execute("SELECT * FROM slots WHERE id=?",(sid,)).fetchone()
    if not row or row['outcome'] not in ('shortened','review','unverified') or row['decision']:
        raise Problem("This airing has no open review.",409)
    if not isinstance(reason,str) or not 3<=len(reason.strip())<=500 or decision not in ('cancel','confirm'):
        raise Problem("Choose a decision and give a reason of 3–500 characters.")
    e = json.loads(row['evidence'] or '{}')
    if decision=='confirm' and not (row['payment']=='held' and row['expires'] and min(row['expires'],row['end']+300)>time.time()
            and e.get('digest') and e.get('matched_seconds',0)>=29.95 and e.get('coverage',0)>=0.99
            and e.get('matched_in_window') and e.get('match_start_epoch') is not None
            and e['match_start_epoch']>=row['start']
            and e['match_start_epoch']+e.get('reference_seconds',30)<=row['end']):
        raise Problem("Confirmation requires evidence of the full recording inside the window and a live hold.",409)
    conn.execute("UPDATE slots SET decision=?,review_reason=?,review_by=?,reviewed_at=? WHERE id=?",
                 (decision,reason.strip(),actor,time.time(),sid))
    record(conn,sid,'Review '+decision,reason.strip())
