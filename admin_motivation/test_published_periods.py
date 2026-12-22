from unittest.mock import patch
from django.test import TestCase
from django.http import QueryDict
from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from . import test_shareholder_original_rules as originals, test_shareholder_role_access as roles
from .services import published_periods as periods, report_metrics, shareholder_reports as reports
from .services.report_read_models import rebuild
from .models import ShareholderPeriodRead


class PeriodTests(TestCase):
    setUp = originals.OriginalSnapshotTests.setUp

    def prepare(self):
        with patch.object(periods,'supported',return_value=True):
            rebuild(self.run)
        self.run.refresh_from_db()

    def test_non_money_exception_keeps_sql_period_summary_and_exact_input(self):
        from decimal import Decimal
        from .models import ShareholderPremiumRead
        chunk = self.run.chunks.get(dataset='report_pol')
        value = '0.0000000000000000007'
        chunk.payload[0]['СуммаПланUSDКвартал'] = value
        chunk.save()
        self.prepare()
        self.assertEqual(ShareholderPremiumRead.objects.filter(metrics_ready__isnull=True).count(), 1)
        self.assertTrue(periods.ready(self.run, 'pol'))
        rows = periods.read(self.run,'pol',QueryDict())
        first = next(row for row in rows if row['КварталМотивации']=='1 Квартал')
        self.assertEqual(first['_personal_inputs']['СуммаПланUSDКвартал'], Decimal(value))
        self.assertEqual(first['СуммаМотивацииUSDУчетПроцента'], 100)
        self.assertEqual(first['СуммаМотивацииRURУчетПроцента'], 9000)

    def test_exception_in_same_group_as_ready_row_and_mismatch(self):
        from .models import ShareholderPremiumRead
        chunk = self.run.chunks.get(dataset='report_pol')
        chunk.payload.append(dict(chunk.payload[0], Марка='B', СуммаПланUSD='1e-21'))
        chunk.save()
        self.prepare()
        self.assertEqual(ShareholderPeriodRead.objects.get(period='1').paid_rub, 18000)
        rows = ShareholderPremiumRead.objects.filter(dataset='report_pol')
        expected = periods.totals(rows.values_list('payload',flat=True))
        bad = rows.get(metrics_ready__isnull=True)
        bad.payload['СуммаМотивацииRURУчетПроцента'] = '8999.9999999999999999999'
        bad.save(update_fields=['payload'])
        with self.assertRaisesMessage(ValidationError, 'Сверка'):
            periods.sql_totals(self.run, 'pol', expected)

    def test_exact_money_too_precise_for_period_uses_verified_product_rows(self):
        from decimal import Decimal
        from .models import ShareholderPremiumRead
        chunk = self.run.chunks.get(dataset='report_pol')
        value = '100.0000000000000000001'
        for name in ('СуммаМотивацииUSD','СуммаМотивацииUSDУчетПроцента'):
            chunk.payload[0][name] = value
        chunk.save()
        self.prepare()
        self.assertFalse(periods.ready(self.run,'pol'))
        self.assertEqual(self.run.metadata['period_product_fallback'], ['pol'])
        self.assertFalse(ShareholderPeriodRead.objects.filter(dataset='period_pol').exists())
        self.assertEqual(ShareholderPremiumRead.objects.get(period='1').payload['СуммаМотивацииUSD'],value)
        for currency, amount in [('USD', Decimal(value)), ('RUB', 9000)]:
            query = QueryDict('type=Политики&period=1&currency='+currency)
            with patch.object(report_metrics,'active',return_value=True), patch.object(
                    originals.original,'attach',side_effect=AssertionError('live annual')):
                for detailed in (True, False):
                    report = reports.data_for(self.run, query, detailed=detailed)
                    self.assertEqual(report['total'], amount)

        with patch.object(report_metrics,'active',return_value=True), patch.object(
                originals.original,'attach',side_effect=AssertionError('live annual')):
            for currency, expected in [('USD',550), ('RUB',49500)]:
                query = QueryDict('type=Политики&period=5&brand=A&currency='+currency)
                result = reports.data_for(self.run, query, detailed=False)
                self.assertEqual(result['total'], expected)

    def test_exact_sum_preserves_low_digits_and_rejects_invalid_money(self):
        from decimal import Decimal
        row = originals.row('1',1,1)
        amount = '12345678901234567890.123456789012345678'
        row['СуммаМотивацииUSD'] = amount
        self.assertEqual(periods.totals([row])[periods.key(row)]['possible_usd'], Decimal(amount))
        for invalid in ('NaN', 'Infinity', 'invalid'):
            with self.assertRaises(ValidationError):
                periods.totals([dict(row, СуммаМотивацииUSD=invalid)])

    def test_worker_stages_product_rows_before_publication(self):
        from unittest.mock import Mock
        from .services import shareholder_runner as runner
        from .models import ShareholderPremiumRead
        source = list(self.run.chunks.values_list('dataset','payload'))
        self.run.chunks.all().delete()
        self.run.state = 'running'
        self.run.save()
        self.run._read_counts = {}
        self.run._defer_premium = True
        for dataset, rows in source:
            cursor = Mock()
            cursor.description = [(key,) for key in rows[0]]
            cursor.fetchmany.side_effect = [[tuple(r.values()) for r in rows],[]]
            runner.save_query(self.run,cursor,'combined',dataset,'SELECT fixture')
        self.assertFalse(ShareholderPremiumRead.objects.exists())
        state = periods.publish(self.run,self.run.metadata)
        self.assertEqual(state['verified_read_counts']['report_pol'],5)
        self.assertEqual(state['period_facts_counts']['pol'],5)
        self.assertEqual(ShareholderPeriodRead.objects.get(period='5').bonus_usd,300)
        self.assertFalse(periods.ready(self.run))
        self.assertFalse(self.run.chunks.get(dataset='report_pol').payload[0].get('_shareholder_original_rules'))

    def test_summary_personal_product_and_details(self):
        for dataset in ('report_pol','eligibility_pol','annual_pol'):
            chunk = self.run.chunks.get(dataset=dataset)
            chunk.payload += [dict(r,Марка='B') for r in chunk.payload]
            chunk.save()
        rebuild(self.run)
        self.run.refresh_from_db()
        def render():
            results = []
            for sku in ('','&brand=A'):
                for currency in ('RUB','USD'):
                    for window in ('3','5','1&period=3&period=5'):
                        q = QueryDict('type=Политики&period='+window+'&currency='+currency+sku)
                        data = reports.data_for(self.run,q,detailed=False)
                        results.append({k:data[k] for k in ('rows','total','plan_fact','coefficient_plan_fact')})
                for options in (dict(personal=True,include_lifetime_total=True),dict(defer_detail=True)):
                    data = reports.data_for(self.run,q,**options)
                    results.append((data['rows'],data['total'],data['lifetime_total'],data['lifetime_breakdown']))
            return results
        with patch.object(report_metrics,'active',return_value=True):
            expected = render()
            self.prepare()
            self.assertEqual(ShareholderPeriodRead.objects.count(),5)
            with patch.object(originals.original,'attach',side_effect=AssertionError('live annual')):
                self.assertEqual(render(),expected)
            with CaptureQueriesContext(connection) as sql:
                reports.data_for(self.run,QueryDict('type=Политики&period=5'),detailed=False)
            self.assertTrue(any('shareholderperiodread' in q['sql'] for q in sql))
            self.assertFalse(any('shareholderpremiumread' in q['sql'] for q in sql))

    def test_validation_failure_keeps_previous_publication(self):
        self.prepare()
        ids = list(ShareholderPeriodRead.objects.values_list('pk',flat=True))
        with patch.object(periods,'check',side_effect=ValidationError('mismatch')):
            with self.assertRaises(ValidationError):
                self.prepare()
        self.assertEqual(list(ShareholderPeriodRead.objects.values_list('pk',flat=True)),ids)

    def branch(self):
        from .models import Chanel,Subdivision
        return Subdivision.all_objects.create(subdivision_key='Д-Москва',subdivision_name='Д-Москва',
              subdivision_global='Москва',chanel=Chanel.objects.create(chanel_name='Period test'))

    def test_only_affected_amounts_change_and_product_and_period_agree(self):
        from .models import PeriodMotivationCoefficient
        from decimal import Decimal
        self.run.metadata['manager_correction_mode']='period-unified-v1'
        self.run.save()
        self.prepare()
        target = ShareholderPeriodRead.objects.get(period='1')
        other = ShareholderPeriodRead.objects.get(period='2')
        coefficient = PeriodMotivationCoefficient.objects.create(subdivision=self.branch(),period=1,year=2026,
                                                               coefficient=Decimal('0.8'))
        target.refresh_from_db()
        self.assertEqual(target.adjusted_paid_usd,80)
        self.assertEqual(target.paid_usd,100)
        coefficient.personal_coefficients={'Политики':{'Иванов':'0.6'}}
        coefficient.save()
        target.refresh_from_db()
        self.assertEqual(target.adjusted_paid_usd,60)
        self.assertEqual(ShareholderPeriodRead.objects.get(pk=other.pk).adjusted_paid_usd,other.adjusted_paid_usd)
        for filters in ('','&brand=A'):
            q=QueryDict('type=Политики&period=1&currency=USD'+filters)
            self.assertEqual(reports.data_for(self.run,q,detailed=False)['total'],60)
        coefficient.delete()
        self.assertEqual(reports.data_for(self.run,QueryDict('type=Политики&period=1'),detailed=False)['total'],100)

    def test_closed_distribution_revision_replaces_only_its_payments(self):
        from .models import PremiumDistribution
        batch=PremiumDistribution.objects.create(subdivision=self.branch(),year=2026,period=1,currency='USD',
            shareholder_calculation=self.run,state='completed',funds=[{'kind':'Политики'}],
            rows=[dict(kind='Политики',author='Иванов',payment='quarter',amount='70')])
        self.assertEqual(batch.prepared_payments.get().payment,70)
        batch.revision+=1
        batch.rows[0]['amount']='90'
        batch.save()
        self.assertEqual(batch.prepared_payments.get().payment,90)
        q=QueryDict('type=Политики&period=1')
        self.assertEqual(reports.data_for(self.run,q,detailed=False)['rows'][0]['distributed_total'],90)
        batch.state='archived'
        batch.save()
        self.assertFalse(batch.prepared_payments.exists())
        self.assertIsNone(reports.data_for(self.run,q,detailed=False)['rows'][0]['distributed_total'])

    def test_rates_count_quarters_once_and_details_load_only_requested_period(self):
        from .services.today_average_rates import tables
        from decimal import Decimal
        chunk=self.run.chunks.get(dataset='report_pol')
        for row in chunk.payload:
            row.update(K0Weight='100',K0WeightedSum='1' if row['КварталМотивации']!='Год' else '60')
        chunk.save()
        self.prepare()
        q=QueryDict('type=Политики&period=3')
        data=reports.data_for(self.run,q,personal=True,include_lifetime_total=True)
        self.assertEqual(tables(data)[0]['rows'][0]['rate'],Decimal('0.01'))
        self.assertEqual(data['lifetime_total'],1250)
        self.assertEqual({r['КварталМотивации'] for r in data['sections'][0]['data']['_source_rows']},{'3 Квартал'})

    def test_family_pay_includes_annual_catchup_once_for_all_periods(self):
        from .services.today_average_rates import tables
        self.prepare()
        for active in (False, True):
            with self.subTest(sql=active), patch.object(report_metrics, 'active', return_value=active):
                data = reports.data_for(self.run, QueryDict('type=Политики&period=3'),
                                        personal=True, include_lifetime_total=True, include_family_pay=True)
                from .services.shareholder_today import family_bonuses
                self.assertEqual(family_bonuses(data)[('Политики','Д-Москва','2026','3','RAC')],
                                 data['rows'][0]['potential_bonus'])
                cards = tables(data)[0]['rows']
                self.assertEqual([c['premium'] for c in cards], [1250, 1250, 0, 0, 0])

    def test_diagnostics_and_export(self):
        from django.urls import reverse
        self.prepare()
        url=reverse('motivation_report_check',args=[self.run.pk])
        inventory=self.client.post(url,{'step':'inventory'}).json()
        self.assertEqual(inventory['tables']['Period']['rows'],5)
        step=self.client.post(url,{'step':'team'}).json()
        self.assertIn('Period',step['used'])
        self.assertNotIn('Premium',step['used'])
        for report in ('team','registry','detail','executive','mine','today'):
            response=self.client.get(reverse('motivation_shareholder_report',args=[self.run.pk,report]),
                {'author':'Иванов','subdivision':'Д-Москва','type':'Политики','period':'5','export':'xlsx'})
            self.assertEqual(response.status_code,200,report)
            response.close()




class PreparedAccessTests(TestCase):
    setUp=roles.ShareholderRoleAccessTests.setUp
    login_role=roles.ShareholderRoleAccessTests.login_role
    url=roles.ShareholderRoleAccessTests.url

    def test_scoped_reads_do_not_expose_other_people_or_branches(self):
        from .models import ShareholderSnapshot
        from base.access import POLITICIAN
        self.run.configuration['rule']=originals.original.RULE
        self.run.save()
        for tag in reports.KINDS.values():
            chunk=self.run.chunks.get(dataset='report_'+tag)
            ShareholderSnapshot.objects.create(calculation=self.run,mode='combined',dataset='eligibility_'+tag,
                sequence=0,payload=[originals.gate(row,True) for row in chunk.payload if row['КварталМотивации']=='Год'])
        with patch.object(periods,'supported',return_value=True):
            rebuild(self.run)
        self.login_role(POLITICIAN)
        response=self.client.get(self.url('mine'),{'period':'1'})
        self.assertEqual(response.status_code,200)
        self.assertEqual({(r['subdivision'],r['author'],r['kind']) for r in response.context['ledger']['rows']},
                         {('A',roles.OWN,'Политики')})
        self.assertNotContains(response,roles.OTHER)
        self.assertEqual(self.client.get(self.url('mine'),{'author':roles.OTHER}).status_code,403)
