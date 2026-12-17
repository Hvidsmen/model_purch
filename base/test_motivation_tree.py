from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse
from admin_motivation import models as m
from .access import BRANCH_DIRECTOR, POLITICIAN
from .models import PortalReportGroup, UserProjectAccess


class TreeTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser('tree-admin'))
        self.url = reverse('portal_users') + '?project=motivation'
        self.branch = m.Subdivision.objects.create(subdivision_key='Д-Тест', subdivision_name='Д-Тест',
            chanel=m.Chanel.objects.create(chanel_name='Канал тест'))
        self.person = m.PoliticianEmployee.objects.create(full_name='Орлов Илья', deal_author='Орлов Илья П.')
        self.person.subdivisions.add(self.branch)

    def test_directory_search_and_save(self):
        page = self.client.get(reverse('portal_users'), {'project':'motivation', 'q':'орлов'})
        self.assertContains(page, 'Орлов Илья')
        self.assertContains(page, 'Д-Тест')
        self.assertTrue(page.context['tree_open'])
        self.assertNotContains(page, 'Центральный офис')
        link = page.context['tree_nodes'][0]['blocks'][0]['items'][0]['url']
        url = reverse('portal_users') + link.split('#')[0]
        form = self.client.get(url).context['form']
        self.assertEqual(form['report_subdivision'].value(), self.branch.pk)
        self.assertEqual(form['motivation_role'].value(), POLITICIAN)
        response = self.client.post(url, dict(username='domain\\orlov', is_active='on',
            motivation_role=POLITICIAN, report_subdivision=self.branch.pk, report_author=self.person.deal_author))
        self.assertEqual(response.status_code, 302)
        self.person.refresh_from_db()
        self.assertEqual(self.person.user.username, 'domain\\orlov')
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertContains(self.client.get(self.url+'&view=roles'), 'domain\\orlov')
        self.assertNotContains(self.client.get(self.url), 'Предоставить доступ')

    def test_director_and_multi_branch(self):
        group = Group.objects.create(name='Управление тест')
        scope = PortalReportGroup.objects.create(group=group, portal_role=BRANCH_DIRECTOR)
        scope.subdivisions.add(self.branch)
        form = self.client.get(self.url+'&branch=%s&add_role=Директор' % self.branch.pk).context['form']
        self.assertEqual(form.initial['groups'], [group.pk])
        actor = User.objects.create_user('chief', first_name='Антон', last_name='Иванов')
        actor.groups.add(group)
        director = m.DirectorEmployee.objects.create(full_name='Иванов Антон')
        director.subdivisions.add(self.branch)
        second = m.Subdivision.objects.create(subdivision_key='Д-Два', subdivision_name='Д-Два', chanel=self.branch.chanel)
        scope.subdivisions.add(second)
        self.assertContains(self.client.get(self.url), 'chief', count=2)
        self.assertContains(self.client.get(self.url+'&view=roles'), 'chief', count=1)
        self.assertNotContains(self.client.get(self.url), 'person=director-')

    def test_mask_and_archive(self):
        branch = m.Subdivision.objects.create(subdivision_key='Д-Ростов', subdivision_name='Д-Ростов', chanel=self.branch.chanel)
        m.BackOfficeEmployee.objects.create(full_name='Секретов Василий', subdivision=branch)
        m.SalesEmployee.objects.create(full_name='Архивный Иван', subdivision=branch, is_archived=True)
        page = self.client.get(self.url)
        self.assertNotContains(page, 'Д-Ростов')
        self.assertNotContains(page, 'Секретов')
        self.assertNotContains(page, 'Архивный')
        self.assertContains(page, 'Филиал А')

    def test_existing_account_link_only_on_save(self):
        user = User.objects.create_user('domain\\existing')
        url = self.url + f'&person=politician-{self.person.pk}&branch={self.branch.pk}&edit={user.pk}'
        self.assertContains(self.client.get(url), 'При сохранении сотрудник')
        self.person.refresh_from_db()
        self.assertIsNone(self.person.user_id)
        result = self.client.post(url, dict(user=user.pk, is_active='on', motivation_role=POLITICIAN,
            report_subdivision=self.branch.pk, report_author=self.person.deal_author))
        self.assertEqual(result.status_code, 302)
        self.person.refresh_from_db()
        self.assertEqual(self.person.user_id, user.pk)
        self.assertTrue(UserProjectAccess.objects.filter(user=user, role=POLITICIAN).exists())

    def test_leader_group_created_on_save_only_and_reused(self):
        from .access import DEPUTY_DIRECTOR, role_for
        from .report_access import politician_scope
        director = m.DirectorEmployee.objects.create(full_name='Иванов Антон')
        director.subdivisions.add(self.branch)
        url = self.url + f'&person=director-{director.pk}&branch={self.branch.pk}'
        self.assertContains(self.client.get(url), 'назначится автоматически')
        self.assertEqual(self.client.post(url, {'motivation_role': BRANCH_DIRECTOR}).status_code, 200)
        self.assertFalse(PortalReportGroup.objects.filter(subdivisions=self.branch).exists())
        for login, role in [('one', BRANCH_DIRECTOR), ('two', BRANCH_DIRECTOR), ('three', DEPUTY_DIRECTOR)]:
            if login != 'one':
                url = self.url + f'&branch={self.branch.pk}&add_role={role}'
            username = 'domain\\' + login
            response = self.client.post(url, dict(username=username, first_name='Антон', last_name='Иванов',
                                                   is_active='on', motivation_role=role))
            self.assertEqual(response.status_code, 302)
            user = User.objects.get(username=username)
            self.assertEqual(user.groups.get().name, 'Д-Тест · ' + role)
            self.assertEqual(role_for(user, 'motivation'), role)
            self.assertIsNone(role_for(user, 'purchases'))
            self.assertEqual(politician_scope(user)['subdivision'], ['Д-Тест'])
        self.assertEqual(PortalReportGroup.objects.filter(subdivisions=self.branch).count(), 2)

    def test_leader_group_never_expands_to_other_branches(self):
        other = m.Subdivision.objects.create(subdivision_key='Д-Два', subdivision_name='Д-Два', chanel=self.branch.chanel)
        group = Group.objects.create(name='Д-Тест · Директор')
        scope = PortalReportGroup.objects.create(group=group, portal_role=BRANCH_DIRECTOR)
        scope.subdivisions.add(self.branch, other)
        url = self.url + f'&branch={self.branch.pk}&add_role={BRANCH_DIRECTOR}'
        data = dict(username=r'domain\chief', is_active='on', motivation_role=BRANCH_DIRECTOR)
        self.assertEqual(self.client.post(url, dict(data, groups=[group.pk])).status_code, 200)
        self.assertEqual(self.client.post(url, data).status_code, 302)
        user = User.objects.get(username=data['username'])
        self.assertNotEqual(user.groups.get(), group)
        self.assertEqual(list(user.groups.get().portal_scope.subdivisions.all()), [self.branch])
        self.assertEqual(scope.subdivisions.count(), 2)
        self.assertEqual(self.client.post(self.url, dict(data, username=r'domain\other')).status_code, 200)
        self.assertFalse(User.objects.filter(username=r'domain\other').exists())
