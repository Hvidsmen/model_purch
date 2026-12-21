from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from .access import ADMIN, ANALYST
from .models import UserProjectAccess


@skipUnless('sales_planning' in settings.PLANNING_SB_APPS, 'Install Planning with sales_planning first')
class SalesPlanningPortalTests(TestCase):
    sales = '/planning/sales/'

    def setUp(self):
        self.user = User.objects.create_user('sales-employee')
        self.client.force_login(self.user)
        self.index = reverse('split_monitoring_index')
        self.tree = reverse('portal_users') + '?project=split_monitoring'
        # Exercise the actual Planning routes and identity checks, without a SQL release.
        for stub in (
            patch('sales_planning.sales_db.connect', side_effect=AssertionError('Unexpected SQL connection')),
            patch('sales_planning.sales_release.ensure'),
            patch('sales_planning.server.basis', 'test-release', create=True),
            patch('sales_planning.director_forms.close_due'),
        ):
            stub.start()
            self.addCleanup(stub.stop)

    def grant(self, role=ANALYST):
        return UserProjectAccess.objects.create(user=self.user, project='split_monitoring', role=role)

    def join(self, name):
        group, _ = Group.objects.get_or_create(name=name)
        self.user.groups.add(group)
        return group

    def session(self):
        response = self.client.get(self.sales + 'api/session')
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['login'], self.user.username)
        return data

    def assert_sales_forbidden(self):
        for route in ('', 'api/session', 'forms', 'annual', 'cycle', 'assets/navigation.js'):
            with self.subTest(route=route):
                self.assertEqual(self.client.get(self.sales + route).status_code, 403)
        self.assertEqual(self.client.post(self.sales + 'api/save').status_code, 403)

    def test_sales_role_without_sb_project_is_denied(self):
        # The separate DA sales model must not grant access to SB.
        UserProjectAccess.objects.create(user=self.user, project='sales_planning', role=ADMIN)
        self.join('sales_editors')
        self.assertEqual(self.client.get(self.index).status_code, 403)
        self.assert_sales_forbidden()

    def test_sb_project_without_sales_role_is_denied(self):
        self.grant()
        self.assertNotContains(self.client.get(self.index), f'href="{self.sales}"')
        self.assert_sales_forbidden()

    def test_admin_owner_access_is_request_scoped(self):
        portal_admin = self.join(ADMIN)
        self.assertTrue(self.session()['admin'])
        self.assertEqual(list(self.user.groups.all()), [portal_admin])
        self.user.groups.remove(portal_admin)
        grant = self.grant(ADMIN)
        self.assertTrue(self.session()['admin'])
        self.assertFalse(self.user.groups.exists())
        grant.role = ANALYST
        grant.save()
        self.assertEqual(self.client.get(self.sales + 'api/session').status_code, 403)

    def test_admin_keeps_explicit_roles(self):
        self.grant(ADMIN)
        editor = self.join('sales_editors')
        product = self.join('sales_products')
        data = self.session()
        self.assertTrue(data['admin'])
        self.assertTrue(data['commercial'])
        self.assertTrue(data['product'])
        self.assertCountEqual(self.user.groups.all(), [editor, product])

    def test_preview_uses_employee_permissions_and_blocks_writes(self):
        self.grant()
        actor = User.objects.create_superuser('sales-preview-admin')
        self.client.force_login(actor)
        response = self.client.post(reverse('portal_user_preview'),
                                    {'user': self.user.pk, 'preview_project': 'split_monitoring'})
        self.assertRedirects(response, self.index)
        self.assertEqual(self.client.get(self.sales + 'api/session').status_code, 403)
        self.join('sales_editors')
        data = self.session()
        self.assertTrue(data['commercial'])
        self.assertFalse(data['admin'])
        self.assertEqual(self.client.post(self.sales + 'api/save').status_code, 403)
        self.assertEqual(self.client.session['_auth_user_id'], str(actor.pk))

    def test_tree_grants_changes_and_revokes_general_access(self):
        actor = User.objects.create_superuser('sales-tree-admin')
        self.client.force_login(actor)
        self.assertContains(self.client.get(self.tree), 'id="sb-sales"')

        def assign(level, **extra):
            self.client.force_login(actor)
            result = self.client.post(self.tree, dict(sb_section='sales', sb_level=level,
                                                      sb_account=self.user.pk, **extra))
            self.assertEqual(result.status_code, 302)
            self.client.force_login(self.user)

        assign('viewers')
        self.assertEqual(self.user.project_access.get(project='split_monitoring').role, ANALYST)
        self.assertEqual(list(self.user.groups.values_list('name', flat=True)), ['sales_viewers'])
        page = self.client.get(self.index)
        self.assertContains(page, 'Планирование продаж')
        self.assertContains(page, f'href="{self.sales}"')
        self.assertEqual(self.client.get(self.sales).status_code, 200)
        data = self.session()
        self.assertTrue(data['wide'])
        self.assertFalse(data['commercial'])
        self.assertFalse(data['admin'])
        self.assertEqual(self.client.post(self.sales + 'api/save').status_code, 403)
        assign('editors')
        self.assertEqual(list(self.user.groups.values_list('name', flat=True)), ['sales_editors'])
        data = self.session()
        self.assertTrue(data['commercial'])
        self.assertFalse(data['admin'])
        assign('remove', previous='editors')
        self.assertFalse(self.user.groups.exists())
        self.assertEqual(self.client.get(self.sales).status_code, 403)

    def test_branch_director_can_only_open_assigned_forms(self):
        self.grant()
        self.join('sales_branch:Филиал А')
        self.assertContains(self.client.get(self.index), f'href="{self.sales}"')
        forms = self.sales + 'forms'
        self.assertRedirects(self.client.get(self.sales), forms)
        self.assertEqual(self.client.get(forms, {'branch': 'Филиал Б'}).status_code, 403)
        data = self.session()
        self.assertEqual(data['branches'], ['Филиал А'])
        self.assertFalse(data['wide'])
        self.assertFalse(self.user.groups.filter(name='sales_viewers').exists())

    def test_special_groups_open_their_own_sections(self):
        self.grant()
        for role, target in [('sales_finance', 'cycle'), ('sales_category:VRF', 'cycle'),
                             ('sales_channel:dealer', 'annual'), ('sales_pm:rac', 'annual')]:
            with self.subTest(role=role):
                group = self.join(role)
                self.assertContains(self.client.get(self.index), f'href="{self.sales}"')
                self.assertRedirects(self.client.get(self.sales), self.sales + target, fetch_redirect_response=False)
                self.assertEqual(self.client.get(self.sales + 'forms').status_code, 403)
                self.user.groups.remove(group)

    def test_product_role_keeps_its_own_scope(self):
        self.grant()
        product = self.join('sales_products')
        self.join('sales_viewers')
        self.assertTrue(self.session()['product'])
        self.client.force_login(User.objects.create_superuser('sales-role-admin'))
        response = self.client.post(self.tree, {'sb_section': 'sales', 'sb_level': 'remove',
                                               'sb_account': self.user.pk, 'previous': 'viewers'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(list(self.user.groups.all()), [product])
        self.assertContains(self.client.get(self.tree), 'Специальные группы')
        self.client.force_login(self.user)
        self.assertContains(self.client.get(self.index), f'href="{self.sales}"')
        self.assertRedirects(self.client.get(self.sales), self.sales + 'models')
        data = self.session()
        self.assertTrue(data['product'])
        self.assertFalse(data['wide'])
        self.assertFalse(data['commercial'])
        self.assertEqual(self.client.get(self.sales + 'forms').status_code, 403)
