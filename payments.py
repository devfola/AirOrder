"""Trusted verifier and restartable outbox for two FNN v0.9.0 nodes."""
import hashlib
import json
import math
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

import store
from store import db, record, utc


def network():
    value = os.environ.get("AIRORDER_NETWORK", "devnet")
    if value not in ("devnet", "testnet"):
        raise ValueError("AirOrder accepts only devnet and testnet.")
    return value


def number(value):
    return int(value, 16) if isinstance(value,str) and value.startswith("0x") else int(value)


class RPCError(Exception):
    pass


class Rpc:
    def __init__(self, url):
        parsed = urllib.parse.urlsplit(url)
        if parsed.hostname not in ("127.0.0.1", "::1", "localhost") or parsed.scheme != "http" or parsed.username:
            raise ValueError("Use a loopback HTTP node RPC or a local tunnel.")
        self.url = url
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def __call__(self, method, *params):
        payload = json.dumps(dict(jsonrpc="2.0",id=1,method=method,params=list(params))).encode()
        req = urllib.request.Request(self.url,data=payload,headers={"Content-Type":"application/json"})
        try:
            with self.opener.open(req,timeout=4) as response:
                data = json.load(response)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            raise RPCError("Node RPC unavailable at " + self.url) from None
        if "error" in data:
            # Error data may echo request parameters, including a settlement preimage.
            msg = data['error'].get('message','RPC rejected request')
            if method == 'settle_invoice':
                msg = 'Settlement was not acknowledged. Reconciliation will retry.'
            raise RPCError(str(msg)[:220])
        return data["result"]


def lookup(node, method, ph):
    try:
        return node(method, {"payment_hash":ph})
    except RPCError as exc:
        if any(word in str(exc).lower() for word in ("invoice not found", "payment session not found", "payment not found")):
            return None
        raise


class Fiber:
    def __init__(self):
        self.network = network()
        self.currency = {'devnet':'Fibd','testnet':'Fibt'}[self.network]
        self.buyer = Rpc(os.environ.get("AIRORDER_BUYER_RPC","http://127.0.0.1:21714"))
        self.station = Rpc(os.environ.get("AIRORDER_STATION_RPC","http://127.0.0.1:21715"))
        self.ckb = Rpc(os.environ.get("AIRORDER_CKB_RPC","http://127.0.0.1:8114"))

    def identify(self):
        chain = self.ckb("get_blockchain_info")["chain"]
        expected = "ckb_dev" if self.network=="devnet" else "ckb_testnet"
        if chain != expected:
            raise RPCError("CKB chain does not match the configured development network.")
        genesis = self.ckb("get_block_hash","0x0")
        nodes = {}
        for label,node in [('buyer',self.buyer),('station',self.station)]:
            info = node('node_info')
            if info['chain_hash'] != genesis or info['version'] != '0.9.0':
                raise RPCError("Fiber genesis or release differs from the pinned development environment.")
            nodes[label] = {k:info[k] for k in ('pubkey','version','chain_hash')}
        if nodes['buyer']['pubkey'] == nodes['station']['pubkey']:
            raise RPCError("Buyer and station must be distinct nodes.")
        return nodes

    def capacity(self, nodes):
        channels = self.buyer("list_channels", {"pubkey":nodes['station']['pubkey']})["channels"]
        return max((number(c['local_balance'])-number(c['offered_tlc_balance']) for c in channels
                    if c['pubkey']==nodes['station']['pubkey'] and c.get('enabled',True)
                    and 'channelready' in str(c['state']).replace('_','').lower()
                    and not c.get('funding_udt_type_script')), default=0)

    def validate(self, address, slot, nodes):
        inv = self.buyer("parse_invoice",{"invoice":address})['invoice']
        data = inv['data']
        attrs = {}
        for attr in data['attrs']:
            if attrs.keys() & attr.keys():
                raise RPCError("Ambiguous invoice attributes.")
            attrs.update(attr)
        expires = number(data['timestamp'])/1000 + number(attrs.get('expiry_time',0))
        if not (inv['currency']==self.currency and inv.get('signature') and number(inv['amount'])==slot['price']
                and data['payment_hash']==slot['hash'] and attrs.get('hash_algorithm')=='sha256'
                and attrs.get('payee_public_key')==nodes['station']['pubkey'] and 'udt_script' not in attrs
                and expires>=slot['end']+300 and expires<=slot['end']+960):
            raise RPCError("Invoice did not match the accepted network, payee, amount, asset, hash or expiry.")
        return expires


def change(sid, **values):
    # Keys are constants internal to this module.
    with db(True) as conn:
        conn.execute("UPDATE slots SET "+",".join(k+"=?" for k in values)+" WHERE id=?", (*values.values(), sid))


def state(sid, value, note, **extra):
    with db(True) as conn:
        last = conn.execute("SELECT payment,payment_note FROM slots WHERE id=?",(sid,)).fetchone()
        if last['payment']!=value or note!=last['payment_note']:
            record(conn,sid,value,note)
        extra.update(payment=value,payment_note=note)
        conn.execute("UPDATE slots SET "+",".join(k+"=?" for k in extra)+" WHERE id=?",(*extra.values(),sid))


def reserve(s):
    with db(True) as conn:
        current = conn.execute("SELECT payment FROM slots WHERE id=?",(s['id'],)).fetchone()[0]
        if current!='scheduled':
            return
        used = conn.execute("""SELECT COALESCE(SUM(reserved+CASE WHEN payment='paid' THEN ?+fee ELSE 0 END),0)
                  FROM slots WHERE order_id=?""",(s['price'],s['order_id'])).fetchone()[0]
        needed = s['price']+s['fee_cap']
        if used+needed>s['cap'] or time.time()>=s['start']:
            reason = "The cap cannot cover this slot." if used+needed>s['cap'] else "Authorization arrived too late for a hold."
            conn.execute("UPDATE slots SET payment='failed',payment_note=? WHERE id=?",(reason,s['id']))
            record(conn,s['id'],'failed',reason)
            return
        # Persist the secret first. A crash can orphan a file but cannot lose a live hash.
        secret = secrets.token_bytes(32)
        ph = "0x"+hashlib.sha256(secret).hexdigest()
        path = store.DATA / 'private' / ph
        with path.open("xb") as handle:
            handle.write(secret)
            handle.flush()
            os.fsync(handle.fileno())
        conn.execute("""UPDATE slots SET payment='reserving',reserved=?,hash=?,
                     payment_note='Checking node identity and available channel balance.' WHERE id=?""",(needed,ph,s['id']))
        record(conn,s['id'],'reserved',str(needed))


def read_slot(sid):
    with db() as conn:
        return dict(conn.execute("""SELECT s.*,o.price,o.fee_cap,o.cap,o.network,o.binding,c.digest AS creative_digest
                    FROM slots s JOIN orders o ON o.id=s.order_id JOIN creatives c ON c.id=o.creative
                    WHERE s.id=?""",(sid,)).fetchone())


def eligible(s):
    if s['held_at'] is None or s['held_at']>=s['start'] or not s['expires'] or time.time()>=s['expires']:
        return False
    if not (s['outcome']=='heard' or s['decision']=='confirm') or s['decision']=='cancel':
        return False
    evidence = json.loads(s['evidence'] or '{}')
    if evidence.get('reference_sha256')!=s['creative_digest'] or not evidence.get('matched_in_window'):
        return False
    if s['outcome']=='heard' and not evidence.get('full_in_window'):
        return False
    path = store.DATA/'clips'/(s['id']+'.wav')
    return path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest()==evidence.get('digest')


def step(f, sid):
    s = read_slot(sid)
    now = time.time()
    if s['payment'] in ('paid','released','failed') or s['start']>now+65:
        return
    if s['payment']=='scheduled':
        reserve(s)
        return
    ph = s['hash']
    nodes = f.identify()
    old = json.loads(s['nodes']) if s['nodes'] else None
    if s['binding'] is not None and json.loads(s['binding'])!=nodes:
        if not s['send_intent'] and not s['address']:
            state(sid,'failed','Accepted order has no matching development node identity.',reserved=0)
            return
        raise RPCError("Accepted node identity differs from the connected pair.")
    if s['network']!=f.network or (old and old!=nodes):
        raise RPCError("Configured nodes differ from the reserved payment identity.")
    if not old:
        change(sid,nodes=json.dumps(nodes))
    invoice = lookup(f.station,'get_invoice',ph)
    payer = lookup(f.buyer,'get_payment',ph)
    now = time.time()
    if payer and payer['payment_hash']!=ph:
        raise RPCError("Payer returned a different payment hash.")
    if not invoice:
        if payer or s['address'] or s['send_intent']:
            raise RPCError("Station invoice is unavailable for an existing payment.")
        if now>=s['start']:
            state(sid,'failed','No invoice or payment session exists at the booked start.',reserved=0)
            return
        if f.capacity(nodes)<s['price']+s['fee_cap']:
            state(sid,'failed','Insufficient buyer-to-station channel liquidity.',reserved=0)
            return
        # Same persisted hash when replaying an interrupted new_invoice call.
        f.station('new_invoice',dict(amount=hex(s['price']),currency=f.currency,payment_hash=ph,
                    expiry=hex(math.ceil(s['end']+600-now)),hash_algorithm='sha256',
                    description='AirOrder slot '+sid,allow_mpp=False))
        return
    address = invoice['invoice_address']
    expires = f.validate(address,s,nodes)
    if not s['address']:
        change(sid,address=address,expires=expires)
    elif s['address']!=address:
        raise RPCError("Station returned a different invoice for this slot.")
    status = invoice['status']
    pay = payer['status'] if payer else None
    now = time.time()
    receipt = dict(paymentHash=ph,stationStatus=status,buyerStatus=pay,checkedAt=utc(now),
                   network=s['network'],buyer=nodes['buyer'],station=nodes['station'],asset='CKB',
                   amountShannons=s['price'],feeShannons=number(payer['fee']) if payer else 0)
    if status=='Paid' and pay=='Success':
        state(sid,'paid','Station and buyer confirmed settlement.',receipt=json.dumps(receipt),fee=receipt['feeShannons'],reserved=0)
        return
    if status in ('Cancelled','Expired') and pay in ('Failed',None):
        state(sid,'released' if s['held_at'] else 'failed','Station invoice closed and buyer has no live payment.',
              receipt=json.dumps(receipt),reserved=0)
        return
    cancel = (s['decision']=='cancel' or s['outcome']=='missed' or now>=s['end']+300
              or (s['held_at'] is None and now>=s['start']) or pay=='Failed')
    if cancel and status in ('Open','Received'):
        f.station('cancel_invoice',{'payment_hash':ph})
        return
    if status=='Open' and not payer and now<s['start']:
        # Store the outbound intent before RPC. On recovery consult both nodes
        # before redispatch, always using the same station invoice and payment hash.
        change(sid,send_intent=1)
        f.buyer('send_payment',dict(invoice=address,max_fee_amount=hex(s['fee_cap']),max_parts='0x1',
                                   timeout=hex(max(1,math.ceil(expires-now)))))
        return
    if status=='Received' and pay=='Inflight':
        if not s['held_at']:
            state(sid,'held','Both nodes confirmed the hold before airtime.',held_at=now,receipt=json.dumps(receipt))
            return
        if eligible(s):
            secret = (store.DATA/'private'/ph).read_bytes()
            if '0x'+hashlib.sha256(secret).hexdigest()!=ph:
                raise RPCError("Verifier secret failed its integrity check.")
            f.station('settle_invoice',dict(payment_hash=ph,payment_preimage='0x'+secret.hex()))
            # Settlement is only posted to the ledger on a subsequent two-node read.
            probe=store.DATA/'private'/'acceptance-crash-after-settle'
            if probe.exists() and probe.read_text().strip()==sid:
                probe.unlink()
                with db(True) as conn:
                    record(conn,sid,'Restart test','Worker exited after settle_invoice returned, before local reconciliation.')
                os._exit(75)


def tick(f):
    with db() as conn:
        ids = [r[0] for r in conn.execute("""SELECT s.id FROM slots s JOIN orders o ON o.id=s.order_id
                WHERE o.status='accepted' AND o.authorized AND s.payment NOT IN ('paid','failed','released')
                AND s.start<=? ORDER BY s.start""",(time.time()+65,))]
    for sid in ids:
        try:
            step(f,sid)
        except (RPCError, OSError, ValueError, KeyError, TypeError) as exc:
            s = read_slot(sid)
            msg = str(exc)[:230]
            if not s['send_intent'] and not s['address'] and s['start']<=time.time():
                state(sid,'failed','Hold unavailable before airtime. '+msg,reserved=0)
            else:
                state(sid,s['payment'],'Hold unconfirmed. '+msg)


if __name__=='__main__':
    store.init()
    fiber = Fiber()
    while True:
        tick(fiber)
        time.sleep(0.45)
