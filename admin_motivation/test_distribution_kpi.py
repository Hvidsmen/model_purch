from decimal import Decimal
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase
from .services.distribution_kpi import factor, settings, effective
from . import test_distribution_shared as fixtures
from .services import premium_distribution as service
from .services.distribution_shared import minimum
from unittest.mock import patch
from django.urls import reverse


class DirectorKpiSettingsTests(SimpleTestCase):
    def test_bounded_finite_values_and_comma(self):
        for value in ('-0.01','1.0001','NaN','Infinity','0.12345','bad'):
            with self.subTest(value=value),self.assertRaises(ValidationError):factor(value)
        self.assertEqual(factor('0,75'),Decimal('.75'))
        self.assertEqual(factor('0'),0)
        self.assertEqual(factor('1'),1)

    def test_personal_overrides_kind_and_blank_inherits(self):
        rows=[{'kind':'Продажи','author':'Сотрудник Один'},
              {'kind':'Продажи','author':'Сотрудник Два'}]
        config=settings(rows,'Продажи','0.8',{'сотрудник один':'0','сотрудник два':''})
        self.assertEqual(effective(config,'  СОТРУДНИК   Один '),0)
        self.assertEqual(effective(config,'Сотрудник Два'),Decimal('.8'))
        with self.assertRaises(ValidationError):
            settings(rows,'Политики','1',{'сотрудник один':'0.5'})


class DirectorKpiWorkflowTests(TestCase):
    setUp=fixtures.SharedDistributionTests.setUp
    batch=fixtures.SharedDistributionTests.batch
    changes=fixtures.SharedDistributionTests.changes
    edit=fixtures.SharedDistributionTests.edit
    def confirm_kpi(self,batch,**addition):
        return service.update(self.admin,batch.pk,batch.revision,self.changes(batch),action='confirm_kpi',addition=addition)

    def test_kpi_before_distribution_and_floor_uses_post_kpi_amount(self):
        batch=self.batch(confirm_kpi=False)
        self.assertEqual(batch.source['workflow']['stage'],'kpi')
        with self.assertRaises(ValidationError):self.edit(batch,'Продажи',1)
        batch=self.confirm_kpi(batch,kinds={'Политики':'.5','Директора':'0','Продажи':'.8'},people={'Политики':'.25'})
        policy=next(r for r in batch.rows if r['kind']=='Политики')
        self.assertEqual(policy['original'],'25.00')
        self.assertEqual(policy['before_director_kpi'],'100.00')
        self.assertEqual(minimum(policy),Decimal('22.50'))
        self.assertEqual(next(f for f in batch.funds if f['kind']=='Директора')['amount'],'0.00')
        self.assertEqual(batch.source['funds_by_currency']['RUB'],batch.funds)
        batch=service.update(self.admin,batch.pk,batch.revision,self.changes(batch),action='edit_kpi')
        batch=self.confirm_kpi(batch,kinds={'Политики':'.5'})
        self.assertEqual(next(r for r in batch.rows if r['kind']=='Политики')['original'],'50.00')

    def test_kpi_server_bounds_revision_and_permissions(self):
        from django.core.exceptions import PermissionDenied
        batch=self.batch(confirm_kpi=False)
        for value in ('1.01','-1','NaN'):
            with self.assertRaises(ValidationError):self.confirm_kpi(batch,kinds={'Политики':value})
        with self.assertRaises(ValidationError):self.confirm_kpi(batch,people={'foreign':'0'})
        with self.assertRaises(PermissionDenied):
            service.update(self.finance,batch.pk,batch.revision,self.changes(batch),action='confirm_kpi',addition={})
        self.confirm_kpi(batch)
        with self.assertRaises(ValidationError):self.confirm_kpi(batch)

    def test_personal_kpi_applies_to_both_payments_with_one_field(self):
        self.funds=[dict(kind=k,payment=p,amount=str(amount)) for k in service.KINDS for p,amount in [('annual',100),('catchup',20)]]
        self.rows=[dict(id=k+p,kind=k,payment=p,author=k,original=str(amount),amount=str(amount),comment='') for k in service.KINDS for p,amount in [('annual',100),('catchup',20)]]
        batch=self.batch(period=5,confirm_kpi=False)
        response=self.client.get(reverse('motivation_distribution_detail',args=[batch.pk]))
        self.assertContains(response,'name="kpi_person_Политикиannual"',count=1)
        self.assertNotContains(response,'name="kpi_person_Политикиcatchup"')
        batch=self.confirm_kpi(batch,kinds={'Политики':'.9'},people={'Политикиannual':'.5'})
        policies={r['payment']:r for r in batch.rows if r['kind']=='Политики'}
        self.assertEqual(policies['annual']['original'],'50.00')
        self.assertEqual(policies['catchup']['original'],'10.00')

    def test_kpi_http_stage_and_ceo_bounded_coefficients(self):
        from .services.closing_coefficient import confirm
        batch=self.batch(confirm_kpi=False)
        url=reverse('motivation_distribution_detail',args=[batch.pk])
        response=self.client.get(url)
        self.assertContains(response,'Подтвердить KPI и перейти к распределению')
        self.assertNotContains(response,'data-shared-input')
        response=self.client.post(url,{'revision':batch.revision,'action':'confirm_kpi','kpi_kind_Политики':'0.5','kpi_person_Политики':'0.2'})
        self.assertEqual(response.status_code,302)
        batch.refresh_from_db()
        self.assertEqual(next(r for r in batch.rows if r['kind']=='Политики')['original'],'20.00')
        with self.assertRaises(ValidationError):confirm(self.ceo,self.branch,2025,3,'1.01')
        with self.assertRaises(ValidationError):confirm(self.ceo,self.branch,2025,3,'1',personal_coefficients={'Политики':{'P':'1.01'}})

    def test_ceo_and_director_factors_multiply_and_export_keeps_audit(self):
        from .services.closing_coefficient import confirm,ReportMultipliers
        from copy import deepcopy
        confirm(self.ceo,self.branch,2025,4,'.8')
        raw={'Подразделение':'Closing','АвторСделки':'Policy','Год':2025,'КварталМотивации':'4 Квартал','ТипКоэф':'Политики','СуммаМотивацииUSDУчетПроцента':100}
        amount=ReportMultipliers(mode='period-unified-v1').apply([raw])[0]['СуммаМотивацииUSDУчетПроцента']
        self.assertEqual(amount,80)
        self.funds=[dict(kind='Политики',payment='quarter',amount=str(amount)),dict(kind='Директора',payment='quarter',amount='0')]
        self.rows=[dict(id='policy',kind='Политики',payment='quarter',author='Policy',original=str(amount),amount=str(amount),comment='')]
        with patch.object(service,'read_source',return_value=(deepcopy(self.funds),deepcopy(self.rows))):
            batch=service.create(self.admin,self.run,self.branch,4,'USD')
        batch=self.confirm_kpi(batch,kinds={'Политики':'.5'})
        self.assertEqual(batch.funds[0]['amount'],'40.00')
        policy=next(r for r in batch.rows if r['kind']=='Политики')
        self.assertEqual(minimum(policy),36)
        batch=service.update(self.admin,batch.pk,batch.revision,self.changes(batch),action='go_policies')
        batch=service.update(self.admin,batch.pk,batch.revision,self.changes(batch),action='complete')
        response=self.client.get(reverse('motivation_distribution_detail',args=[batch.pk]),{'export':'xlsx'})
        from io import BytesIO
        from openpyxl import load_workbook
        book=load_workbook(BytesIO(b''.join(response.streaming_content)))
        self.assertEqual(list(book['KPI директора'].values)[1][3:6],(80,'0.5',40))
        book.close()

    def branch_director(self):
        from django.contrib.auth.models import User, Group
        from base.access import BRANCH_DIRECTOR
        from base.models import PortalReportGroup
        actor = User.objects.create_user('branch-kpi')
        group = Group.objects.create(name='KPI branch')
        scope = PortalReportGroup.objects.create(group=group, portal_role=BRANCH_DIRECTOR)
        scope.subdivisions.add(self.branch)
        actor.groups.add(Group.objects.get(name=BRANCH_DIRECTOR), group)
        return actor

    def test_preview_reads_confirmed_kpi_without_changing_distribution(self):
        from base.preview import SESSION_KEY
        batch = self.confirm_kpi(self.batch(confirm_kpi=False), kinds={'Политики': '0.5'})
        actor = self.branch_director()
        session = self.client.session
        session[SESSION_KEY] = {'actor': str(self.admin.pk), 'target': str(actor.pk)}
        session.save()
        url = reverse('motivation_distribution_detail', args=[batch.pk])
        before = (batch.revision, batch.source, batch.rows)
        page = self.client.get(reverse('motivation_distributions'), {'year': 2025, 'period': 4})
        self.assertContains(page, f'href="{url}#director-kpi">Посмотреть KPI директора')
        self.assertNotContains(page, 'Изменить KPI директора')
        detail = self.client.get(url)
        self.assertContains(detail, 'name="kpi_kind_Политики" value="0.5"')
        self.assertContains(detail, 'value="review_kpi"')
        for field in ('value="edit_kpi"', 'value="confirm_kpi"', 'value="apply_kpi"'):
            self.assertNotContains(detail, field)
        denied = self.client.post(url, {'revision': batch.revision, 'action': 'edit_kpi'})
        self.assertEqual(denied.status_code, 403)
        batch.refresh_from_db()
        self.assertEqual((batch.revision, batch.source, batch.rows), before)

    def test_branch_director_revises_admin_kpi_in_open_distribution(self):
        batch = self.confirm_kpi(self.batch(confirm_kpi=False), kinds={'Политики': '0.5'})
        base = batch.source['director_kpi_base']
        actor = self.branch_director()
        self.client.force_login(actor)
        url = reverse('motivation_distribution_detail', args=[batch.pk])
        index = reverse('motivation_distributions')
        page = self.client.get(index, {'year': 2025, 'period': 4})
        self.assertContains(page, 'Изменить KPI директора')
        self.assertContains(self.client.get(url), 'Изменить KPI директора')
        old_rows = batch.rows
        response = self.client.post(url, {'revision': batch.revision, 'action': 'edit_kpi'}, follow=True)
        self.assertContains(response, 'Повторное подтверждение сбросит ручные назначения')
        batch.refresh_from_db()
        self.assertEqual(batch.rows, old_rows)
        self.assertEqual(batch.source['workflow']['stage'], 'kpi')
        response = self.client.post(url, {'revision': batch.revision, 'action': 'confirm_kpi',
                                          'kpi_kind_Политики': '0.8'})
        self.assertEqual(response.status_code, 302)
        batch.refresh_from_db()
        self.assertEqual(batch.source['director_kpi_base'], base)
        self.assertEqual(batch.source['director_kpi']['actor'], actor.pk)
        self.assertEqual(batch.source['workflow']['stage'], 'sales')
        self.assertEqual(next(r for r in batch.rows if r['kind']=='Политики')['original'], '80.00')

    def test_preview_admin_confirmation_is_scoped_signed_and_audited(self):
        from base.preview import SESSION_KEY
        batch = self.batch(confirm_kpi=False)
        actor = self.branch_director()
        session = self.client.session
        session[SESSION_KEY] = {'actor': str(self.admin.pk), 'target': str(actor.pk)}
        session.save()
        url = reverse('motivation_preview_director_kpi')
        detail = reverse('motivation_distribution_detail', args=[batch.pk])
        page = self.client.get(detail)
        self.assertContains(page, 'name="kpi_person_Политики"')
        self.assertContains(page, 'value="review_kpi"')
        data = dict(action='review_kpi', batch=batch.pk, revision=batch.revision,
                    kpi_kind_Политики='0.8', kpi_kind_Директора='1', kpi_kind_Продажи='1',
                    kpi_person_Политики='0.6')
        self.assertEqual(self.client.post(url, dict(data, action='complete')).status_code, 403)
        self.assertEqual(self.client.post(detail, dict(data, action='confirm_kpi')).status_code, 403)
        review = self.client.post(url, data)
        self.assertContains(review, 'Подтвердить KPI от имени администратора')
        token = review.context['review']
        self.assertEqual(self.client.post(url, {'action':'apply_kpi','review':token+'x'}).status_code, 403)
        batch.refresh_from_db()
        self.assertEqual(batch.source['workflow']['stage'], 'kpi')
        self.assertEqual(batch.revision, data['revision'])
        confirm = dict(action='apply_kpi', review=token, kpi_person_Политики='0.1')
        self.assertEqual(self.client.post(url, confirm).status_code, 302)
        batch.refresh_from_db()
        self.assertEqual(batch.source['workflow']['stage'], 'sales')
        self.assertEqual(batch.events.first().actor_id, self.admin.pk)
        self.assertEqual(batch.source['director_kpi']['actor'], self.admin.pk)
        self.assertEqual(next(r for r in batch.rows if r['kind']=='Политики')['original'], '60.00')
        revision = batch.revision
        self.client.post(url, confirm)
        batch.refresh_from_db()
        self.assertEqual(batch.revision, revision)
        review = self.client.post(url, dict(data, revision=revision))
        self.assertContains(review, 'сбросит ручные назначения')
        self.assertEqual(self.client.post(url, dict(action='apply_kpi',review=review.context['review'])).status_code,302)
        batch.refresh_from_db()
        self.assertEqual(batch.revision, revision + 2)
        self.client.force_login(actor)
        self.assertEqual(self.client.post(url, data).status_code, 403)

    def test_admin_can_distribute_after_kpi_in_director_preview(self):
        from base.preview import SESSION_KEY
        from base.models import PortalReportGroup
        batch = self.batch()
        director = self.branch_director()
        session = self.client.session
        session[SESSION_KEY] = {'actor': str(self.admin.pk), 'target': str(director.pk)}
        session.save()
        url = reverse('motivation_preview_allocation')
        detail = reverse('motivation_distribution_detail', args=[batch.pk])
        page = self.client.get(detail)
        self.assertContains(page, 'data-equal-sales="quarter"')
        self.assertContains(page, 'value="go_policies"')
        self.assertContains(page, 'value="complete"')
        self.assertContains(page, f'action="{url}"')
        self.assertContains(page, '<details id="director-kpi" class="pd-fund">')
        self.assertNotContains(page, 'Только просмотр.')
        payload = dict(preview_target=director.pk, batch=batch.pk, revision=batch.revision)
        for action in ('archive', 'reopen', 'return_coefficients', 'edit_kpi', 'confirm_kpi', 'confirm_row'):
            self.assertEqual(self.client.post(url, dict(payload, action=action)).status_code, 403)
        self.assertEqual(self.client.post(url, dict(payload, action='save', preview_target=0)).status_code, 403)
        self.assertEqual(self.client.post(detail, dict(payload, action='save')).status_code, 403)
        sales = [r for r in batch.rows if r['kind'] == 'Продажи']
        amounts = {'amount_'+r['id']: v for r, v in zip(sales, ['33.34', '33.33', '33.33'])}
        for action in ('save', 'go_policies', 'go_directors', 'go_backoffice', 'complete'):
            response = self.client.post(url, dict(payload, action=action, revision=batch.revision, **amounts))
            self.assertEqual(response.status_code, 302)
            batch.refresh_from_db()
            self.assertEqual(batch.events.first().actor_id, self.admin.pk)
            self.assertEqual(batch.events.first().action, action)
            amounts = {}
        self.assertEqual(batch.completed_by_id, self.admin.pk)
        self.assertEqual(batch.state, 'completed')
        self.assertNotContains(self.client.get(detail), 'value="complete"')
        self.assertEqual(self.client.post(url, dict(payload, action='save')).status_code, 403)
        PortalReportGroup.objects.get(group__name='KPI branch').subdivisions.clear()
        self.assertEqual(self.client.post(url, dict(payload, action='delete_draft')).status_code, 403)
        self.client.force_login(director)
        self.assertEqual(self.client.post(url, dict(payload, action='save')).status_code, 403)

    def test_preview_create_and_delete_as_admin_only_for_scoped_branch(self):
        from base.preview import SESSION_KEY
        from .services.closing_coefficient import confirm
        from .models import PremiumDistribution
        director = self.branch_director()
        session = self.client.session
        session[SESSION_KEY] = {'actor': str(self.admin.pk), 'target': str(director.pk)}
        session.save()
        confirm(self.ceo, self.branch, 2025, 4, 1)
        url = reverse('motivation_preview_allocation')
        data = dict(preview_target=director.pk, year=2025, period=4, currency='USD', subdivision=self.branch.pk)
        page = self.client.get(reverse('motivation_distributions'), data)
        self.assertContains(page, 'Открыть KPI и распределение')
        with patch('admin_motivation.services.execution_tracking.latest_for_report',return_value=self.run), \
             patch.object(service,'read_source',return_value=(self.funds,self.rows)):
            self.assertEqual(self.client.post(url, data).status_code, 302)
        batch = PremiumDistribution.objects.get()
        self.assertEqual(batch.created_by_id, self.admin.pk)
        self.assertEqual(batch.source['workflow']['stage'], 'kpi')
        data = dict(preview_target=director.pk, batch=batch.pk, revision=batch.revision, action='delete_draft', reason='Тест')
        self.assertEqual(self.client.post(url, data).status_code, 302)
        batch.refresh_from_db()
        self.assertEqual(batch.state, 'deleted')
        self.assertEqual(batch.events.first().actor_id, self.admin.pk)
