from django.test import TestCase
from django.urls import reverse
from django.contrib.auth.models import User
from base.testing import authorize_admin
from .models import PoliticianEmployee


class PoliticianDeleteTests(TestCase):
    def setUp(self):
        authorize_admin(self.client)
        self.user=User.objects.create_user(username='politician-account')
        self.person=PoliticianEmployee.objects.create(full_name='Политик для удаления',user=self.user)
        self.url=reverse('motivation_politicians')

    def test_delete_requires_confirmation_and_is_reversible(self):
        self.assertContains(self.client.get(self.url),'Удалить')
        self.client.post(self.url,{'action':'delete','employee':self.person.pk})
        self.person.refresh_from_db();self.assertFalse(self.person.is_archived)
        self.client.post(self.url,{'action':'delete','employee':self.person.pk,'confirm':'yes'})
        self.person.refresh_from_db();self.assertTrue(self.person.is_archived)
        self.assertNotContains(self.client.get(self.url),self.person.full_name)
        self.assertContains(self.client.get(self.url,{'archived':'1'}),self.person.full_name)
        self.assertEqual(self.person.user_id,self.user.pk)
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())
        self.client.post(self.url,{'action':'restore','employee':self.person.pk,'confirm':'yes'})
        self.person.refresh_from_db();self.assertFalse(self.person.is_archived)
        self.assertContains(self.client.get(self.url),self.person.full_name)

    def test_get_does_not_delete_and_unauthorized_post_is_denied(self):
        self.client.get(self.url,{'action':'delete','employee':self.person.pk,'confirm':'yes'})
        self.person.refresh_from_db();self.assertFalse(self.person.is_archived)
        self.client.force_login(User.objects.create_user(username='no-directory-access'))
        self.assertEqual(self.client.post(self.url,{'action':'delete','employee':self.person.pk,'confirm':'yes'}).status_code,403)
        self.person.refresh_from_db();self.assertFalse(self.person.is_archived)
