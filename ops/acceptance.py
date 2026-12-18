"""Run a three-slot booking in Chrome against two local Fiber nodes. Uses devnet funds."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from urllib.request import urlopen

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import audio_engine
import payments
import run
import server
import store
from prove import snapshot
from playwright.sync_api import sync_playwright


def wait_for(read,timeout,description):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        result=read()
        if result:
            return result
        time.sleep(.35)
    raise AssertionError('Timed out: '+description)


def write(path,data):
    path.write_text(json.dumps(data,indent=2),encoding='utf-8')


def write_visitor_evidence(folder, campaign, nodes, result):
    record={k:campaign[k] for k in ('id','name','network','station','stationId','cap','price','asset','totals')}
    record['slots']=[]
    keys=('number','start','end','amount','fee','outcome','payment','digest','coverage','matchedSeconds',
          'paymentHash','receipt','heldAt','reviewDecision','reviewReason')
    for slot in campaign['slots']:
        audio=(store.DATA/'clips'/(slot['id']+'.wav')).read_bytes()
        assert hashlib.sha256(audio).hexdigest()==slot['digest']
        clip=f"airing-{slot['number']}.wav"
        (folder/clip).write_bytes(audio)
        record['slots'].append({**{k:slot[k] for k in keys},'clip':clip})
    (folder/'receipts.csv').write_bytes(server.as_csv(campaign))
    audit={k:result[k] for k in ('before','after','repeatedEvidenceSHA256','tests','finishedUTC')}
    audit['paymentWorkerChanged']=result['paymentWorkerBefore']!=result['paymentWorkerAfter']
    write(folder/'visitor-receipts.json',dict(nodes=nodes,campaigns=[record],**audit))


def trial(folder, resume=False, visitor=False):
    folder.mkdir(exist_ok=True,parents=True)
    journal=folder/'campaign-test.json'
    if journal.exists() and not resume:
        raise SystemExit("Choose an empty output folder for a new campaign or pass --resume.")
    result=json.loads(journal.read_text()) if journal.exists() else {}
    f=payments.Fiber()
    assert f.network=='devnet'
    nodes=f.identify()
    def featured():
        with store.db() as conn:
            return [r[0] for r in conn.execute('SELECT id FROM orders WHERE featured=1 ORDER BY id')]
    if not result:
        result.update(before=snapshot(nodes,f),tests=[],visitor=visitor,originalFeatured=featured())
    elif visitor!=result.get('visitor',False):
        raise ValueError('Resume with the same booking mode.')
    if not journal.exists():
        write(journal,result)
    links=run.private_links()
    base=f'http://127.0.0.1:{server.PORT}'
    def campaign():
        with store.db() as c:
            o=c.execute("SELECT * FROM orders WHERE id=?",(result['campaign'],)).fetchone()
            return server.present(c,o)
    with sync_playwright() as pw:
        chrome=os.environ.get('CHROME_PATH',r'C:\Program Files\Google\Chrome\Application\chrome.exe')
        browser=pw.chromium.launch(executable_path=chrome,headless=True,args=['--autoplay-policy=no-user-gesture-required'])
        storage=store.DATA/'private'/('visitor-check-'+result.get('campaign','new')+'.json')
        args={'storage_state':str(storage)} if visitor and resume and storage.exists() else {}
        ctx=browser.new_context(viewport={'width':1440,'height':960},**args)
        page=ctx.new_page()
        page.set_default_timeout(10000)
        def desk(role):
            page.goto(base+'/my-ads' if visitor and role=='advertiser' else links[role])
            page.wait_for_selector('main[aria-busy=false]')
            assert page.locator('main').get_attribute('data-role')==role
            if 'campaign' in result and page.locator('#campaign-select').count():
                page.locator('#campaign-select').select_option(result['campaign'])
        def action(key):
            page.locator('[data-action=decision][data-id='+key+']').click()
            if key=='broadcast':
                page.get_by_role('checkbox',name='Run the three-slot playback test',exact=False).check()
            page.locator('[data-action=submit-decision]').click()
            page.wait_for_selector('dialog[open]',state='hidden')
        if 'campaign' not in result:
            if visitor:
                page.goto(base+'/judge#airings')
                page.get_by_role('heading',name='Book radio airtime').wait_for()
                page.get_by_role('link',name='Book an ad',exact=True).click()
                page.get_by_role('dialog',name='Book an ad').wait_for()
                assert page.locator('[name=stationId]').input_value()=='relay'
                result['tests'].append('First visitor opened a personal booking directly from the public page')
            else:
                desk('advertiser')
                page.get_by_role('button',name='Book an ad',exact=True).first.click()
            page.locator('[name=name]').fill('Relay FM · Visitor booking' if visitor else 'Northline Coffee · Morning rotation')
            page.locator('[name=upload]').set_input_files({'name':'Northline Coffee.wav','mimeType':'audio/wav','buffer':server.DEMO.read_bytes()})
            page.wait_for_function("document.querySelector('#creative-label').textContent.includes('Northline Coffee.wav')")
            page.locator('[name=cap]').fill('2')
            page.locator('#send-order').click()
            assert 'spending cap' in page.locator('#form-error').inner_text()
            page.locator('[name=cap]').fill('3')
            # Use a short schedule for this timed worker-restart exercise.
            start=time.time()+55
            for index,field in enumerate(page.locator('[name=utc]').all()):
                field.fill(time.strftime('%Y-%m-%dT%H:%M:%S',time.gmtime(start+42*index)))
            page.screenshot(path=folder/'booking.png')
            with page.expect_response(lambda r:r.url.endswith('/api/orders') and r.request.method=='POST') as response:
                page.locator('#send-order').click()
            reply=response.value
            assert reply.status==201,reply.text()
            result['campaign']=reply.json()['id']
            if visitor:
                ctx.storage_state(path=store.DATA/'private'/('visitor-check-'+result['campaign']+'.json'))
            result['tests']+=['Chrome upload and preview of 30-second creative','Browser rejected a 2 CKB budget for three 1 CKB slots',
                              'Advertiser created the three-slot order']
            write(journal,result)
            desk('station')
            action('accept')
            desk('advertiser')
            action('authorize')
            desk('station')
            action('broadcast')
            c=campaign()
            sid=c['slots'][0]['id']
            (store.DATA/'private'/'acceptance-crash-after-settle').write_text(sid)
            result['paymentWorkerBefore']=json.loads((store.DATA/'private'/'pids.json').read_text())['payments']
            result['tests']+=['Station accepted frozen terms','Advertiser authorized the cap','Station scheduled real HTTP playout']
            write(journal,result)
            print('AUTHORIZED',result['campaign'],flush=True)
        c=campaign()
        sid=c['slots'][0]['id']
        if not c['slots'][0]['heldAt']:
            wait_for(lambda: campaign()['slots'][0]['heldAt'],62,'real hold before slot one')
            desk('station')
            page.screenshot(path=folder/'funds-held.png')
        print('FIRST HOLD VERIFIED',flush=True)
        wait_for(lambda: campaign()['slots'][0]['payment']=='paid',125,'first slot heard and reconciled')
        c=campaign()
        assert c['slots'][0]['outcome']=='heard'
        result['paymentWorkerAfter']=json.loads((store.DATA/'private'/'pids.json').read_text())['payments']
        assert result['paymentWorkerAfter']!=result['paymentWorkerBefore']
        assert any(e['kind']=='Restart test' for e in c['slots'][0]['events'])
        s=payments.read_slot(sid)
        tmp=folder/'repeat-capture.wav'
        repeat=audio_engine.analyze_slot(store.DATA/'monitor',store.DATA/'media'/(c['creative']['id']+'.wav'),s['start'],s['end'],tmp)
        assert repeat['digest']==c['slots'][0]['digest'] and not server.publish_observation(sid,repeat)
        payments.step(f,sid)
        result.update(repeatedEvidenceSHA256=repeat['digest'])
        result['tests']+=['Worker exited immediately after real settle_invoice and recovered','Independent reanalysis produced identical evidence and no new payment']
        write(journal,result)
        print('FIRST SETTLED; RESTART AND REPLAY VERIFIED',flush=True)
        wait_for(lambda: campaign()['slots'][1]['outcome']!='scheduled',85,'shortened second airing')
        c=campaign()
        assert c['slots'][1]['outcome']=='shortened',c['slots'][1]
        if not c['slots'][1]['reviewDecision']:
            desk('reviewer')
            page.get_by_role('button',name='Details for airing 2',exact=True).click()
            page.locator('textarea[name=reason]').fill('The listener matched 12 of 30 seconds. The approved ending is missing.')
            page.screenshot(path=folder/'review.png')
            page.get_by_role('button',name='Save review decision').click()
            page.wait_for_selector('dialog[open]',state='hidden')
        wait_for(lambda: campaign()['slots'][2]['payment']=='released',90,'silent window cancellation')
        c=campaign()
        assert [s['outcome'] for s in c['slots']]==['heard','shortened','missed']
        assert [s['payment'] for s in c['slots']]==['paid','released','released']
        assert c['totals']==dict(earned=10**8,held=0,reserved=0,fees=0,available=2*10**8)
        def final_channels():
            view=snapshot(nodes,f)
            return view if all(x['pending_tlcs']==0 and int(x['offered_tlc_balance'],16)==int(x['received_tlc_balance'],16)==0 for x in view.values()) else None
        result['after']=wait_for(final_channels,30,'both channel ends free of outstanding holds')
        for name,sign in [('station',1),('buyer',-1)]:
            delta=int(result['after'][name]['local_balance'],16)-int(result['before'][name]['local_balance'],16)
            assert delta==sign*10**8,(name,delta)
        for role in ('advertiser','station'):
            desk(role)
            page.reload()
            page.wait_for_selector('main[aria-busy=false]')
            assert page.locator('.air-row[data-payment="released"]').count()==2
            assert page.locator('.metrics dd').all_inner_texts()==['3','1','2','0']
        if visitor:
            assert featured()==result['originalFeatured']
        else:
            run.feature(c['id'])
        page.goto(base+'/judge')
        page.wait_for_selector('main[aria-busy=false]')
        assert not page.locator('[data-action=decision]').count()
        page.screenshot(path=folder/'desktop.png',full_page=True)
        if visitor:
            desk('advertiser')
        page.set_viewport_size({'width':390,'height':844})
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.get_by_role('button',name='Details for airing 2',exact=True).click()
        audio=page.locator('dialog audio')
        audio.evaluate('a=>a.play()')
        page.wait_for_function("document.querySelector('dialog audio').currentTime > 1")
        page.screenshot(path=folder/'mobile.png')
        result['tests']+=['Reviewer cancelled shortened play','Healthy listener confirmed silent slot','Two-node balances matched 1 CKB earnings and zero holds',
                          'Both desks retained reconciled totals after reload','390px mobile evidence playback advanced','Judge interface had no spending controls']
        result['tests']=list(dict.fromkeys(result['tests']))
        result.setdefault('finishedUTC',store.utc(time.time()))
        if visitor:
            write_visitor_evidence(folder,c,nodes,result)
        write(journal,result)
        browser.close()
        print('ACCEPTANCE PASSED',c['totals'],flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('folder',type=Path)
    p.add_argument('--resume',action='store_true')
    p.add_argument('--visitor',action='store_true',help='Book from the public entry and preserve the featured campaign.')
    args=p.parse_args()
    trial(args.folder,args.resume,args.visitor)
