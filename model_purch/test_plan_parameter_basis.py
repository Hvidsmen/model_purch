"""Reference unit prices use the final-year plan; procurement keeps its full window."""
import sqlite3
from datetime import date
from unittest.mock import Mock
from django.test import TestCase, SimpleTestCase
from django.core.exceptions import ValidationError
from django.urls import reverse
from . import test_pricing as fixtures
from .models import ScenarioPlanSales
from .services.erp_plan_parameters import update_parameters, parameter_period, SQL


class ParameterBasisTests(TestCase):
    setUp=fixtures.ProductPricingTests.setUp

    def test_final_year_reference_preserves_full_procurement_quantity_and_stock_date(self):
        self.scenario.date_start_plan=date(2026,11,2)
        self.scenario.date_end_plan=date(2027,12,31)
        self.scenario.save()
        end_plan=ScenarioPlanSales.objects.create(scenario_model=self.scenario,name='Plan 2027',flag_order_in_purch=True)
        ScenarioPlanSales.objects.create(scenario_model=self.scenario,name='Plan 2026',flag_order_in_purch=False)
        connection,cursor=Mock(),Mock()
        # Reference quantities differ from the full procurement quantities.
        cursor.fetchall.return_value=[('Unit',100,.1,1000,80,.4,25,90,.3,200,10),(' unit ',300,.5,100,80,.4,25,90,.3,200,30)]
        update_parameters(self.scenario,connector=Mock(return_value=(connection,cursor)))
        self.good.refresh_from_db()
        self.assertEqual((self.good.plan_ddp_usd,self.good.plan_volume),(250,.4))
        self.assertEqual(self.good.plan_quantity,1100)
        self.assertEqual(self.good.stock_quantity,50)
        self.assertEqual(self.good.fact_ddp_usd,90)
        self.assertEqual(cursor.execute.call_args.args[1:],('2026-11-02','2027-12-31','2027-01-01','2027-12-31','Plan 2027','Plan 2027','Plan 2026'))
        page=self.client.get(reverse('goods_plan_parameters',args=[self.scenario.pk]))
        self.assertContains(page,'01.01.2027')
        self.assertEqual(page.context['parameter_sources'],['Plan 2027'])
        self.assertEqual(page.context['sources'],['Plan 2027','Plan 2026'])
        # A flag change during loading invalidates the response atomically.
        before=self.good.plan_ddp_usd
        def changed():
            end_plan.flag_order_in_purch=False;end_plan.save(update_fields=['flag_order_in_purch'])
            return [('Unit',999,.9,100,None,None,None,None,None,None,10)]
        cursor.fetchall.side_effect=changed
        with self.assertRaises(ValidationError):update_parameters(self.scenario,connector=Mock(return_value=(connection,cursor)))
        self.good.refresh_from_db();self.assertEqual(self.good.plan_ddp_usd,before)

    def test_plan_volume_weights_physical_units_independently_of_ddp_accounting_units(self):
        self.scenario.refresh_from_db()
        ScenarioPlanSales.objects.create(scenario_model=self.scenario,name='Plan',flag_order_in_purch=True)
        connection,cursor=Mock(),Mock()
        cursor.fetchall.return_value=[('Unit',100,.1,1000,80,.4,25,90,.3,200,10,100),
                                     (' unit ',300,.5,100,80,.4,25,90,.3,200,30,100)]
        update_parameters(self.scenario,connector=Mock(return_value=(connection,cursor)))
        self.good.refresh_from_db()
        self.assertAlmostEqual(self.good.plan_volume,.3)
        self.assertEqual(self.good.plan_ddp_usd,250)
        self.assertEqual(self.good.plan_quantity,1100)
        self.assertIn('plan_.PlanVolume / NULLIF(plan_.PlanVolumeQuantity, 0)',SQL)
        self.assertIn('SUM(p.Количество * d.P_) AS PlanVolumeQuantity',SQL)
        self.assertIn('SUM(p.Количество * d.P_ * n.ОбъемЧислитель) AS PlanVolume',SQL)

    def test_unmarked_plan_is_not_silently_used_as_reference(self):
        ScenarioPlanSales.objects.create(scenario_model=self.scenario,name='Bridge 2026',flag_order_in_purch=False)
        connector=Mock()
        with self.assertRaisesMessage(ValidationError,'Отметьте план'):
            update_parameters(self.scenario,connector=connector)
        connector.assert_not_called()

    def test_reference_period_is_intersected_with_procurement_window(self):
        self.scenario.date_start_plan=date(2027,4,1);self.scenario.date_end_plan=date(2027,9,30)
        self.assertEqual(parameter_period(self.scenario),(date(2027,4,1),date(2027,9,30)))


class ParameterBasisSQLTests(SimpleTestCase):
    def test_actual_sql_separates_reference_plan_from_bridge_quantity(self):
        db=sqlite3.connect(':memory:');self.addCleanup(db.close)
        db.execute('CREATE TABLE plans (НоменклатураСсылка,ПодразделениеСсылка,Период,Сценарий,Количество,Сумма,даичи_СуммаДДП)')
        db.execute('CREATE TABLE goods (Ссылка,Наименование,Даичи_ГруппаПланирования,ОбъемЧислитель)')
        db.execute('CREATE TABLE models (ModelCode,FlagAccountingQtyBA)')
        db.execute('CREATE TABLE subdivisions (Ссылка)')
        db.execute("INSERT INTO goods VALUES ('id','Model','LCAC',.783)")
        db.execute("INSERT INTO models VALUES ('Model',1)");db.execute("INSERT INTO subdivisions VALUES ('branch')")
        db.executemany('INSERT INTO plans VALUES (?,?,?,?,?,?,?)',[
            ('id','branch','2026-11-01','Bridge',1000,1,999999),
            ('id','branch','2026-11-01','End',10,1,999999),
            ('id','branch','2027-01-01','End',9,1,5312.51),
            ('id','branch','2027-01-01','Bridge',100,1,999999),
        ])
        prefix="""WITH parameters(DateFrom,DateTo,PlanFrom,PlanTo) AS (VALUES ('2026-11-02','2027-12-31','2027-01-01','2027-12-31')),
        work_days(FullDateAlternateKey,CalendarYear,MonthNumberOfYear,P_) AS (VALUES ('2026-11-02',2026,11,1.0),('2027-01-04',2027,1,1.0)) """
        def query(name,end):
            text=SQL.split('), '+name+' AS (',1)[1].split('), '+end+' AS (',1)[0]
            for old,new in [('DataWH.erp.[РегистрыНакопления.ПланыПродаж]','plans'),('DataWH.erp.[Справочники.Номенклатура]','goods'),('DataWH.dbo.ModelCodeERP','models'),('DataWH.erp.[Справочники.СтруктураПредприятия]','subdivisions')]:text=text.replace(old,new)
            text=text.replace('YEAR(CAST(p.Период AS date))',"CAST(substr(p.Период,1,4) AS INT)").replace('MONTH(CAST(p.Период AS date))',"CAST(substr(p.Период,6,2) AS INT)")
            return prefix+text.replace('/*SCENARIOS*/',"'End'").replace('/*QUANTITY_SCENARIOS*/',"'End','Bridge'")
        _,qty,amount,volume,volume_quantity=db.execute(query('plan_','plan_quantity')).fetchone()
        self.assertEqual(qty,9)
        self.assertAlmostEqual(amount/qty,590.2788888889)
        self.assertAlmostEqual(volume/volume_quantity,.783)
        db.execute("INSERT INTO goods VALUES ('id2','Component','LCAC',.1)")
        db.execute("INSERT INTO models VALUES ('Component',0)")
        db.execute("INSERT INTO plans VALUES ('id2','branch','2027-01-01','End',10,1,0)")
        _,accounted,ddp,physical_volume,physical_quantity=db.execute(query('plan_','plan_quantity')).fetchone()
        self.assertEqual(accounted,9)
        self.assertEqual(physical_quantity,19)
        self.assertAlmostEqual(physical_volume/physical_quantity,(9*.783+10*.1)/19)
        self.assertEqual(db.execute(query('plan_quantity','sales')).fetchone(),('LCAC',1119))
