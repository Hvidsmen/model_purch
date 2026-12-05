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
