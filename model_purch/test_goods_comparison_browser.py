import os
from pathlib import Path
from unittest import skipUnless
from django.conf import settings
from django.test import TestCase
from . import test_goods_comparison as fixtures


@skipUnless(os.environ.get('RUN_BROWSER_TESTS') == '1','Browser checks are opt-in')
class GoodsComparisonBrowserTests(TestCase):
    setUp=fixtures.GoodsComparisonTests.setUp

    def test_searchable_multi_filters_desktop_mobile_and_matrix_link(self):
        from playwright.sync_api import sync_playwright,expect
        response=self.client.get(self.url,{'scenario':self.scenario.pk})
        root=Path(settings.BASE_DIR)/'model_purch/static/model_purch'
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None,headless=True)
            try:
                for width in (1600,390):
                    page=browser.new_page(viewport={'width':width,'height':950})
                    page.set_content(response.content.decode())
                    section=page.locator('.gc-page').evaluate('el=>el.outerHTML')
                    page.set_content('<style>*{box-sizing:border-box}body{margin:0;padding:16px;background:#f5f6fa;font:14px system-ui}a{color:#6551b8}button{cursor:pointer}.btn{display:inline-block;padding:9px 12px;border:1px solid #d4cee7;border-radius:7px;background:white;text-decoration:none}.btn-primary{background:#7056bb;color:white}</style>'+section)
                    page.add_style_tag(content=(root/'goods_comparison.css').read_text())
                    page.add_script_tag(content=(root/'comparison_filters.js').read_text())
                    self.assertEqual(page.locator('select[multiple]').count(),19)
                    trigger=page.get_by_role('button',name='Бренд',exact=True)
                    trigger.click()
                    popup=page.locator('.cf-popup:not([hidden])')
                    search=popup.get_by_role('searchbox',name='Поиск: Бренд')
                    expect(search).to_be_focused()
                    search.fill('DAI')
                    expect(popup.get_by_role('checkbox')).to_have_count(1)
                    popup.get_by_role('checkbox',name='DAICHI',exact=True).check()
                    popup.get_by_role('button',name='Готово',exact=True).click()
                    expect(trigger).to_have_text('DAICHI')
                    page.get_by_role('button',name='Товар / плановая группа',exact=True).click()
                    popup=page.locator('.cf-popup:not([hidden])')
                    popup.get_by_role('button',name='Выбрать всё',exact=True).click()
                    expect(popup.get_by_role('checkbox',checked=True)).to_have_count(2)
                    popup.get_by_role('button',name='Снять всё',exact=True).click()
                    expect(popup.get_by_role('checkbox',checked=True)).to_have_count(0)
                    popup.get_by_role('button',name='Готово',exact=True).click()
                    # Make the viewport scroll in both directions, then measure sticky positions.
                    page.locator('.gc-table tbody').evaluate('body=>{for(let i=0;i<30;i++)body.append(body.firstElementChild.cloneNode(true));}')
                    scroller=page.locator('.gc-scroll')
                    product=page.locator('.gc-table tbody tr').nth(10).locator('td').first
                    header=page.locator('.gc-table thead')
                    start_left=product.bounding_box()['x']
                    start_top=header.bounding_box()['y']
                    scroller.evaluate('el=>{el.scrollLeft=700;el.scrollTop=250;}')
                    page.wait_for_timeout(50)
                    self.assertAlmostEqual(product.bounding_box()['x'],start_left,delta=2)
                    self.assertAlmostEqual(header.bounding_box()['y'],start_top,delta=2)
                    corner=page.locator('.gc-table thead tr').last.locator('th').first
                    self.assertAlmostEqual(corner.bounding_box()['x'],start_left,delta=2)
                    scroller.evaluate('el=>{el.scrollLeft=0;el.scrollTop=0;}')
                    page.locator('.gc-table tbody tr').evaluate_all('rows=>rows.slice(2).forEach(row=>row.remove())')
                    params=page.locator('form').evaluate('el=>Array.from(new FormData(el).entries())')
                    link=page.get_by_role('link',name='Товар А ↗',exact=True).get_attribute('href')
                    self.assertTrue(page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
                    page.screenshot(path=f'/tmp/goods-comparison-multi-{width}.png',full_page=True)
                    selected={}
                    for key,value in params:selected.setdefault(key,[]).append(value)
                    page.close()
            finally:browser.close()
        filtered=self.client.get(self.url,selected)
        self.assertEqual(filtered.context['page_obj'].paginator.count,1)
        matrix=self.client.get(link)
        self.assertEqual([g.pk for g in matrix.context['page_obj']],[self.good.pk])
