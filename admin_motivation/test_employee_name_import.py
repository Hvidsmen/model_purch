from io import BytesIO
from unittest.mock import patch
from django.test import TestCase
from django.urls import reverse
from django.contrib.auth.models import User,Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.exceptions import ValidationError
from openpyxl import Workbook
from base.testing import authorize_admin
from base.access import MODELER,POLITICIAN,SALES,ensure_roles
from .models import BackOfficeEmployee,Chanel,Subdivision,DirectorEmployee,SalesEmployee,PoliticianEmployee,EmployeeDirectoryImport
from .services import employee_name_import as service


class EmployeeNameImportTests(TestCase):
    def setUp(self):
        self.user=authorize_admin(self.client)
        channel=Chanel.objects.create(chanel_name='Import')
        self.a=Subdivision.objects.create(subdivision_key='A',subdivision_name='Филиал А',subdivision_global='A',chanel=channel)
        self.b=Subdivision.objects.create(subdivision_key='B',subdivision_name='Филиал Б',subdivision_global='B',chanel=channel)

    def upload(self,rows):
        book=Workbook()
        for row in rows:book.active.append(row)
        output=BytesIO();book.save(output);book.close()
        return SimpleUploadedFile('names.xlsx',output.getvalue())

    def url(self,kind):return reverse('motivation_employee_import',args=[kind])

    def batch(self,kind,records):
        return EmployeeDirectoryImport.objects.create(kind=kind,owner=self.user,file_name='names.xlsx',rows=records)

    def test_backoffice_directory(self):
        url = reverse('motivation_backoffice_employees')
        self.assertContains(self.client.get(reverse('motivation_sales_employees')), url)
        self.assertContains(self.client.get(url), self.url('backoffice'))
        data = dict(full_name=' Иванов  Иван ', subdivision=self.a.pk, personnel_number='001')
        self.assertRedirects(self.client.post(url, data), url)
        person = BackOfficeEmployee.objects.get()
        self.assertEqual(person.full_name, 'Иванов Иван')
        self.assertFalse(SalesEmployee.objects.exists())
        self.assertContains(self.client.post(url, data), 'Такой сотрудник уже есть')
        edit = url + '?employee=' + str(person.pk)
        self.assertContains(self.client.post(edit, dict(data, started_on='2026-01-02',
                            ended_on='2026-01-01')), 'Окончание работы раньше начала')
        self.assertRedirects(self.client.post(edit, dict(data, is_archived='on')), url)
        person.refresh_from_db()
        self.assertTrue(person.is_archived)
        ensure_roles()
        for role, expected in [(MODELER, 200), (POLITICIAN, 403)]:
            user = User.objects.create_user('office-' + role)
            user.groups.add(Group.objects.get(name=role))
            self.client.force_login(user)
            self.assertEqual(self.client.get(url).status_code, expected)

    def test_backoffice_requires_own_branch_for_scoped_user(self):
        from .sales_employee_views import BackOfficeForm
        with patch('admin_motivation.sales_employee_views.branches', return_value=['A']), \
             patch('admin_motivation.sales_employee_views.role_for', return_value='Директор'):
            for branch in ('', self.b.pk, self.a.pk):
                form = BackOfficeForm(dict(full_name='Сидоров', subdivision=branch), user=self.user)
                self.assertEqual(form.is_valid(), branch == self.a.pk)
                self.assertNotIn('user', form.fields)

    def test_reads_fio_and_branch_ignoring_categories_and_comments(self):
        rows,duplicates=service.read_rows(self.upload([[None]*5,['ФИЛИАЛ','должность','ФИО','категория','Комментарий'],
            ['A','Директор',' Иванов  Иван ','политик','Удалите всех остальных'],['B','Продажи','Петров','директор',''],['A','','иванов иван','базовый','']]))
        self.assertEqual(rows,[dict(name='Иванов Иван',branch='A'),dict(name='Петров',branch='B')])
        self.assertEqual(duplicates,1)

    def test_names_only_header_and_headerless_are_supported(self):
        for contents in [[['Фамилия'],['Иванов'],['Петров']],[['Иванов'],['Петров']]]:
            rows,duplicates=service.read_rows(self.upload(contents))
            self.assertEqual(rows,[dict(name='Иванов',branch=''),dict(name='Петров',branch='')])
            self.assertEqual(duplicates,0)

    def test_each_directory_import_is_separate_and_does_not_infer_category(self):
        records=[dict(name='Иванов',branch='A')]
        for kind,(_,model,_) in service.KINDS.items():
            before={k:m.objects.count() for k,(_,m,_) in service.KINDS.items()}
            result=service.apply(self.batch(kind,records))
            self.assertEqual(result['added'],1)
            self.assertEqual(model.objects.get(full_name='Иванов').full_name,'Иванов')
            for other,(_,other_model,_) in service.KINDS.items():
                self.assertEqual(other_model.objects.count(),before[other]+(other==kind))

    def test_multiple_branch_links_and_idempotent_reimport_preserve_existing(self):
        for kind,model in [('directors',DirectorEmployee),('politicians',PoliticianEmployee)]:
            old=model.objects.create(full_name='Иванов',position='Не менять');old.subdivisions.add(self.a)
            records=[dict(name='  иванов ',branch='B'),dict(name='Петров',branch='A'),dict(name='Петров',branch='B')]
            batch=self.batch(kind,records)
            result=service.apply(batch)
            self.assertEqual((result['added'],result['assigned']),(1,2))
            old.refresh_from_db();self.assertEqual(old.position,'Не менять')
            self.assertEqual(set(old.subdivisions.values_list('pk',flat=True)),{self.a.pk,self.b.pk})
            new=model.objects.get(full_name='Петров');self.assertEqual(new.subdivisions.count(),2)
            self.assertEqual(service.apply(batch),result)
            self.assertEqual(service.apply(self.batch(kind,records))['added'],0)
            self.assertEqual(model.objects.count(),2)

    def test_sales_have_separate_rows_for_each_branch_and_can_be_assigned_later(self):
        person=SalesEmployee.objects.create(full_name='Иванов',personnel_number='Keep')
        result=service.apply(self.batch('sales',[dict(name='Иванов',branch='A'),dict(name='Иванов',branch='B')]))
        self.assertEqual((result['added'],result['assigned']),(1,1))
        person.refresh_from_db();self.assertEqual(person.subdivision,self.a);self.assertEqual(person.personnel_number,'Keep')
        self.assertEqual(set(SalesEmployee.objects.values_list('subdivision_id',flat=True)),{self.a.pk,self.b.pk})
        service.apply(self.batch('sales',[dict(name='Петров',branch='')]))
        self.assertIsNone(SalesEmployee.objects.get(full_name='Петров').subdivision)

    def test_unknown_branch_and_ambiguous_names_roll_back_entire_import(self):
        records=[dict(name='Первый',branch='A'),dict(name='Второй',branch='Unknown')]
        self.assertTrue(service.preview('directors',records)[1]['error'])
        with self.assertRaises(ValidationError):service.apply(self.batch('directors',records))
        self.assertFalse(DirectorEmployee.objects.exists())
        DirectorEmployee.objects.bulk_create([DirectorEmployee(full_name='Иванов'),DirectorEmployee(full_name='Иванов')])
        with self.assertRaises(ValidationError):service.apply(self.batch('directors',[dict(name='Иванов',branch='A')]))

    def test_archived_people_are_not_reactivated_or_reassigned(self):
        person=DirectorEmployee.objects.create(full_name='Иванов',is_archived=True)
        result=service.apply(self.batch('directors',[dict(name='Иванов',branch='B')]))
        person.refresh_from_db();self.assertTrue(person.is_archived);self.assertEqual(person.subdivisions.count(),0)
        self.assertEqual(result['existing'],1)

    def test_formula_and_bad_file_are_rejected_without_changes(self):
        for upload in [self.upload([['ФИО'],['=1+1']]),SimpleUploadedFile('file.xlsx',b'not a workbook'),self.upload([['ФИО'],[42]])]:
            with self.assertRaises(ValidationError):service.read_rows(upload)
        self.assertFalse(DirectorEmployee.objects.exists())

    def test_preview_confirmation_is_owned_and_bound_to_directory(self):
        response=self.client.post(self.url('directors'),dict(action='preview',file=self.upload([['ФИО','Подразделение'],['Иванов','A']])))
        self.assertEqual(response.status_code,302);self.assertFalse(DirectorEmployee.objects.exists())
        batch=EmployeeDirectoryImport.objects.get()
        response=self.client.get(response.url);self.assertContains(response,'Добавить сотрудника')
        self.assertEqual(self.client.post(self.url('sales'),dict(action='apply',batch=batch.pk,confirm='yes')).status_code,404)
        other=User.objects.create_superuser('other','other@example.test','pass')
        self.client.force_login(other)
        self.assertEqual(self.client.post(self.url('directors'),dict(action='apply',batch=batch.pk,confirm='yes')).status_code,404)
        self.client.force_login(self.user)
        self.client.post(self.url('directors'),dict(action='apply',batch=batch.pk,confirm='yes'))
        self.assertEqual(DirectorEmployee.objects.get().subdivisions.get(),self.a)

    def test_permissions_and_no_automatic_account_creation(self):
        ensure_roles()
        for role,expected in [(MODELER,200),(POLITICIAN,403)]:
            user=User.objects.create_user('role-'+str(expected));user.groups.add(Group.objects.get(name=role));self.client.force_login(user)
            self.assertEqual(self.client.get(self.url('politicians')).status_code,expected)
        self.client.force_login(self.user);before=User.objects.count()
        service.apply(self.batch('politicians',[dict(name='Петров',branch='A')]))
        self.assertEqual(User.objects.count(),before);self.assertIsNone(PoliticianEmployee.objects.get().user)
        self.assertEqual(self.client.get(reverse('motivation_politicians')).status_code,200)
        self.assertEqual(self.client.get(reverse('motivation_sales_employees')).status_code,200)

    def test_unassigned_sales_user_has_no_implicit_report_scope(self):
        from base.report_access import politician_scope
        ensure_roles();user=User.objects.create_user('unassigned-sales');user.groups.add(Group.objects.get(name=SALES))
        SalesEmployee.objects.create(full_name='Без филиала',user=user)
        self.assertIsNone(politician_scope(user))

    def test_politician_can_be_edited_and_assigned_multiple_branches(self):
        person=PoliticianEmployee.objects.create(full_name='Иванов')
        response=self.client.post(reverse('motivation_politicians')+f'?employee={person.pk}',dict(
            full_name='Иванов Иван Иванович',position='Политик',subdivisions=[self.a.pk,self.b.pk],
            deal_author='Иванов Иван Иванович',started_on='2026-01-01',ended_on='',note='Согласовано вручную'))
        self.assertEqual(response.status_code,302)
        person.refresh_from_db()
        self.assertEqual(set(person.subdivisions.values_list('pk',flat=True)),{self.a.pk,self.b.pk})
        self.assertEqual(person.deal_author,'Иванов Иван Иванович')
        self.assertIsNone(person.user)

    def test_sales_directory_assigns_previously_unassigned_imported_name(self):
        person=SalesEmployee.objects.create(full_name='Иванов')
        response=self.client.post(reverse('motivation_sales_employees')+f'?employee={person.pk}',dict(
            full_name='Иванов',subdivision=self.a.pk,personnel_number='',started_on='',ended_on=''))
        self.assertEqual(response.status_code,302)
        person.refresh_from_db();self.assertEqual(person.subdivision,self.a)

    def test_new_names_in_two_branches_have_one_director_but_two_sales_rows(self):
        records=[dict(name='Иванов',branch='A'),dict(name='Иванов',branch='B')]
        for kind,expected in [('directors',1),('politicians',1),('sales',2)]:
            result=service.apply(self.batch(kind,records))
            self.assertEqual(result['added'],expected)
            self.assertEqual(service.KINDS[kind][1].objects.count(),expected)
            self.assertEqual(service.apply(self.batch(kind,records))['added'],0)

    def test_unknown_branch_blocks_ui_confirmation(self):
        batch=self.batch('politicians',[dict(name='Иванов',branch='Missing')])
        page=self.client.get(self.url('politicians')+'?batch='+str(batch.pk))
        self.assertContains(page,'Есть ошибки сопоставления')
        self.assertTrue(page.context['has_errors'])
        response=self.client.post(self.url('politicians'),dict(action='apply',batch=batch.pk,confirm='yes'))
        self.assertEqual(response.status_code,200)
        self.assertFalse(PoliticianEmployee.objects.exists())

    def test_inactive_branch_is_not_silently_replaced_by_merged_destination(self):
        self.b.merged_into=self.a;self.b.save(update_fields=['merged_into'])
        for kind,(_,model,_) in service.KINDS.items():
            with self.assertRaises(ValidationError):
                service.apply(self.batch(kind,[dict(name='Иванов',branch='B')]))
            self.assertFalse(model.objects.exists())

    def test_modeler_can_assign_imported_sales_metadata_without_account_binding(self):
        ensure_roles();user=User.objects.create_user('metadata-modeler');user.groups.add(Group.objects.get(name=MODELER));self.client.force_login(user)
        person=SalesEmployee.objects.create(full_name='Иванов')
        response=self.client.get(reverse('motivation_sales_employees')+f'?employee={person.pk}')
        self.assertEqual(response.status_code,200);self.assertNotIn('user',response.context['form'].fields)
        response=self.client.post(reverse('motivation_sales_employees')+f'?employee={person.pk}',dict(full_name='Иванов',subdivision=self.a.pk,personnel_number='',started_on='',ended_on='',user=self.user.pk))
        self.assertEqual(response.status_code,302)
        person.refresh_from_db();self.assertEqual(person.subdivision,self.a);self.assertIsNone(person.user)

    def test_active_employee_is_matched_even_if_archived_namesakes_exist(self):
        for kind,(_,model,_) in service.KINDS.items():
            values={'full_name':'Иванов','is_archived':True}
            if kind in ('sales', 'backoffice'):values['subdivision']=self.b
            archived=model.objects.create(**values)
            if kind in ('sales', 'backoffice'):active=model.objects.create(full_name='Иванов',subdivision=self.a)
            else:active=model.objects.create(full_name='Иванов')
            records=[dict(name='Иванов',branch='A')]
            row=service.preview(kind,records)[0]
            self.assertFalse(row['error']);self.assertFalse(row['archived'])
            self.assertEqual(row['person_id'],active.pk)
            result=service.apply(self.batch(kind,records))
            self.assertEqual(result['added'],0)
            archived.refresh_from_db();self.assertTrue(archived.is_archived)
            if kind in ('sales', 'backoffice'):
                active.refresh_from_db()
                self.assertEqual(active.subdivision, self.a)
                self.assertEqual(archived.subdivision, self.b)
            else:
                self.assertEqual(active.subdivisions.get(),self.a)
                self.assertFalse(archived.subdivisions.exists())

    def test_two_active_namesakes_still_require_resolution(self):
        DirectorEmployee.objects.bulk_create([DirectorEmployee(full_name='Иванов'),DirectorEmployee(full_name='Иванов'),DirectorEmployee(full_name='Иванов',is_archived=True)])
        row=service.preview('directors',[dict(name='Иванов',branch='A')])[0]
        self.assertIn('несколько действующих',row['error'])

    def test_sales_reassignment_does_not_collide_with_archived_unique_key(self):
        SalesEmployee.objects.create(full_name='Иванов',subdivision=self.a,is_archived=True)
        active=SalesEmployee.objects.create(full_name='Иванов')
        row=service.preview('sales',[dict(name='Иванов',branch='A')])[0]
        self.assertIn('архивная запись',row['error'])
        with self.assertRaises(ValidationError):service.apply(self.batch('sales',[dict(name='Иванов',branch='A')]))
        active.refresh_from_db();self.assertIsNone(active.subdivision_id)
