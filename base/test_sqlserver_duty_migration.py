from importlib import import_module
from types import SimpleNamespace
from unittest.mock import Mock
from django.db.migrations.loader import MigrationLoader
from django.test import SimpleTestCase


class DutyMigrationTests(SimpleTestCase):
    def states(self):
        migration=import_module('model_purch.migrations.0025_alter_goodsgroup_duty_rate_alter_pggoods_duty_rate').Migration('0025','model_purch')
        before=MigrationLoader(None).project_state(('model_purch','0024_goodsgroup_container_volume_and_more'))
        result=[]
        for operation in migration.operations:
            after=before.clone();operation.state_forwards('model_purch',after)
            result.append((operation,before,after));before=after
        return result

    def test_sqlserver_removes_check_before_alter_and_restores_it_without_mutating_state(self):
        for operation,before,after in self.states():
            events=[]
            def altered(model,old,new):
                self.assertNotIn(operation.check_names[operation.model_name_lower],[c.name for c in model._meta.constraints])
                self.assertEqual(old.get_internal_type(),'DecimalField')
                self.assertEqual(new.get_internal_type(),'FloatField')
                events.append('alter')
            editor=SimpleNamespace(connection=SimpleNamespace(vendor='microsoft',alias='default'),
                remove_constraint=lambda *args:events.append('drop'),alter_field=altered,add_constraint=lambda *args:events.append('add'))
            old_names=[c.name for c in before.apps.get_model('model_purch',operation.model_name)._meta.constraints]
            new_names=[c.name for c in after.apps.get_model('model_purch',operation.model_name)._meta.constraints]
            operation.database_forwards('model_purch',editor,before,after)
            self.assertEqual(events,['drop','alter','add'])
            self.assertEqual([c.name for c in before.apps.get_model('model_purch',operation.model_name)._meta.constraints],old_names)
            self.assertEqual([c.name for c in after.apps.get_model('model_purch',operation.model_name)._meta.constraints],new_names)

    def test_sqlite_uses_native_alter_with_checks_in_model_state(self):
        for operation,before,after in self.states():
            editor=SimpleNamespace(connection=SimpleNamespace(vendor='sqlite',alias='default'),remove_constraint=Mock(),add_constraint=Mock(),alter_field=Mock())
            operation.database_forwards('model_purch',editor,before,after)
            editor.remove_constraint.assert_not_called();editor.add_constraint.assert_not_called()
            model=editor.alter_field.call_args.args[0]
            self.assertIn(operation.check_names[operation.model_name_lower],[c.name for c in model._meta.constraints])

    def test_reverse_also_removes_and_restores_check(self):
        for operation,before,after in self.states():
            editor=Mock();editor.connection=SimpleNamespace(vendor='microsoft',alias='default')
            operation.database_backwards('model_purch',editor,after,before)
            self.assertEqual([call[0] for call in editor.method_calls],['remove_constraint','alter_field','add_constraint'])
            self.assertEqual(editor.alter_field.call_args.args[2].get_internal_type(),'DecimalField')

    def test_mssql_generates_explicit_drop_and_recreate_of_known_checks(self):
        from mssql.base import DatabaseWrapper
        from mssql.schema import DatabaseSchemaEditor
        connection=DatabaseWrapper({'ENGINE':'mssql','NAME':'Portal_Test_offline','OPTIONS':{},'TIME_ZONE':None,'AUTOCOMMIT':True},alias='offline')
        connection.__dict__['sql_server_version']=2019
        for operation,before,after in self.states():
            model=before.apps.get_model('model_purch',operation.model_name)
            name=operation.check_names[operation.model_name_lower]
            constraint=next(c for c in model._meta.constraints if c.name==name)
            with DatabaseSchemaEditor(connection,collect_sql=True,atomic=False) as schema:
                schema.remove_constraint(model,constraint)
                target=after.apps.get_model('model_purch',operation.model_name)
                schema.add_constraint(target,next(c for c in target._meta.constraints if c.name==name))
            sql='\n'.join(schema.collected_sql)
            self.assertIn('DROP CONSTRAINT ['+name+']',sql)
            self.assertIn('ADD CONSTRAINT ['+name+'] CHECK',sql)
