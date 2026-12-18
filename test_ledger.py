import concurrent.futures
import hashlib
import json
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import payments
import server
import store


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.patch=patch.object(store,'DATA',self.root)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        store.init()
        with store.db(True) as c:
            c.execute("INSERT INTO creatives VALUES('demo','northline','Test',30,'test')")
        self.body={'name':'Morning','creativeId':'demo','stationId':'relay','price':100,'feeCap':3,'cap':309,
                   'starts':[store.utc(time.time()+i) for i in (45,88,131)]}

    def make(self,**changes):
        with store.db(True) as c:
            return store.new_order(c,self.body|changes,'northline','devnet')

    def test_cap_rejects_overrun_and_noninteger(self):
        for value in [308,309.0,True,-1]:
            with self.assertRaises(store.Problem):
                self.make(cap=value)
        with store.db() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM orders').fetchone()[0],0)

    def test_directory_only_stations_cannot_receive_an_order(self):
        for station in ('cjtm','',None,['relay']):
            with self.subTest(station=station), self.assertRaisesRegex(store.Problem,'unavailable'):
                self.make(stationId=station)
        with store.db() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM orders').fetchone()[0],0)

    def test_personal_bookings_and_uploads_are_scoped_to_their_owner(self):
        alice='guest-'+store.uid()
        bob='guest-'+store.uid()
        with store.db(True) as c:
            c.execute('INSERT INTO creatives VALUES(?,?,?,?,?)',('my-ad',alice,'My recording',30,'digest'))
            order=store.new_order(c,self.body|{'creativeId':'my-ad'},alice,'devnet')
            with self.assertRaisesRegex(store.Problem,'own workspace'):
                store.new_order(c,self.body|{'creativeId':'my-ad'},bob,'devnet')
            store.order_action(c,order,'accept','station','relay')
            with self.assertRaisesRegex(store.Problem,'unavailable'):
                store.order_action(c,order,'authorize','advertiser',bob)
            store.order_action(c,order,'authorize','advertiser',alice)
            self.assertEqual(server.state(c,'advertiser',bob)['campaigns'],[])
            self.assertEqual(server.state(c,'judge',None)['campaigns'],[])
            self.assertEqual(server.state(c,'advertiser',alice)['campaigns'][0]['station'],'Relay FM')

    def test_booking_cookie_accepts_only_its_own_signature(self):
        owner='guest-'+store.uid()
        with store.db() as c:
            prefix=server.BOOKING_COOKIE+'='+owner+'.'
            self.assertEqual(server.booking_owner(c,prefix+server.signature(c,'booking-owner/'+owner)),owner)
            for header in (None,prefix+'0'*64,prefix+server.signature(c,'/media/demo.wav')):
                self.assertIsNone(server.booking_owner(c,header))

    def test_time_window_and_acceptance(self):
        for starts in [[self.body['starts'][0]]*2,['2026-12-10T00:00:00']]:
            with self.assertRaises(store.Problem):
                self.make(starts=starts)
        oid=self.make()
        other=self.make()
        with store.db(True) as c:
            for role,person,verb in [('station','other','accept'),('advertiser','northline','accept'),('station','relay','authorize')]:
                with self.assertRaises(store.Problem):
                    store.order_action(c,oid,verb,role,person)
            store.order_action(c,oid,'accept','station','relay')
            with self.assertRaises(store.Problem):
                store.order_action(c,other,'accept','station','relay')
            store.order_action(c,oid,'authorize','advertiser','northline')
            self.assertTrue(c.execute('SELECT version FROM orders WHERE id=?',(oid,)).fetchone()[0])

    def test_regular_station_playout_for_one_three_and_twenty_four_airings(self):
        server.audio.ensure_creative(self.root/'media'/'demo.wav')
        count=0
        with patch.object(server,'DATA',self.root),store.db(True) as c:
            for n in (1,3,24):
                start=time.time()+n*3600
                starts=[store.utc(start+42*i) for i in range(n)]
                order=store.new_order(c,self.body|{'starts':starts,'cap':n*103},'northline','devnet')
                store.order_action(c,order,'accept','station','relay')
                store.order_action(c,order,'authorize','advertiser','northline')
                if n!=3:
                    with self.assertRaisesRegex(store.Problem,'exactly three'):
                        server.schedule_broadcast(c,order,'station','relay','demo')
                server.schedule_broadcast(c,order,'station','relay','full')
                # Recover after the playout spool committed and before the ledger flag was saved.
                c.execute("UPDATE orders SET broadcast=0 WHERE id=?",(order,))
                with patch.object(server.time,'time',return_value=start+15):
                    server.schedule_broadcast(c,order,'station','relay','full')
                server.schedule_broadcast(c,order,'station','relay','full')
                with self.assertRaisesRegex(store.Problem,'different schedule'):
                    server.schedule_broadcast(c,order,'station','relay','demo')
                count+=n
                with closing(server.audio._open_spool(self.root/'playout.sqlite')) as spool:
                    self.assertEqual(spool.execute("SELECT COUNT(*),MIN(length),MAX(length) FROM plays").fetchone(),(count,30,30))

    def test_original_three_slot_station_request_retries_the_same_demo(self):
        server.audio.ensure_creative(self.root/'media'/'demo.wav')
        order=self.make()
        with patch.object(server,'DATA',self.root),store.db(True) as c:
            store.order_action(c,order,'accept','station','relay')
            store.order_action(c,order,'authorize','advertiser','northline')
            server.schedule_broadcast(c,order,'station','relay')
            server.schedule_broadcast(c,order,'station','relay','demo')
            with closing(server.audio._open_spool(self.root/'playout.sqlite')) as spool:
                self.assertEqual(list(spool.execute("SELECT length FROM plays ORDER BY start")),[(30,),(12,)])

    def test_duplicate_reservations_and_observations(self):
        oid=self.make()
        with store.db() as c:
            sid=c.execute("SELECT id FROM slots WHERE order_id=? LIMIT 1",(oid,)).fetchone()[0]
        slot=payments.read_slot(sid)
        with concurrent.futures.ThreadPoolExecutor(5) as pool:
            list(pool.map(payments.reserve,[slot]*8))
        with store.db() as c:
            row=c.execute("SELECT * FROM slots WHERE id=?",(sid,)).fetchone()
            self.assertEqual(row['reserved'],103)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM events WHERE kind='reserved'").fetchone()[0],1)
            self.assertEqual(len(list((self.root/'private').iterdir())),1)
        e=dict(outcome='shortened',reason='Partial match',matched_seconds=12)
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            winners=list(pool.map(lambda _:server.publish_observation(sid,e),range(6)))
        self.assertEqual(sum(winners),1)
        with store.db(True) as c:
            with self.assertRaises(store.Problem):
                store.review(c,sid,'editor','confirm','Too short.')
            store.review(c,sid,'editor','cancel','Only 12 seconds matched.')
            with self.assertRaises(store.Problem):
                store.review(c,sid,'editor','confirm','Second decision.')

    def test_private_media_and_order_scope(self):
        oid=self.make()
        with store.db(True) as c, patch.object(server.audio,'monitor_status',return_value={}):
            self.assertEqual(server.state(c,'advertiser','someone-else')['campaigns'],[])
            self.assertEqual(server.state(c,'station','someone-else')['campaigns'],[])
            self.assertEqual(server.state(c,'judge',None)['campaigns'],[])
            self.assertEqual(server.state(c,'advertiser','northline')['campaigns'][0]['id'],oid)
            self.assertNotEqual(server.signature(c,'/clips/x.wav'),server.signature(c,'/clips/y.wav'))

    def test_validate_invoice_rejects_mismatched_terms(self):
        now=time.time()
        slot={'price':100,'hash':'0x123','end':now+45}
        nodes={'station':{'pubkey':'station'}}
        attrs=[{'payee_public_key':'station'},{'expiry_time':hex(650)},{'hash_algorithm':'sha256'}]
        inv={'signature':'signed','amount':'0x64','currency':'Fibd',
             'data':{'timestamp':hex(int(now*1000)),'payment_hash':'0x123','attrs':attrs}}
        f=payments.Fiber()
        f.buyer=lambda *a:{'invoice':inv}
        self.assertGreater(f.validate('address',slot,nodes),now)
        for key,value in [('currency','Fibb'),('amount','0x65'),('signature',None)]:
            with patch.dict(inv,{key:value}),self.assertRaises(payments.RPCError):
                f.validate('address',slot,nodes)
        for attrs2 in [[{'payee_public_key':'other'},*attrs[1:]], [attrs[0],{'expiry_time':'0x01'},attrs[2]],
                       [*attrs,{'udt_script':'unexpected'}],[*attrs[:2],{'hash_algorithm':'ckb_hash'}]]:
            with patch.dict(inv['data'],{'attrs':attrs2}),self.assertRaises(payments.RPCError):
                f.validate('address',slot,nodes)

    def test_preimage_release_requires_eligible_live_evidence(self):
        sid='slot'
        path=self.root/'clips'/'slot.wav'
        path.write_bytes(b'capture')
        now=time.time()
        s={'id':sid,'held_at':now-90,'start':now-45,'expires':now+100,'outcome':'heard','decision':None,
           'creative_digest':'original','evidence':json.dumps({'digest':hashlib.sha256(path.read_bytes()).hexdigest(),
                      'matched_in_window':True,'full_in_window':True,'reference_sha256':'original'})}
        self.assertTrue(payments.eligible(s))
        for change in [{'outcome':'shortened'},{'held_at':now},{'expires':now-1},{'decision':'cancel'},{'evidence':'{}'},
                       {'creative_digest':'different recording'}]:
            self.assertFalse(payments.eligible(s|change))

    def test_review_requires_a_full_in_window_recording(self):
        oid=self.make()
        with store.db(True) as c:
            row=c.execute("SELECT * FROM slots WHERE order_id=? ORDER BY number",(oid,)).fetchone()
            e=dict(digest='test',matched_in_window=True,matched_seconds=30,coverage=1,reference_seconds=30,match_start_epoch=row['start']-1)
            c.execute("UPDATE slots SET outcome='review',payment='held',expires=?,evidence=? WHERE id=?",
                      (time.time()+450,json.dumps(e),row['id']))
            with self.assertRaises(store.Problem):
                store.review(c,row['id'],'editor','confirm','A second candidate overlaps.')
            e['match_start_epoch']=row['start']+2
            c.execute("UPDATE slots SET evidence=? WHERE id=?",(json.dumps(e),row['id']))
            store.review(c,row['id'],'editor','confirm','Reviewed the complete timed recording.')
            self.assertEqual(c.execute("SELECT decision FROM slots WHERE id=?",(row['id'],)).fetchone()[0],'confirm')


if __name__=='__main__':
    unittest.main()
