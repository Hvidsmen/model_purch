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
SQL Server**, в `T:\SQLBackups\Portal` на самом сервере базы данных.
Перед записью портал проверяет свободное место через `master.sys.xp_fixeddrives`.
Оценка учитывает занятые страницы файлов данных, запас 15% и 1 ГиБ. Фактический
объём зависит от журнала транзакций и сжатия. Для редакций Standard, Enterprise,
Developer и Evaluation портал включает COMPRESSION.
Диск должен быть доступен службе SQL Server с правами создания, записи, чтения
и удаления. Сетевой диск пользовательского сеанса может быть невидим службе.
Автоматического возврата к диску C: нет. При недоступном каталоге/правах/ошибке проверки миграции запрещены.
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

### Одна копия перед обновлением схемы

Бекапы обновления отделены от администраторских: внутри `T:\SQLBackups\Portal`
портал создаёт `PortalMigrationBackups-<имя базы>/<UUID>/backup.bak`.
В database-level extended property `PortalMigrationBackupState` хранятся только
созданные этим механизмом UUID и текущая проверенная копия. Сессионный applock
исключает одновременную ротацию одной базы разными процессами.
При переходе на T: портал проверяет зарегистрированные пути на G: в `G:\SQLBackups\Portal`
и в прежнем каталоге InstanceDefaultBackupPath.
Зарегистрированные копии в нём удаляются только после проверки новой копии на T:
и сохранения её UUID. Ошибка очистки сохраняет очередь для следующей попытки.

Последовательность: BACKUP COPY_ONLY/CHECKSUM → полностью завершить ODBC-результаты →
RESTORE VERIFYONLY/CHECKSUM → сохранить новую текущую копию в журнале → удалить
предыдущие зарегистрированные копии. Новая копия никогда не перезаписывает старую.
При ошибке создания/проверки предыдущая проверенная копия сохраняется; миграция
не выполняется. При сбое только очистки проверенная новая копия позволяет продолжить
обновление, прежние копии сохраняются и остаются в очереди повторной очистки;
в portal-task.log/выводе появляется WARNING. До устранения проблемы копий может
быть больше одной; после 32 накопленных попыток создание новых останавливается.
До записи новой полной копии API очистки и права проверяются на новом пустом
UUID-каталоге; ни одна существующая копия в этой проверке не участвует.
Для штатной работы нужны права на xp_fileexist, xp_create_subdir, xp_dirtree,
xp_delete_file и database extended properties у учётной записи PortalComp.
Ротация проверяет, что прежний файл действительно удалён, не полагаясь только на
код возврата extended procedure.

Удаление использует xp_delete_file без рекурсии только в зарегистрированном
UUID-каталоге с единственным принадлежащим порталу `backup.bak`. При обнаружении
постороннего .bak каталог не очищается. Общий каталог бекапов и бекапы администраторов
не сканируются и не удаляются. Старые копии предыдущей реализации, лежащие прямо
в общем каталоге, автоматически не присваиваются порталу и остаются нетронутыми.
Пустые UUID-каталоги могут сохраняться после удаления файла.

Без миграции можно проверить тот же механизм вручную при работающем портале:

```powershell
.\.venv310\Scripts\python.exe manage.py backup_portal_database --settings=portal.settings_local
```

Это не расписание: автоматический вызов остаётся только перед изменениями схемы
(либо явной командой migrate, как раньше). Создание и проверка копии выполняются
на SQL Server; свободное место на диске машины портала к ним не относится.
RESTORE VERIFYONLY проверяет читаемость/структуру и checksum бекапа, но не заменяет
периодическое настоящее тестовое восстановление администраторами.
