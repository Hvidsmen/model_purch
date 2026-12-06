"""Keep Django's identity, FK, M2M and transaction handling with streaming JSON."""
from django.core import serializers
from django.core.management.base import CommandError
from django.core.management.commands.loaddata import Command as LoadCommand
from portal.trial_transfer import require_trial


class Command(LoadCommand):
    help='Потоковая загрузка JSON только в помеченную тестовую базу SQL Server.'
    def handle(self,*fixture_labels,**options):
        connection=require_trial()
        with connection.cursor() as cursor:
            cursor.execute("SELECT CAST(value AS nvarchar(100)) FROM sys.extended_properties WHERE class=0 AND name=N'PortalSqliteTrialPhase'")
            row=cursor.fetchone()
        if not row or row[0]!='loading':raise CommandError('Загрузка разрешена только на этапе loading тестового переноса.')
        original=serializers.get_serializer('json').__module__
        serializers.register_serializer('json','portal.trial_stream_json')
        try:return super().handle(*fixture_labels,**options)
        finally:serializers.register_serializer('json',original)
