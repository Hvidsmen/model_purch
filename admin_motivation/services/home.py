"""Role-specific starting points; no DWH reads or payroll amounts on the landing page."""
from base.access import role_for, ADMIN, MODELER, FINANCIER, DIRECTOR, PERSONAL_ROLES
from django.urls import reverse
from .reports_next import available


def home_context(user):
    role = role_for(user, 'motivation')
    catalog = available(user)
    primary = 'mine' if role in PERSONAL_ROLES else 'registry' if role == FINANCIER else 'executive' if role == DIRECTOR else 'team'
    cards=[{'title':'Основные отчёты · 2026 / 2027','description':'Факт 2026 и плановая премия 2027 при выполнении на 100%.','url':reverse('motivation_reports')+('?year=2027' if role==MODELER else ''),'primary':role not in (ADMIN,MODELER)}]
    if role in (ADMIN, MODELER):
        for card in cards:
            card['primary'] = False
        cards.insert(0, {'title': 'Работа с моделью', 'description': 'Открыть черновик, изменить коэффициенты и проверить влияние на план премий.', 'url': reverse('global_coeff_admin_motivation'), 'primary': True})
        cards.insert(1, {'title': 'Проверить коэффициенты', 'description': 'Найти пропуски и создать недостающие ставки перед согласованием.', 'url': reverse('motivation_coefficient_coverage'), 'primary': False})
    if role in (ADMIN, MODELER, FINANCIER, DIRECTOR):
        cards.append({'title': 'На проверке', 'description': 'Посмотреть замечания и решения по версии модели.', 'url': reverse('motivation_reviews'), 'primary': False})
    if role == ADMIN:
        cards.append({'title': 'Основной расчёт · 2026 / 2027', 'description': 'Запустить расчёт, проверить состояние и открыть результат.', 'url': reverse('motivation_main_calculations'), 'primary': False})
    from .shareholder_access import can_view as can_shareholder
    if role not in PERSONAL_ROLES:cards.append({'title':'Д-Москва 2026','description':'IV квартал и год по особым правилам.','url':reverse('motivation_moscow_reports'),'primary':False})
    descriptions = {
        ADMIN: 'Настройте модель, проверьте данные и запустите расчёт.',
        MODELER: 'Изменяйте модель в черновике, проверяйте результат и отправляйте на согласование.',
        FINANCIER: 'Проверьте рассчитанные суммы, замечания и реестр премий.',
        DIRECTOR: 'Сравните план премий и рассмотрите модель, отправленную на согласование.',
    }
    return {'home_cards': sorted(cards, key=lambda card: not card['primary']), 'home_description': descriptions.get(role, 'Посмотрите премии и откройте объяснение каждой суммы.'), 'home_personal': role in PERSONAL_ROLES}
