"""Serve an extracted judge ZIP on loopback and check evidence, desktop and mobile playback."""
import argparse
import functools
import hashlib
import http.server
import json
import os
from pathlib import Path
import tempfile
import threading
import sys
from urllib.parse import urlsplit
import zipfile
from playwright.sync_api import sync_playwright

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from public_assets import ASSETS


def verify(package):
    with tempfile.TemporaryDirectory() as tmp,zipfile.ZipFile(package) as z:
        names=set(z.namelist())
        required={'index.html',*ASSETS,'creative.wav','receipts.csv','evidence.json'}
        if 'demo.mp4' in names or 'watch.html' in names:
            required.update({'watch.html','demo.mp4'})
        manifest=json.loads(z.read('evidence.json'))
        assert manifest['recorded'] and manifest['role']=='judge'
        order=manifest['campaigns'][0]
        required.update(s['clip'] for s in order['slots'] if s['clip'])
        assert required==names
        assert all(Path(n).name==n or n in ASSETS for n in names)
        assert hashlib.sha256(z.read('creative.wav')).hexdigest()==order['creative']['digest']
        for s in order['slots']:
            if s['clip']:
                assert hashlib.sha256(z.read(s['clip'])).hexdigest()==s['digest']
            receipt=s['receipt']
            if receipt:
                assert set(receipt)=={'paymentHash','stationStatus','buyerStatus','checkedAt','network','buyer','station',
                                      'asset','amountShannons','feeShannons'}
                assert all(set(receipt[role])=={'pubkey','version','chain_hash'} for role in ('buyer','station'))
        contents=json.dumps(manifest)
        assert all(term not in contents for term in ('?access=','payment_preimage','Bearer ','127.0.0.1:','C:\\'))
        z.extractall(Path(tmp)/'judge')
        class Quiet(http.server.SimpleHTTPRequestHandler):
            def log_message(self,*args):
                pass
        with http.server.ThreadingHTTPServer(('127.0.0.1',0),functools.partial(Quiet,directory=tmp)) as httpd:
            threading.Thread(target=httpd.serve_forever,daemon=True).start()
            try:
                with sync_playwright() as pw:
                    browser=pw.chromium.launch(executable_path=os.environ.get('CHROME_PATH',r'C:\Program Files\Google\Chrome\Application\chrome.exe'),
                                               args=['--autoplay-policy=no-user-gesture-required'])
                    page=browser.new_page()
                    requests=[]
                    errors=[]
                    page.on('request',lambda r:requests.append((r.method,urlsplit(r.url).path)))
                    page.on('pageerror',lambda error:errors.append(str(error)))
                    page.goto(f'http://127.0.0.1:{httpd.server_port}/judge/')
                    page.get_by_role('heading',name='Pay only for radio ads that play in full.').wait_for()
                    page.get_by_text('Recorded campaign',exact=True).wait_for()
                    assert page.locator('.budget strong').inner_text()=='CKB'
                    assert not page.locator('.campaign-tools > span').count()
                    page.evaluate('document.fonts.ready')
                    assert page.evaluate("""document.fonts.check('700 32px "Barlow Condensed"') &&
                        [...document.querySelectorAll('img')].every(i=>i.complete&&i.naturalWidth>0)""")
                    for width in (320,390,620,768,1024,1440):
                        page.set_viewport_size({'width':width,'height':900})
                        for screen in ('campaigns','receipts','stations'):
                            page.locator('[data-action=screen][data-id='+screen+']').click()
                            page.wait_for_selector('main[data-screen='+screen+']')
                            assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),(width,screen)
                        assert not page.locator('[data-action=decision], [data-action=book], #review-form').count()
                    catalog=json.loads(z.read('stations.json'))
                    listing_count=len(catalog['stations'])
                    assert listing_count and listing_count==len({s['id'] for s in catalog['stations']})
                    assert all(s['id']!='relay' for s in catalog['stations'])
                    page.get_by_text(f'{listing_count+1} stations · 1 available',exact=True).wait_for()
                    page.get_by_role('button',name='Show more stations').click()
                    assert page.locator('.station-row').count()==24
                    page.get_by_label('Station availability').select_option('available')
                    assert page.locator('.station-row').count()==1
                    page.locator('.bookable').get_by_text('Preview',exact=True).wait_for()
                    page.get_by_role('button',name='Book station').click()
                    page.get_by_role('dialog',name='Book an ad').get_by_text('Review as station').wait_for()
                    page.keyboard.press('Escape')
                    page.get_by_label('Station availability').select_option('unavailable')
                    page.get_by_role('searchbox').fill('CJTM')
                    assert page.locator('.station-row').count()==1
                    assert 'Unavailable' in page.locator('.station-row').inner_text()
                    assert not page.locator('.station-row a,.station-row button').count()
                    page.get_by_role('searchbox').fill('does not match any station')
                    page.locator('.no-results').wait_for()
                    assert not page.locator('a[href^="/book"]').count()
                    page.locator('[data-action=screen][data-id=campaigns]').click()
                    page.get_by_role('link',name='See all payments').click()
                    page.get_by_role('heading',name='Receipts by airing').wait_for()
                    page.go_back()
                    page.get_by_role('heading',name='Airing log').wait_for()
                    page.reload()
                    page.get_by_role('heading',name='Airing log').wait_for()
                    for s in order['slots']:
                        page.get_by_role('button',name='Play airing '+str(s['number']),exact=True).click()
                        assert urlsplit(page.locator('#player-line').get_attribute('data-src')).path.endswith('/'+s['clip'])
                        page.wait_for_function("document.getElementById('player-time').textContent.startsWith('0:01')")
                        assert page.locator('body').evaluate("e=>e.classList.contains('listening')")
                        page.get_by_role('button',name='Pause audio',exact=True).click()
                    for s in order['slots']:
                        page.get_by_role('button',name=('Receipt' if s.get('receipt') else 'Details')+' for airing '+str(s['number']),exact=True).click()
                        player=page.locator('dialog audio')
                        player.evaluate('a=>a.play()')
                        page.wait_for_function("document.querySelector('dialog audio').currentTime>.35")
                        page.locator('dialog').get_by_text('View Fiber receipt').click()
                        assert s['paymentHash'] in page.locator('dialog pre').inner_text()
                        page.keyboard.press('Escape')
                    page.get_by_role('link',name='Payments',exact=True).click()
                    page.get_by_role('button',name='Receipt for airing 1',exact=True).click()
                    page.get_by_role('heading',name='Airing 1 receipt',exact=True).wait_for()
                    assert page.locator('dialog h3').first.inner_text()=='Payment'
                    page.keyboard.press('Escape')
                    with page.expect_download() as download:
                        page.get_by_role('link',name='Export CSV',exact=True).click()
                    assert download.value.path().read_bytes()==z.read('receipts.csv')
                    if manifest.get('reconciliation'):
                        page.get_by_role('button',name='Check Fiber evidence').click()
                        page.get_by_role('heading',name='Recorded evidence matches').wait_for()
                        page.keyboard.press('Escape')
                    page.get_by_role('button',name='Book an ad').click()
                    page.get_by_role('button',name='Review as station').click()
                    page.get_by_role('button',name='Accept booking').click()
                    page.get_by_role('button',name='Approve budget').click()
                    page.get_by_role('button',name='Run audio check').click()
                    page.get_by_role('button',name='Review recording').click()
                    page.get_by_role('button',name='Release hold').click()
                    page.get_by_text('Campaign complete',exact=True).wait_for()
                    page.reload()
                    page.get_by_text('Campaign complete',exact=True).wait_for()
                    assert page.locator('.metrics dd').all_inner_texts()==['3','1','2','0']
                    assert page.locator('.metrics dt').all_inner_texts()==['authorized','paid','retained','held']
                    assert page.locator('.budget strong').text_content()=='CKB'
                    assert not page.locator('[data-action=decision], #review-form').count()
                    assert not errors,errors
                    assert all(m=='GET' and '/api/' not in path for m,path in requests)
                    browser.close()
                print(f'PASS: extracted ZIP, {len(names)} public files, logo, mascot, local fonts, matching SHA-256 digests, 6 widths / 3 screens, station search and availability, history and direct links, '
                      f'{len(order["slots"])} playable clips and receipts, identical CSV, practice booking, review, persistence, zero API calls.')
            finally:
                httpd.shutdown()


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('package',type=Path)
    verify(p.parse_args().package)
