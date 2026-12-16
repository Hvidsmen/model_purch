from base.access import can_access
from django.conf import settings
from django.urls import reverse
from django.utils.html import format_html


def allowed(user):
    permission = getattr(settings, "STOCK_AGE_PERMISSION", None)
    return can_access(user, "admin") or bool(permission and user.has_perm(permission))


def tabs(active=False, *, can_view_age=True):
    selected = 'color:#006d65;border-bottom:3px solid #008574;font-weight:600'
    normal = 'color:#43586a;border-bottom:3px solid transparent'
    if can_view_age:
        age = format_html(
            '<a href="{}" aria-current="{}" style="padding:12px 0;text-decoration:none;{}">Возраст товарных остатков</a>',
            reverse('stock_age:report'), 'page' if active else 'false', selected if active else normal,
        )
    else:
        age = format_html(
            '<span aria-disabled="true" style="padding:12px 0;{}">Возраст товарных остатков'
            ' <small>· Нужен доступ к себестоимости</small></span>', normal,
        )
    return format_html(
        '<nav aria-label="Портал SB" style="display:flex;flex-wrap:wrap;'
        'gap:0 24px;padding:0 20px;background:white;border-bottom:1px solid #dae2ea;'
        'font:15px/1.5 Segoe UI,Arial,sans-serif">'
        '<strong style="padding:12px 0;color:#172d49">Портал SB</strong>'
        '<a href="{}" aria-current="{}" style="padding:12px 0;text-decoration:none;{}">Карточка линейки RAC</a>'
        '{}</nav>',
        reverse('split_monitoring_index'), 'false' if active else 'page', normal if active else selected,
        age,
    )
