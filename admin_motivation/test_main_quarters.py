from django.test import SimpleTestCase,override_settings
from django.http import QueryDict
from .test_pilot_calculation import procedure
from .services.pilot_calculation import main_patch
from .services.reports_next import selected_periods
from .services.calculation_pipeline import main_projection
from .services.main_quarter_mode import enabled,all_subdivisions,periods


class MainQuarterTests(SimpleTestCase):
    def test_legacy_moscow_uses_q4_and_year_with_existing_guards(self):
        sql=main_patch(procedure())
        self.assertEqual(sql.count('WHERE 1=0 AND'),3)
        self.assertIn('IIF(Квартал=4,СуммаМотивацииUSDГод,0)',sql)
        self.assertIn('IF 1=0\nINSERT INTO',sql)
        self.assertIn('SUBSTRING',main_projection())
        self.assertEqual(selected_periods(QueryDict('period=all')),['4','5'])

    @override_settings(MOTIVATION_MAIN_ALL_QUARTERS=True,MOTIVATION_MAIN_ALL_SUBDIVISIONS=True)
    def test_old_temporary_switches_cannot_expand_moscow_namespace(self):
        self.assertFalse(enabled());self.assertFalse(all_subdivisions())
        self.assertEqual(periods(),('4','5'))

    def test_separate_main_snapshot_engine_is_not_changed(self):
        from .services.calculation_variants import full_year_patch
        sql=full_year_patch(procedure())
        self.assertNotIn('WHERE 1=0 AND',sql)
        self.assertIn('WHERE Квартал=1',sql)
