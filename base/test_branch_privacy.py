from io import BytesIO
from urllib.parse import quote
from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse
from openpyxl import Workbook, load_workbook
from admin_motivation import models as m
from admin_motivation import test_report_structure as fixture
from .access import BRANCH_DIRECTOR
from .branch_aliases import BRANCH, LABEL, collect
from .branch_privacy import Aliases
from .models import PortalReportGroup, MotivationReportAccess


class BranchPrivacyTests(TestCase):
    setUp = fixture.DistributionSourceTests.setUp

    def test_rights_and_preview(self):
        group = Group.objects.create(name='Директора Д-Ростов')
        scope = PortalReportGroup.objects.create(group=group,portal_role=BRANCH_DIRECTOR)
        scope.subdivisions.add(self.region)
        director = User.objects.create_user('domain\\ivan.sim', first_name='Павел',
                                            last_name='Симонов', email='pavel@example.org')
        director.groups.add(group)
        politician = User.objects.create_user('politician-login', first_name='Анна', last_name='Ветрова')
        MotivationReportAccess.objects.create(user=politician, subdivision=self.region, deal_author='Ветрова Анна')
        page = self.client.get(reverse('portal_users'), {'edit':director.pk})
        self.assertContains(page, LABEL)
        for word in ('Симонов','Павел','ivan.sim','pavel@example.org','Ростов','Ветрова','politician-login'):
            self.assertNotContains(page,word)
        self.client.post(reverse('portal_user_preview'),{'user':director.pk})
        page = self.client.get('/')
        self.assertContains(page,'Просмотр как Сотрудник')
        self.assertNotContains(page,'Симонов')
        director.refresh_from_db()
        self.assertEqual(director.last_name,'Симонов')

    def test_directories_and_distribution(self):
        for model in (m.DirectorEmployee, m.PoliticianEmployee, m.CuratorEmployee):
            person = model.objects.create(full_name='Фамилия '+model.__name__)
            person.subdivisions.add(self.region)
        m.SalesEmployee.objects.create(subdivision=self.region,full_name='Отдел Продаж')
        batch = m.PremiumDistribution.objects.create(subdivision=self.region,year=2026,period=1,
            shareholder_calculation=self.run, currency='USD', rows=[{'author':'Редкий Автор'}])
        m.PremiumDistributionEvent.objects.create(distribution=batch,revision=1,action='create',
            snapshot={'rows':[{'author':'Бывший Автор'}]})
        names = collect()
        for name in ('Фамилия DirectorEmployee','Фамилия PoliticianEmployee','Фамилия CuratorEmployee',
                     'Отдел Продаж','Редкий Автор','Бывший Автор'):
            self.assertIn(name,names)
        self.assertNotIn('Д-Москва',names)
        aliases = Aliases(names)
        self.assertNotIn(quote(BRANCH),aliases.mask('?branch='+quote(BRANCH)))
        book = Workbook()
        book.active.append([BRANCH,'Бывший Автор','Д-Москва',123.45])
        buf = BytesIO()
        book.save(buf)
        result = load_workbook(BytesIO(aliases.spreadsheet(buf.getvalue())))
        self.assertEqual(next(result.active.values),(LABEL,names['Бывший Автор'],'Д-Москва',123.45))

    def test_report_and_reverse_filter(self):
        from admin_motivation.services.report_read_models import rebuild
        rebuild(self.run)
        names = collect()
        author = self.run.chunks.get(dataset='report_pol').payload[0]['АвторСделки']
        self.assertIn(author,names)
        from django.http import QueryDict
        params = QueryDict(mutable=True)
        params.setlist('subdivision',[LABEL,'Д-Москва'])
        params['author']=names[author]
        restored = Aliases(names).params(params)
        self.assertEqual(restored.getlist('subdivision'),[BRANCH,'Д-Москва'])
        self.assertEqual(restored['author'],author)
        url = reverse('motivation_shareholder_report',args=[self.run.pk,'team'])
        page = self.client.get(url,{'subdivision': LABEL, 'author':names[author], 'period':'1'})
        self.assertContains(page,LABEL)
        self.assertNotContains(page,BRANCH)
        self.assertNotContains(page,author)

    def test_editing_masked_directory_keeps_identity_and_personnel_number(self):
        person = m.SalesEmployee.objects.create(subdivision=self.region,full_name='Акимов Андрей',
                                                 personnel_number='78888')
        url = reverse('motivation_sales_employees')+'?employee='+str(person.pk)
        page = self.client.get(url)
        self.assertNotContains(page, 'Акимов')
        self.assertNotContains(page, '78888')
        names = collect()
        result = self.client.post(url, {'full_name':names[person.full_name],
                                        'personnel_number':names['78888'],'subdivision':self.region.pk})
        self.assertEqual(result.status_code,302)
        person.refresh_from_db()
        self.assertEqual((person.full_name, person.personnel_number),('Акимов Андрей','78888'))
        with self.settings(MASK_MOTIVATION_BRANCH=False):
            page = self.client.get(url)
            self.assertContains(page,'Акимов Андрей')
            self.assertContains(page,BRANCH)

    def test_saved_distribution_and_xlsx(self):
        from admin_motivation.services import distribution_sources
        batch = distribution_sources.create(self.user,self.run,self.region,1,'USD')
        url = reverse('motivation_distribution_detail',args=[batch.pk])
        name = next(row['author'] for row in batch.rows if row['author'])
        result = self.client.get(url)
        self.assertContains(result,LABEL)
        self.assertNotContains(result,name)
        self.assertNotContains(result,BRANCH)
        from admin_motivation.services import premium_distribution as allocation
        for action in ('confirm_kpi','go_policies','complete'):
            changes={r['id']:{'amount':r['amount'],'comment':''} for r in batch.rows}
            batch=allocation.update(self.user,batch.pk,batch.revision,changes,action=action)
        result = self.client.get(url,{'export':'xlsx'})
        self.assertEqual(result.status_code,200)
        book = load_workbook(BytesIO(b''.join(result.streaming_content)))
        content = str([list(sheet.values) for sheet in book])
        self.assertNotIn(name,content)
        self.assertNotIn(BRANCH,content)
        self.assertIn('Сотрудник ',content)
