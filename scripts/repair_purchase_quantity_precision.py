"""Check/apply the purchase UNION precision repair; never execute the procedure."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import re
from uuid import uuid4

ROOT = Path(__file__).resolve().parent.parent
TYPE = 'decimal(28,10)'


def masked(sql):
    return re.sub(r"--[^\n]*|/\*[\s\S]*?\*/|N?'(?:''|[^'])*'",
                  lambda m: ' ' * len(m[0]), sql, flags=re.I)


def ident(name):
    return r'\[?' + re.escape(name) + r'\]?'


def table(name):
    return r'(?:' + ident('ModelPurch') + r'\s*\.\s*)?' + ident('dbo') + r'\s*\.\s*' + ident(name)


def alter_statement(sql):
    code = masked(sql)
    header = re.search(r'\b(?:CREATE\s+(?:OR\s+ALTER\s+)?|ALTER\s+)PROC(?:EDURE)?\s+' + table('sp_CreateTableModel'), code, re.I)
    if not header:
        raise ValueError('Unsupported procedure header; no change applied.')
    keyword = re.match(r'(?:CREATE\s+(?:OR\s+ALTER\s+)?|ALTER\s+)PROC(?:EDURE)?', code[header.start():], re.I)
    return sql[:header.start()] + 'ALTER PROCEDURE' + sql[header.start()+keyword.end():]


def patched_definition(sql):
    code = masked(sql)
    starts = list(re.finditer(r'\bINTO\s+#stock_wo_rt\s+FROM\s*\(', code, re.I))
    if len(starts) != 1:
        raise ValueError('Expected one #stock_wo_rt input UNION; no change applied.')
    start = starts[0].end()
    depth = 1
    end = None
    for pos in range(start, len(code)):
        if code[pos] == '(': depth += 1
        elif code[pos] == ')':
            depth -= 1
            if depth == 0:
                end = pos
                break
    if end is None or not re.match(r'\)\s+(?:AS\s+)?t\s+INNER\s+JOIN\s+' + table('Goods'), code[end:], re.I):
        raise ValueError('Unsupported UNION boundary; no change applied.')
    body = code[start:end]
    qty = ident('Количество')
    stock = ident('ВНаличии')
    dtype = r'decimal\s*\(\s*28\s*,\s*10\s*\)'
    def expression(raw):
        return r'(?P<quantity>(?:CAST\s*\(\s*' + raw + r'\s+AS\s+' + dtype + r'\s*\)|' + raw + r'))'
    patterns = [
        r'\bSELECT\s+' + ident('Date_') + r'\s*,\s*' + ident('Номенклатура') + r'\s*,\s*' + expression(r'-\s*' + qty) + r'\s+(?:AS\s+)?' + qty + r'\s*,\s*IIF\b',
        r'\bSELECT\s+' + ident('ReportDate') + r'\s*,\s*' + ident('Номенклатура') + r'\s*,\s*' + expression(stock) + r'\s*,\s*0\s*,\s*' + stock + r'\s*,\s*0\s*,\s*' + ident('СценарийМодели') + r'\s+FROM\s+' + table('StockModel'),
        r'\bSELECT\s+' + ident('ДатаПоступления') + r'\s*,\s*' + ident('Номенклатура') + r'\s*,\s*' + expression(r'i\s*\.\s*' + stock) + r'\s*,\s*0\s*,\s*0\s*,\s*' + stock + r'\s*,\s*' + ident('СценарийМодели') + r'\s+FROM\s+' + table('IncomesModel') + r'\s+i\b',
    ]
    changes = []
    for pattern in patterns:
        matches = list(re.finditer(pattern, body, re.I))
        if len(matches) != 1:
            raise ValueError('Expected exactly one supported quantity expression in each branch; no change applied.')
        match = matches[0]
        if not match['quantity'].lstrip().upper().startswith('CAST'):
            a, b = match.span('quantity')
            original = sql[start+a:start+b]
            changes.append((start+a, start+b, f'CAST({original} AS {TYPE})'))
    if not changes:
        return sql, 0
    if len(changes) != 3:
        raise ValueError('Partially modified UNION; review manually. No change applied.')
    for a, b, value in reversed(sorted(changes)):
        sql = sql[:a] + value + sql[b:]
    return sql, 3


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--server', default='vm-dwh')
    parser.add_argument('--driver', choices=('ODBC Driver 17 for SQL Server', 'ODBC Driver 18 for SQL Server'), default='ODBC Driver 17 for SQL Server')
    parser.add_argument('--trust-server-certificate', action='store_true')
    parser.add_argument('--apply', action='store_true', help='ALTER the procedure only; does not rebuild data or run calculations')
    args = parser.parse_args()
    if any(c in args.server for c in ';{}\r\n'):
        raise ValueError('Invalid server name.')
    import pyodbc
    trust = 'yes' if args.trust_server_certificate else 'no'
    connection = pyodbc.connect(f'DRIVER={{{args.driver}}};SERVER={args.server};DATABASE=ModelPurch;Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate={trust};', autocommit=False, timeout=15)
    try:
        cursor = connection.cursor()
        cursor.execute("SELECT DB_NAME(), definition, uses_ansi_nulls, uses_quoted_identifier FROM sys.sql_modules WHERE object_id=OBJECT_ID(N'dbo.sp_CreateTableModel')")
        row = cursor.fetchone()
        if not row or row[0] != 'ModelPurch' or not row[1]:
            raise ValueError('Procedure definition unavailable in ModelPurch; no change applied.')
        original, ansi, quoted = row[1:]
        updated, count = patched_definition(original)
        if not count:
            print('Already repaired: all three input quantities use decimal(28,10).')
            connection.rollback()
            return
        statement = alter_statement(updated)
        before = alter_statement(original)
        folder = ROOT / '.local' / 'sql-repairs' / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid4().hex[:6])
        folder.mkdir(parents=True, exist_ok=False)
        settings = f'SET ANSI_NULLS {"ON" if ansi else "OFF"};\nGO\nSET QUOTED_IDENTIFIER {"ON" if quoted else "OFF"};\nGO\n'
        (folder / 'before.sql').write_text(settings + before + '\nGO\n', encoding='utf-8')
        (folder / 'after.sql').write_text(settings + statement + '\nGO\n', encoding='utf-8')
        print('Recognized three input quantity casts. Preview/rollback SQL saved locally: ' + str(folder))
        if not args.apply:
            connection.rollback()
            print('CHECK ONLY: SQL Server unchanged. Repeat with --apply to install the reviewed repair.')
            return
        cursor.execute('SET XACT_ABORT ON; SET LOCK_TIMEOUT 15000;')
        cursor.execute("SELECT definition FROM sys.sql_modules WHERE object_id=OBJECT_ID(N'dbo.sp_CreateTableModel')")
        if cursor.fetchone()[0] != original:
            raise ValueError('Procedure changed since preview; no change applied.')
        cursor.execute(f'SET ANSI_NULLS {"ON" if ansi else "OFF"}; SET QUOTED_IDENTIFIER {"ON" if quoted else "OFF"};')
        cursor.execute(statement)
        cursor.execute("SELECT definition FROM sys.sql_modules WHERE object_id=OBJECT_ID(N'dbo.sp_CreateTableModel')")
        installed = cursor.fetchone()[0]
        if patched_definition(installed)[1] != 0:
            raise ValueError('Post-install verification failed; transaction rolled back.')
        connection.commit()
        print('APPLIED and verified. Run all purchase-model calculation steps, process the cube, then refresh Excel.')
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


if __name__ == '__main__':
    main()
