from copy import deepcopy
from unittest.mock import patch, Mock
from django.core.cache import cache
from django.http import QueryDict
from django.test import TestCase
from .models import ShareholderCalculation,ShareholderSnapshot
from .services import shareholder_reports as reports,shareholder_original_rules as original,shareholder_runner as runner
from . import test_shareholder_original_rules as fixtures


class ShareholderReportSpeedTests(TestCase):
    url=fixtures.OriginalSnapshotTests.url

    def setUp(self):
        fixtures.OriginalSnapshotTests.setUp(self)

    def test_filter_options_survive_a_new_process_without_reading_snapshot_payloads(self):
        expected=reports.options(self.run)
        cache.clear()
        fresh=ShareholderCalculation.objects.get(pk=self.run.pk)
        with patch.object(reports,'records',side_effect=AssertionError('No snapshot scan')),self.assertNumQueries(0):
            self.assertEqual(reports.options(fresh),expected)
        self.assertEqual(fresh.metadata.get('rule'),self.run.metadata.get('rule'))

    def test_mine_without_selected_author_only_uses_persisted_filter_dictionary(self):
        reports.options(self.run)
        cache.clear()
        with patch.object(reports,'records',side_effect=AssertionError('No snapshot scan')),patch.object(reports,'data_for') as data:
            response=self.client.get(self.url('mine'))
        self.assertEqual(response.status_code,200)
        self.assertTrue(response.context['needs_author'])
        data.assert_not_called()

    def test_catchup_preparation_keeps_all_selected_author_periods_and_skips_other_authors(self):
        chunk=self.run.chunks.get(dataset='report_pol')
        other=[{**row,'АвторСделки':'Другой сотрудник'} for row in deepcopy(chunk.payload)]
        chunk.payload+=other;chunk.save(update_fields=['payload'])
        query=QueryDict('type=Политики&period=5&author=Иванов&subdivision=Д-Москва')
        with patch('admin_motivation.services.shareholder_original_rules.attach',wraps=original.attach) as attach:
            result=reports.data_for(self.run,query)
        selected=attach.call_args.args[0]
        self.assertEqual({r['АвторСделки'] for r in selected},{'Иванов'})
        self.assertEqual({reports.period_code(r['КварталМотивации']) for r in selected},set('12345'))
        self.assertEqual(result['rows'][0]['potential_bonus'],300)
        self.assertEqual(result['rows'][0]['bonus'],300)

    def test_new_combined_snapshot_collects_filter_options_during_existing_write(self):
        cursor=Mock()
        cursor.description=[('Подразделение',),('АвторСделки',),('КварталМотивации',),('Марка',)]
        cursor.fetchmany.side_effect=[[('Д-Питер','Автор','1 Квартал','Brand'),('Д-Питер','Скрытый','3 Квартал','Hidden')],[]]
        self.run.quarters=[1]
        count=runner.save_query(self.run,cursor,'combined','report_sales','SELECT source',kind='Продажи')
        self.assertEqual(count,2)
        self.assertEqual(self.run._report_options['author'],{'Автор'})
        self.assertEqual(self.run._report_options['brand'],{'Brand'})

    def test_detail_builds_tree_once_and_preserves_the_complete_report(self):
        from .services.manager_detail import combine_reports,manager_detail_report
        chunk=self.run.chunks.get(dataset='report_pol')
        ShareholderSnapshot.objects.create(calculation=self.run,mode='combined',dataset='report_sales',sequence=0,payload=deepcopy(chunk.payload))
        gate=self.run.chunks.get(dataset='eligibility_pol')
        ShareholderSnapshot.objects.create(calculation=self.run,mode='combined',dataset='eligibility_sales',sequence=0,payload=deepcopy(gate.payload))
        for types in ['type=Политики','type=Политики&type=Продажи']:
            for currency in ['USD','RUB']:
                with self.subTest(types=types,currency=currency):
                    query=QueryDict(types+'&period=1&period=2&period=5&currency='+currency)
                    before=reports.data_for(self.run,query)
                    expected=combine_reports(before['sections'],currency)
                    with patch.object(reports,'manager_detail_report',side_effect=AssertionError('No per-type detail trees')):
                        after=reports.data_for(self.run,query,defer_detail=True)
                    with patch('admin_motivation.services.manager_detail.manager_detail_report',wraps=manager_detail_report) as build:
                        actual=combine_reports(after['sections'],currency)
                    self.assertEqual(build.call_count,1)
                    self.assertEqual(actual,expected)
                    self.assertEqual(after['rows'],before['rows'])

    def test_summary_skips_detailed_multiplier_pass_and_keeps_amounts(self):
        from .services.closing_coefficient import ReportMultipliers
        original_apply=ReportMultipliers.apply;calls=[]
        def tracked(instance,rows):
            calls.append(rows)
            return original_apply(instance,rows)
        query=QueryDict('type=Политики&period=1&period=2&period=5&currency=USD')
        expected=reports.data_for(self.run,query)
        with patch.object(ReportMultipliers,'apply',new=tracked):
            summary=reports.data_for(self.run,query,detailed=False)
        self.assertEqual(len(calls),2)  # Filtered premiums and annual accrual, no unused detail pass.
        self.assertEqual(summary['rows'],expected['rows'])
        self.assertEqual(summary['total'],expected['total'])

    def test_html_and_excel_do_not_load_removed_plan_forecasts(self):
        from .services import plan_premium_forecast
        actual=plan_premium_forecast.load
        for export in ['', 'xlsx']:
            with self.subTest(export=export),patch.object(plan_premium_forecast,'load',wraps=actual) as load:
                response=self.client.get(self.url('team'),{'type':'Политики','export':export})
            self.assertEqual(response.status_code,200)
            load.assert_not_called()
            if export:response.close()

    def test_period_template_is_resolved_once_per_context_and_never_shared_between_requests(self):
        from datetime import date
        from decimal import Decimal
        from .services.closing_coefficient import ReportMultipliers
        class Templates(list):
            reads=0
            def __iter__(self):
                self.reads+=1
                return super().__iter__()
        report=ReportMultipliers(mode='period-unified-v1')
        # A lookup before inputs are loaded must not poison the report cache.
        self.assertEqual(report.template('a',2026,2),1)
        report.values={}
        report.templates=Templates([(date(2027,1,1),'a',2,Decimal('.5')),(date(2026,1,1),'a',2,Decimal('.9'))])
        for _ in range(20):self.assertEqual(report.template('a','2026','2'),Decimal('.9'))
        self.assertEqual(report.templates.reads,1)
        self.assertEqual(report.template('b',2026,2),1)
        self.assertEqual(report.template('a',2027,2),Decimal('.5'))
        fresh=ReportMultipliers(mode='period-unified-v1');fresh.values={}
        fresh.templates=[(date(2026,1,1),'a',2,Decimal('1.1'))]
        self.assertEqual(fresh.template('a',2026,2),Decimal('1.1'))

    def test_only_executive_builds_macro_presentation(self):
        for kind in ('team','mine','registry','detail','executive'):
            for currency, total in [('USD',1250),('RUB',112500)]:
                with self.subTest(kind=kind,currency=currency),patch.object(reports,'macro_rows',wraps=reports.macro_rows) as macro:
                    response=self.client.get(self.url(kind),{'type':'Политики','author':'Иванов','subdivision':'Д-Москва','currency':currency})
                    self.assertEqual(response.status_code,200)
                    self.assertEqual(macro.call_count,1 if kind=='executive' else 0)
                    self.assertEqual(response.context['ledger']['total'],total)

    def test_removed_forecasts_do_not_walk_registry_matrix(self):
        from .services.detail_summary_breakdown import enrich
        from .services.subdivision_premium_cards import cards
        response=self.client.get(self.url('detail'),{'type':'Политики','author':'Иванов'})
        ledger=response.context['ledger'];display=response.context['presentation']
        expected=cards(ledger,display,list('12345'))
        class UnusedForecastRows(list):
            def __iter__(self):raise AssertionError('Unused forecast matrix must not be traversed')
        display=dict(display,registry_rows=UnusedForecastRows())
        detail=deepcopy(response.context['data'])
        enrich(detail,ledger,display)
        self.assertEqual(cards(ledger,display,list('12345')),expected)
        self.assertEqual(detail['period_summary'],response.context['data']['period_summary'])

    def test_identical_selected_and_department_bases_are_aggregated_once(self):
        from .services import coefficient_totals
        with patch.object(coefficient_totals,'performance',wraps=coefficient_totals.performance) as aggregate:
            ledger=reports.data_for(self.run,QueryDict('type=Политики'),detailed=False,include_forecast=False)
        self.assertEqual(aggregate.call_count,1)
        self.assertEqual(ledger['coefficient_plan_fact'],ledger['sections'][0]['data']['coefficient_performance'])
        self.assertEqual(ledger['total'],1250)

    def test_team_reuses_scoped_inputs_but_refreshes_distributions_and_corrections(self):
        from django.utils import timezone
        from decimal import Decimal
        from .services import distribution_reporting, closing_coefficient
        self.run.completed_at = timezone.now()
        self.run.save(update_fields=['completed_at'])
        query = {'type':'Политики', 'currency':'USD'}
        with patch.object(reports,'filtered_performance',side_effect=AssertionError('unused formula windows')):
            first = self.client.get(self.url('team'),query)
        self.assertEqual(first.context['ledger']['total'],1250)
        with patch.object(reports,'records',side_effect=AssertionError('second snapshot scan')), patch.object(
                distribution_reporting,'apply',wraps=distribution_reporting.apply) as live:
            second = self.client.get(self.url('team'),dict(query,page_policies='1'))
            live.assert_called_once()
        self.assertEqual(first.context['ledger']['rows'],second.context['ledger']['rows'])
        self.assertEqual(first.context['ledger']['department_slice_plan_fact'],second.context['ledger']['department_slice_plan_fact'])
        with patch.object(reports,'_collect',wraps=reports._collect) as collect:
            other = self.client.get(self.url('team'),dict(query,period='3'))
            self.assertEqual(other.context['ledger']['total'],0)
            collect.assert_called_once()
        def changed(factors):
            factors.mode='period-unified-v1'
            factors.values={('д-москва','2026','1'):Decimal('.5')}
        with patch.object(closing_coefficient.ReportMultipliers,'load',changed):
            adjusted = self.client.get(self.url('team'),query)
        self.assertEqual(adjusted.context['ledger']['total'],1200)

    def test_team_cache_respects_current_access_even_for_same_login(self):
        from django.utils import timezone
        from .services import team_snapshot, shareholder_scope
        from .services.closing_coefficient import ReportMultipliers
        self.run.completed_at = timezone.now()
        scope = Mock()
        build = Mock(side_effect=['full','restricted'])
        token = shareholder_scope.current.set(scope)
        try:
            for rights,expected in [('all','full'),('all','full'),('one','restricted')]:
                scope.cache_identity.return_value=rights
                self.assertEqual(team_snapshot.read(self.run,QueryDict(),1,ReportMultipliers(physical=True,mode='legacy'),build),expected)
        finally:
            shareholder_scope.current.reset(token)
        self.assertEqual(build.call_count,2)
