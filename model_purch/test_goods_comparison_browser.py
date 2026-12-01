import os
from unittest import skipUnless
from django.test import TestCase
from . import test_goods_comparison as fixtures


@skipUnless(os.environ.get('RUN_BROWSER_TESTS') == '1','Browser checks are opt-in')
class GoodsComparisonBrowserTests(TestCase):
    setUp=fixtures.GoodsComparisonTests.setUp

    def test_column_filters_and_product_navigation_desktop_and_mobile(self):
        from playwright.sync_api import sync_playwright,expect
        from urllib.parse import urlsplit,parse_qs
        from pathlib import Path
        from django.conf import settings
        response=self.client.get(self.url,{'scenario':self.scenario.pk})
        root=Path(settings.BASE_DIR)
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None,headless=True)
            try:
                for width in (1600,390):
                    page=browser.new_page(viewport={'width':width,'height':900})
                    page.set_content(response.content.decode())
                    page.add_style_tag(content=(root/'model_purch/static/bootstrap-5.0.2-dist/css/bootstrap.min.css').read_text() if (root/'model_purch/static/bootstrap-5.0.2-dist/css/bootstrap.min.css').exists() else '.gc-card{max-width:100%;min-width:0}.gc-scroll{max-width:100%;overflow:auto}')
                    form=page.locator('form').filter(has=page.get_by_role('button',name='Применить фильтры'))
                    expect(form.locator('thead input')).to_have_count(39)
                    form.locator('[name=planning_group]').fill('Товар А')
                    form.locator('[name=plan_ddp_usd_min]').fill('90')
                    params=form.evaluate('el=>Array.from(new FormData(el).entries())')
                    link=page.get_by_role('link',name='Товар А',exact=True).get_attribute('href')
                    parsed=parse_qs(urlsplit(link).query)
                    self.assertEqual(parsed['good'],[str(self.good.pk)])
                    self.assertIn('comparison_query',parsed)
                    post_filter={key:value for key,value in params}
                    page.close()
            finally:browser.close()
        filtered=self.client.get(self.url,post_filter)
        self.assertEqual(filtered.context['page_obj'].paginator.count,1)
        matrix=self.client.get(link)
        self.assertEqual([g.pk for g in matrix.context['page_obj']],[self.good.pk])
