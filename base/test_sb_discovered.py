from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import Group, User
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.http import JsonResponse
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import path, resolve, reverse

from portal.sqlserver_trial import TrialIsolationMiddleware
from portal.urls import urlpatterns as portal_urls
from .access import ADMIN, ANALYST
from .invitations import invitation_projects
from .models import UserProjectAccess
from .sb_registry import Section, build_sections, check_sections


def supply(request):
    return JsonResponse({'level': request.sb_level, 'groups': list(request.user.groups.values_list('name', flat=True))})


# No namespace or internal permission checks. The host must protect both routes.
urlpatterns = [
    path('planning/supply/', supply),
    path('planning/supply/api/save/', supply),
    *portal_urls,
]


class SectionRegistrationTests(SimpleTestCase):
    configs = {'supply_plan': SimpleNamespace(verbose_name='План поставок', sb_description='Заявки'),
               'new_report': SimpleNamespace(verbose_name='New_Report')}
    entry = ('supply-plan', 'supply_plan', 'planning/supply/')

    def test_registered_apps_have_one_entry_per_module_and_stable_keys(self):
        extra = ('report', 'new_report', 'reports/new/')
        actual = build_sections([('rac-2027', 'rac_plan', 'planning/rac/'), self.entry, extra], self.configs)
        self.assertEqual(list(actual), ['supply_plan', 'new_report'])
        self.assertEqual(actual['supply_plan'], Section('supply_plan', 'План поставок', 'Заявки', '/planning/supply/'))
        self.assertEqual(actual['new_report'].title, 'New report')
        changed = build_sections([('other', 'supply_plan', 'planning/new/')], self.configs)
        self.assertEqual(list(changed), ['supply_plan'])

    def test_invalid_module_collisions_and_nonlocal_links_are_rejected(self):
        for module, route in [
            ('new_report', '//example.org/'), ('new_report', 'planning/../admin/'),
            ('new_report', 'planning/supply/'), ('new_report', 'planning/supply/child/'),
            ('supply_plan', 'planning/duplicate/'), ('rac', 'planning/new/'), ('absent', 'planning/new/'),
        ]:
            with self.subTest(module=module, route=route), self.assertRaises(ImproperlyConfigured):
                build_sections([self.entry, ('other', module, route)], self.configs)

    def test_check_blocks_missing_entry_page_and_reserved_portal_paths(self):
        for route, expected in [('planning/nonexistent-report/', 'base.E001'), ('accounts/', 'base.E002')]:
            section = Section('supply_plan', 'План поставок', '', '/' + route)
            with self.subTest(route=route), patch('base.sb_registry.discovered', return_value={section.code: section}):
                self.assertEqual([issue.id for issue in check_sections(None)], [expected])


@skipUnless(settings.PLANNING_SB_APPS, 'Install Planning first')
@override_settings(ROOT_URLCONF=__name__)
class DiscoveredSectionTests(TestCase):
    section = Section(code='supply_plan', title='План поставок', description='Заявки', path='/planning/supply/')
    api = section.path + 'api/save/'

    def setUp(self):
        registry = patch('base.sb_registry.discovered', return_value={self.section.code: self.section})
        registry.start()
        self.addCleanup(registry.stop)
        self.employee = User.objects.create_user('supply-user')
        self.admin = User.objects.create_superuser('supply-admin')
        self.index = reverse('split_monitoring_index')
        self.tree = reverse('portal_users') + '?project=split_monitoring'

    def assign(self, level, **extra):
        self.client.force_login(self.admin)
        result = self.client.post(self.tree, dict(sb_section=self.section.code, sb_level=level,
                                                  sb_account=self.employee.pk, **extra))
        self.assertEqual(result.status_code, 302)
        self.client.force_login(self.employee)

    def test_section_appears_before_assignment_and_respects_revocation(self):
        self.client.force_login(self.admin)
        tree = self.client.get(self.tree)
        self.assertContains(tree, 'id="sb-supply_plan"', count=1)
        self.assertContains(tree, self.section.title)
        self.assertContains(self.client.get(self.index), 'href="/planning/supply/"', count=1)
        self.assertFalse(self.employee.groups.exists())
        self.assign('viewers')
        self.assertEqual(self.employee.project_access.get(project='split_monitoring').role, ANALYST)
        self.assertContains(self.client.get(self.index), 'Заявки')
        self.assertEqual(self.client.get(self.section.path).json(),
                         {'level': 'viewers', 'groups': ['sb_supply_plan_viewers']})
        self.assertEqual(self.client.post(self.api).status_code, 403)
        project, = invitation_projects(self.employee, '/login/')
        card, = project['sections']
        self.assertEqual(card['title'], self.section.title)
        self.assertEqual(card['role'], 'Чтение')
        self.assertEqual(card['url'], '/login/?next=%2Fplanning%2Fsupply%2F')
        self.assign('editors')
        self.assertEqual(self.client.post(self.api).json(),
                         {'level': 'editors', 'groups': ['sb_supply_plan_editors']})
        self.assign('remove', previous='editors')
        self.assertFalse(self.employee.groups.exists())
        self.assertNotContains(self.client.get(self.index), 'href="/planning/supply/"')
        self.assertEqual(self.client.get(self.section.path).status_code, 403)
        self.assertEqual(self.client.post(self.api).status_code, 403)

    def test_explicit_project_deny_overrides_editor_group(self):
        self.assign('editors')
        self.employee.project_access.filter(project='split_monitoring').update(role='')
        self.assertEqual(self.client.get(self.section.path).status_code, 403)
        self.assertEqual(self.client.post(self.api).status_code, 403)
        self.assertFalse(list(invitation_projects(self.employee, '/login/')))

    def test_preview_uses_the_employee_level_and_rejects_writes(self):
        self.assign('editors')
        self.client.force_login(self.admin)
        self.client.post(reverse('portal_user_preview'),
                         {'user': self.employee.pk, 'preview_project': 'split_monitoring'})
        self.assertEqual(self.client.get(self.section.path).json()['level'], 'editors')
        self.assertEqual(self.client.post(self.api).status_code, 403)
        self.employee.groups.clear()
        self.assertEqual(self.client.get(self.section.path).status_code, 403)

    def test_removed_section_rejects_stale_form(self):
        self.client.force_login(self.admin)
        with patch('base.sb_registry.discovered', return_value={}):
            self.assertNotContains(self.client.get(self.tree), 'id="sb-supply_plan"')
            self.assertNotContains(self.client.get(self.index), 'href="/planning/supply/"')
            result = self.client.post(self.tree, dict(sb_section=self.section.code, sb_level='editors',
                                                       sb_account=self.employee.pk))
            self.assertEqual(result.status_code, 400)
        self.assertFalse(self.employee.project_access.exists())

    def test_sync_creates_only_groups_and_admin_owner_is_temporary(self):
        for _ in range(2):
            call_command('sync_sb_groups')
        names = Group.objects.filter(name__startswith='sb_supply_plan_').values_list('name', flat=True)
        self.assertCountEqual(names, ['sb_supply_plan_viewers', 'sb_supply_plan_editors', 'sb_supply_plan_owners'])
        self.assertFalse(self.employee.groups.exists())
        UserProjectAccess.objects.create(user=self.employee, project='split_monitoring', role=ADMIN)
        self.client.force_login(self.employee)
        data = self.client.get(self.section.path).json()
        self.assertEqual(data['level'], 'owners')
        self.assertIn('sb_supply_plan_owners', data['groups'])
        self.assertFalse(self.employee.groups.exists())
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(self.tree), 'Портал SB · План поставок · Чтение')

    def test_trial_blocks_discovered_api(self):
        request = RequestFactory().get(self.api)
        request.resolver_match = resolve(self.api)
        middleware = TrialIsolationMiddleware(lambda req: None)
        self.assertEqual(middleware.process_view(request, supply, [], {}).status_code, 403)
