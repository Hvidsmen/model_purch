from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from django.test import SimpleTestCase, TestCase
from django.http import QueryDict
from . import test_shareholders as fixtures
from . import test_shareholder_original_rules as originals
from .services import shareholder_reports as reports
from .services.shareholder_today import lifetime_rows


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
                breakdown = response.context['ledger']['lifetime_breakdown']
                self.assertEqual(sum(r['amount'] for r in breakdown), expected)
                self.assertContains(response, 'class="today-lifetime-breakdown"', count=1)
                self.assertEqual(response.context['today_average_rates'][0]['rows'][0]['premium'], expected)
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

    def test_quarter_breakdown_uses_filtered_payments_not_potential_bonus(self):
        products = self.run.chunks.get(dataset='report_pol')
        # A second product has a missed quarter and a catch-up. Only A is selected.
        products.payload += [dict(item, Марка='B') for item in products.payload]
        products.payload[2]['СуммаМотивацииUSDУчетПроцента'] = '300'
        products.save()
        gates = self.run.chunks.get(dataset='eligibility_pol')
        gates.payload += [dict(gates.payload[0], Марка='B')]
        gates.save()
        response = self.client.get(self.url('today'), {
            'author': 'Иванов', 'type': 'Политики', 'brand': 'A', 'currency': 'USD', 'period': '4',
        })
        ledger = response.context['ledger']
        self.assertEqual(ledger['lifetime_total'], 1250)
        self.assertEqual([r['amount'] for r in ledger['lifetime_breakdown']], [600, 400, 250])
        self.assertContains(response, '<dt>I–III кварталы</dt><dd>600,00</dd>', html=True)

    def test_paid_catchup_shown_once_for_every_selection(self):
        for currency, factor in [('USD', 1), ('RUB', 90)]:
            for periods in (['1'], ['4'], ['2', '3'], ['5']):
                with self.subTest(currency=currency, periods=periods):
                    response = self.client.get(self.url('today'), {
                        'author': 'Иванов', 'type': 'Политики', 'currency': currency, 'period': periods,
                    })
                    ledger = response.context['ledger']
                    self.assertEqual(ledger['lifetime_total'], 1250 * factor)
                    self.assertEqual(ledger['lifetime_breakdown'], [
                        {'label': 'I–III кварталы', 'amount': 300 * factor},
                        {'label': 'IV квартал', 'amount': 400 * factor},
                        {'label': 'Годовая часть за I–IV кв.', 'amount': 250 * factor},
                        {'label': 'Доплата за кварталы', 'amount': 300 * factor},
                    ])

    def test_unearned_catchup_excluded_and_zero_annual_payment_kept(self):
        gates = self.run.chunks.get(dataset='eligibility_pol')
        gates.payload[0]['YearEligible'] = 0
        gates.save()
        products = self.run.chunks.get(dataset='report_pol')
        products.payload[-1]['СуммаМотивацииUSDУчетПроцента'] = '0'
        products.save()
        query = QueryDict('author=Иванов&type=Политики&period=3&currency=USD')
        ledger = reports.data_for(self.run, query, personal=True, include_lifetime_total=True)
        self.assertEqual(ledger['lifetime_total'], 700)
        self.assertEqual([r['amount'] for r in ledger['lifetime_breakdown']], [300, 400, 0])


class LifetimeRowTests(SimpleTestCase):
    def rows(self, month, amounts):
        run = SimpleNamespace(as_of=date(2026, month, 15), quarters=[1, 2, 3, 4])
        amounts = {code: Decimal(value) for code, value in amounts.items()}
        return lifetime_rows(run, amounts, sum(amounts.values(), Decimal(0)))

    def test_snapshot_date_and_sparse_periods(self):
        self.assertEqual(self.rows(3, {'1': 40, '2': 0, '3': 0, '4': 0}), [
            {'label': 'I квартал', 'amount': 40}])
        self.assertEqual(self.rows(9, {'1': 40, '2': 50, '3': 0}), [
            {'label': 'I–II кварталы', 'amount': 90}, {'label': 'III квартал', 'amount': 0}])
        self.assertEqual(self.rows(12, {'1': 40, '3': 60}), [
            {'label': 'I, III кварталы', 'amount': 100}])
        self.assertEqual(self.rows(12, {}), [])

    def test_display_reconciles_fractional_cents(self):
        rows = self.rows(12, {'1': '10.005', '4': '20.005'})
        self.assertEqual(rows[-1], {'label': 'Округление', 'amount': Decimal('-0.01')})
        self.assertEqual(sum(r['amount'] for r in rows), Decimal('30.01'))
