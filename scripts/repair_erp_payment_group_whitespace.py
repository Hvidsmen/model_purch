"""Add an unambiguous whitespace fallback to the ERP payment view, not ERP data."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import re
from uuid import uuid4

ROOT=Path(__file__).resolve().parent.parent
MARKER='Portal ERP payment group whitespace fallback v1'
FALLBACK='COALESCE(pg.GoodsKey, pg_clean.GoodsKey, s.name)'


def normalized(expression):
    return (f"NULLIF(LTRIM(RTRIM(REPLACE(REPLACE(REPLACE(REPLACE({expression}, "
            "NCHAR(9), N''), NCHAR(13), N''), NCHAR(10), N''), NCHAR(160), N' '))), N'')")


APPLY=f'''\n    -- {MARKER}
    OUTER APPLY (
        SELECT MIN(clean.GoodsKey) AS GoodsKey
        FROM ModelPurch.portal.vPGGoods_Lag clean
        WHERE pg.GoodsKey IS NULL
          AND clean.scenario_name = s.name
          AND {normalized('clean.planning_group')} =
              {normalized('n.Даичи_ГруппаПланирования')}
        HAVING COUNT_BIG(*) = 1
    ) pg_clean
'''


def masked(sql):
    return re.sub(r"--[^\n]*|/\*[\s\S]*?\*/|N?'(?:''|[^'])*'",
        lambda match:' '*len(match[0]),sql,flags=re.I)


def header(sql):
    match=re.search(r'\b(?:CREATE\s+(?:OR\s+ALTER\s+)?|ALTER\s+)VIEW\s+\[?dbo\]?\s*\.\s*\[?vOrderPayERP\]?\b',masked(sql),re.I)
    if not match:raise ValueError('Unsupported view header; no change applied.')
    return match


def alter(sql):
    match=header(sql)
    keyword=re.match(r'(?:CREATE\s+(?:OR\s+ALTER\s+)?|ALTER\s+)VIEW',sql[match.start():],re.I)
    return sql[:match.start()]+'ALTER VIEW'+sql[match.start()+keyword.end():]


def patched_definition(sql):
    header(sql)
    code=masked(sql)
    if MARKER in sql:
        if sql.count(MARKER)!=1 or APPLY not in sql or sql.count(FALLBACK)!=2:
            raise ValueError('Incomplete previous repair; review manually.')
        return sql,0
    if re.search(r'\bpg_clean\b',code,re.I):raise ValueError('Fallback alias already exists.')
    joins=list(re.finditer(
        r'LEFT\s+JOIN\s+(?:\[?ModelPurch\]?\s*\.\s*)?\[?portal\]?\s*\.\s*\[?vPGGoods_Lag\]?\s+pg\s+'
        r'ON\s+pg\.GoodsKey\s*=\s*CONCAT\s*\(\s*COALESCE\s*\(\s*n\.Даичи_ГруппаПланирования\s*,\s*N?\x27\x27\s*\)\s*,\s*s\.name\s*\)',sql,re.I))
    joins=[m for m in joins if code[m.start():m.start()+4].upper()=='LEFT']
    matches=list(re.finditer(r'COALESCE\s*\(\s*pg\.GoodsKey\s*,\s*s\.name\s*\)',code,re.I))
    if len(joins)!=1 or len(matches)!=2:
        raise ValueError('Expected one exact goods join and two fallback keys; no change applied.')
    edits=[(m.start(),m.end(),FALLBACK) for m in matches]
    edits.append((joins[0].end(),joins[0].end(),APPLY))
    for start,end,value in sorted(edits,reverse=True):sql=sql[:start]+value+sql[end:]
    if patched_definition(sql)[1]!=0:raise ValueError('Repair validation failed.')
    return sql,3


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--server',default='vm-dwh')
    parser.add_argument('--driver',choices=('ODBC Driver 17 for SQL Server','ODBC Driver 18 for SQL Server'),default='ODBC Driver 17 for SQL Server')
    parser.add_argument('--trust-server-certificate',action='store_true')
    parser.add_argument('--apply',action='store_true')
    args=parser.parse_args()
    if any(c in args.server for c in ';{}\r\n'):raise ValueError('Invalid server name.')
    import pyodbc
    trust='yes' if args.trust_server_certificate else 'no'
    connection=pyodbc.connect(f'DRIVER={{{args.driver}}};SERVER={args.server};DATABASE=ModelPurch;Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate={trust};',autocommit=False,timeout=15)
    connection.timeout=60
    try:
        cursor=connection.cursor()
        cursor.execute("SELECT DB_NAME(),definition,uses_ansi_nulls,uses_quoted_identifier FROM sys.sql_modules WHERE object_id=OBJECT_ID(N'dbo.vOrderPayERP')")
        row=cursor.fetchone()
        if not row or row[0]!='ModelPurch' or not row[1]:raise ValueError('View definition unavailable; no change applied.')
        original,ansi,quoted=row[1:]
        updated,count=patched_definition(original)
        if not count:
            connection.rollback();print('Already repaired.');return
        folder=ROOT/'.local'/'sql-repairs'/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid4().hex[:6])
        folder.mkdir(parents=True,exist_ok=False)
        settings=f'SET ANSI_NULLS {"ON" if ansi else "OFF"};\nGO\nSET QUOTED_IDENTIFIER {"ON" if quoted else "OFF"};\nGO\n'
        (folder/'before.sql').write_text(settings+alter(original)+'\nGO\n',encoding='utf-8')
        (folder/'after.sql').write_text(settings+alter(updated)+'\nGO\n',encoding='utf-8')
        print('Preview and rollback SQL saved locally: '+str(folder))
        if not args.apply:
            connection.rollback();print('CHECK ONLY: SQL Server unchanged. Repeat with --apply to install.');return
        cursor.execute('SET XACT_ABORT ON; SET LOCK_TIMEOUT 15000;')
        cursor.execute("SELECT definition FROM sys.sql_modules WHERE object_id=OBJECT_ID(N'dbo.vOrderPayERP')")
        if cursor.fetchone()[0]!=original:raise ValueError('View changed since preview; no change applied.')
        cursor.execute(f'SET ANSI_NULLS {"ON" if ansi else "OFF"}; SET QUOTED_IDENTIFIER {"ON" if quoted else "OFF"};')
        cursor.execute(alter(updated))
        cursor.execute("SELECT definition FROM sys.sql_modules WHERE object_id=OBJECT_ID(N'dbo.vOrderPayERP')")
        installed=cursor.fetchone()[0]
        if patched_definition(installed)[1]!=0:raise ValueError('Post-install verification failed.')
        connection.commit()
        print('APPLIED and verified. Process the ERP supplier-payment measure group/cube, then refresh Excel.')
    except Exception:
        connection.rollback();raise
    finally:connection.close()


if __name__=='__main__':main()
