"""Case-insensitive, edge-whitespace matching without SQL Server CLR regex."""
import re
from django.db.models import CharField, Func
from django.db.models.lookups import IRegex, Lookup

# Unicode whitespace recognized by Python str.strip()/re \s, excluding NUL.
WHITESPACE='\t\n\v\f\r\x1c\x1d\x1e\x1f \x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000'


class SqlServerEdgeWhitespace(Func):
    output_field=CharField()

    def as_microsoft(self,compiler,connection,**extra_context):
        lhs,params=compiler.compile(self.source_expressions[0])
        lhs=f'({lhs} COLLATE Latin1_General_100_BIN2)'
        pattern='%[^'+WHITESPACE+']%'
        # Appending a non-space makes LEN include original trailing spaces.
        sql=(f"CASE WHEN PATINDEX(%s, {lhs})=0 THEN N'' ELSE "
             f"SUBSTRING({lhs}, PATINDEX(%s, {lhs}), "
             f"LEN({lhs}+N'#')-PATINDEX(%s, {lhs})-PATINDEX(%s, REVERSE({lhs}))+1) END")
        values=[pattern,*params,*params,pattern,*params,*params,pattern,*params,pattern,*params]
        return sql,values


class ExcludedSubdivisionName(Lookup):
    lookup_name='excluded_subdivision_name'

    def get_prep_lookup(self):
        return tuple(self.rhs)

    def as_sql(self,compiler,connection):
        pattern=r'^\s*('+'|'.join(re.escape(name) for name in self.rhs)+r')\s*$'
        return compiler.compile(IRegex(self.lhs,pattern))

    def as_microsoft(self,compiler,connection):
        lhs,params=compiler.compile(SqlServerEdgeWhitespace(self.lhs))
        if not self.rhs:return '1=0',[]
        return 'UPPER('+lhs+') IN ('+', '.join('UPPER(%s)' for _ in self.rhs)+')',[*params,*self.rhs]
