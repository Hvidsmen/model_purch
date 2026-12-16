from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import Group, User
from django.test import TestCase, override_settings
from django.urls import reverse

from .access import ADMIN, ANALYST
from .models import UserProjectAccess


@skipUnless(settings.PLANNING_SB_APPS, 'Install the private Planning checkout first')
class PlanningPortalTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('sb-test')
        self.client.force_login(self.user)
        self.index = reverse('split_monitoring_index')

    def grant(self):
        UserProjectAccess.objects.create(user=self.user, project='split_monitoring', role=ANALYST)

    @override_settings(PLANNING_STOCK_URL='https://stock.example.org')
    def test_project_and_module_permissions(self):
        self.user.groups.add(Group.objects.get(name='vrf_editors'))
        self.assertEqual(self.client.get(self.index).status_code, 403)
        self.assertEqual(self.client.get('/planning/vrf/models.js').status_code, 403)
        self.grant()
        page = self.client.get(self.index)
        for label in ('План-факт', 'Возраст товарных остатков', 'RAC', 'VRF',
                      'PROF и PROF ACC', 'https://stock.example.org'):
            self.assertContains(page, label)
        self.assertEqual(self.client.get('/planning/vrf/models.js').status_code, 200)
        for path in ('/planning/prof/data/', '/planning/rac/state/', '/reports/plan-fact/',
                     '/split-monitoring/stock-age/?data=1'):
            self.assertEqual(self.client.get(path).status_code, 403, path)
        self.user.groups.clear()
        self.assertEqual(self.client.get('/planning/vrf/models.js').status_code, 403)
        self.assertEqual(self.client.get('/card-api/meta').status_code, 404)

    @patch('stock_age.store.payload', return_value=None)
    def test_admin_cost_and_missing_data(self, payload):
        self.user.groups.add(Group.objects.get(name=ADMIN))
        page = self.client.get(self.index)
        self.assertContains(page, 'Настройка разделов')
        self.assertContains(page, 'Ожидает подключения данных')
        self.assertContains(self.client.get('/split-monitoring/stock-age/'), 'startDashboard')
        self.assertEqual(self.client.get('/split-monitoring/stock-age/?data=1').status_code, 503)
        payload.assert_called_once()

    @override_settings(PLANFACT_BUNDLE_DIR='', VRF_PLAN_FILE='', PROF_PLAN_FILE='')
    def test_admin_has_owner_access_without_persistent_membership(self):
        admin = Group.objects.get(name=ADMIN)
        self.user.groups.add(admin)
        self.assertNotContains(self.client.get(self.index), 'Нет доступа')
        self.assertEqual(self.client.get('/planning/rac/history/').status_code, 200)
        for code in ('vrf', 'prof'):
            self.assertEqual(self.client.get(f'/planning/{code}/models.js').status_code, 200)
            # Owner check passed, but there is no data file.
            self.assertEqual(self.client.get(f'/planning/{code}/plan.csv').status_code, 503)
        self.assertEqual(self.client.get('/reports/plan-fact/').status_code, 503)
        self.assertEqual(list(self.user.groups.all()), [admin])
        self.grant()
        self.user.groups.remove(admin)
        self.assertEqual(self.client.get('/planning/rac/history/').status_code, 403)

    def test_preview_uses_employee_permissions(self):
        from .preview import SESSION_KEY
        self.grant()
        actor = User.objects.create_user('sb-admin')
        actor.groups.add(Group.objects.get(name=ADMIN))
        self.client.force_login(actor)
        session = self.client.session
        session[SESSION_KEY] = {'actor': str(actor.pk), 'target': self.user.pk}
        session.save()
        self.assertContains(self.client.get(self.index), 'Нет доступа')
        self.assertEqual(self.client.get('/planning/rac/history/').status_code, 403)
