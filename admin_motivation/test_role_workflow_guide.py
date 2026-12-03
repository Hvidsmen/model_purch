import os
from unittest import skipUnless
from unittest.mock import patch
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from base.models import UserProjectAccess
from base.access import ADMIN,MODELER,DIRECTOR,FINANCIER,BRANCH_DIRECTOR,DEPUTY_DIRECTOR,POLITICIAN,SALES,CURATOR,MOTIVATION_VIEWER
from base.testing import authorize_admin


class RoleWorkflowGuideTests(TestCase):
    def setUp(self):
        self.admin=authorize_admin(self.client)
        self.url=reverse('motivation_calculation_guide')

    def user(self,role):
        user=User.objects.create_user('role-'+str(User.objects.count()))
        UserProjectAccess.objects.create(user=user,project='motivation',role=role)
        self.client.force_login(user)
        return user

    def test_project_roles_get_their_own_guidance_without_live_data(self):
        for role in (ADMIN,MODELER,DIRECTOR,FINANCIER,BRANCH_DIRECTOR,DEPUTY_DIRECTOR,POLITICIAN,SALES,CURATOR,MOTIVATION_VIEWER):
            with self.subTest(role=role):
                self.user(role)
                with patch('admin_motivation.conns.connect_database',side_effect=AssertionError('Live SQL')):
                    response=self.client.get(self.url)
                self.assertEqual(response.status_code,200)
                guide=response.context['role_workflow'];self.assertEqual(guide['role'],role)
                self.assertEqual(len(guide['steps']),7)
                self.assertContains(response,'Ваши действия')
                urls=[a['url'] for a in guide['actions']]
                if role not in (ADMIN,FINANCIER):self.assertNotIn(reverse('motivation_fao_review'),urls)
                if role not in (ADMIN,MODELER):self.assertNotIn(reverse('global_coeff_admin_motivation'),urls)
                if role in (POLITICIAN,SALES,CURATOR,DEPUTY_DIRECTOR,MOTIVATION_VIEWER):
                    self.assertNotIn(reverse('motivation_distributions'),urls)
                if role in (POLITICIAN,SALES,CURATOR,DEPUTY_DIRECTOR,BRANCH_DIRECTOR):
                    self.assertTrue(guide['needs_scope'])
                self.assertIn(self.client.post(self.url,{}).status_code,(403,405))

    def test_director_distribution_link_requires_assigned_scope(self):
        self.user(BRANCH_DIRECTOR)
        response=self.client.get(self.url)
        self.assertNotIn('distribution',[step['key'] for step in response.context['role_workflow']['steps'] if step['active']])
        with patch('admin_motivation.services.premium_distribution.branches',return_value=['Д-Питер']),patch('admin_motivation.services.shareholder_access.can_view',return_value=True):
            response=self.client.get(self.url)
        guide=response.context['role_workflow']
        self.assertIn(reverse('motivation_distributions'),[a['url'] for a in guide['actions']])
        self.assertFalse(guide['needs_scope'])

    def test_guide_uses_motivation_project_role_and_denies_anonymous(self):
        self.user(FINANCIER)
        response=self.client.get(self.url)
        self.assertEqual(response.context['role_workflow']['role'],FINANCIER)
        self.assertContains(response,'Проверка и закрытие выплат')
        self.client.logout();self.assertEqual(self.client.get(self.url).status_code,302)

    @skipUnless(os.environ.get('RUN_BROWSER_TESTS')=='1','Optional Chromium check')
    def test_browser_desktop_mobile_and_action_links(self):
        from urllib.parse import urlparse
        from django.contrib.staticfiles import finders
        from playwright.sync_api import sync_playwright
        html=self.client.get(self.url).content.decode()
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path='/usr/bin/chromium',args=['--no-sandbox'])
            page=browser.new_page();errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
            def serve(route):
                path=urlparse(route.request.url).path
                if path.startswith('/static/'):
                    file=finders.find(path[len('/static/'):]);route.fulfill(path=file) if file else route.fulfill(status=404)
                else:route.fulfill(body=html,content_type='text/html')
            page.route('**/*',serve)
            for width in (1440,390):
                page.set_viewport_size(dict(width=width,height=1000));page.goto('http://testserver'+self.url)
                self.assertEqual(page.locator('.rg-step').count(),7)
                self.assertEqual(page.locator('.rg-step-active').count(),7)
                self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'),width)
                self.assertTrue(page.locator('.rg-actions a').first.is_visible())
                self.assertTrue(page.locator('.rg-step h3').evaluate_all('(nodes)=>nodes.every(e=>e.scrollWidth<=e.clientWidth+1)'))
            self.assertEqual(errors,[]);browser.close()
