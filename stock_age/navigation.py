from django.conf import settings
from django.urls import reverse
from django.utils.html import format_html


def allowed(user):
    permission = getattr(settings, "STOCK_AGE_PERMISSION", None)
    return bool(permission and user.has_perm(permission))


def tabs(active=False):
    selected = 'color:#006d65;border-bottom:3px solid #008574;font-weight:600'
    normal = 'color:#43586a;border-bottom:3px solid transparent'
    return format_html(
        '<nav aria-label="Мониторинг сплитов" style="display:flex;flex-wrap:wrap;'
        'gap:0 24px;padding:0 20px;background:white;border-bottom:1px solid #dae2ea;'
        'font:15px/1.5 Segoe UI,Arial,sans-serif">'
        '<a href="{}" aria-current="{}" style="padding:12px 0;text-decoration:none;{}">Карточка линейки</a>'
        '<a href="{}" aria-current="{}" style="padding:12px 0;text-decoration:none;{}">Возраст товарных остатков</a>'
        '</nav>',
        reverse('split_monitoring_index'), 'false' if active else 'page', normal if active else selected,
        reverse('stock_age:report'), 'page' if active else 'false', selected if active else normal,
    )
