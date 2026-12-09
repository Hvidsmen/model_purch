# Рабочее переключение портала на SQL Server

Это отдельный этап после функциональной проверки тестовой копии. Нельзя включать
рабочий портал через `portal.settings_sqlserver_trial`: там отключены AD, внешние
подключения, обновления, экспорт и используются отдельные каталоги/сессии.
Штатный запуск сохраняет `portal.settings_local`, задание PortalComp, порт, bind,
SSO, media и корпоративные MS_SQL_CONN_STR/DWH_SQL_CONN_STR. Только Django storage
меняется по явно созданному `.local/portal-database.json`. Без профиля остаётся
SQLite. Повреждённый профиль останавливает запуск, а не включает SQLite молча.
В профиле нет пароля: используется Windows identity задания. У этой учётной записи
должен быть доступ db_owner к базе портала. Корпоративная DataWH не изменяется.

## До остановки

Установить опубликованный код и зависимости рабочего окружения:

```powershell
cd D:\model_purch
git pull --ff-only origin main
if ($LASTEXITCODE -ne 0) { throw 'Не удалось получить код.' }
& .\.venv310\Scripts\python.exe -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw 'Не установлены зависимости.' }
& .\.venv310\Scripts\python.exe scripts/portal_database.py status
Get-ScheduledTask -TaskName PortalComp | Select-Object -ExpandProperty Principal |
    Format-List UserId, LogonType
Get-PSDrive D, G | Select-Object Name,
    @{Name='Свободно, ГБ'; Expression={[math]::Round($_.Free / 1GB, 2)}}
```

До первого переключения статус должен быть `sqlite`. Планировать окно: остановка
нужна на весь новый снимок/импорт/сверку, для большой базы это может занять часы.
Нужны место для двух SQLite-копий и JSON-выгрузки (ориентир 3 размера базы с запасом),
а также место SQL Server под данные/лог. Остановить сторонние записи в SQLite,
не только браузеры. Сохранить резервную копию. Учётная запись запуска переноса
должна иметь те же права, что PortalComp. Не запускать одновременно обновление.

## Замороженный финальный перенос

После согласованной остановки пользователей (PowerShell администратора):

```powershell
$ErrorActionPreference = 'Stop'
Disable-ScheduledTask -TaskName PortalComp | Out-Null
& .\.venv310\Scripts\python.exe scripts/portal_task_process.py stop
if ($LASTEXITCODE -ne 0) { throw 'Не удалось остановить веб-процесс.' }
Stop-ScheduledTask -TaskName PortalComp

$stamp = Get-Date -Format 'yyyyMMddHHmmss'
$workspace = "G:\PortalFinal\$stamp"
$database = "Portal_Test_Final$stamp"
powershell.exe -NoProfile -ExecutionPolicy Bypass `
    -File .\scripts\sqlserver_trial.ps1 -Mode Prepare `
    -Server vm-dwh -Database $database -Workspace $workspace `
    -Source 'D:\model_purch\db.sqlite3' -TrustServerCertificate
if ($LASTEXITCODE -ne 0) { throw 'Перенос не завершён. Профиль SQLite ещё не изменён.' }
```

Команда не запускает тестовый HTTP-сервер. Новый импорт автоматически восстанавливает
потерянные fixture микросекунды по исходному снимку до reseed/полной сверки. Все
ограничения sqlserver_trial_repair сохраняются, произвольные различия не игнорируются.
При ошибке не переходить к включению профиля. SQLite сохранена; при необходимости
до активации можно включить/запустить PortalComp и продолжить работу на SQLite, но
следующий финальный импорт тогда должен быть новым.

## Активация

При всё ещё остановленных записях:

```powershell
& .\.venv310\Scripts\python.exe scripts/portal_database.py activate `
    --workspace $workspace --portal-stopped --trust-server-certificate
if ($LASTEXITCODE -ne 0) { throw 'Переключение не выполнено. Изучите cutover-verified.json.' }
Enable-ScheduledTask -TaskName PortalComp | Out-Null
Start-ScheduledTask -TaskName PortalComp
Get-Content .\.local\portal-task.log -Tail 30 -Encoding UTF8
```

Активация проверяет отчёты, имя/маркер назначения, путь текущей рабочей SQLite,
блокирует её запись BEGIN IMMEDIATE и повторно сравнивает **живую остановленную**
SQLite с MSSQL (все модели/связи/JSON), затем делает новый probe с rollback.
Несовпадение или ошибка не меняет профиль. Итог — cutover-verified.json.
Резерв пути SQLite и выбранного назначения сохраняется в sqlite-cutover-reserve.json.
PortalComp повторно проверяет SQL-маркер до миграций/запуска, не открывает SQLite
для WAL/миграций и сохраняет старый путь в config.json/task-settings.json для отката.
Проверить обычный адрес портала, вход, отчёты, запись, расчёт и внешние подключения
под реальной учётной записью задания; локальные тесты этого не заменяют.

База остаётся под именем Portal_Test_Final<время>, но после активации это рабочая
база: не удалять её как тестовую и не запускать на ней trial repair/load/очистку.
Тестовые отчёты, snapshot и data.json содержат рабочие данные; ограничить доступ.

## Бекапы и последующие обновления

Сохранённые SQLite-бекапы остаются на диске портала. При изменениях схемы рабочего
MSSQL migrate делает нативный COPY_ONLY/CHECKSUM backup и RESTORE VERIFYONLY **на
SQL Server**, в его InstanceDefaultBackupPath. Это путь на сервере vm-dwh, не D:
машины портала. При недоступном каталоге/правах/ошибке проверки миграции запрещены.
Нужны согласованные с DBA отдельные регулярные SQL-бекапы, место, ротация и
проверяемое восстановление; startup backup перед миграцией не заменяет их.
Повторный запуск без изменений схемы не создаёт полный backup.
Обновление браузером и scheduler используют тот же профиль через settings_local.

## Явный откат

Остановить PortalComp и все записи, как выше. Команда не удаляет базу MSSQL:

```powershell
& .\.venv310\Scripts\python.exe scripts/portal_database.py rollback `
    --portal-stopped --accept-sqlite-snapshot
if ($LASTEXITCODE -ne 0) { throw 'Откат не выполнен.' }
Enable-ScheduledTask -TaskName PortalComp | Out-Null
Start-ScheduledTask -TaskName PortalComp
```

Это возврат к SQLite на момент переключения. Новые записи, появившиеся в MSSQL
после запуска, в ней отсутствуют. Если они есть, сначала согласовать и перенести
их: автоматически смешивать две рабочие базы нельзя. Профиль MSSQL архивируется,
SQLite не переписывается; обратно MSSQL не включается автоматически.
