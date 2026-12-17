from django.test import TestCase
from django.template.loader import render_to_string
from . import test_shareholders as fixtures


class PersonalCardLabelTests(TestCase):
    setUp=fixtures.SnapshotTests.setUp
    url=fixtures.SnapshotTests.url

    def test_today_and_mine_use_accrued_label_and_no_possible_premium(self):
        query={'author':'Иванов','type':'Политики','subdivision':'Д-Москва','currency':'RUB','period':'1'}
        for kind in ('today','mine'):
            response=self.client.get(self.url(kind),query)
            self.assertEqual(response.status_code,200)
            html=render_to_string('admin_motivation/reports_next/_my_periods.html',{
                'kind':kind,'single_personal':kind=='mine','presentation':response.context['presentation'],
                'ledger':response.context['ledger'],'shareholder_report':True})
            self.assertIn('Начислено до распределения',html)
            self.assertIn('Мин. премия при <em>100% плана</em>',html)
            self.assertNotIn('Возможная премия',html)
            self.assertNotIn('<span>Политики</span>',html)
            self.assertEqual(response.context['presentation']['total'],response.context['ledger']['total'])
