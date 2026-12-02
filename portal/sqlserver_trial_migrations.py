"""Backend-specific DDL for indexed text; SQLite and model state stay intact."""
from django.db import migrations, models

POWER_KEY_LENGTH = 255


class CreateBlockPairModel(migrations.CreateModel):
    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor == 'microsoft':
            # nvarchar(max) cannot participate in the (group_id, power) key.
            # Adapt a private state copy, leaving the source SQLite schema and
            # historical/runtime TextField semantics unchanged.
            to_state = to_state.clone()
            to_state.alter_field(
                app_label, self.name_lower, 'power',
                models.CharField('Мощность', max_length=POWER_KEY_LENGTH),
                preserve_default=True,
            )
        return super().database_forwards(app_label, schema_editor, from_state, to_state)


class AlterDutyRate(migrations.AlterField):
    """SQL Server requires named checks removed before changing decimal to float."""
    check_names = {'goodsgroup': 'goods_group_duty_range', 'pggoods': 'pggoods_duty_rate_range'}

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor != 'microsoft':
            return super().database_forwards(app_label, schema_editor, from_state, to_state)
        target = to_state.apps.get_model(app_label, self.model_name)
        if not self.allow_migrate_model(schema_editor.connection.alias, target):
            return
        name = self.check_names.get(self.model_name_lower)
        if self.name != 'duty_rate' or name is None:
            raise ValueError('AlterDutyRate supports only the two known duty-rate checks.')
        source = from_state.apps.get_model(app_label, self.model_name)
        before = [c for c in source._meta.constraints if c.name == name]
        after = [c for c in target._meta.constraints if c.name == name]
        if len(before) != 1 or len(after) != 1:
            raise ValueError('Duty-rate check is missing or ambiguous; migration stopped.')
        private_from, private_to = from_state.clone(), to_state.clone()
        private_from.remove_constraint(app_label, self.model_name_lower, name)
        private_to.remove_constraint(app_label, self.model_name_lower, name)
        schema_editor.remove_constraint(source, before[0])
        super().database_forwards(app_label, schema_editor, private_from, private_to)
        schema_editor.add_constraint(target, after[0])
