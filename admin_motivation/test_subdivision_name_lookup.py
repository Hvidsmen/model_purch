import json
from io import StringIO
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from unittest.mock import patch
from django.core import serializers
from django.core.management import call_command
from django.db.models import Value
from django.test import TestCase, SimpleTestCase
from .models import Chanel,Subdivision,DirectorEmployee
from .services.subdivision_name_lookup import WHITESPACE,SqlServerEdgeWhitespace


NAMES=('Retail','Вентиляция','A.B','Two Names')


class SubdivisionNameScopeTests(TestCase):
    def setUp(self):
        self.channel=Chanel.objects.create(chanel_name='Lookup tests')

    def branch(self,name):
        return Subdivision.all_objects.create(subdivision_key='key-'+str(Subdivision.all_objects.count()),subdivision_name=name,subdivision_global=name,chanel=self.channel)

    def test_existing_sqlite_scope_handles_whitespace_case_literal_names_and_merges(self):
        for name in ('retail','\t\r\nВеНтИлЯцИя\xa0','\u2003A.B\u3000',' Two Names '):self.branch(name)
        keep=[self.branch(name) for name in ('Retail Plus','AxB','Two  Names','Москва')]
        merged=self.branch('Old source');merged.merged_into=keep[-1];merged.save()
        with patch('admin_motivation.services.subdivision_scope.excluded_names',return_value=NAMES):
            self.assertSetEqual(set(Subdivision.objects.values_list('pk',flat=True)),{r.pk for r in keep})
        self.assertEqual(Subdivision.all_objects.count(),9)

    def test_loaddata_preserves_many_to_many_ids_including_excluded_and_merged(self):
        active=self.branch('Москва');excluded=self.branch('Retail')
        merged=self.branch('Source');merged.merged_into=active;merged.save()
        director=DirectorEmployee.objects.create(full_name='Fixture director')
        data=json.loads(serializers.serialize('json',[director]))
        data[0]['fields']['subdivisions']=[active.pk,excluded.pk,merged.pk]
        director.subdivisions.add(active)
        with TemporaryDirectory() as folder:
            fixture=Path(folder)/'directors.json';fixture.write_text(json.dumps(data),encoding='utf-8')
            with patch('admin_motivation.services.subdivision_scope.excluded_names',return_value=NAMES):
                call_command('loaddata',str(fixture),stdout=StringIO(),verbosity=0)
        through=director.subdivisions.through
        self.assertSetEqual(set(through.objects.filter(directoremployee_id=director.pk).values_list('subdivision_id',flat=True)),{active.pk,excluded.pk,merged.pk})


class SqlServerSubdivisionNameCompileTests(SimpleTestCase):
    def connection(self):
        from mssql.base import DatabaseWrapper
        connection=DatabaseWrapper({'ENGINE':'mssql','NAME':'Portal_Test_offline','OPTIONS':{},'TIME_ZONE':None,'AUTOCOMMIT':True},alias='offline')
        connection.__dict__['sql_server_version']=2019
        return connection

    def test_sqlserver_manager_and_related_query_compile_without_clr_regex(self):
        with patch('admin_motivation.services.subdivision_scope.excluded_names',return_value=NAMES):
            queries=[Subdivision.objects.all(),DirectorEmployee(pk=1).subdivisions.all()]
        for query in queries:
            sql,params=query.query.get_compiler(connection=self.connection()).as_sql()
            self.assertNotIn('REGEXP',sql.upper())
            self.assertIn('PATINDEX',sql)
            self.assertIn('REVERSE',sql)
            self.assertIn('UPPER(',sql)
            self.assertIn('merged_into_id',sql)
            start=list(params).index(NAMES[0])
            self.assertEqual(list(params[start:start+len(NAMES)]),list(NAMES))

    def test_unicode_whitespace_matches_python_regex_definition(self):
        self.assertEqual(set(WHITESPACE),{chr(i) for i in range(0x3100) if re.match(r'\s',chr(i))})

    def test_expression_parameters_follow_repeated_source_order(self):
        connection=self.connection()
        compiler=Subdivision.all_objects.all().query.get_compiler(connection=connection)
        sql,params=compiler.compile(SqlServerEdgeWhitespace(Value('Retail ')))
        self.assertEqual(sql.count('%s'),len(params))
        self.assertEqual(params.count('Retail '),6)
        self.assertEqual(params.count('%[^'+WHITESPACE+']%'),4)
