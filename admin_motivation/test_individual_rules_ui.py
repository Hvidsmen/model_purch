import importlib.util
import os
from pathlib import Path
from unittest import skipUnless
from django.conf import settings
from django.test import TestCase
from django.urls import reverse
from . import test_individual_rules as fixtures
from .individual_rule_views import RuleForm, recipient_catalog
from .models import DirectorEmployee, CuratorEmployee, Subdivision, MotivationChannelExclusion


class IndividualRulesFormTests(TestCase):
    setUp=fixtures.RuleVersionTests.setUp

    def fields(self,**changes):
        return dict(author='Павлов',kind='Директора',date_from='2026-07-01',excluded_channels=['ДПП'],**changes)

    def make_branch(self,name):
        return Subdivision.all_objects.create(subdivision_key=name,subdivision_name=name,subdivision_global=name,chanel=self.channel)

    def test_single_branch_is_automatic_without_posted_value_and_cannot_be_overridden(self):
        form=RuleForm(self.fields())
        self.assertTrue(form.is_valid(),form.errors)
        self.assertEqual(form.cleaned_data['subdivision'],'Д-Урал')
        self.assertTrue(form.fields['subdivision'].disabled)
        form=RuleForm({**self.fields(),'subdivision':'Чужой филиал'})
        self.assertFalse(form.is_valid());self.assertIn('subdivision',form.errors)
        url=reverse('motivation_individual_rules')
        response=self.client.post(url,{'version':self.version.pk,'revision':self.version.revision,**self.fields()})
        self.assertEqual(response.status_code,302)
        self.version.refresh_from_db()
        self.assertEqual(self.version.individual_rules[0]['subdivision'],'Д-Урал')

    def test_changed_directory_assignment_does_not_silently_retarget_a_rule(self):
        new=self.make_branch('Д-Казань')
        self.employee.subdivisions.set([new])
        form=RuleForm({**self.fields(),'subdivision':'Д-Урал'})
        self.assertFalse(form.is_valid());self.assertIn('subdivision',form.errors)
        self.assertEqual(form.initial['subdivision'],'Д-Казань')

    def test_multiple_branches_offer_only_assignments_and_missing_branch_is_error(self):
        branch=self.make_branch('Д-Казань');self.employee.subdivisions.add(branch)
        form=RuleForm(self.fields())
        self.assertFalse(form.fields['subdivision'].disabled)
        self.assertFalse(form.is_valid());self.assertIn('subdivision',form.errors)
        form=RuleForm({**self.fields(),'subdivision':'Д-Казань'})
        self.assertTrue(form.is_valid(),form.errors)
        form=RuleForm({**self.fields(),'subdivision':'Чужой филиал'})
        self.assertFalse(form.is_valid());self.assertIn('subdivision',form.errors)
        self.assertEqual({v for v,label in form.fields['subdivision'].choices if v},{'Д-Урал','Д-Казань'})

    def test_recipient_kind_and_archived_or_unassigned_people_are_validated(self):
        form=RuleForm({**self.fields(),'kind':'Кураторы'})
        self.assertFalse(form.is_valid());self.assertIn('author',form.errors)
        DirectorEmployee.objects.create(full_name='Без привязки')
        form=RuleForm({**self.fields(),'author':'Без привязки'})
        self.assertFalse(form.is_valid());self.assertIn('subdivision',form.errors)
        self.employee.is_archived=True;self.employee.save()
        form=RuleForm(self.fields());self.assertFalse(form.is_valid())

    def test_curators_keep_physical_branches_even_when_directory_branch_is_merged(self):
        curator=CuratorEmployee.objects.create(full_name='Куратор')
        branch=self.make_branch('Физический филиал');branch.merged_into=self.branch;branch.save()
        curator.assigned_subdivisions().add(self.branch,branch)
        people=recipient_catalog()['Кураторы']
        self.assertEqual(people[0]['branches'],['Д-Урал','Физический филиал'])
        form=RuleForm({**self.fields(),'author':'Куратор','kind':'Кураторы','subdivision':'Физический филиал'})
        self.assertTrue(form.is_valid(),form.errors)

    def test_dpp_is_offered_even_if_branch_channel_directory_has_only_dealer(self):
        self.channel.chanel_name='Дилерский';self.channel.save()
        MotivationChannelExclusion.objects.all().delete()
        MotivationChannelExclusion.objects.create(coefficient_type='Директора',value='Дополнительный',enabled=False)
        form=RuleForm(self.fields())
        channels={value for value,label in form.fields['excluded_channels'].choices}
        self.assertTrue({'ДПП','Дилерский','Дополнительный'}<=channels)
        self.assertTrue(form.is_valid(),form.errors)
        form=RuleForm({**self.fields(),'extra_channels':'Спец;ДПП\nспец, B2B'})
        self.assertTrue(form.is_valid(),form.errors)
        self.assertEqual(form.cleaned_data['excluded_channels'],['ДПП','СПЕЦ','B2B'])

    def test_extra_channels_are_saved_and_available_on_subsequent_edit(self):
        url=reverse('motivation_individual_rules')
        response=self.client.post(url,{'version':self.version.pk,'revision':self.version.revision,**self.fields(),'extra_channels':'Спец'})
        self.assertEqual(response.status_code,302)
        self.version.refresh_from_db();rule=self.version.individual_rules[0]
        page=self.client.get(url,{'version':self.version.pk,'edit':rule['id']})
        self.assertEqual(page.context['form'].initial['date_from'],'2026-07-01')
        self.assertIn(('СПЕЦ','СПЕЦ'),page.context['form'].fields['excluded_channels'].choices)
        self.assertContains(page,'Сохранить изменения')

    def test_page_can_open_recipient_from_link_and_shows_scoped_branch_and_errors(self):
        url=reverse('motivation_individual_rules')
        page=self.client.get(url,{'version':self.version.pk,'author':'Павлов','kind':'Директора'})
        self.assertEqual(page.context['form'].initial['subdivision'],'Д-Урал')
        self.assertContains(page,'Подставлено из привязок сотрудника')
        self.assertContains(page,'individual_rules.css')
        self.assertContains(page,'individual-recipient-catalog')
        page=self.client.post(url,{'version':self.version.pk,'revision':self.version.revision,**self.fields(),'date_to':'2025-01-01'})
        self.assertEqual(page.status_code,200)
        self.assertContains(page,'Окончание раньше начала')
        self.assertContains(page,'individual-recipient-catalog')


@skipUnless(os.environ.get('RUN_BROWSER_TESTS')=='1' and importlib.util.find_spec('playwright'),'Optional Chromium UI test')
class IndividualRulesBrowserTests(TestCase):
    setUp=fixtures.RuleVersionTests.setUp

    def test_recipient_dependencies_channels_search_checkbox_size_and_mobile(self):
        from playwright.sync_api import sync_playwright,expect
        curator=CuratorEmployee.objects.create(full_name='Куратор Первый')
        curator.assigned_subdivisions().add(self.branch)
        other=Subdivision.all_objects.create(subdivision_key='Д-Казань',subdivision_name='Д-Казань',subdivision_global='Д-Казань',chanel=self.channel)
        second=DirectorEmployee.objects.create(full_name='Директор с двумя филиалами');second.subdivisions.add(self.branch,other)
        from .models import Goods
        for name in ('1. RAC','2. VRF','2. VRF ACC','3. PROF ACC','4. VENT'):
            Goods.objects.create(goods_key='ui-'+name,planning_group_sales=name,group='Группа',brand='Марка')
        response=self.client.get(reverse('motivation_individual_rules'),{'version':self.version.pk,'author':'Павлов'})
        html=response.content.decode();start=html.index('<section class="content pgr-page ir-page">');end=html.index('</section><script src=',start)+len('</section>')
        css='\n'.join((Path(settings.BASE_DIR)/'admin_motivation/static/admin_motivation'/name).read_text() for name in ('planning_group_rules.css','individual_rules.css'))
        script=(Path(settings.BASE_DIR)/'admin_motivation/static/admin_motivation/individual_rules.js').read_text()
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or '/usr/bin/chromium',headless=True)
            try:
                page=browser.new_page(viewport={'width':1440,'height':1100});errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
                page.set_content('<style>body{font:14px system-ui;margin:0;background:#f5f6fa}'+css+'</style>'+html[start:end])
                page.add_script_tag(content=script)
                expect(page.locator('#id_subdivision')).to_have_value('Д-Урал')
                expect(page.locator('#id_subdivision')).to_be_disabled()
                self.assertEqual(page.locator('#individual-rule-form').evaluate("form => new FormData(form).getAll('subdivision')"),['Д-Урал'])
                expect(page.get_by_label('ДПП',exact=True)).to_be_visible()
                page.get_by_label('ДПП',exact=True).check()
                check=page.get_by_label('ДПП',exact=True).bounding_box()
                self.assertLessEqual(check['width'],20);self.assertLessEqual(check['height'],20)
                page.locator('#ir-group-search').fill('VRF')
                expect(page.locator('[data-selection=groups] [data-choice]:visible')).to_have_count(2)
                page.get_by_label('2. VRF',exact=True).check()
                page.locator('#ir-group-search').fill('')
                page.locator('#id_author').select_option('Директор с двумя филиалами')
                expect(page.locator('#id_subdivision')).to_be_enabled()
                expect(page.locator('#id_subdivision option')).to_have_count(3)
                page.locator('#id_subdivision').select_option('Д-Казань')
                self.assertEqual(page.locator('#individual-rule-form').evaluate("form => new FormData(form).getAll('subdivision')"),['Д-Казань'])
                page.locator('#id_author').select_option('Павлов')
                expect(page.locator('#id_subdivision')).to_have_value('Д-Урал')
                page.screenshot(path='/tmp/individual-rules-desktop.png',full_page=True)
                page.locator('#id_kind').select_option('Кураторы')
                expect(page.locator('#id_author option')).to_have_count(2)
                page.locator('#id_author').select_option('Куратор Первый')
                expect(page.locator('#id_subdivision')).to_have_value('Д-Урал')
                expect(page.locator('#id_subdivision')).to_be_disabled()
                page.set_viewport_size({'width':390,'height':900})
                self.assertTrue(page.evaluate('document.documentElement.scrollWidth<=innerWidth'))
                page.screenshot(path='/tmp/individual-rules-mobile.png',full_page=True)
                self.assertEqual(errors,[])
            finally:browser.close()
