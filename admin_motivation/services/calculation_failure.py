"""Extract a limited diagnostic from a worker log without exposing SQL or data."""
from pathlib import Path
import re

from django.conf import settings


REASONS = {
    '207': 'SQL Server не нашёл столбец. Проверьте версии схемы и процедур.',
    '208': 'SQL Server не нашёл таблицу или представление. Проверьте базу и схему.',
    '229': 'Недостаточно прав для операции SQL Server.',
    '1205': 'SQL Server прервал запрос из-за взаимной блокировки.',
    '1222': 'Истекло время ожидания блокировки.',
    '2628': 'Значение не помещается в столбец.',
    '8152': 'Значение не помещается в столбец.',
    '8115': 'Переполнение числового типа в SQL Server.',
    '8134': 'Деление на ноль в SQL Server.',
    '8003': 'Превышено число параметров SQL-запроса.',
    '2601': 'Нарушена уникальность данных.',
    '2627': 'Нарушена уникальность данных.',
    '18456': 'SQL Server отклонил вход.',
    '08S01': 'Прервалась связь с SQL Server.',
    '08001': 'Не удалось подключиться к SQL Server.',
    'HYT00': 'Истекло время ожидания операции SQL Server.',
    'HYT01': 'Истекло время подключения к SQL Server.',
}


# Match only a quoted SQL identifier immediately before native error 208.
# ODBC uses the server language and repr() may escape quotes in worker logs.
_OBJECT = r'(?:\[?[A-Za-z_][A-Za-z0-9_]{0,127}\]?\.){0,2}\[?#?[A-Za-z_][A-Za-z0-9_]{0,127}\]?'
_MISSING = re.compile(
    r"""(?:invalid object name|недопустимое имя объекта|неверное имя объекта)\s+"""
    r"""['"«](?P<object>""" + _OBJECT + r""")['"»]\.?\s*\(208\)""", re.I
)


def missing_object(message):
    match = _MISSING.search(message.replace("\\'", "'").replace('\\"', '"'))
    return match['object'] if match else ''


def sql_reason(message):
    state = re.search(r"(?:\['?|\(')([0-9A-Z]{5})(?:\]|')", message)
    if not state:
        return ''
    numbers = re.findall(r'\((-?\d{1,6})\)(?=\s*(?:\(SQL|;|$|[\x27"]))', message)
    code = next((n for n in numbers if n in REASONS), None)
    label = 'SQLSTATE ' + state[1] + (', SQL ' + (code or numbers[0]) if numbers else '')
    if code == '208':
        name = missing_object(message)
        if name:
            label += ' · Объект ' + name
    return REASONS.get(code or state[1], 'Ошибка SQL Server.') + ' ' + label


def _nearby_update(run):
    from datetime import datetime
    from scripts.portal_update_state import history
    checkpoint = run.metadata.get('progress_at')
    if not isinstance(checkpoint, int):
        return ''
    try:
        for record in history(settings.BASE_DIR, limit=100):
            for event in record.get('events', []):
                if event.get('stage') != 'stop':
                    continue
                delta = int(datetime.fromisoformat(event['at']).timestamp()) - checkpoint
                if 0 <= delta <= 60:
                    project = 'SB' if record.get('sb_only') else 'DA'
                    return f'Через {delta} с после последнего прогресса обновление {project} запросило остановку портала.'
    except (OSError, KeyError, ValueError, TypeError):
        pass
    return ''


def diagnostic(run):
    result = [f'Запуск {run.pk}', run.stage]
    ref = re.search(r'Код: ([a-f0-9]{12})$', run.error)
    missing = 'Запись не найдена в журнале этого сервера.'
    if not ref:
        if run.stage.startswith('Расчёт прерван'):
            result.append('Процесс не оставил итогового статуса.')
            result.append(_nearby_update(run) or 'Совпадение с остановкой портала не установлено.')
            return '\n'.join(result)
        return '\n'.join(result + [missing])
    result.append('Код: ' + ref[1])
    path = Path(settings.BASE_DIR) / '.local' / 'shareholder-runs' / f'{run.pk}.log'
    try:
        with path.open('rb') as stream:
            stream.seek(max(0, stream.seek(0, 2) - 131072))
            text = stream.read(131072).decode('utf-8', 'replace')
    except OSError:
        return '\n'.join(result + [missing])
    marker = f'Shareholder calculation {run.pk} failed, reference {ref[1]}'
    _, found, trace = text.rpartition(marker)
    if not found:
        return '\n'.join(result + [missing])
    for line in trace.splitlines():
        frame = re.match(r'  File ".*[/\\]admin_motivation[/\\](?:services[/\\])?(\w+\.py)", line (\d+)', line)
        if frame:
            result.append(f'{frame[1]}:{frame[2]}')
        exc = re.match(r'^(?:[\w.]+\.)?(\w{0,55}Error|Exception): ', line)
        if exc:
            result.append(exc[1] + ' ' + sql_reason(line))
    return '\n'.join(result)
