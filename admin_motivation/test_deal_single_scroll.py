import os,json
from unittest import skipUnless
from urllib.parse import urlparse
from django.test import TestCase
from django.contrib.staticfiles import finders
from . import test_partner_column_filters as fixtures


@skipUnless(os.environ.get('RUN_BROWSER_TESTS')=='1','Optional Chromium check')
class DealSingleScrollTests(TestCase):
    setUp=fixtures.PartnerColumnTests.setUp
    save=fixtures.PartnerColumnTests.save
    query=fixtures.PartnerColumnTests.query
    prepare=fixtures.PartnerColumnTests.prepare

    def test_page_scroll_fixed_header_alignment_and_filters(self):
        from playwright.sync_api import sync_playwright
        self.prepare()
        html=self.client.get(self.url,self.query()).content.decode()
        options=self.client.get(self.url,self.query('&_column_choices=6')).json()
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path='/usr/bin/chromium',args=['--no-sandbox'])
            page=browser.new_page(viewport=dict(width=1440,height=900));errors=[]
            page.on('pageerror',lambda error:errors.append(str(error)))
            def serve(route):
                path=urlparse(route.request.url).path
                if path.startswith('/static/'):
                    file=finders.find(path[len('/static/'):])
                    route.fulfill(path=file) if file else route.fulfill(status=404)
                elif '_column_choices=' in route.request.url:route.fulfill(body=json.dumps(options),content_type='application/json')
                else:route.fulfill(body=html,content_type='text/html')
            page.route('**/*',serve);page.goto('http://testserver'+self.url+'?'+self.query().urlencode())
            page.wait_for_function("document.querySelector('#deal-scroll table').clientHeight>620")
            self.assertTrue(page.evaluate("document.querySelector('#deal-scroll').scrollHeight<=document.querySelector('#deal-scroll').clientHeight+1"))
            page.evaluate("window.scrollTo(0,document.querySelector('#deal-scroll').getBoundingClientRect().top+window.scrollY+100)")
            page.wait_for_function("!document.querySelector('.deal-floating-header').hidden")
            self.assertEqual(page.locator('.deal-floating-header').bounding_box()['y'],0)
            page.locator('.deal-floating-header [data-deal-column="6"]').click()
            self.assertTrue(page.get_by_role('dialog').is_visible())
            page.get_by_role('button',name='Закрыть',exact=True).click()
            page.evaluate("document.querySelector('#deal-detail-toggle').checked=true;document.querySelector('#deal-detail-toggle').dispatchEvent(new Event('change',{bubbles:true}))")
            page.evaluate("document.querySelector('#deal-scroll').scrollLeft=300")
            page.wait_for_timeout(100)
            geometry=page.evaluate("""() => {
                const real=[...document.querySelector('#deal-scroll thead tr').children].filter(c=>!c.hidden);
                const mirror=[...document.querySelector('.deal-floating-header thead tr').children].filter(c=>!c.hidden);
                return {real:real.map(c=>[c.getBoundingClientRect().x,c.getBoundingClientRect().width]),mirror:mirror.map(c=>[c.getBoundingClientRect().x,c.getBoundingClientRect().width])};
            }""")
            self.assertEqual(len(geometry['real']),len(geometry['mirror']))
            self.assertTrue(all(abs(a[0]-b[0])<2 for a,b in zip(geometry['real'],geometry['mirror'])),geometry)
            page.set_viewport_size(dict(width=390,height=844));page.wait_for_timeout(100)
            self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'),390)
            page.evaluate("const space=document.createElement('div');space.style.height='1200px';document.body.append(space);window.scrollTo(0,document.body.scrollHeight)");page.wait_for_timeout(100)
            self.assertTrue(page.locator('.deal-floating-header').evaluate('(e)=>e.hidden'))
            self.assertEqual(errors,[]);browser.close()
