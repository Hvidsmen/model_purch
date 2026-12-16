from copy import deepcopy
from decimal import Decimal
from unittest.mock import patch
from django.test import TestCase
from django.urls import reverse
from django.core.exceptions import ValidationError,PermissionDenied
from . import test_distribution_stages as fixture
from .models import DirectorEmployee,Subdivision,Chanel
from .services import premium_distribution as service
from .services.closing_coefficient import confirm
from .services.distribution_shared import pools,minimum,upgrade,POLICY


class SharedDistributionTests(TestCase):
    def setUp(self):
        fixture.ClosingWorkflowTests.setUp(self)
        self.director=DirectorEmployee.objects.create(full_name='Branch director')
        self.director.subdivisions.add(self.branch)
        self.funds=[dict(kind=kind,payment='quarter',amount='100.00') for kind in service.KINDS]
        self.rows=[dict(id=kind,kind=kind,payment='quarter',author=('Policy' if kind=='Политики' else 'Branch director' if kind=='Директора' else 'Sales'),original='100.00',amount='100.00',comment='') for kind in service.KINDS]

    def batch(self,period=4,confirm_kpi=True):
        confirm(self.ceo,self.branch,2025,period,1)
        with patch.object(service,'read_source',return_value=(deepcopy(self.funds),deepcopy(self.rows))):
            batch=service.create(self.admin,self.run,self.branch,period,'USD')
        if confirm_kpi:
            batch=service.update(self.admin,batch.pk,batch.revision,self.changes(batch),action='confirm_kpi',addition={})
        return batch

    def changes(self,batch):
        return {r['id']:dict(amount=r['amount'],comment=r['comment']) for r in batch.rows}

    def edit(self,batch,kind,amount,action='save',payment='quarter'):
        changes=self.changes(batch)
        row=next(r for r in batch.rows if r['kind']==kind and r['payment']==payment)
        changes[row['id']]['amount']=str(amount)
        return service.update(self.admin,batch.pk,batch.revision,changes,action=action)

    def balance(self,batch,payment='quarter'):
        return next(p for p in pools(batch.funds,batch.rows) if p['payment']==payment)['remaining']

    def fill_sales(self,batch):
        return self.edit(batch,'Продажи',100,action='go_policies')

    def test_cross_kind_balance_and_completion_from_any_tab(self):
        batch=self.batch();self.assertEqual(batch.source['workflow']['rebalance_policy'],POLICY)
        self.assertEqual({r['kind'] for r in batch.rows},set(service.KINDS))
        batch=self.fill_sales(batch);self.assertEqual(self.balance(batch),0)
        batch=self.edit(batch,'Политики',90,action='go_directors');self.assertEqual(self.balance(batch),10)
        batch=self.edit(batch,'Директора',105,action='go_sales');self.assertEqual(self.balance(batch),5)
        batch=self.edit(batch,'Продажи',105,action='complete')
        self.assertEqual(batch.state,'completed');self.assertEqual(self.balance(batch),0)
        self.assertTrue(all(f['amount']=='100.00' for f in batch.funds))
        self.assertEqual(sum(Decimal(r['amount']) for r in batch.rows),300)
        response=self.client.get(reverse('motivation_distribution_detail',args=[batch.pk])+'?export=xlsx')
        from openpyxl import load_workbook
        from io import BytesIO
        book=load_workbook(BytesIO(b''.join(response.streaming_content)))
        self.assertIn('Общий остаток',book.sheetnames);book.close()

    def test_personal_floor_cannot_reset_by_saving_or_tab_switch(self):
        batch=self.fill_sales(self.batch())
        batch=self.edit(batch,'Политики',90)
        with self.assertRaises(ValidationError):self.edit(batch,'Политики','89.99')
        batch.refresh_from_db();self.assertEqual(next(r for r in batch.rows if r['kind']=='Политики')['original'],'100.00')
        batch=self.edit(batch,'Политики',90,action='go_directors')
        batch=self.edit(batch,'Директора','0')
        self.assertEqual(minimum(next(r for r in batch.rows if r['kind']=='Директора')),Decimal(0))
        with self.assertRaises(ValidationError):self.edit(batch,'Директора','-0.01')
        self.assertEqual(minimum(dict(kind='Политики',author='P',original='.01')),Decimal('.01'))

    def test_payment_pools_are_independent_and_no_overspending(self):
        self.funds=[dict(kind=k,payment=p,amount=str(amount)) for k in service.KINDS for p,amount in [('annual',100),('catchup',20)]]
        self.rows=[dict(id=k+p,kind=k,payment=p,author=k,original=str(amount),amount=str(amount),comment='') for k in service.KINDS for p,amount in [('annual',100),('catchup',20)]]
        batch=self.batch(period=5)
        batch=self.edit(batch,'Продажи',100,payment='annual')
        batch=self.edit(batch,'Продажи',20,payment='catchup',action='go_policies')
        batch=self.edit(batch,'Политики',90,payment='annual',action='go_sales')
        with self.assertRaises(ValidationError):self.edit(batch,'Продажи',21,payment='catchup')
        with self.assertRaises(ValidationError):service.update(self.admin,batch.pk,batch.revision,self.changes(batch),action='complete')
        self.assertEqual(self.balance(batch,'annual'),10);self.assertEqual(self.balance(batch,'catchup'),0)

    def test_tampering_other_tab_and_original_fields_is_ignored(self):
        batch=self.batch();changes=self.changes(batch)
        changes['Политики'].update(amount='0',original='0',minimum='0')
        batch=service.update(self.admin,batch.pk,batch.revision,changes)
        self.assertEqual(next(r for r in batch.rows if r['kind']=='Политики')['amount'],'100.00')
        with self.assertRaises(ValidationError):service.update(self.admin,batch.pk,batch.revision-1,self.changes(batch))
        with self.assertRaises(PermissionDenied):service.update(self.finance,batch.pk,batch.revision,self.changes(batch))

    def test_director_addition_scoped_to_branch_and_reports_include_allocation(self):
        batch=self.fill_sales(self.batch());batch=self.edit(batch,'Политики',90,action='go_directors')
        other=DirectorEmployee.objects.create(full_name='Another director');other.subdivisions.add(self.branch)
        foreign=DirectorEmployee.objects.create(full_name='Foreign director')
        addition=dict(kind='Директора',director=foreign.pk,payment='quarter')
        with self.assertRaises(ValidationError):service.update(self.admin,batch.pk,batch.revision,self.changes(batch),addition=addition)
        addition['director']=other.pk
        batch=service.update(self.admin,batch.pk,batch.revision,self.changes(batch),addition=addition)
        added=next(r for r in batch.rows if r.get('director_id')==other.pk)
        changes=self.changes(batch);changes[added['id']]['amount']='10'
        batch=service.update(self.admin,batch.pk,batch.revision,changes,action='complete')
        from .services.distribution_reporting import apply
        report=[];apply(report,self.run,'Директора',{'Currency':'USD','Subdivision':['Closing']},['4'])
        self.assertEqual(sum(r['distributed_total'] for r in report),110)

    def test_office_uses_only_free_balance_and_is_in_final_excel(self):
        from .models import BackOfficeEmployee
        from io import BytesIO
        from openpyxl import load_workbook
        person = BackOfficeEmployee.objects.create(subdivision=self.branch, full_name='Office One')
        batch = self.edit(self.batch(), 'Продажи', 80, action='go_backoffice')
        url = reverse('motivation_distribution_detail', args=[batch.pk])
        page = self.client.get(url)
        self.assertContains(page, 'Office One')
        self.assertContains(page, 'go_backoffice')
        payload = dict(action='add_person', revision=batch.revision, new_employee=person.pk,
                       new_payment='quarter', new_kind='Бэк-офис')
        self.assertRedirects(self.client.post(url, payload), url)
        batch.refresh_from_db()
        self.assertEqual(self.balance(batch), 20)
        self.assertEqual(batch.rows[-1]['backoffice_id'], person.pk)
        self.assertEqual(len(batch.funds), 3)
        with self.assertRaises(ValidationError):
            self.edit(batch, 'Бэк-офис', '20.01')
        batch = self.edit(batch, 'Бэк-офис', 20, action='complete')
        self.assertEqual(self.balance(batch), 0)
        self.assertContains(self.client.get(url), 'data-office-allocated')
        response = self.client.get(url, {'export':'xlsx'})
        book = load_workbook(BytesIO(b''.join(response.streaming_content)))
        lines = list(book.active.values)
        self.assertIn(('Office One', 0, 20), [row[5:8] for row in lines if row[3]=='Бэк-офис'])
        self.assertEqual(lines[-1][7], 300)
        self.assertEqual(sum(r[3] for r in list(book['Фонды'].values)[1:]), 300)
        self.assertEqual(list(book['Общий остаток'].values)[1][3], 0)
        book.close()
        with self.assertRaises(ValidationError):
            self.edit(batch, 'Бэк-офис', 0)

    def test_office_annual_balance_cannot_pay_catchup(self):
        from .models import BackOfficeEmployee
        self.funds = [dict(kind=k, payment=p, amount='100') for k in service.KINDS for p in ('annual','catchup')]
        self.rows = [dict(**f, id=f['kind']+f['payment'], author=f['kind'], original='100', comment='') for f in self.funds]
        person = BackOfficeEmployee.objects.create(subdivision=self.branch, full_name='Office Two')
        batch = self.edit(self.batch(period=5), 'Продажи', 100, payment='catchup')
        batch = self.edit(batch, 'Продажи', 90, action='go_backoffice', payment='annual')
        for payment in ('annual', 'catchup'):
            batch = service.update(self.admin, batch.pk, batch.revision, self.changes(batch),
                                   addition=dict(employee=person.pk, kind='Бэк-офис', payment=payment))
        with self.assertRaises(ValidationError):
            self.edit(batch, 'Бэк-офис', 10, payment='catchup')
        batch = self.edit(batch, 'Бэк-офис', 10, payment='annual', action='complete')
        self.assertEqual(batch.state, 'completed')

    def test_office_recipient_scope_and_duplicates(self):
        from .models import BackOfficeEmployee
        batch = self.edit(self.batch(), 'Продажи', 50, action='go_backoffice')
        def add(person):
            return service.update(self.admin, batch.pk, batch.revision, self.changes(batch),
                                  addition=dict(employee=person.pk, kind='Бэк-офис', payment='quarter'))
        for data in [dict(subdivision=None), dict(subdivision=self.branch, started_on='2026-01-01')]:
            with self.assertRaises(ValidationError):
                add(BackOfficeEmployee.objects.create(full_name='Unavailable', **data))
        person = BackOfficeEmployee.objects.create(subdivision=self.branch, full_name='Available')
        batch = add(person)
        with self.assertRaises(ValidationError):
            add(person)

    def test_ui_shows_four_tabs_pool_and_minimum_without_discarding_changes(self):
        batch=self.fill_sales(self.batch())
        response=self.client.get(reverse('motivation_distribution_detail',args=[batch.pk]))
        self.assertContains(response,'go_directors');self.assertContains(response,'data-pool-payment="quarter"')
        self.assertContains(response,'data-minimum="90.00"')
        self.assertContains(response,'Общий фонд подразделения')

    def test_legacy_upgrade_is_explicit_and_keeps_frozen_originals(self):
        batch=self.batch();batch.source['workflow'].pop('rebalance_policy')
        batch.funds=[f for f in batch.funds if f['kind']!='Директора'];batch.rows=[r for r in batch.rows if r['kind']!='Директора'];batch.save()
        with patch.object(service,'read_source',return_value=(deepcopy(self.funds),deepcopy(self.rows))):
            batch=upgrade(self.admin,batch.pk,batch.revision)
        self.assertEqual(batch.source['workflow']['rebalance_policy'],POLICY)
        self.assertEqual(next(r for r in batch.rows if r['kind']=='Политики')['original'],'100.00')
        self.assertEqual(next(r for r in batch.rows if r['kind']=='Директора')['amount'],'100.00')

    def test_http_tab_switch_preserves_policy_reduction_and_director_access(self):
        batch=self.fill_sales(self.batch())
        url=reverse('motivation_distribution_detail',args=[batch.pk])
        policy=next(r for r in batch.rows if r['kind']=='Политики')
        response=self.client.post(url,{'revision':batch.revision,'action':'go_sales','amount_'+policy['id']:'90','comment_'+policy['id']:'10 to sales'})
        self.assertEqual(response.status_code,302)
        batch.refresh_from_db();self.assertEqual(batch.source['workflow']['stage'],'sales')
        self.assertEqual(self.balance(batch),10)
        response=self.client.get(url)
        self.assertContains(response,'data-fixed-allocated="190.00"')
        from django.contrib.auth.models import User,Group
        from base.access import BRANCH_DIRECTOR
        from base.models import PortalReportGroup
        actor=User.objects.create_user('shared-branch');actor.groups.add(Group.objects.get(name=BRANCH_DIRECTOR))
        scope=Group.objects.create(name='Shared branch scope')
        entry=PortalReportGroup.objects.create(group=scope,portal_role=BRANCH_DIRECTOR);entry.subdivisions.add(self.branch);actor.groups.add(scope)
        from .models import TypeCoeff
        TypeCoeff.objects.get_or_create(type_coeff_name='Политики')
        self.client.force_login(actor)
        self.assertEqual(self.client.get(url).status_code,200)
        other=Subdivision.objects.create(subdivision_key='Elsewhere',subdivision_name='Elsewhere',subdivision_global='Elsewhere',chanel=self.branch.chanel)
        from .models import PremiumDistribution
        outside=PremiumDistribution.objects.create(subdivision=other,execution=self.run,year=2025,period=4,currency='USD')
        self.assertEqual(self.client.get(reverse('motivation_distribution_detail',args=[outside.pk])).status_code,403)

    def test_invalid_amount_rerenders_with_errors_and_no_write(self):
        batch=self.fill_sales(self.batch());policy=next(r for r in batch.rows if r['kind']=='Политики')
        response=self.client.post(reverse('motivation_distribution_detail',args=[batch.pk]),{'revision':batch.revision,'action':'save','amount_'+policy['id']:'bad'})
        self.assertEqual(response.status_code,200)
        self.assertContains(response,'точностью до двух знаков')
        batch.refresh_from_db();self.assertEqual(next(r for r in batch.rows if r['kind']=='Политики')['amount'],'100.00')

    def test_negative_source_adjustments_are_preserved_and_cannot_be_changed(self):
        self.funds[0]['amount']='-10.00'
        self.rows[0].update(author='alice',original='-10.00',amount='-10.00')
        batch=self.batch()
        negative=next(r for r in batch.rows if Decimal(r['original'])<0)
        self.assertEqual(Decimal(negative['amount']),-10)
        self.assertEqual(self.balance(batch),0)
        changes=self.changes(batch);changes[negative['id']]['amount']='0'
        with self.assertRaises(ValidationError):service.update(self.admin,batch.pk,batch.revision,changes)

    def test_detail_displays_each_kind_fund_and_cross_kind_remaining(self):
        batch=self.fill_sales(self.batch())
        batch=self.edit(batch,'Политики',90,action='go_directors')
        batch=self.edit(batch,'Директора',105,action='go_sales')
        self.client.force_login(self.admin)
        response=self.client.get(reverse('motivation_distribution_detail',args=[batch.pk]))
        self.assertEqual(response.status_code,200)
        by_kind={f['kind']:f for f in response.context['kind_funds']}
        self.assertEqual(by_kind['Политики']['remaining'],Decimal(10))
        self.assertEqual(by_kind['Директора']['remaining'],Decimal(-5))
        self.assertEqual(sum(f['remaining'] for f in by_kind.values()),self.balance(batch))
        self.assertContains(response,'data-equal-sales="quarter"',count=1)
        self.assertContains(response,'data-kind-fund',count=3)
        self.assertContains(response,'Остаток своего фонда',count=3)

    def test_policy_floor_checked_per_person_and_payment_on_server(self):
        from .services.distribution_shared import validate
        rows=deepcopy(self.rows)
        policy=next(r for r in rows if r['kind']=='Политики')
        policy.update(original='60',amount='53.99')
        rows.append({**policy,'id':'policy-second','original':'40','amount':'36'})
        with self.assertRaisesMessage(ValidationError,'10%'):
            validate(self.funds,rows)
        policy['amount']='54'
        validate(self.funds,rows)
        self.assertEqual(minimum(dict(kind='Политики',author='P',original='1.01')),Decimal('.91'))

    def test_director_zero_can_be_fully_redistributed_and_completed(self):
        batch=self.fill_sales(self.batch())
        batch=self.edit(batch,'Политики',90,action='go_directors')
        batch=self.edit(batch,'Директора',0,action='go_sales')
        self.assertEqual(self.balance(batch),110)
        batch=self.edit(batch,'Продажи',210,action='complete')
        self.assertEqual(batch.state,'completed')
        self.assertEqual(self.balance(batch),0)
        with self.assertRaises(ValidationError):self.edit(batch,'Продажи',200)

    def test_http_rejects_policy_below_ninety_percent_without_saving(self):
        batch=self.fill_sales(self.batch())
        policy=next(r for r in batch.rows if r['kind']=='Политики')
        response=self.client.post(reverse('motivation_distribution_detail',args=[batch.pk]),
            {'revision':batch.revision,'action':'save','amount_'+policy['id']:'89.99'})
        self.assertEqual(response.status_code,200)
        self.assertContains(response,'уменьшение не более 10%')
        batch.refresh_from_db()
        self.assertEqual(next(r for r in batch.rows if r['kind']=='Политики')['amount'],'100.00')

    def test_browser_funds_stay_visible_and_update_while_scrolling(self):
        import os
        from pathlib import Path
        if os.environ.get('RUN_BROWSER_TESTS') != '1':
            self.skipTest('Browser checks are opt-in')
        from playwright.sync_api import sync_playwright
        batch = self.batch()
        self.client.force_login(self.admin)
        html = self.client.get(reverse('motivation_distribution_detail', args=[batch.pk])).content.decode()
        root = Path(__file__).parent
        assets = root / 'static/admin_motivation'
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None)
            page = browser.new_page()
            page.route('**/*', lambda route: route.abort())
            page.set_content(html)
            for css in (root/'static/css/main.css', root.parent/'base/static/base/portal.css', assets/'distribution_funds.css'):
                page.add_style_tag(path=str(css))
            page.add_script_tag(path=str(assets/'distribution_shared.js'))
            page.add_script_tag(path=str(assets/'distribution_employee_filter.js'))
            page.locator('.pd-distribution').evaluate("el=>el.style.paddingBottom='2000px'")
            panel = page.locator('.pd-summary')
            self.assertEqual(panel.locator('article').count(), 4)
            for width, height in [(1440,900), (390,700)]:
                page.set_viewport_size(dict(width=width, height=height))
                page.evaluate("window.scrollTo(0,0)")
                y = panel.bounding_box()['y']
                page.evaluate('y=>window.scrollTo(0,y+500)', y)
                box = panel.bounding_box()
                self.assertAlmostEqual(box['y'], 0, delta=1)
                self.assertLessEqual(box['height'], height * .36 + 1)
                self.assertLessEqual(box['x'] + box['width'], width)
                if width == 1440:
                    self.assertTrue(panel.evaluate('el=>el.scrollWidth===el.clientWidth'))
            field = page.locator('[data-shared-input]').first
            field.evaluate("el=>el.scrollIntoView({block:'start'})")
            self.assertGreater(field.bounding_box()['y'], panel.bounding_box()['height'])
            field.fill('12.34')
            self.assertEqual(panel.locator('[data-remaining]').inner_text(), '87,66')
            self.assertEqual(panel.locator('[data-fund-kind="Продажи"] [data-kind-remaining]').inner_text(), '87,66')
            grid = page.locator('.pd-employees .pd-grid')
            grid.evaluate('''el => {
                const body = el.querySelector('tbody');
                for (let i=0; i<20; i++) body.append(body.rows[0].cloneNode(true));
            }''')
            for width, height in [(1440, 900), (390, 700)]:
                page.set_viewport_size(dict(width=width, height=height))
                grid.evaluate('el=>window.scrollBy(0,el.getBoundingClientRect().top+300)')
                grid.evaluate('el=>el.scrollLeft=180')
                page.evaluate('() => new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))')
                self.assertTrue(grid.evaluate('el=>el.scrollHeight<=el.clientHeight+1'))
                bar = page.locator('[data-employee-filter]').bounding_box()
                self.assertAlmostEqual(bar['y'], panel.bounding_box()['height'], delta=1)
                header = grid.locator('thead').bounding_box()
                self.assertAlmostEqual(header['y'], bar['y']+bar['height'], delta=1)
                self.assertLess(header['y']+header['height'], height * .6)
                self.assertTrue(grid.evaluate('''el => [...el.querySelectorAll('th')].every((th,i) =>
                    Math.abs(th.getBoundingClientRect().left -
                        el.querySelector('tbody tr').cells[i].getBoundingClientRect().left) < 1)'''))
            browser.close()
