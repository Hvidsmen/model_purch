from decimal import Decimal
from io import BytesIO
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from openpyxl import Workbook
from . import test_curator_matrix_import as existing
from .models import CuratorEmployee, CuratorCoefficient, GlobalCoeff
from .services import curator_matrix_import as service


RATES=(
    (.001026,.002001,.001539,.001283,.001026),
    (.000609,.001187,.000913,.000761,.000609),
    (.000485,.000946,.000728,.000606,.000485),
)
NAMES=(('Первый Куратор','Второй Куратор'),('Третий Куратор','Четвёртый Куратор','Пятый Куратор'),('Шестой Куратор','Седьмой Куратор'))


def grouped(names=NAMES,starts=(5,11,17),rates=RATES,alter=None):
    book=Workbook();sheet=book.active;sheet.title=service.SHEET
    for col,label in enumerate(('№','Группа планов продаж','Группа ERP','Марка / бренд'),1):sheet.cell(25,col,label)
    for i,(start,people,values) in enumerate(zip(starts,names,rates)):
        sheet.merge_cells(start_row=25,start_column=start,end_row=25,end_column=start+4)
        for row,name in enumerate(people,19):sheet.cell(row,start+1,name)
        for step in range(5):sheet.cell(26,start+step,'K'+str(step))
        for step,value in enumerate(values):sheet.cell(27,start+step,value)
    for col,value in enumerate((1,'1. RAC','Group','Brand'),1):sheet.cell(27,col,value)
    if alter:alter(sheet)
    ignored=book.create_sheet('Распределение по регионам');ignored.cell(1,1,'Другой сотрудник')
    out=BytesIO();book.save(out);book.close()
    return SimpleUploadedFile('grouped-curators.xlsx',out.getvalue())


class GroupedParsingTests(SimpleTestCase):
    def test_three_separate_rosters_and_rates_with_blank_merged_captions(self):
        parsed=service.parse(grouped())
        self.assertEqual(parsed['block_count'],3)
        self.assertEqual(parsed['names'],[name for group in NAMES for name in group])
        self.assertEqual([item['names'] for item in parsed['items']],[list(group) for group in NAMES])
        self.assertEqual([item['rates'][0] for item in parsed['items']],['0.001026','0.000609','0.000485'])
        self.assertNotIn('Другой сотрудник',parsed['names'])

    def test_steps_and_names_can_be_shifted_beyond_old_ten_columns(self):
        parsed=service.parse(grouped(names=NAMES[:2],starts=(12,96),rates=RATES[:2]))
        self.assertEqual(parsed['block_count'],2)
        self.assertEqual(parsed['items'][1]['names'],list(NAMES[1]))
        self.assertEqual(parsed['items'][1]['rates'][4],'0.000609')

    def test_duplicate_people_missing_roster_partial_steps_formula_and_partial_rates_rejected(self):
        invalid=[
            grouped(names=(NAMES[0],('первый куратор',),NAMES[2])),
            grouped(names=(NAMES[0],(),NAMES[2])),
            grouped(alter=lambda s:setattr(s.cell(26,13),'value','K9')),
            grouped(alter=lambda s:setattr(s.cell(27,14),'value',None)),
            grouped(alter=lambda s:setattr(s.cell(27,18),'value','=1/100')),
            grouped(alter=lambda s:setattr(s.cell(25,11),'value','Политики')),
        ]
        for upload in invalid:
            with self.subTest(file=upload.name),self.assertRaises(ValidationError):service.parse(upload)

    def test_multiline_roster_and_blank_unused_block(self):
        def alter(sheet):
            sheet.cell(19,6,'Первый Куратор\nВторой Куратор');sheet.cell(20,6).value=None
            for i in range(5):sheet.cell(26,30+i,'K'+str(i))
        parsed=service.parse(grouped(alter=alter))
        self.assertEqual(parsed['block_count'],3)
        self.assertEqual(parsed['items'][0]['names'],list(NAMES[0]))

    def test_common_and_downloaded_flat_formats_remain_supported(self):
        parsed=service.parse(existing.upload())
        self.assertEqual(parsed['block_count'],1)
        self.assertEqual(parsed['items'][0]['names'],list(NAMES[0]))
        book=Workbook();sheet=book.active;sheet.title=service.SHEET
        sheet.append(service.HEADERS)
        sheet.append(['Первый Куратор','A','1. RAC','Group','Brand',*RATES[0]])
        sheet.cell(1,30).number_format='0.00%'
        out=BytesIO();book.save(out);book.close()
        flat=service.parse(SimpleUploadedFile('export.xlsx',out.getvalue()))
        self.assertTrue(flat['flat']);self.assertEqual(flat['items'][0]['name'],'Первый Куратор')
        self.assertEqual(flat['items'][0]['rates'][0],'0.001026')

    def test_nonempty_roster_with_no_rates_and_numeric_roster_are_not_silently_ignored(self):
        def empty(sheet):
            for i in range(5):sheet.cell(27,11+i).value=None
        for change in (empty,lambda s:setattr(s.cell(19,12),'value',123)):
            with self.assertRaises(ValidationError):service.parse(grouped(alter=change))


class GroupedImportTests(TestCase):
    setUp=existing.CuratorMatrixImportTests.setUp

    def full_roster(self):
        for name in [name for group in NAMES[1:] for name in group]:
            person=CuratorEmployee.objects.create(full_name=name)
            person.assigned_subdivisions().add(self.b)

    def test_three_block_import_never_crosses_recipient_groups_or_physical_branches(self):
        self.full_roster()
        first=CuratorCoefficient.objects.create(version=self.version,goods=self.good,employee=self.people[0],subdivision=self.a,k0='.5',variation_calculate=self.formula)
        self.version.refresh_from_db()
        parsed=service.parse(grouped());plan=service.resolve(self.version,parsed)
        self.assertTrue(plan['ready']);self.assertEqual(plan['blocks'],3);self.assertEqual(plan['matrices'],8)
        service.apply(self.actor,self.version.pk,self.version.revision,parsed,plan['roster'])
        for group,rates in zip(NAMES,RATES):
            for name in group:
                rows=CuratorCoefficient.objects.filter(employee__full_name=name)
                self.assertTrue(rows.exists())
                for row in rows:
                    self.assertEqual([getattr(row,'k'+str(i)) for i in range(5)],[Decimal(str(v)) for v in rates])
        first.refresh_from_db();self.assertEqual(first.variation_calculate,self.formula)
        self.assertEqual(CuratorCoefficient.objects.filter(employee=self.people[0]).count(),2)
        self.assertEqual(GlobalCoeff.objects.get().motivation_coeff,.1)
        self.assertEqual(CuratorEmployee.objects.count(),7)

    def test_preview_shows_three_blocks_and_confirmation_is_required(self):
        self.full_roster()
        url=reverse('motivation_curator_matrix_import')+'?version='+str(self.version.pk)
        response=self.client.post(url,dict(file=grouped(),action='preview'))
        self.assertContains(response,'Блоков ставок: 3.')
        self.assertEqual(CuratorCoefficient.objects.count(),0)
        token=response.context['preview_token']
        self.client.post(url,dict(action='apply',preview_token=token))
        self.assertEqual(CuratorCoefficient.objects.count(),0)
        result=self.client.post(url,dict(action='apply',preview_token=token,confirm='yes'))
        self.assertEqual(result.status_code,302)
        self.assertEqual(CuratorCoefficient.objects.count(),8)

    def test_unknown_people_in_file_still_block_all_groups(self):
        parsed=service.parse(grouped())
        plan=service.resolve(self.version,parsed)
        self.assertFalse(plan['ready']);self.assertEqual(len(plan['unknown']),5)
        with self.assertRaises(ValidationError):service.apply(self.actor,self.version.pk,self.version.revision,parsed,plan['roster'])
        self.assertEqual(CuratorCoefficient.objects.count(),0)

    def test_curator_absent_from_all_blocks_is_warning_and_keeps_all_existing_rates(self):
        self.full_roster()
        absent=CuratorEmployee.objects.create(full_name='Восьмой Куратор')
        absent.assigned_subdivisions().add(self.a,self.b)
        for branch in (self.a,self.b):
            CuratorCoefficient.objects.create(version=self.version,goods=self.good,employee=absent,subdivision=branch,k0='.31',k1='.32',k2='.33',k3='.34',k4='.35',variation_calculate=self.formula)
        self.version.refresh_from_db()
        before=list(CuratorCoefficient.objects.filter(employee=absent).order_by('pk').values())
        parsed=service.parse(grouped());plan=service.resolve(self.version,parsed)
        self.assertEqual(plan['missing'],['Восьмой Куратор']);self.assertTrue(plan['ready'])
        service.apply(self.actor,self.version.pk,self.version.revision,parsed,plan['roster'])
        self.assertEqual(list(CuratorCoefficient.objects.filter(employee=absent).order_by('pk').values()),before)
        self.assertEqual(CuratorCoefficient.objects.exclude(employee=absent).count(),8)

    def test_legacy_signed_common_preview_without_item_names_keeps_its_scope(self):
        parsed=service.parse(existing.upload())
        parsed.pop('block_count')
        for item in parsed['items']:item.pop('names')
        plan=service.resolve(self.version,parsed)
        self.assertTrue(plan['ready']);self.assertEqual(plan['matrices'],3)
