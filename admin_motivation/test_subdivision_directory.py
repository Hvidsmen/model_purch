from django.test import TestCase
from django.urls import reverse
from base.testing import authorize_admin
from .models import Chanel, Subdivision


class SubdivisionDirectoryTests(TestCase):
    def setUp(self):
        authorize_admin(self.client)
        channel = Chanel.objects.create(chanel_name='Канал справочника')
        self.branch = Subdivision.objects.create(subdivision_key='dir-main', subdivision_name='Д-Москва', subdivision_global='Москва', chanel=channel)
        self.merged = Subdivision.all_objects.create(subdivision_key='dir-merged', subdivision_name='Термотрейд', subdivision_global='ТТ', chanel=channel, merged_into=self.branch)
        self.url = reverse('motivation_subdivision_directory')

    def test_directory_includes_merged_branches_and_navigation(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'dir-main')
        self.assertContains(response, 'dir-merged')
        self.assertContains(response, 'Термотрейд')
        self.assertContains(response, 'Объединено с')
        self.assertContains(response, 'href="'+self.url+'"')

    def test_search_by_source_key_and_no_writes(self):
        response = self.client.get(self.url, {'q': 'dir-merged'})
        self.assertEqual([row.pk for row in response.context['subdivisions']], [self.merged.pk])
        self.assertEqual(self.client.post(self.url, {}).status_code, 200)

    def test_create_with_name_defaults_and_channel(self):
        response=self.client.post(self.url,{'subdivision_name':'Д-Новый','chanel':self.branch.chanel_id})
        self.assertRedirects(response,self.url)
        branch=Subdivision.objects.get(subdivision_key='Д-Новый')
        self.assertEqual(branch.subdivision_global,'Д-Новый')
        self.assertEqual(branch.chanel,self.branch.chanel)
        self.assertIsNone(branch.merged_into)

    def test_duplicate_key_including_merged_case_and_spaces_is_rejected(self):
        before=Subdivision.all_objects.count()
        response=self.client.post(self.url,{'subdivision_name':'Другой','subdivision_key':'  DIR-MERGED  ','chanel':self.branch.chanel_id})
        self.assertContains(response,'уже существует')
        self.assertEqual(Subdivision.all_objects.count(),before)

    def test_explicit_fields_and_invalid_channel(self):
        response=self.client.post(self.url,{'subdivision_name':'Новое','subdivision_key':'new-key','subdivision_global':'Глобальное','chanel':self.branch.chanel_id})
        self.assertEqual(response.status_code,302)
        self.assertEqual(Subdivision.objects.get(subdivision_key='new-key').subdivision_global,'Глобальное')
        before=Subdivision.all_objects.count()
        response=self.client.post(self.url,{'subdivision_name':'Ошибка','chanel':'999999'})
        self.assertEqual(response.status_code,200)
        self.assertEqual(Subdivision.all_objects.count(),before)

    def test_non_editor_cannot_create(self):
        from django.contrib.auth.models import User
        self.client.force_login(User.objects.create_user(username='no-editor'))
        before=Subdivision.all_objects.count()
        response=self.client.post(self.url,{'subdivision_name':'Нет доступа','chanel':self.branch.chanel_id})
        self.assertEqual(response.status_code,403)
        self.assertEqual(Subdivision.all_objects.count(),before)
