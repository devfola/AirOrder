"""Exercise the public build in Chrome with mouse, keyboard and touch input."""
import argparse
import csv
from functools import partial
from http.server import ThreadingHTTPServer
import io
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import zipfile

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import demo


class Preview(demo.Preview):
    def log_message(self, *args):
        pass


def exercise(browser, url, width, height, output):
    mobile = width < 600
    page = browser.new_page(viewport=dict(width=width, height=height),
                            is_mobile=mobile, has_touch=mobile, reduced_motion="reduce")
    page.set_default_timeout(8000)
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('request', lambda r: errors.append(r.method + ' ' + r.url)
            if r.method != "GET" or "/api/" in r.url or not r.url.startswith((url, 'blob:', 'data:')) else None)
    loc = page.locator
    wait = page.wait_for_function

    def hit(selector):
        el = loc(selector) if isinstance(selector, str) else selector
        el.tap() if mobile else el.click()

    def button(name):
        hit(page.get_by_role("button", name=name, exact=True))

    def check(step):
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth"), (width, step)
        assert page.evaluate("Array.from(document.querySelectorAll('dialog[open]')).every(d=>d.scrollWidth<=d.clientWidth && d.getBoundingClientRect().bottom<=innerHeight)"), (width, step, 'dialog')
        assert not errors, errors
        body=loc('body').inner_text().lower()
        for label in ('test ckb','demo ckb','development ckb','local development evidence','local devnet','development funds only'):
            assert label not in body, (width,step,label)
        if output and width in (390, 1440):
            page.screenshot(path=output/f'{step}-{width}.png', full_page=not loc('dialog[open]').count())

    def budget(*values):
        wait("expected => [...document.querySelectorAll('.metrics dd')].map(x=>x.innerText).join('|')===expected",
             arg='|'.join(map(str,values)))

    def play():
        hit('#play-audio')
        wait("!player.paused && player.currentTime>0.12")
        hit('#play-audio')
        wait("player.paused")

    page.goto(url)
    wait("document.querySelector('#player-time')?.textContent.includes('0:36')")
    assert page.evaluate("player.paused && player.currentTime===0")
    assert loc('#play-audio').bounding_box()['y'] + 48 < height
    assert loc('.air-row').count() == 3
    if width == 1440:
        assert loc('.air-row').last.bounding_box()['y']+loc('.air-row').last.bounding_box()['height'] <= 900
    budget(3, 1, 2, 0)
    for i in range(1,4):
        button(f'Play airing {i}')
        wait("player.currentTime>0.15 && !player.paused")
        assert loc('#player-line').get_attribute('data-src').endswith(f'airing-{i}.wav')
        button('Pause audio')
    hit('.jump-row')
    wait("Math.abs(player.currentTime-12)<0.05 && player.paused")
    assert '0:14' in loc('#cue-label').inner_text()
    check('cut')
    hit('[data-source=approved]')
    wait("player.duration===30 && Math.abs(player.currentTime-10)<0.05 && player.paused")
    loc('#seek').press('ArrowRight')
    wait("Math.abs(player.currentTime-11)<0.05")
    hit('[data-source=listener]')
    wait("Math.abs(player.currentTime-13)<0.05 && player.paused")
    hit('#jump-cut')
    wait("Math.abs(player.currentTime-12)<0.05")
    loc('#seek').press('Home')
    loc('#play-audio').press('Space')
    wait("!player.paused && player.currentTime>0.1")
    button('Receipt for airing 2')
    wait("player.paused")
    assert 'Cancelled' in loc('dialog').inner_text()
    check('receipt')
    page.keyboard.press('Escape')
    hit('[data-action=select-airing] >> nth=2')
    page.get_by_text('Silence', exact=True).wait_for()
    assert page.evaluate("player.paused")
    hit('[data-source=approved]')
    wait("player.duration===30")
    play()
    hit('[data-source=listener]')
    wait("player.duration===36 && player.currentTime===0")
    assert not loc('#cut-marker').is_visible()
    hit('[data-id=receipts]')
    button('Check Fiber evidence')
    loc('dialog a[download]').wait_for()
    page.keyboard.press('Escape')
    page.go_back()
    page.wait_for_selector('main[data-screen=campaigns]')
    if not mobile:
        page.context.grant_permissions(['clipboard-read','clipboard-write'])
    else:
        page.evaluate("Object.defineProperty(navigator,'clipboard',{value:undefined,configurable:true})")
    button('Copy campaign brief')
    if mobile:
        brief = loc('#brief').input_value()
        page.keyboard.press('Escape')
    else:
        page.get_by_text('Campaign brief copied.', exact=True).wait_for()
        brief = page.evaluate("navigator.clipboard.readText()")
    assert all(part in brief for part in ('Relay FM','30 s','UTC','Spending cap: 3 CKB','05:30:50'))
    print(width, 'recordings, playback, alignment, cue, keyboard, receipts, navigation and local brief passed', flush=True)

    page.goto(url+'watch')
    button('Play demo · 1:47')
    wait("document.querySelector('video').currentTime>0.3")
    assert page.evaluate("Math.round(document.querySelector('video').duration)===107 && !document.querySelector('video').muted")
    hit('[data-start="86"]')
    wait("document.querySelector('video').currentTime>=86")
    page.evaluate("document.querySelector('video').pause()")
    check('watch')
    hit('a[href="./book"]')
    loc('#book-form').wait_for()
    assert loc('[name=stationId]').input_value() == 'relay'
    assert 'preview' not in loc('#book-form').inner_text().lower()
    assert loc('#book-form .dialog-body > :first-child').get_attribute('class') == 'form-grid'
    check('form')
    loc('[name=name]').fill('Morning, "Rush"' if width==360 else 'Morning Rush')
    loc('[name=cap]').fill('2')
    hit('#send-order')
    assert 'spending cap' in loc('#form-error').inner_text()
    loc('[name=cap]').fill('3')
    hit('#times-label')
    check('schedule')
    assert loc('#slot-inputs input').first.bounding_box()['width'] >= 194
    hit('[data-action=add-slot]')
    hit('[data-action=remove-slot] >> nth=3')
    hit('#times-label')
    page.evaluate("const btn=document.querySelector('#send-order');btn.click();btn.click()")
    page.get_by_text('Accept booking', exact=True).wait_for()
    assert loc('#campaign-select option').count() == 2
    check('station-review')
    button('Accept booking')
    page.wait_for_selector('[data-id=approve]')
    check('approval')
    button('Approve budget')
    budget(3, 0, 0, 3)
    button('Run audio check')
    page.get_by_text('Review recording', exact=True).wait_for()
    budget(3, 1, 1, 1)
    check('held')
    button('Review recording')
    check('review')
    loc('#practice-review textarea').fill('=short, "ending" missing')
    button('Release hold')
    page.get_by_text('Campaign complete', exact=True).wait_for()
    budget(3, 1, 2, 0)
    page.reload()
    page.get_by_text('Campaign complete', exact=True).wait_for()
    hit('.practice-step a')
    page.wait_for_selector('main[data-screen=receipts]')
    check('breakdown')
    assert loc('.budget strong').inner_text()=='CKB'
    with page.expect_download() as d:
        button('Export CSV')
    rows = list(csv.DictReader(io.StringIO(d.value.path().read_text(encoding='utf-8'))))
    assert [r['Status'] for r in rows] == ['paid','released','released']
    assert all(r['Mode']=='Simulation' for r in rows) and 'Earned (CKB)' in rows[0]
    assert rows[1]['Review reason'].startswith("'=") and rows[1]['Campaign']==('Morning, "Rush"' if width==360 else 'Morning Rush')
    button('View Fiber receipts')
    button('Check Fiber evidence')
    page.get_by_text('Recorded evidence matches', exact=True).wait_for()
    page.keyboard.press('Escape')
    page.go_back()
    page.wait_for_selector('[data-id=export]')
    budget(3,1,2,0)
    page.goto(url+'my-ads')
    page.get_by_text('Campaign complete', exact=True).wait_for()
    page.goto(url+'book?station=relay')
    hit('#send-order')
    button('Decline')
    page.get_by_text('Booking declined', exact=True).wait_for()
    budget(3,0,3,0)
    assert not loc('[data-id=approve]').count()
    page.reload()
    page.get_by_text('Booking declined', exact=True).wait_for()
    button('Book an ad')
    loc('input[type=file]').set_input_files(str(demo.AD))
    page.wait_for_selector('#use-sample:visible')
    hit('#send-order')
    button('Accept booking')
    button('Approve budget')
    loc('#trial-mode').select_option('outage')
    button('Run audio check')
    page.get_by_text('Review recording', exact=True).wait_for()
    assert 'Listener offline' in loc('.air-row').first.inner_text()
    budget(3,2,0,1)
    button('Review recording')
    button('Release hold')
    page.get_by_text('Campaign complete', exact=True).wait_for()
    budget(3,2,1,0)
    check('outage')
    page.close()
    print(width, 'video, booking, schedule, review, CSV, persistence, declined offer, upload privacy and outage passed', flush=True)


def pilot_checks(browser, url, output=None):
    """Use a fake network response, never send a public enquiry during QA."""
    for width,height in [(360,740),(1440,900)]:
        p=browser.new_page(viewport=dict(width=width,height=height), is_mobile=width<600,has_touch=width<600)
        p.set_default_timeout(9500)
        errors=[]
        p.on('pageerror', lambda e: errors.append(str(e)))
        sent=[]
        def accept(route):
            item=route.request.post_data_json
            sent.append(item)
            if len(sent)==1:
                route.fulfill(status=503,json={'error':'Unavailable'})
            else:
                route.fulfill(status=200,json={'received':True,'id':item['id']})
        p.route('**/api/pilot',accept)
        p.goto(url+'pilot')
        p.wait_for_selector('#pilot-form')
        p.evaluate('document.fonts.ready')
        if output:
            p.screenshot(path=output/f'pilot-{width}.png')
        assert p.evaluate('document.documentElement.scrollWidth<=innerWidth && document.querySelector("dialog").scrollWidth <= document.querySelector("dialog").clientWidth+1')
        p.select_option('#pilot-form select','station')
        p.fill('#pilot-form input[name=email]','test@example.invalid')
        send=p.locator('#pilot-form [type=submit]')
        send.click()
        assert not sent and p.locator('#pilot-form [name=station]').evaluate('s=>s.validity.valueMissing')
        p.fill('#pilot-form [name=station]','AirOrder form test')
        send.click()
        p.get_by_text('We couldn’t confirm delivery.',exact=False).wait_for()
        assert not p.get_by_text('Enquiry received').count()
        send.click()
        p.get_by_text('Enquiry received').wait_for()
        assert len(sent)==2 and sent[0]==sent[1]
        assert set(sent[0])=={'id','email','role','station','schedule','budget','website'}
        p.get_by_role('button',name='Done',exact=True).click()
        p.locator('[data-id=stations]').click()
        p.locator('[data-action=pilot]').click()
        assert p.locator('#pilot-form [name=role]').input_value()=='advertiser'
        assert not errors, errors
        p.close()
        print(width,'pilot modal, form validation, failure and safe retry passed',flush=True)


def faults(browser, url):
    page = browser.new_page()
    page.set_default_timeout(7500)
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    def unavailable(route):
        route.fulfill(status=503, body='offline')
    page.route('**/evidence.json', unavailable)
    page.goto(url)
    page.unroute('**/evidence.json')
    page.get_by_text('Try again').click()
    page.wait_for_selector('#play-audio')
    page.route('**/airing-2.wav', unavailable)
    page.locator('[data-action=select-airing]').nth(1).click()
    page.get_by_text('Retry audio').wait_for()
    page.unroute('**/airing-2.wav')
    page.get_by_text('Retry audio').click()
    page.wait_for_function('player.readyState>=1 && !player.error')
    requests = []
    page.route('**/airing-3.wav', lambda route: requests.append(route))
    page.locator('[data-action=select-airing]').last.click()
    page.get_by_text('Loading audio…').wait_for()
    assert page.locator('#seek').is_disabled()
    page.locator('[data-action=select-airing]').first.click()
    page.wait_for_function("player.src.endsWith('airing-1.wav') && player.readyState>=1")
    for route in requests:
        route.continue_()
    page.unroute('**/airing-3.wav')
    page.route('**/stations.json', unavailable)
    page.locator('[data-id=stations]').click()
    page.wait_for_selector('[data-action=retry-stations]')
    page.unroute('**/stations.json')
    page.locator('[data-action=retry-stations]').click()
    page.wait_for_selector('.station-row:not(.bookable)')
    page.fill('#station-search','no-station-xyz')
    page.wait_for_selector('.no-results')
    page.goto(url+'my-ads')
    page.get_by_text('Try a booking', exact=True).wait_for()
    assert not errors, errors
    print('Failed requests, retry, missing and slow audio, station search and empty bookings passed', flush=True)
    page.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('package', type=Path)
    parser.add_argument('--screenshots', type=Path)
    args = parser.parse_args()
    if args.screenshots:
        args.screenshots.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as tmp, zipfile.ZipFile(args.package) as package, sync_playwright() as pw:
        assert {'demo.mp4','watch.html','share.png'}.issubset(package.namelist())
        package.extractall(tmp)
        with ThreadingHTTPServer(('127.0.0.1',0), partial(Preview,directory=tmp)) as server:
            Thread(target=server.serve_forever,daemon=True).start()
            browser = pw.chromium.launch(executable_path=os.getenv('CHROME_PATH',r'C:\Program Files\Google\Chrome\Application\chrome.exe'))
            try:
                url = f'http://127.0.0.1:{server.server_port}/'
                for width,height in [(1440,900),(390,844),(360,800),(1024,768)]:
                    exercise(browser,url,width,height,args.screenshots)
                faults(browser,url)
                if '_worker.js' in package.namelist():
                    pilot_checks(browser,url,args.screenshots)
            finally:
                browser.close()
                server.shutdown()
