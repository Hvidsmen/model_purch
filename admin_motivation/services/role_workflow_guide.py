"""Read-only guidance based on the motivation project's actual role and scope."""
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from base.access import (role_for,ADMIN,MODELER,DIRECTOR,FINANCIER,BRANCH_DIRECTOR,
                         DEPUTY_DIRECTOR,POLITICIAN,SALES,CURATOR,MOTIVATION_VIEWER)

PROFILES={
 ADMIN:('Весь процесс мотивации','Готовьте расчёты и настройки, контролируйте согласование, проверку ОЗС, распределение и закрытие выплат.',('settings','approval','calculation','reports','review','distribution','payment')),
 MODELER:('Подготовка модели','Подготовьте планы и черновики коэффициентов, проверьте настройки и отправьте их на согласование. Плановый расчёт 2027 доступен отдельно.',('settings','approval')),
 FINANCIER:('Проверка и закрытие выплат','Проверяйте настройки на этапе финансиста, работайте с ОЗС ФАО и отмечайте произведённые выплаты после завершения распределения.',('approval','review','payment')),
 DIRECTOR:('Согласование и управление премией','Согласуйте настройки на этапе гендиректора. В распределении задавайте доступные коэффициенты и KPI и проверяйте итоговые назначения.',('approval','distribution')),
 BRANCH_DIRECTOR:('Премии вашего подразделения','Проверяйте доступные показатели команды и распределяйте премию в назначенных подразделениях в пределах действующих ограничений.',('reports','distribution')),
 DEPUTY_DIRECTOR:('Проверка показателей подразделения','Смотрите доступные отчёты по назначенным подразделениям, сотрудникам и видам мотивации. Эта роль не даёт права запускать расчёт или распределять премии.',('reports',)),
 POLITICIAN:('Ваша премия и планы','Проверяйте свои начисления, выполнение планов, вклад товаров и закрытые сделки. Детали ставок доступны в отчёте «Коэффициенты и сегменты».',('reports',)),
 SALES:('Ваша премия и закрытые сделки','Проверяйте свои начисления, планы, закрытые сделки и ставки по товарам в доступных отчётах.',('reports',)),
 CURATOR:('Ваша кураторская премия','Смотрите свои начисления и вклад назначенных подразделений. Состав подразделений и доступный вид мотивации берутся из вашей привязки в портале.',('reports',)),
 MOTIVATION_VIEWER:('Просмотр и сверка','Изучайте доступные отчёты и настройки. Роль предназначена для просмотра и сравнения сохранённых данных без изменения расчётных настроек и выплат.',('reports',)),
}

STEPS=[
 ('settings','Настройки','Планы, коэффициенты K0–K4 и сегменты скидок.','Администратор · Моделятор'),
 ('approval','Согласование','Проверка подготовленных настроек и решения по этапам.','Моделятор → Финансист → Гендиректор'),
 ('calculation','Расчёт','Подготовка факта и сохранение результата на дату расчёта.','Администратор'),
 ('reports','Проверка отчётов','Начисления, минимум при 100% плана, годовые доли и условия.','Сотрудник · Руководитель · Финансист'),
 ('review','Проверка ОЗС ФАО','Проверка документов; корректировки возвращают процесс к пересчёту.','Финансист · Администратор'),
 ('distribution','Распределение','Коэффициенты гендиректора и назначения сотрудникам по правилам распределения.','Гендиректор · Директор · Администратор'),
 ('payment','Закрытие выплат','Отметка «Выплаты произведены» после завершённого распределения.','Финансист · Администратор'),
]


def context(user):
    role=role_for(user,'motivation')
    title,description,active=PROFILES[role]
    active=set(active);actions=[]
    def link(label,route,text,query=''):
        actions.append(dict(label=label,url=reverse(route)+query,text=text))
    if role in (ADMIN,MODELER):
        link('Коэффициенты','global_coeff_admin_motivation','Подготовить или проверить версию настроек.')
        link('Планы продаж','motivation_sales_plans','Проверить исходные планы.')
        link('Расчёты' if role==ADMIN else 'Плановый расчёт · 2027','motivation_main_calculations','Открыть доступные задания расчёта.','' if role==ADMIN else '?year=2027')
    if role in (ADMIN,MODELER,FINANCIER,DIRECTOR):
        link('Согласование','motivation_reviews','Открыть проверку настроек и доступные решения своего этапа.')
    if role in (ADMIN,FINANCIER):
        link('Проверка ОЗС ФАО','motivation_fao_review','Проверить документы и корректировки.')
    distribution=role in (ADMIN,DIRECTOR,FINANCIER)
    if role==BRANCH_DIRECTOR:
        from .premium_distribution import branches
        try:branches(user,write=True);distribution=True
        except PermissionDenied:
            active.discard('distribution')
            description='Проверяйте показатели команды в пределах назначенного доступа. Для распределения нужна привязка директора к подразделению.'
    if distribution:
        link('Распределение премий','motivation_distributions','Просмотреть распределение и закрытие выплат.' if role==FINANCIER else 'Открыть распределение в пределах своих полномочий.')
    from .shareholder_access import can_view
    reports=can_view(user)
    if reports:link('Отчёты · 2026','motivation_reports','Открыть доступные отчёты сохранённого расчёта.','?year=2026')
    if role==MODELER:link('Отчёты · 2027','motivation_reports','Посмотреть результаты планового расчёта.','?year=2027')
    return dict(role=role,title=title,description=description,actions=actions,
                needs_scope=not reports and role in (BRANCH_DIRECTOR,DEPUTY_DIRECTOR,POLITICIAN,SALES,CURATOR),
                steps=[dict(key=key,title=label,text=text,owners=owners,active=key in active) for key,label,text,owners in STEPS])
