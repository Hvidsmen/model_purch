from django.test import TestCase
from django.http import QueryDict
from unittest.mock import patch
from base.access import BRANCH_DIRECTOR,POLITICIAN,ADMIN,SALES
from . import test_shareholder_role_access as fixtures
from .services.report_currency import apply


class ReportCurrencyTests(TestCase):
    setUp=fixtures.ShareholderRoleAccessTests.setUp
    login_role=fixtures.ShareholderRoleAccessTests.login_role
    url=fixtures.ShareholderRoleAccessTests.url

    def test_currency_defaults_to_rub_and_other_roles_keep_explicit_usd(self):
        for role in (ADMIN,SALES):
            with patch('admin_motivation.services.report_currency.role_for',return_value=role):
                query=QueryDict('',mutable=True)
                self.assertEqual(apply(None,query),('RUB','USD'));self.assertEqual(query['currency'],'RUB')
                query['currency']='USD';apply(None,query);self.assertEqual(query['currency'],'USD')

    def test_director_and_politician_cannot_select_usd_in_page_or_excel(self):
        from .services import shareholder_reports
        for role in (BRANCH_DIRECTOR,POLITICIAN):
            self.login_role(role)
            with patch.object(shareholder_reports,'data_for',wraps=shareholder_reports.data_for) as read:
                response=self.client.get(self.url('today'),{'currency':'USD','author':fixtures.OWN})
                self.assertEqual(response.status_code,200)
                self.assertEqual(response.context['ledger']['currency'],'RUB')
                self.assertNotContains(response,'<option value="USD"')
                self.assertContains(response,'<option value="RUB" selected>RUB</option>')
                export=self.client.get(self.url('today'),{'currency':'USD','author':fixtures.OWN,'export':'xlsx'})
                if role == POLITICIAN:
                    self.assertNotContains(response,'Скачать Excel')
                    self.assertNotContains(response,'export=xlsx')
                    self.assertEqual(export.status_code,403)
                else:
                    self.assertContains(response,'Скачать Excel')
                    self.assertEqual(export.status_code,200)
                export.close()
                self.assertTrue(all(call.args[1]['currency']=='RUB' for call in read.call_args_list))
