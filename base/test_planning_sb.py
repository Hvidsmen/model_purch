from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import Group, User
from django.test import TestCase, override_settings
from django.urls import reverse

from portal.planning_sb import REVISION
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
                      'PROF и PROF ACC', 'Распродажа остатков'):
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
        self.assertContains(page, 'Не задан адрес службы распродажи')
        self.assertContains(self.client.get('/split-monitoring/stock-age/'), 'startDashboard')
        self.assertEqual(self.client.get('/split-monitoring/stock-age/?data=1').status_code, 503)
        payload.assert_called_once()

    @override_settings(PLANNING_DATA_SOURCE='file', PLANFACT_BUNDLE_DIR='', VRF_PLAN_FILE='', PROF_PLAN_FILE='')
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

    def test_preview_from_vrf_tree_and_editor(self):
        self.grant()
        self.user.groups.add(Group.objects.get(name='vrf_editors'))
        actor = User.objects.create_superuser('tree-preview-admin')
        self.client.force_login(actor)
        url = reverse('portal_users') + f'?project=split_monitoring&section=vrf&edit={self.user.pk}'
        page = self.client.get(url)
        self.assertContains(page, 'Посмотреть как сотрудник', count=2)
        self.assertContains(page, 'name="preview_project" value="split_monitoring"', count=2)
        self.assertNotContains(page, f'edit={self.user.pk}&amp;edit=')
        preview = self.client.post(reverse('portal_user_preview'),
                                   {'user': self.user.pk, 'preview_project': 'split_monitoring'})
        self.assertRedirects(preview, self.index)
        self.assertContains(self.client.get(self.index), 'Просмотр как sb-test')
        self.assertEqual(self.client.get('/planning/vrf/models.js').status_code, 200)
        self.assertEqual(self.client.post('/planning/vrf/data/').status_code, 403)
        self.assertEqual(self.client.get('/planning/prof/models.js').status_code, 403)
        self.assertEqual(self.client.session['_auth_user_id'], str(actor.pk))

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

    @override_settings(PLANNING_DATA_SOURCE='dwh', PLANFACT_BUNDLE_DIR='', RAC_PLAN_FILE='')
    @patch('planning_portal.dwh.connect')
    def test_dwh_and_updates(self, connect):
        self.grant()
        url = reverse('sb_check_data')
        self.assertNotContains(self.client.get(self.index), 'Проверить данные на vm-dwh')
        self.assertEqual(self.client.post(url).status_code, 403)
        self.user.groups.add(Group.objects.get(name=ADMIN))
        page = self.client.get(self.index)
        self.assertContains(page, reverse('portal_updates'))
        self.assertContains(page, 'Проверить данные на vm-dwh')
        for path in ('/planning/rac/', '/planning/prof/', '/planning/vrf/', '/reports/plan-fact/'):
            self.assertContains(page, 'href="'+path+'"')
        connect.assert_not_called()
        import pyodbc
        has_sales = 'sales_planning' in settings.PLANNING_SB_APPS
        connect.return_value.execute.return_value.fetchone.side_effect = [
            (1,), None, pyodbc.Error('private'), (1,), (1,), (1,)] + ([(1,)] if has_sales else [])
        page = self.client.post(url)
        self.assertContains(page, 'Есть публикация', count=4 + has_sales)
        if has_sales:
            connect.return_value.execute.assert_any_call('SELECT TOP (1) 1 FROM sales_plan.current_release WHERE singleton=1')
            self.assertContains(page, 'href="/planning/sales/"')
        else:
            self.assertContains(page, 'ещё нет раздела «Планирование продаж»')
            self.assertNotContains(page, 'href="/planning/sales/"')
        self.assertContains(page, 'Нет активной публикации')
        self.assertContains(page, 'Проверьте представление')
        self.assertNotContains(page, 'private')
        connect.return_value.close.assert_called_once()

    @override_settings(PLANNING_DATA_SOURCE='dwh')
    @patch('stock_age.store.payload', return_value=b'published')
    def test_project_admin_reports_in_login_and_preview(self, payload):
        from .preview import SESSION_KEY
        grant = UserProjectAccess.objects.create(user=self.user, project='split_monitoring', role=ADMIN)
        for preview in (False, True):
            if preview:
                actor = User.objects.create_superuser('preview-actor')
                self.client.force_login(actor)
                session = self.client.session
                session[SESSION_KEY] = {'actor': str(actor.pk), 'target': self.user.pk}
                session.save()
            page = self.client.get(self.index)
            self.assertNotContains(page, 'Нет доступа')
            self.assertNotContains(page, reverse('portal_updates'))
            self.assertEqual(self.client.get(reverse('portal_updates')).status_code, 403)
            self.assertContains(page, 'Обновить Портал SB')
            with patch('planning_portal.dwh.connect'):
                self.assertEqual(self.client.post(reverse('sb_check_data')).status_code, 403 if preview else 200)
            if preview:
                self.assertNotContains(page, reverse('split_monitoring_updates'))
                self.assertEqual(self.client.post(reverse('portal_update_sb_start')).status_code, 403)
            else:
                self.assertContains(page, reverse('split_monitoring_updates'))
            self.assertEqual(self.client.get('/planning/rac/history/').status_code, 200)
            for code in ('vrf', 'prof'):
                self.assertEqual(self.client.get(f'/planning/{code}/models.js').status_code, 200)
            with patch('planning_portal.dwh.read', side_effect=ValueError) as read:
                self.assertEqual(self.client.get('/reports/plan-fact/').status_code, 503)
                read.assert_called_once_with('planfact')
            url = '/split-monitoring/stock-age/?data=1'
            self.assertEqual(self.client.get(url, HTTP_ACCEPT_ENCODING='gzip').status_code, 200)
        self.assertFalse(self.user.groups.exists())
        grant.role = ANALYST
        grant.save()
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.get('/planning/rac/history/').status_code, 403)

    def assign(self, code, level, **extra):
        self.client.force_login(self.actor)
        result = self.client.post(self.tree_url, dict(sb_section=code, sb_level=level,
                                                       sb_account=self.user.pk, **extra))
        self.assertEqual(result.status_code, 302)
        self.client.force_login(self.user)

    @override_settings(PLANNING_DATA_SOURCE='dwh', PLANNING_STOCK_URL='https://stock.example.org')
    def test_section_tree(self):
        from .sb_access import sections
        self.tree_url = reverse('portal_users') + '?project=split_monitoring'
        self.actor = User.objects.create_superuser('tree-admin')
        self.client.force_login(self.actor)
        page = self.client.get(self.tree_url)
        expected = set(sections())
        self.assertEqual({row['code'] for row in page.context['sb_sections']}, expected)
        for key in expected:
            self.assertContains(page, f'id="sb-{key}"')
        self.assertFalse(self.user.groups.exists())
        self.assign('vrf', 'viewers')
        self.assertEqual(self.client.get('/planning/vrf/models.js').status_code, 200)
        self.assertEqual(self.client.post('/planning/vrf/data/').status_code, 403)
        self.assertEqual(self.client.get('/planning/prof/models.js').status_code, 403)
        self.assertNotContains(self.client.get(self.index), 'https://stock.example.org')
        self.assertEqual(self.client.post(self.tree_url, {'sb_section':'age'}).status_code, 403)
        self.assign('prof', 'viewers')
        self.assign('rac', 'viewers')
        self.assertEqual(self.client.post('/planning/prof/data/').status_code, 403)
        self.assertEqual(self.client.post('/planning/rac/state/').status_code, 403)
        self.assertEqual(self.client.get('/planning/rac/history/').status_code, 403)
        self.assign('planfact', 'editors')
        self.assertContains(self.client.get(self.index), '/reports/plan-fact/')
        self.assign('age', 'viewers')
        self.assertEqual(self.client.get('/split-monitoring/stock-age/').status_code, 200)
        self.assign('stock', 'editors')
        self.assertContains(self.client.get(self.index), 'https://stock.example.org')
        self.assign('vrf', 'editors')
        self.assertTrue(self.user.groups.filter(name='vrf_editors').exists())
        self.assertFalse(self.user.groups.filter(name='sb_vrf_viewers').exists())
        self.assign('vrf', 'remove', previous='editors')
        self.assertEqual(self.client.get('/planning/vrf/models.js').status_code, 403)
        self.assertEqual(self.client.get('/planning/prof/models.js').status_code, 200)
        self.client.force_login(self.actor)
        branches = self.client.get(self.tree_url).context['sb_sections']
        self.assertEqual(sum(row['count'] for row in branches), 5)

    def test_sb_reader_and_editor_api(self):
        self.tree_url = reverse('portal_users') + '?project=split_monitoring'
        self.actor = User.objects.create_superuser('rights-admin')
        self.assign('vrf', 'viewers')
        with patch('vrf_plan.service.load', return_value={'version':1, 'plan':'test'}), \
                patch('vrf_plan.service.read_changes', return_value=(None, {}, None)), \
                patch('vrf_plan.service.save', return_value={}) as save:
            url = '/planning/vrf/data/'
            self.assertFalse(self.client.get(url).json()['write'])
            self.assertEqual(self.client.post(url, {}, content_type='application/json').status_code, 403)
            save.assert_not_called()
            self.assign('vrf', 'editors')
            self.assertTrue(self.client.get(url).json()['write'])
            self.assertEqual(self.client.post(url, {}, content_type='application/json').status_code, 200)
            self.assertFalse(save.call_args.kwargs['owner'])
            self.assign('vrf', 'viewers')
            self.assertFalse(self.client.get(url).json()['write'])

    @skipUnless(getattr(settings, 'PLANNING_REVISION', None) == REVISION, 'Requires pinned Planning with editor Excel')
    def test_distribution_excel_uses_current_section_role(self):
        self.grant()
        for code, other in (('prof', 'vrf'), ('vrf', 'prof')):
            with self.subTest(section=code):
                url = f'/planning/{code}/'
                excel = url + 'excel/access/'
                reader, _ = Group.objects.get_or_create(name=f'sb_{code}_viewers')
                editor = Group.objects.get(name=f'{code}_editors')
                self.user.groups.set([reader, editor])
                self.assertEqual(self.client.get(excel).json(), {'excel': True})
                self.assertEqual(self.client.get(f'/planning/{other}/excel/access/').status_code, 403)
                for export in ('plan.csv', 'plan.json'):
                    self.assertEqual(self.client.get(url + export).status_code, 403)
                with patch(f'{code}_plan.service.load', return_value={}):
                    result = self.client.post(url + 'data/', {'action': 'approve'}, content_type='application/json')
                    self.assertEqual(result.status_code, 403)

                self.user.groups.remove(editor)
                self.assertEqual(self.client.get(url).status_code, 200)
                self.assertEqual(self.client.get(excel).status_code, 403)
                self.user.groups.set([Group.objects.get(name=f'{code}_owners')])
                self.assertEqual(self.client.get(excel).json(), {'excel': True})

    def test_tree_preserves_explicit_deny_and_owner(self):
        self.tree_url = reverse('portal_users') + '?project=split_monitoring'
        self.actor = User.objects.create_superuser('rights-admin')
        grant = UserProjectAccess.objects.create(user=self.user, project='split_monitoring', role='')
        self.assign('age', 'editors')
        self.assertFalse(self.user.groups.exists())
        self.assertEqual(self.client.get(self.index).status_code, 403)
        grant.role = ANALYST
        grant.save()
        self.user.groups.add(Group.objects.get(name='rac_owners'))
        self.assign('rac', 'viewers')
        self.assertEqual(self.client.get('/planning/rac/history/').status_code, 200)
