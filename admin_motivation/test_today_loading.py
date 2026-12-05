from unittest.mock import patch
from django.test import TestCase
from . import test_shareholders as fixtures
from .services import shareholder_reports
from .services.manager_detail import manager_detail_report


class TodayLoadingTests(TestCase):
    setUp=fixtures.SnapshotTests.setUp
    url=fixtures.SnapshotTests.url

    def test_initial_screen_skips_forecast_and_product_tree_without_changing_cards(self):
        query={'author':'Иванов','type':'Политики','subdivision':'Д-Москва','currency':'RUB','period':'1'}
        with patch('admin_motivation.services.plan_premium_forecast.load',side_effect=AssertionError('Hidden forecast must not load')):
            with patch.object(shareholder_reports,'manager_detail_report',wraps=manager_detail_report) as build:
                initial=self.client.get(self.url('today'),query)
        self.assertEqual(initial.status_code,200)
        self.assertFalse(initial.context['today_full'])
        self.assertTrue(build.called)
        self.assertTrue(all(call.kwargs['include_products'] is False for call in build.call_args_list))
        full=self.client.get(self.url('today'),{**query,'today_section':'products'})
        self.assertTrue(full.context['today_full'])
        for field in ('total','base','annual_accrual'):
            self.assertEqual(initial.context['presentation'][field],full.context['presentation'][field])
        for field in ('today_goals','today_department'):
            self.assertEqual(initial.context[field],full.context[field])
        self.assertNotContains(initial,'data-premium-schema')
        self.assertContains(initial,'data-today-products-url=')
        self.assertEqual(initial.context['query']['period'],'1')

    def test_requested_forecast_loads_only_on_demand_and_preserves_filters(self):
        query={'author':'Иванов','type':'Политики','subdivision':'Д-Москва','currency':'USD','period':'5'}
        with patch('admin_motivation.services.plan_premium_forecast.load',return_value=[]) as forecast:
            response=self.client.get(self.url('today'),{**query,'today_section':'forecast'})
        self.assertEqual(response.status_code,200)
        forecast.assert_called_once()
        self.assertTrue(response.context['today_full'])
        self.assertEqual(response.context['today_section'],'forecast')
        self.assertEqual(response.context['query']['period'],'5')
        self.assertEqual(response.context['query']['author'],'Иванов')
        self.assertEqual(self.client.get(self.url('today'),{**query,'today_section':'bad'}).status_code,400)

    def test_summary_metrics_match_full_tree_for_personal_and_global_formulas(self):
        from .test_manager_detail import detail_rows
        for formula in ('Подразделение','Подразделение(Глобально)'):
            own=[dict(row, VariationCalculate=formula) for row in detail_rows()]
            others=[dict(row, АвторСделки='Другой') for row in own]
            full=manager_detail_report(own, 'RUB', performance_rows=own+others)
            fast=manager_detail_report(own, 'RUB', performance_rows=own+others, include_products=False)
            self.assertEqual(full['detail_totals'],fast['detail_totals'])
            self.assertEqual(full['period_summary'],fast['period_summary'])
            self.assertEqual(full['cards'],fast['cards'])
            self.assertEqual(fast['nodes'],[])
