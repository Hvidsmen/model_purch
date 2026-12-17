from datetime import date
from types import SimpleNamespace
from django.test import SimpleTestCase,TestCase
from .services.premium_period_overview import default_period
from . import test_shareholders as fixtures


class DefaultPeriodTests(SimpleTestCase):
    def test_quarter_follows_snapshot_date_not_host_clock(self):
        for month,expected in ((1,'1'),(3,'1'),(4,'2'),(6,'2'),(7,'3'),(9,'3'),(10,'4'),(12,'4')):
            self.assertEqual(default_period(SimpleNamespace(as_of=date(2026,month,5),quarters=[1,2,3,4])),expected)
        self.assertEqual(default_period(SimpleNamespace(as_of=date(2026,12,5),quarters=[1,2])),'2')


class TodayDefaultPeriodTests(TestCase):
    setUp=fixtures.SnapshotTests.setUp
    url=fixtures.SnapshotTests.url

    def test_default_and_old_all_link_use_current_quarter_but_explicit_year_remains(self):
        for selection,expected in (({},'4'),({'period':'all'},'4'),({'period':'1'},'1'),({'period':'5'},'5')):
            response=self.client.get(self.url('today'),{'author':'Иванов','type':'Политики',**selection})
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.context['query'].getlist('period'),[expected])
            self.assertEqual([tab['code'] for tab in response.context['today_periods']['tabs'] if tab['active']],[expected])
            self.assertNotContains(response,'data-premium-period="all"')


class MultiplePeriodLinkTests(SimpleTestCase):
    def test_toggle_adds_removes_and_preserves_filters(self):
        from django.http import QueryDict
        from urllib.parse import parse_qs
        from .services.premium_period_overview import period_tabs
        query=QueryDict('period=1&period=3&author=Иванов&currency=RUB&today_section=forecast&page=2')
        tabs=period_tabs(query,['1','3'])['tabs']
        for code,expected in [('1',['3']),('2',['1','2','3']),('3',['1']),('5',['5'])]:
            params=parse_qs(next(tab['url'][1:] for tab in tabs if tab['code']==code))
            self.assertEqual(params['period'],expected)
            self.assertEqual(params['author'],['Иванов'])
            self.assertEqual(params['today_section'],['forecast'])
            self.assertNotIn('page',params)
