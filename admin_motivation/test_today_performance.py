from copy import deepcopy
from decimal import Decimal
from unittest.mock import patch
from django.core.cache import cache
from django.http import QueryDict
from django.test import TestCase
from django.utils import timezone
from . import test_shareholder_original_rules as originals
from . import test_plan_premium_forecast as forecasts
from .services import shareholder_reports as reports,plan_premium_forecast as forecast


class TodayPersonalPerformanceTests(TestCase):
    setUp=originals.OriginalSnapshotTests.setUp

    def test_selected_money_and_complete_department_bases_match_old_path(self):
        chunk=self.run.chunks.get(dataset='report_pol')
        original=deepcopy(chunk.payload)
        chunk.payload+= [{**r,'АвторСделки':'Другой','СуммаПланUSD':'9000','СуммаОтгрузокUSD':'7000'} for r in original]
        chunk.save()
        for currency in ('USD','RUB'):
            query=QueryDict('author=Иванов&type=Политики&currency='+currency)
            before=reports.data_for(self.run,query,include_forecast=False)
            after=reports.data_for(self.run,query,include_forecast=False,personal=True)
            self.assertEqual(before['rows'],after['rows'])
            self.assertEqual(before['total'],after['total'])
            for field in ('detail_totals','nodes','division_execution'):
                self.assertEqual(before['sections'][0]['data'][field],after['sections'][0]['data'][field])
            self.assertEqual(before['coefficient_plan_fact'],after['coefficient_plan_fact'])

    def test_filtered_execution_does_not_read_unused_stored_global_bases(self):
        def stored():
            raise AssertionError('No global formula should mean no stored performance read')
            yield
        self.assertEqual(reports.filtered_performance([],stored()),[])

    def test_global_department_formula_still_uses_other_authors(self):
        chunk=self.run.chunks.get(dataset='report_pol')
        chunk.payload=[{**r,'VariationCalculate':'Подразделение(Глобально)'} for r in chunk.payload]
        chunk.save()
        self.test_selected_money_and_complete_department_bases_match_old_path()

    def test_unused_premium_multiplier_pass_never_touches_other_authors(self):
        from .services.closing_coefficient import ReportMultipliers
        chunk=self.run.chunks.get(dataset='report_pol')
        chunk.payload+=[{**r,'АвторСделки':'Другой'} for r in deepcopy(chunk.payload)];chunk.save()
        apply=ReportMultipliers.apply;authors=[]
        def tracked(instance,rows):
            rows=list(rows);authors.extend(r.get('АвторСделки') for r in rows)
            return apply(instance,rows)
        with patch.object(ReportMultipliers,'apply',new=tracked):
            reports.data_for(self.run,QueryDict('author=Иванов&type=Политики'),personal=True,include_forecast=False)
        self.assertNotIn('Другой',authors)

    def test_no_detail_tree_or_extra_datasets_for_an_absent_author_kind(self):
        from .models import ShareholderSnapshot
        chunk=self.run.chunks.get(dataset='report_pol')
        ShareholderSnapshot.objects.create(calculation=self.run,mode='combined',dataset='report_sales',sequence=0,
            payload=[{**r,'АвторСделки':'Другой'} for r in chunk.payload])
        read=reports.records;datasets=[]
        def tracked(run,dataset,**filters):
            datasets.append(dataset);return read(run,dataset,**filters)
        with patch.object(reports,'records',side_effect=tracked):
            actual=reports.data_for(self.run,QueryDict('author=Иванов'),personal=True,include_forecast=False)
        self.assertEqual({row['author'] for row in actual['rows']},{'Иванов'})
        self.assertNotIn('annual_sales',datasets)
        self.assertNotIn('perf_sales',datasets)
        self.assertNotIn('dept_sales',datasets)


class ImmutableForecastCacheTests(TestCase):
    setUp=forecasts.PlanForecastSnapshotTests.setUp

    def tearDown(self):cache.clear();super().tearDown()

    def test_minimum_summary_cache_is_compact_and_does_not_mix_with_weighted_forecast(self):
        self.run.completed_at=timezone.now()
        query=QueryDict('subdivision=A&author=One&currency=USD')
        full=forecast.load_minimum(self.run,query,['1','5'],['Политики'])
        compact=forecast.load_minimum(self.run,query,['1','5'],['Политики'],compact=True,cache_result=True)
        self.assertEqual(sum(r['quarter'] for r in full),sum(r['quarter'] for r in compact))
        self.assertEqual(sum(r['annual'] for r in full),sum(r['annual'] for r in compact))
        with patch.object(forecast,'_load',side_effect=AssertionError('Minimum cache should avoid snapshot reads')):
            self.assertEqual(forecast.load_minimum(self.run,query,['1','5'],['Политики'],compact=True,cache_result=True),compact)
        with patch.object(forecast,'_load',wraps=forecast._load) as build:
            forecast.load(self.run,query,['1','5'],['Политики'],audit=False,cache_result=True)
            build.assert_called_once()
        unknown=[dict(full[0],quarter=None),dict(full[0],quarter=Decimal(1))]
        self.assertIsNone(forecast.compact_minimum(unknown)[0]['quarter'])

    def test_cache_reuses_only_frozen_forecast_with_all_filters_and_scope_in_key(self):
        self.run.completed_at=timezone.now()
        query=QueryDict('author=Иванов&currency=USD')
        with patch.object(forecast,'_load',wraps=forecast._load) as build:
            first=forecast.load(self.run,query,['1'],['Политики'],audit=False,cache_result=True)
            self.assertEqual(forecast.load(self.run,query,['1'],['Политики'],audit=False,cache_result=True),first)
            self.assertEqual(build.call_count,1)
            forecast.load(self.run,QueryDict('author=Иванов&currency=RUB'),['1'],['Политики'],audit=False,cache_result=True)
            self.assertEqual(build.call_count,2)
            scope=type('Scope',(),{'cache_identity':lambda self:'other-permissions'})()
            from .services.shareholder_scope import current
            token=current.set(scope)
            try:
                with patch.object(forecast,'_load',return_value=[]) as restricted:
                    forecast.load(self.run,query,['1'],['Политики'],audit=False,cache_result=True)
                    restricted.assert_called_once()
            finally:current.reset(token)
            self.run.configuration={**self.run.configuration,'forecast_usd_rub':'105'}
            forecast.load(self.run,query,['1'],['Политики'],audit=False,cache_result=True)
            self.assertEqual(build.call_count,3)

    def test_mutable_or_undated_fixture_is_not_cached(self):
        with patch.object(forecast,'_load',return_value=[]) as build:
            for _ in range(2):forecast.load(self.run,QueryDict(),['1'],['Политики'],cache_result=True)
        self.assertEqual(build.call_count,2)
