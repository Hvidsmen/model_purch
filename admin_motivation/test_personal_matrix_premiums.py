from decimal import Decimal as D
from pathlib import Path
from unittest import skipUnless
import os,re
from django.test import TestCase
from . import test_shareholder_original_rules as fixture
from .models import ShareholderSnapshot
from .services.plan_premium_forecast import VERSION
from .test_plan_premium_forecast import plan


class PersonalMatrixPremiumTests(TestCase):
    setUp=fixture.OriginalSnapshotTests.setUp
    url=fixture.OriginalSnapshotTests.url

    def prepare(self):
        self.run.metadata['plan_forecast_version']=VERSION
        self.run.configuration.update(quarter_share='80',year_share='20',forecast_usd_rub='90')
        self.run.save(update_fields=['metadata','configuration'])
        ShareholderSnapshot.objects.create(calculation=self.run,mode='combined',dataset='forecast_plan_pol',sequence=0,payload=[
            plan(Подразделение='Д-Москва',АвторСделки='Иванов',ГруппаПлановПродаж='1. RAC',ГруппаТоваров='Бытовые кондиционеры',Марка=brand,VariationCalculate='Подразделение(Глобально)',Квартал=q)
            for brand in ('A','Без отгрузок') for q in range(1,5)])

    def page(self,**params):
        query=dict(year=2026,type='Политики',subdivision='Д-Москва',author='Иванов',period=['1','2','3','4','5']);query.update(params)
        return self.client.get(self.url('mine'),query)

    def test_matrix_components_match_cards_and_children_include_plan_only_products(self):
        self.prepare()
        for currency in ('USD','RUB'):
            page=self.page(currency=currency);self.assertEqual(page.status_code,200)
            display=page.context['presentation'];section=display['product_sections'][0];group=section['groups'][0]
            for card,metric in zip(display['period_cards'],group['premium_periods']):
                self.assertEqual(metric['accrued'],card['total'])
                self.assertEqual(metric['minimum'],card['minimum_plan'])
                if card['code']!='5':self.assertEqual(metric['annual'],card['annual_accrual'])
                if card['total']==0:self.assertEqual(metric['potential'],card['potential_bonus'])
                if card['code']=='5':self.assertEqual(metric['bonus'],card['bonus'])
            self.assertEqual(group['premium_summary']['accrued'],display['total'])
            self.assertEqual(group['premium_summary']['minimum'],display['minimum_plan'])
            self.assertEqual(group['premium_summary']['annual'],display['annual_accrual'])
            def check(node):
                children=node.get('formula_groups',node.get('children',[]))
                if not children:return
                for i,metric in enumerate(node['premium_periods']):
                    for key in ('accrued','minimum','annual','bonus'):
                        if metric.get(key) is not None:
                            self.assertEqual(sum((n['premium_periods'][i].get(key) or 0 for n in children),D(0)),metric[key])
                for child in children:check(child)
            check(group)
            self.assertContains(page,'Без отгрузок')
            self.assertNotContains(page,'Возможная премия')
            self.assertNotContains(page,'Как читать товарную матрицу')
            self.assertNotContains(page,'nr-matrix-division')
            for column in section['premium_columns']:
                self.assertEqual([key for key,label in column['fields'][:4]],['minimum','remaining','ratio','accrued'])
            self.assertNotContains(page,'Показывать остаток и выполнение по товарам')
            columns={c['code']:dict(c['fields']) for c in section['premium_columns']}
            self.assertNotIn('potential',columns['1'])
            self.assertIn('potential',columns['3'])
            self.assertNotIn('potential',columns['5']) # Actual annual catch-up is paid.
            self.assertIn('bonus',columns['5'])

    def test_brand_and_period_filter_do_not_add_other_products_or_duplicate_year(self):
        self.prepare()
        page=self.page(brand='Без отгрузок',period=['5'])
        # No actual premium rows means no personal matrix is invented.
        self.assertEqual(page.status_code,200)
        page=self.page(brand='A',period=['3','5'])
        display=page.context['presentation'];group=display['product_sections'][0]['groups'][0]
        self.assertEqual(group['premium_summary']['minimum'],display['minimum_plan'])
        self.assertNotContains(page,'Без отгрузок')

    def test_unpaid_year_retains_potential_catchup_without_paying_or_double_counting_it(self):
        self.prepare()
        chunk=self.run.chunks.get(dataset='report_pol')
        for row in chunk.payload:
            if row['КварталМотивации']=='Год':
                row['СуммаМотивацииUSDУчетПроцента']='0'
                row['СуммаМотивацииRURУчетПроцента']='0'
        chunk.save(update_fields=['payload'])
        gates=self.run.chunks.get(dataset='eligibility_pol')
        for gate in gates.payload:gate['YearEligible']=0
        gates.save(update_fields=['payload'])
        page=self.page(period=['3','5'])
        display=page.context['presentation'];group=display['product_sections'][0]['groups'][0]
        annual=display['period_cards'][-1];metric=group['premium_periods'][-1]
        self.assertEqual(metric['accrued'],0)
        self.assertEqual(metric['bonus'],0)
        self.assertEqual(metric['potential'],annual['potential_bonus'])
        self.assertGreater(metric['potential'],0)
        self.assertEqual(group['premium_summary']['accrued'],display['total'])
        columns=display['product_sections'][0]['premium_columns']
        self.assertIn('potential',dict(next(c for c in columns if c['code']=='5')['fields']))

    def test_quarter_catchup_is_visible_without_selecting_year_and_never_added_to_total(self):
        self.prepare()
        chunk=self.run.chunks.get(dataset='report_pol')
        for row in chunk.payload:
            if row['КварталМотивации']=='2 Квартал':
                row['СуммаМотивацииUSDУчетПроцента']='0'
                row['СуммаМотивацииRURУчетПроцента']='0'
        chunk.save(update_fields=['payload'])
        for currency,expected,paid in [('USD',D(200),D(100)),('RUB',D(18000),D(9000))]:
            page=self.page(period=['1','2'],currency=currency)
            display=page.context['presentation'];section=display['product_sections'][0]
            self.assertFalse(display['show_catchup'])
            self.assertEqual(display['period_cards'][1]['potential_bonus'],expected)
            self.assertEqual(display['total'],paid)
            self.assertContains(page,'+ к годовой при вып. плана')
            cards_html=page.content.decode().split('id="my-premium-periods"',1)[1].split('id="my-premium-products"',1)[0]
            self.assertEqual(cards_html.count('+ к годовой при вып. плана'),2)  # Period and selected-period total.
            columns={c['code']:dict(c['fields']) for c in section['premium_columns']}
            self.assertIn('potential',columns['2'])
            self.assertNotIn('potential',columns['1'])
            self.assertEqual(section['groups'][0]['premium_periods'][1]['potential'],expected)
            self.assertEqual(section['groups'][0]['premium_summary']['accrued'],paid)

    @skipUnless(os.environ.get('RUN_BROWSER_TESTS')=='1','Browser checks are opt-in')
    def test_browser_columns_align_when_bases_expand_without_details_toggle(self):
        from playwright.sync_api import sync_playwright
        self.prepare();response=self.page()
        html=re.sub(r'<(?:link|script)\b[^>]*(?:href|src)=[^>]*>(?:</script>)?','',response.content.decode())
        root=Path(__file__).parent/'static/admin_motivation'
        css='\n'.join((root/f).read_text() for f in ('reports_next.css','motivation_ux.css','shareholders.css'))
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path='/usr/bin/chromium',headless=True,args=['--no-sandbox'])
            try:
                page=browser.new_page(viewport={'width':1400,'height':1000})
                page.set_content(html);page.add_style_tag(content=css)
                for file in ('reports_next.js','personal_matrix_plan.js'):page.add_script_tag(content=(root/file).read_text())
                matrix=page.locator('[data-premium-schema]');matrix.locator('.nr-matrix-node').evaluate_all('(nodes)=>nodes.forEach(n=>n.open=true)')
                def check():
                    rows=matrix.locator('.nr-matrix-grid').evaluate_all("rows=>rows.map(r=>[...r.children].filter(c=>getComputedStyle(c).display!=='none'&&!c.hidden).map(c=>[c.getBoundingClientRect().x,c.getBoundingClientRect().width]))")
                    for row in rows[1:]:
                        self.assertEqual(len(row),len(rows[0]))
                        for actual,expected in zip(row,rows[0]):
                            self.assertAlmostEqual(actual[0],expected[0],delta=1)
                            self.assertAlmostEqual(actual[1],expected[1],delta=1)
                check()
                matrix.locator('[data-matrix-plan-button="0"]').click();check()
                self.assertEqual(page.locator('[data-matrix-details]').count(),0)
                matrix.locator('[data-matrix-motivation-button="0"]').click();check()
            finally:browser.close()
