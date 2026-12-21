"""Sections supplied by the active Planning checkout. A new release restarts Django."""
from dataclasses import dataclass
from functools import cache
import re

from django.apps import apps
from django.conf import settings
from django.core.checks import Error, Tags, register
from django.core.exceptions import ImproperlyConfigured
from django.urls import Resolver404, get_resolver, resolve


# Existing applications have specific data sources and role mappings.
SECTIONS = {
    'planfact': 'План-факт',
    'sales': 'Планирование продаж',
    'age': 'Возраст товарных остатков',
    'vrf': 'VRF',
    'stock': 'Распродажа остатков',
    'prof': 'PROF и PROF ACC',
    'rac': 'RAC',
}
BUILTINS = {'rac_plan': 'rac', 'vrf_plan': 'vrf', 'prof_plan': 'prof',
            'planfact_portal': 'planfact', 'stock_age': 'age', 'sales_planning': 'sales'}


@dataclass(frozen=True)
class Section:
    code: str
    title: str
    description: str
    path: str


def build_sections(entries, configs):
    sections = {}
    paths = []
    for _, module, route in entries:
        if not re.fullmatch(r'(?:[\w-]+/)+', route):
            raise ImproperlyConfigured(f'У раздела SB {module} должен быть локальный адрес с завершающим /.')
        if any(route.startswith(p) or p.startswith(route) for p in paths):
            raise ImproperlyConfigured(f'Адрес раздела SB {route} пересекается с другим разделом.')
        paths.append(route)
        if module in BUILTINS:
            continue  # These sections already have dedicated ACLs and data checks.
        if (not re.fullmatch(r'[a-z][a-z0-9_]*', module) or len(f'sb_{module}_viewers') > 150
                or module in SECTIONS or module in sections or module not in configs):
            raise ImproperlyConfigured(f'Проверьте уникальность и регистрацию раздела SB {module}.')
        config = configs[module]
        title = str(config.verbose_name).strip()
        if not title or title == module.title():
            title = module.replace('_', ' ').capitalize()
        sections[module] = Section(module, title, str(getattr(config, 'sb_description', '')), '/' + route)
    return sections


@cache
def discovered():
    if not settings.PLANNING_SB_APPS:
        return {}
    from planning_portal import APPS
    configs = {app.name: app for app in apps.get_app_configs() if app.name in settings.PLANNING_SB_APPS}
    return build_sections(APPS, configs)


@register(Tags.urls)
def check_sections(app_configs, **kwargs):
    """Reject a broken entry page during SB staging, before stopping the portal."""
    errors = []
    for section in discovered().values():
        # Planning is mounted at the empty prefix. It must not swallow a DA
        # endpoint such as /accounts/login/ or a whole subtree such as /admin/.
        route = section.path[1:]
        if any(str(url.pattern) and (str(url.pattern).startswith(route) or url.pattern.match(route))
               for url in get_resolver().url_patterns):
            errors.append(Error(f'Адрес раздела SB {section.path} занят в DA.', id='base.E002'))
            continue
        try:
            if resolve(section.path).func is resolve('/', urlconf=section.code + '.urls').func:
                continue
        except Resolver404:
            pass
        errors.append(Error(f'Не найдена главная страница SB {section.code} по адресу {section.path}',
                            hint='Добавьте path("", ...) в urls.py приложения и проверьте адрес в planning_portal.APPS.',
                            id='base.E001'))
    return errors


def request_section(request):
    match = request.resolver_match
    app = (getattr(match, 'app_name', '') or '').partition(':')[0]
    sections = discovered()
    # URLconf without an app_name (including nested APIs) still needs the same checks.
    for code, section in sections.items():
        if request.path_info.startswith(section.path):
            return code
    return app if app in sections else BUILTINS.get(app)
