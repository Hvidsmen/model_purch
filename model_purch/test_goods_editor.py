from base.testing import authorize_test_case
from django.test import TestCase
from django.urls import reverse
from .models import ScenarioModel, KindPurch, PGGoods


class GoodsEditorTests(TestCase):
    def test_excel_sheet_title_is_valid_for_long_and_special_scenario_names(self):
        import io
        import warnings
        from zipfile import ZipFile
        from xml.etree import ElementTree
        from openpyxl import load_workbook

        names = ['Планирование закупок на следующий год ' * 3,
                 'План [2026]: октябрь/ноябрь?*\\']
        for name in names:
            with self.subTest(name=name):
                self.scenario.name = name
                self.scenario.save(update_fields=['name'])
                with warnings.catch_warnings():
                    warnings.simplefilter('error', UserWarning)
                    response = self.client.get(reverse('export_pggoods'), {'scenario': self.scenario.pk})
                self.assertEqual(response.status_code, 200)
                with ZipFile(io.BytesIO(response.content)) as archive:
                    root = ElementTree.fromstring(archive.read('xl/workbook.xml'))
                    sheet = root.find('{*}sheets/{*}sheet')
                    self.assertEqual(sheet.attrib['name'], 'Товары')
                workbook = load_workbook(io.BytesIO(response.content))
                self.assertEqual(workbook.active.cell(2, 2).value, name)
                self.assertEqual(workbook.active.cell(2, 3).value, self.good.planning_group)
                workbook.close()

    def test_excel_includes_saved_plan_unit_volume_as_number_zero_or_blank(self):
        from io import BytesIO
        from openpyxl import load_workbook
        for value in (0.012345,0,None):
            PGGoods.objects.filter(pk=self.good.pk).update(volume=9,plan_volume=value)
            response=self.client.get(reverse('export_pggoods'),{'scenario':self.scenario.pk})
            workbook=load_workbook(BytesIO(response.content))
            try:
                sheet=workbook.active
                headers=[cell.value for cell in sheet[1]]
                cell=sheet.cell(2,headers.index('Объём по плану за единицу, м³')+1)
                self.assertEqual(cell.value,value)
                if value is not None:self.assertEqual(cell.data_type,'n')
                self.assertEqual(cell.number_format,'0.000000')
                self.assertEqual(sheet.cell(2,9).value,9)
            finally:workbook.close()

    def test_excel_exports_weighted_ddp_as_number_or_blank(self):
        import io
        from openpyxl import load_workbook
        PGGoods.objects.filter(pk=self.good.pk).update(exw_usd=120,plan_quantity=100,stock_quantity=25,stock_ddp_usd=80)
        response=self.client.get(reverse('export_pggoods'),{'scenario':self.scenario.pk})
        workbook=load_workbook(io.BytesIO(response.content))
        try:
            sheet=workbook.active
            headers=[cell.value for cell in sheet[1]]
            cell=sheet.cell(2,headers.index('Ср. взв. DDP, USD')+1)
            self.assertAlmostEqual(cell.value,110)
            self.assertEqual(cell.data_type,'n')
            self.assertEqual(cell.number_format,'0.00')
            self.assertEqual(headers[10:16],['DDP USD','KDDP','Запас (дни)','Остаток на конец года, %','Объём контейнера, м³','Пошлина, %'])
        finally:workbook.close()
        PGGoods.objects.filter(pk=self.good.pk).update(stock_quantity=1000)
        response=self.client.get(reverse('export_pggoods'),{'scenario':self.scenario.pk})
        workbook=load_workbook(io.BytesIO(response.content))
        try:self.assertEqual(workbook.active.cell(2,23).value,80)
        finally:workbook.close()
        PGGoods.objects.filter(pk=self.good.pk).update(plan_quantity=0)
        response=self.client.get(reverse('export_pggoods'),{'scenario':self.scenario.pk})
        workbook=load_workbook(io.BytesIO(response.content))
        try:
            self.assertIsNone(workbook.active.cell(2,23).value)
        finally:workbook.close()

    def setUp(self):
        authorize_test_case(self)
        self.scenario = ScenarioModel.objects.create(name='Plan', date_start_plan='2026-01-01', date_end_plan='2026-12-31')
        kind = KindPurch.objects.create(name='Purchased')
        self.good = PGGoods.objects.create(scenario_plan=self.scenario, planning_group='Group', planning_sales='Sales',
            group_goods='Goods', kind_purch=kind, brand='Brand', purch='Supplier', volume=.01, exw_usd=0,
            ddp_usd=117.326646, kddp=1, stock_cnt_day=1, percent_stock_end=0)
        self.url = reverse('edit_pggoods', args=[self.good.pk]) + f'?scenario={self.scenario.pk}'
        self.data = {'scenario': self.scenario.pk, 'volume': '.01', 'exw_usd': '0', 'ddp_usd': '117.326646',
                     'kddp': '', 'stock_cnt_day': '1', 'percent_stock_end': '0'}

    def test_numeric_edit_accepts_zero_exw_and_preserves_unsubmitted_metadata(self):
        response = self.client.post(self.url, self.data)
        self.assertRedirects(response, reverse('pggoods_list') + f'?scenario={self.scenario.pk}')
        self.good.refresh_from_db()
        self.assertEqual((self.good.brand, self.good.purch, self.good.kddp), ('Brand', 'Supplier', 1))
        self.assertEqual(self.good.ddp_usd, 0)  # Zero EXW and no freight parameters.

    def test_brand_and_purchase_are_displayed_and_can_be_changed_or_cleared(self):
        page = self.client.get(self.url)
        self.assertContains(page, 'name="brand"')
        self.assertContains(page, 'name="purch"')
        self.assertContains(page, 'Плановая группа')
        for brand, purchase in [('New brand', 'New supplier'), ('', '')]:
            self.client.post(self.url, dict(self.data, brand=brand, purch=purchase))
            self.good.refresh_from_db()
            self.assertEqual(self.good.brand or '', brand)
            self.assertEqual(self.good.purch or '', purchase)

    def test_coefficient_is_calculated_server_side(self):
        self.client.post(self.url, dict(self.data, exw_usd='10', ddp_usd='15', kddp='999'))
        self.good.refresh_from_db()
        self.assertEqual(self.good.kddp, 1)  # Submitted DDP is ignored; without additional costs DDP = EXW.

    def test_invalid_volume_explains_error_and_preserves_database_values(self):
        response = self.client.post(self.url, dict(self.data, volume='0'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Изменения не сохранены')
        self.assertContains(response, 'Объём должен быть больше нуля')
        self.assertContains(response, 'href="#id_volume"')
        self.good.refresh_from_db()
        self.assertEqual(self.good.volume, .01)

    def test_container_volume_default_edit_and_invalid_values(self):
        self.assertEqual(self.good.container_volume, 65)
        self.assertContains(self.client.get(self.url), 'name="container_volume"')
        response = self.client.post(self.url, dict(self.data, container_volume='72.5'))
        self.assertEqual(response.status_code, 302)
        self.good.refresh_from_db()
        self.assertEqual(self.good.container_volume, 72.5)
        for value in ('0', '-1', 'nan', 'inf', ''):
            response = self.client.post(self.url, dict(self.data, container_volume=value))
            self.assertEqual(response.status_code, 200)
            self.good.refresh_from_db()
            self.assertEqual(self.good.container_volume, 72.5)

    def test_container_volume_bulk_copy_and_excel_round_trip(self):
        import io
        from openpyxl import load_workbook
        from django.core.files.uploadedfile import SimpleUploadedFile
        from .services.copying import copy_goods
        bulk_url = reverse('bulk_update_pggoods') + f'?scenario={self.scenario.pk}'
        response = self.client.post(bulk_url, {'updates': [{'id': self.good.pk, 'container_volume': 70}]}, content_type='application/json')
        self.assertEqual(response.json()['updated'], 1)
        self.good.refresh_from_db()
        self.assertEqual(self.good.container_volume, 70)
        self.client.post(bulk_url, {'updates': [{'id': self.good.pk, 'container_volume': 0}]}, content_type='application/json')
        self.good.refresh_from_db()
        self.assertEqual(self.good.container_volume, 70)
        target = ScenarioModel.objects.create(name='Copy', date_start_plan='2027-01-01', date_end_plan='2027-12-31')
        seed = PGGoods.objects.get(pk=self.good.pk)
        seed.pk = None; seed.scenario_plan = target; seed.container_volume = 65; seed.duty_rate = 0; seed.exw_usd = 1
        seed.save()
        copy_goods(self.scenario, target)
        self.assertEqual(PGGoods.objects.get(scenario_plan=target).container_volume, 70)
        response = self.client.get(reverse('export_pggoods'), {'scenario': self.scenario.pk})
        workbook = load_workbook(io.BytesIO(response.content))
        sheet = workbook.active
        self.assertEqual(sheet.cell(1, 15).value, 'Объём контейнера, м³')
        sheet.cell(2, 15).value = 80
        sheet.cell(2, 16).value = 7.123456789123
        stream = io.BytesIO()
        workbook.save(stream)
        self.client.post(reverse('import_from_excel'), {'scenario': self.scenario.pk, 'excel_file': SimpleUploadedFile('goods.xlsx', stream.getvalue())})
        self.good.refresh_from_db()
        self.assertEqual(self.good.container_volume, 80)
        self.assertEqual(self.good.duty_rate, 7.123456789123)
        sheet.delete_cols(15, 8)
        stream = io.BytesIO()
        workbook.save(stream)
        self.client.post(reverse('import_from_excel'), {'scenario': self.scenario.pk, 'excel_file': SimpleUploadedFile('legacy.xlsx', stream.getvalue())})
        self.good.refresh_from_db()
        self.assertEqual(self.good.container_volume, 80)

    def test_sql_export_adds_container_column_and_sends_custom_value(self):
        from unittest.mock import Mock, patch
        from .models import Purch
        Purch.objects.create(name='Supplier', lag_income=90, lage_make=30)
        self.good.container_volume = 72.5
        self.good.percent_stock_end = .1234
        from decimal import Decimal
        self.good.duty_rate = Decimal('7.25')
        self.good.save()
        connection, cursor = Mock(), Mock()
        connection.cursor.return_value = cursor
        cursor.description = [('id',), ('planning_group',), ('scenario_name',)]
        cursor.fetchall.return_value = []
        cursor.fetchone.side_effect = [(501,), (701,)]
        with patch('model_purch.views.MS_SQL_CONN_STR', 'test'), patch('model_purch.views.pyodbc.connect', return_value=connection):
            self.client.post(reverse('export_scenario_to_sql', args=[self.scenario.pk]))
        calls = cursor.execute.call_args_list
        self.assertTrue(any("COL_LENGTH(N'portal.PGGoods', N'container_volume')" in call.args[0] for call in calls))
        update = next(call for call in calls if call.args[0].startswith('UPDATE [portal].[PGGoods]'))
        self.assertIn('[container_volume] = ?', update.args[0])
        self.assertIn(72.5, update.args[1:])
        merge = next(call for call in calls if 'MERGE INTO portal.PGGoods' in call.args[0])
        self.assertIn(.1234, merge.args[1:])
        self.assertTrue(any('ALTER COLUMN percent_stock_end decimal(18,6)' in call.args[0] for call in calls))
        self.assertIn('[duty_rate] = ?', update.args[0])
        self.assertIn(7.25, update.args[1:])
        self.assertTrue(any("COL_LENGTH(N'portal.PGGoods', N'duty_rate')" in call.args[0] for call in calls))
        connection.rollback.assert_not_called()

    def test_duty_rate_edit_bulk_copy_and_validation(self):
        from decimal import Decimal
        from .services.copying import copy_goods
        self.assertEqual(self.good.duty_rate, 0)
        self.assertContains(self.client.get(self.url), 'name="duty_rate"')
        self.client.post(self.url, dict(self.data, duty_rate='7.25'))
        self.good.refresh_from_db()
        self.assertEqual(self.good.duty_rate, Decimal('7.25'))
        bulk_url = reverse('bulk_update_pggoods') + f'?scenario={self.scenario.pk}'
        for value in ('-1', '101', 'nan', ''):
            response = self.client.post(self.url, dict(self.data, duty_rate=value))
            self.assertEqual(response.status_code, 200)
            self.assertIn('duty_rate', response.context['form'].errors)
            self.client.post(bulk_url, {'updates': [{'id': self.good.pk, 'duty_rate': value}]}, content_type='application/json')
            self.good.refresh_from_db()
            self.assertEqual(self.good.duty_rate, Decimal('7.25'))
        self.client.post(bulk_url, {'updates': [{'id': self.good.pk, 'duty_rate': '12.50'}]}, content_type='application/json')
        self.good.refresh_from_db()
        self.assertEqual(self.good.duty_rate, Decimal('12.50'))
        target = ScenarioModel.objects.create(name='Duty copy', date_start_plan='2027-01-01', date_end_plan='2027-12-31')
        seed = PGGoods.objects.get(pk=self.good.pk)
        seed.pk = None; seed.scenario_plan = target; seed.container_volume = 65; seed.duty_rate = 0; seed.exw_usd = 1
        seed.save()
        copy_goods(self.scenario, target)
        self.assertEqual(PGGoods.objects.get(scenario_plan=target).duty_rate, Decimal('12.50'))
        self.client.post(self.url, self.data)
        self.good.refresh_from_db()
        self.assertEqual(self.good.duty_rate, Decimal('12.50'))

    def test_duty_rate_excel_round_trip_and_legacy_import_preserve_value(self):
        import io
        from decimal import Decimal
        from openpyxl import load_workbook
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.good.duty_rate = Decimal('7.25')
        self.good.save()
        response = self.client.get(reverse('export_pggoods'), {'scenario': self.scenario.pk})
        workbook = load_workbook(io.BytesIO(response.content))
        sheet = workbook.active
        self.assertEqual((sheet.cell(1, 16).value, sheet.cell(2, 16).value), ('Пошлина, %', 7.25))
        self.assertIn('%', sheet.cell(2, 16).number_format)
        sheet.cell(2, 16).value = 12.5
        for legacy in (False, True):
            if legacy:
                sheet.delete_cols(16, 7)
            stream = io.BytesIO()
            workbook.save(stream)
            self.client.post(reverse('import_from_excel'), {'scenario': self.scenario.pk, 'excel_file': SimpleUploadedFile('duty.xlsx', stream.getvalue())})
            self.good.refresh_from_db()
            self.assertEqual(self.good.duty_rate, Decimal('12.50'))

    def test_duty_database_range_constraint(self):
        from django.db import IntegrityError, transaction
        for value in (-1, 101):
            with self.assertRaises(IntegrityError), transaction.atomic():
                PGGoods.objects.filter(pk=self.good.pk).update(duty_rate=value)

    def test_completeness_warning_and_filter(self):
        self.good.weight_kg = 1
        self.good.save()
        from .services.preflight import incomplete_goods, validation_errors
        rows = incomplete_goods(self.scenario)
        self.assertEqual(rows[0]['missing'], 'EXW')
        self.assertTrue(any('EXW' in error and 'больше нуля' in error for error in validation_errors(self.scenario)))
        page = self.client.get(reverse('pggoods_list'), {'scenario': self.scenario.pk, 'incomplete': '1'})
        self.assertContains(page, 'Показать проблемные товары')
        self.assertEqual(page.context['page_obj'].paginator.count, 1)
        self.good.exw_usd = 100
        self.good.save()
        self.assertEqual(incomplete_goods(self.scenario), [])

    def test_missing_purchase_link_filters_goods_in_selected_scenario(self):
        self.good.purch = '   '
        self.good.save()
        other = ScenarioModel.objects.create(name='Other', date_start_plan='2027-01-01', date_end_plan='2027-12-31')
        PGGoods.objects.create(scenario_plan=other, planning_group='Other blank', kind_purch=self.good.kind_purch,
                              volume=.01, exw_usd=10, ddp_usd=10, kddp=1, stock_cnt_day=0, percent_stock_end=0)
        page = self.client.get(reverse('pggoods_list'), {'scenario': self.scenario.pk, 'missing_purchase': '1'})
        self.assertEqual([good.pk for good in page.context['page_obj']], [self.good.pk])
        self.assertContains(page, 'Показаны только товары без закупки')
        results = self.client.get(reverse('results_page'))
        self.assertContains(results, f'scenario={self.scenario.pk}&amp;missing_purchase=1#missing-purchase')
        self.good.purch = 'Supplier'
        self.good.save()
        page = self.client.get(reverse('pggoods_list'), {'scenario': self.scenario.pk, 'missing_purchase': '1'})
        self.assertEqual(page.context['page_obj'].paginator.count, 0)

    def test_purchase_editor_is_directory_select_and_preserves_unknown_value(self):
        page = self.client.get(reverse('pggoods_list'), {'scenario': self.scenario.pk})
        self.assertContains(page, 'name="purch" aria-label="Закупка"')
        self.assertContains(page, '<option value="Supplier" selected>Supplier — нет в справочнике</option>', html=True)
        self.assertNotContains(page, 'list="purchase-options"')

    def test_weight_default_bulk_validation_and_excel_round_trip(self):
        self.assertEqual(self.good.weight_kg, 0)
        page = self.client.get(reverse('pggoods_list'), {'scenario': self.scenario.pk, 'incomplete': '1'})
        self.assertContains(page, 'aria-label="Вес за единицу, кг"')
        self.assertContains(page, 'goods-value-missing')
        from .services.preflight import incomplete_goods
        self.assertIn('Вес', incomplete_goods(self.scenario)[0]['missing'])
        url = reverse('bulk_update_pggoods') + f'?scenario={self.scenario.pk}'
        import json
        result = self.client.post(url, json.dumps({'updates': [{'id': self.good.pk, 'weight_kg': 12.345}]}), content_type='application/json').json()
        self.assertEqual(result['updated'], 1)
        self.assertEqual(result['rows'][0]['values']['weight_kg'], 12.345)
        self.good.refresh_from_db()
        self.assertEqual(self.good.weight_kg, 12.345)
        invalid = self.client.post(url, json.dumps({'updates': [{'id': self.good.pk, 'weight_kg': -1}]}), content_type='application/json').json()
        self.assertEqual(invalid['updated'], 0)
        self.good.refresh_from_db()
        self.assertEqual(self.good.weight_kg, 12.345)
        from io import BytesIO
        from openpyxl import load_workbook
        response = self.client.get(reverse('export_pggoods'), {'scenario': self.scenario.pk})
        workbook = load_workbook(BytesIO(response.content))
        self.assertEqual(workbook.active.cell(1, 24).value, 'Вес за единицу, кг')
        self.assertEqual(workbook.active.cell(2, 24).value, 12.345)
        output = BytesIO()
        workbook.active.cell(2, 24).value = 25.125
        workbook.save(output)
        workbook.close()
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.client.post(reverse('import_from_excel') + f'?scenario={self.scenario.pk}', {'excel_file': SimpleUploadedFile('weight.xlsx', output.getvalue())})
        self.good.refresh_from_db()
        self.assertEqual(self.good.weight_kg, 25.125)
        from .services.copying import copy_goods
        target = ScenarioModel.objects.create(name='Weight copy', date_start_plan='2027-01-01', date_end_plan='2027-12-31')
        copied = PGGoods.objects.create(scenario_plan=target, planning_group=self.good.planning_group,
            kind_purch=self.good.kind_purch, volume=1, exw_usd=10, stock_cnt_day=0, percent_stock_end=0)
        self.assertEqual(copy_goods(self.scenario, target), (1, 0))
        copied.refresh_from_db()
        self.assertEqual(copied.weight_kg, 25.125)

    def test_legacy_scenario_does_not_require_weight(self):
        self.scenario.check_weight_completeness = False
        self.scenario.save()
        self.good.exw_usd = 10
        self.good.save()
        from .services.preflight import incomplete_goods
        self.assertEqual(incomplete_goods(self.scenario), [])
        page = self.client.get(reverse('pggoods_list'), {'scenario': self.scenario.pk})
        self.assertContains(page, 'data-completeness-optional')
        self.assertNotContains(page, 'Не заполнены EXW')
        self.scenario.check_weight_completeness = True
        self.assertIn('Вес', incomplete_goods(self.scenario)[0]['missing'])

    def test_target_stock_percentage_can_be_imported_and_exported_as_excel_percent(self):
        import io
        from openpyxl import load_workbook
        from django.core.files.uploadedfile import SimpleUploadedFile
        url=reverse('import_from_excel')+f'?scenario={self.scenario.pk}'
        response=self.client.get(reverse('export_pggoods'),{'scenario':self.scenario.pk})
        book=load_workbook(io.BytesIO(response.content));sheet=book.active
        self.assertEqual(sheet.cell(2,14).number_format,'0.00%')
        self.assertEqual(sheet.cell(1,14).fill.fgColor.rgb,'00D1FAE5')
        for value,fmt,expected in [(.2534,'0.00%',.2534),('12,34%','General',.1234),(25,'General',.25),(.5,'General',.5),(0,'0.00%',0),(1,'0.00%',1),(None,'General',1),(2,'0.00%',1),(-1,'General',1),(101,'General',1)]:
            with self.subTest(value=value,fmt=fmt):
                sheet.cell(2,14).value=value;sheet.cell(2,14).number_format=fmt
                stream=io.BytesIO();book.save(stream)
                self.client.post(url,{'excel_file':SimpleUploadedFile('stock.xlsx',stream.getvalue())})
                self.good.refresh_from_db()
                self.assertAlmostEqual(self.good.percent_stock_end,expected)
        book.close()
