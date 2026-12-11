from io import BytesIO
from decimal import Decimal
from datetime import date
from django.test import TestCase,SimpleTestCase
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from openpyxl import Workbook,load_workbook
from base.testing import authorize_admin
from .models import (CuratorEmployee,CuratorCoefficient,GlobalCoeffVersion,Goods,Chanel,Subdivision,
                     GlobalCoeff,TypeCoeff,SegmentCoeff,VariationCalculate,CoefficientEditLog)
from .services import curator_matrix_import as service


def upload(names=('Первый Куратор','Второй Куратор'),rates=None,duplicate=False):
    book=Workbook();sheet=book.active;sheet.title=service.SHEET
    for i,name in enumerate(names,1):sheet.cell(i,7,name)
    for col,label in enumerate(('№','Группа планов продаж','Группа ERP','Марка / бренд'),1):sheet.cell(5,col,label)
    for i in range(5):sheet.cell(6,5+i,'K'+str(i))
    for i,value in enumerate((1,'1. RAC','Group','Brand',*(rates if rates is not None else [.0007462686567164179,.001455223880597,.0011194,0,.000746])),1):sheet.cell(7,i,value)
    if duplicate:
        for i,cell in enumerate(sheet[7],1):sheet.cell(8,i,cell.value)
    other=book.create_sheet('Распределение по регионам');other.cell(1,1,'=THIS_IS_NOT_READ()');other.cell(2,1,'Чужой куратор')
    out=BytesIO();book.save(out);book.close();return SimpleUploadedFile('curators.xlsx',out.getvalue())


class CuratorMatrixParsingTests(SimpleTestCase):
    def test_only_named_sheet_common_roster_and_fractional_rates_are_read(self):
        parsed=service.parse(upload());self.assertEqual(len(parsed['names']),2);self.assertEqual(len(parsed['items']),1)
        self.assertEqual(parsed['items'][0]['rates'][0],'0.0007462686567164179')
        self.assertFalse(parsed['flat'])
        self.assertNotIn('Чужой куратор',parsed['names'])
    def test_formula_partial_and_missing_named_sheet_are_rejected(self):
        for values in ([None,.01,.01,.01,.01],['=1+1',.01,.01,.01,.01],[2,.01,.01,.01,.01]):
            with self.assertRaises(ValidationError):service.parse(upload(rates=values))
        book=Workbook();out=BytesIO();book.save(out)
        with self.assertRaisesMessage(ValidationError,'нет листа'):service.parse(SimpleUploadedFile('wrong.xlsx',out.getvalue()))
    def test_percentage_strings_and_duplicate_names(self):
        parsed=service.parse(upload(rates=['0,0746%']*5))
        self.assertEqual(Decimal(parsed['items'][0]['rates'][0]),Decimal('.000746'))
        with self.assertRaises(ValidationError):service.parse(upload(names=['Первый Куратор','первый куратор']))


class CuratorMatrixImportTests(TestCase):
    def setUp(self):
        self.actor=authorize_admin(self.client)
        self.version=GlobalCoeffVersion.objects.exclude(status='superseded').latest('pk')
        ch=Chanel.objects.create(chanel_name='Matrix import')
        self.a=Subdivision.all_objects.create(subdivision_key='A',subdivision_name='A',subdivision_global='A',chanel=ch)
        self.b=Subdivision.all_objects.create(subdivision_key='B',subdivision_name='B',subdivision_global='B',chanel=ch,merged_into=self.a)
        self.people=[CuratorEmployee.objects.create(full_name=name) for name in ('Первый Куратор','Второй Куратор')]
        self.people[0].assigned_subdivisions().add(self.a,self.b);self.people[1].assigned_subdivisions().add(self.b)
        self.good=Goods.objects.create(goods_key='matrix-import-good',planning_group_sales='1. RAC',group='Group',brand='Brand')
        self.formula=VariationCalculate.objects.get_or_create(variation_name='Группа планов продаж')[0]
        GlobalCoeff.objects.create(version=self.version,goods=self.good,type_coeff=TypeCoeff.objects.get_or_create(type_coeff_name='Политики')[0],segment=SegmentCoeff.objects.get_or_create(segment_name='K0')[0],motivation_coeff=.1,manager_coeff=1,variation_calculate=self.formula)
        self.version.refresh_from_db()
    def plan(self,file=None):
        parsed=service.parse(file or upload());return parsed,service.resolve(self.version,parsed)
    def apply(self,parsed,plan):
        return service.apply(self.actor,self.version.pk,self.version.revision,parsed,plan['roster'])
    def test_unknown_people_in_file_block_writes_even_when_other_curators_are_absent(self):
        parsed,plan=self.plan(upload(names=['Первый Куратор','Не заведён']))
        self.assertEqual(plan['unknown'],['Не заведён']);self.assertEqual(plan['missing'],['Второй Куратор'])
        self.assertFalse(plan['ready'])
        with self.assertRaises(ValidationError):self.apply(parsed,plan)
        self.assertEqual(CuratorCoefficient.objects.count(),0)
        self.assertEqual(CuratorEmployee.objects.count(),2)
    def test_absent_curator_is_warning_and_existing_rates_and_formula_are_untouched(self):
        missing=CuratorCoefficient.objects.create(version=self.version,goods=self.good,employee=self.people[1],subdivision=self.b,
            k0='.21',k1='.22',k2='.23',k3='.24',k4='.25',variation_calculate=self.formula)
        self.version.refresh_from_db()
        before=CuratorCoefficient.objects.filter(pk=missing.pk).values().get()
        parsed,plan=self.plan(upload(names=['Первый Куратор']))
        self.assertEqual(plan['missing'],['Второй Куратор']);self.assertTrue(plan['ready'])
        self.assertEqual(plan['matrices'],2)
        self.apply(parsed,plan)
        self.assertEqual(CuratorCoefficient.objects.filter(pk=missing.pk).values().get(),before)
        self.assertEqual(CuratorCoefficient.objects.filter(employee=self.people[0]).count(),2)
        self.assertFalse(any(item['employee_id']==self.people[1].pk for item in CoefficientEditLog.objects.get().changes))

    def test_partial_roster_http_warning_still_offers_and_applies_confirmed_import(self):
        url=reverse('motivation_curator_matrix_import')+'?version='+str(self.version.pk)
        response=self.client.post(url,dict(file=upload(names=['Первый Куратор']),action='preview'))
        self.assertContains(response,'Загрузка остальных разрешена')
        self.assertContains(response,'Загрузить коэффициенты')
        self.assertNotContains(response,'Загрузка заблокирована')
        self.assertEqual(CuratorCoefficient.objects.count(),0)
        result=self.client.post(url,dict(action='apply',preview_token=response.context['preview_token'],confirm='yes'))
        self.assertEqual(result.status_code,302)
        self.assertEqual(CuratorCoefficient.objects.filter(employee=self.people[0]).count(),2)
        self.assertFalse(CuratorCoefficient.objects.filter(employee=self.people[1]).exists())

    def test_common_rates_apply_to_existing_physical_assignments_and_preserve_formulas(self):
        existing=CuratorCoefficient.objects.create(version=self.version,goods=self.good,employee=self.people[0],subdivision=self.a,k0='.5',variation_calculate=self.formula)
        self.version.refresh_from_db();parsed,plan=self.plan()
        self.assertTrue(plan['ready']);self.assertEqual(plan['matrices'],3);self.assertEqual(plan['rounded'],3)
        self.assertEqual(plan['rows'][0]['display_rates'][0],'0,0746%')
        result=self.apply(parsed,plan);self.assertEqual(result,dict(created=2,updated=1))
        existing.refresh_from_db();self.assertEqual(existing.k0,Decimal('.000746'));self.assertEqual(existing.variation_calculate,self.formula)
        self.assertEqual(CuratorCoefficient.objects.filter(subdivision=self.b).count(),2)
        self.assertEqual(CoefficientEditLog.objects.get().scope_label,'Импорт коэффициентов кураторов: '+service.SHEET)
        self.assertEqual(GlobalCoeff.objects.get().motivation_coeff,.1)
        self.version.refresh_from_db();parsed,plan=self.plan();self.assertEqual(self.apply(parsed,plan),dict(created=0,updated=0))
    def test_missing_assignments_missing_global_product_and_duplicates_are_blocked(self):
        self.people[1].assigned_subdivisions().clear();_,plan=self.plan()
        self.assertEqual(plan['unassigned'],['Второй Куратор']);self.assertFalse(plan['ready'])
        self.people[1].assigned_subdivisions().add(self.b)
        parsed,plan=self.plan(upload(duplicate=True));self.assertTrue(plan['errors']);self.assertFalse(plan['ready'])
        parsed['items'][0]['goods'][2]='Not global';plan=service.resolve(self.version,parsed)
        self.assertFalse(plan['ready']);self.assertIn('глобальной матрице',plan['errors'][0])
    def test_assignment_or_version_changes_invalidate_preview(self):
        parsed,plan=self.plan();self.people[0].assigned_subdivisions().remove(self.b)
        with self.assertRaisesMessage(ValidationError,'филиалы изменились'):self.apply(parsed,plan)
        self.assertEqual(CuratorCoefficient.objects.count(),0)
        parsed,plan=self.plan();CuratorCoefficient.objects.create(version=self.version,goods=self.good,employee=self.people[0],subdivision=self.a)
        with self.assertRaisesMessage(ValidationError,'Версия изменилась'):self.apply(parsed,plan)
    def test_export_round_trips_and_missing_rows_never_create_zero_rates(self):
        parsed,plan=self.plan();self.apply(parsed,plan);self.version.refresh_from_db()
        out=service.workbook(self.version);book=load_workbook(out);self.assertEqual(book.sheetnames,[service.SHEET]);self.assertEqual(book.active.max_row,4);book.close()
        parsed=service.parse(service.workbook(self.version));plan=service.resolve(self.version,parsed)
        self.assertTrue(plan['ready']);self.assertEqual(self.apply(parsed,plan),dict(created=0,updated=0))
        CuratorCoefficient.objects.filter(employee=self.people[1]).delete();self.version.refresh_from_db()
        parsed=service.parse(service.workbook(self.version));plan=service.resolve(self.version,parsed)
        self.assertFalse(plan['missing']);self.assertEqual(plan['matrices'],2)
        self.apply(parsed,plan);self.assertFalse(CuratorCoefficient.objects.filter(employee=self.people[1]).exists())
    def test_http_preview_confirm_and_actor_binding(self):
        url=reverse('motivation_curator_matrix_import')+'?version='+str(self.version.pk)
        response=self.client.post(url,dict(file=upload(),action='preview'))
        self.assertContains(response,'пройдена');self.assertEqual(CuratorCoefficient.objects.count(),0)
        token=response.context['preview_token']
        from django.contrib.auth.models import User
        other=User.objects.create_superuser('other-curator-import',password='test')
        self.client.force_login(other)
        self.assertEqual(self.client.post(url,dict(action='apply',preview_token=token,confirm='yes')).status_code,403)
        self.client.force_login(self.actor)
        response=self.client.post(url,dict(action='apply',preview_token=token,confirm='yes'))
        self.assertEqual(response.status_code,302);self.assertEqual(CuratorCoefficient.objects.count(),3)
        response=self.client.get(url+'&export=1');self.assertEqual(response.status_code,200)
        book=load_workbook(BytesIO(b''.join(response.streaming_content)));self.assertEqual(book.active.title,service.SHEET);book.close();response.close()
    def test_buttons_on_global_and_curator_pages_and_unauthorized_access(self):
        for name in ('global_coeff_admin_motivation','motivation_curators','motivation_curator_coefficients'):
            response=self.client.get(reverse(name),dict(version=self.version.pk))
            self.assertContains(response,'Загрузить коэффициенты кураторов');self.assertContains(response,'Excel — все кураторы')
        from django.contrib.auth.models import User
        self.client.force_login(User.objects.create_user('no-curator-import'))
        self.assertEqual(self.client.get(reverse('motivation_curator_matrix_import')).status_code,403)

    def test_modeler_can_open_import_and_export_rejects_stale_revision(self):
        from django.contrib.auth.models import User,Group
        from base.access import MODELER
        modeler=User.objects.create_user('curator-matrix-modeler');modeler.groups.add(Group.objects.get(name=MODELER))
        self.client.force_login(modeler)
        self.assertEqual(self.client.get(reverse('motivation_curator_matrix_import'),dict(version=self.version.pk)).status_code,200)
        CuratorCoefficient.objects.create(version=self.version,goods=self.good,employee=self.people[0],subdivision=self.a)
        with self.assertRaisesMessage(ValidationError,'Версия изменилась'):service.workbook(self.version)
