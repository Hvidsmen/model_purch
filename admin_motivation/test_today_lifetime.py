from unittest.mock import patch
from django.test import TestCase
from django.http import QueryDict
from . import test_shareholders as fixtures
from . import test_shareholder_original_rules as originals
from .services import shareholder_reports as reports


class LifetimeAssertions:
    url=fixtures.SnapshotTests.url

    def test_lifetime_uses_all_saved_periods_and_same_other_filters(self):
        for currency in ('USD','RUB'):
            query=QueryDict('author=Иванов&type=Политики',mutable=True)
            query['currency']=currency
            expected=reports.data_for(self.run,query,detailed=False,include_forecast=False)['total']
            for code in ('1','5'):
                selected=query.copy();selected['period']=code
                response=self.client.get(self.url('today'),selected)
                self.assertEqual(response.status_code,200)
                self.assertEqual(response.context['ledger']['lifetime_total'],expected)
                selected_total=reports.data_for(self.run,selected,detailed=False,include_forecast=False)['total']
                self.assertEqual(response.context['presentation']['total'],selected_total)
                label='1 квартал' if code=='1' else 'Год'
                self.assertContains(response,f'<span>За период · {label}</span>',html=True)
                self.assertContains(response,'<span>За всё время</span>',html=True)
            response=self.client.get(self.url('today'),query)
            self.assertEqual(response.context['ledger']['lifetime_total'],expected)

    def test_selected_card_lists_quarters_in_calendar_order(self):
        response=self.client.get(self.url('today'),{'author':'Иванов','type':'Политики','period':['4','3']})
        self.assertContains(response,'<span>За период · 3 квартал, 4 квартал (1–4)</span>',html=True)

    def test_lifetime_does_not_read_snapshot_twice(self):
        query=QueryDict('author=Иванов&type=Политики&period=1&currency=USD')
        original=reports.records
        def reads(lifetime):
            calls=[]
            def tracked(run,dataset,**kwargs):
                calls.append(dataset)
                return original(run,dataset,**kwargs)
            with patch.object(reports,'records',side_effect=tracked):
                reports.data_for(self.run,query,detailed=False,include_forecast=False,include_lifetime_total=lifetime,include_family_pay=lifetime)
            return calls
        self.assertEqual(reads(False),reads(True))


class LegacyLifetimeTests(LifetimeAssertions,TestCase):
    setUp=fixtures.SnapshotTests.setUp


class OriginalLifetimeTests(LifetimeAssertions,TestCase):
    setUp=originals.OriginalSnapshotTests.setUp
