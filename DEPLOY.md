# Запуск и деплой

Всё, что нужно сделать руками. Порядок важен: каждый шаг опирается на
предыдущий, а первый прогон пайплайна без применённых миграций просто
упадёт на первой же вставке.

---

## 1. Supabase

1. https://supabase.com → New project, регион Frankfurt.
2. **SQL Editor → New query**, выполнить по очереди:
   - `supabase/migrations/0001_init.sql`
   - `supabase/migrations/0002_views_and_rls.sql`
   - `supabase/migrations/0003_insight_and_clone_fields.sql` ← **новая, обязательна**

   Третья миграция добавляет четыре поля, без которых часть данных
   некуда класть: сила неудовлетворённого спроса из разбора отзывов,
   differentiation и признак дисквалификации из Clone Hunter, источник
   разметки постов. Без неё стадии review_mining, clone_hunter и reddit
   упадут на неизвестной колонке.

3. **Settings → API**: скопировать `Project URL` и ключ `service_role`
   (не `anon`).

Проверка: в Table Editor 18 таблиц, `select count(*) from taxonomy` пока 0.

---

## 2. Ключи

`.env` в корне репозитория (скопировать из `.env.example`):

```
SUPABASE_URL=https://xxxx.supabase.co
SUPABASE_SERVICE_ROLE_KEY=...
ANTHROPIC_API_KEY=...
REDDIT_CLIENT_ID=...
REDDIT_CLIENT_SECRET=...
APP_PASSWORD=любой пароль на вход в веб
```

Файл читается автоматически (`gamescout/config.py`), в git не попадает.

Reddit-приложение: https://www.reddit.com/prefs/apps → create app → тип
**script** → redirect uri `http://localhost:8080` (не используется, но поле
обязательное). `client_id` — строка под названием приложения.

Anthropic-ключ — отдельная оплата, подписка Max на API не распространяется.

---

## 3. Первый запуск локально

На Windows `make` нет, команды ниже — прямые. Виртуальное окружение уже
создано в `.venv`.

```powershell
.venv\Scripts\python -m pip install -r pipeline\requirements-dev.txt
cd pipeline
..\.venv\Scripts\python -m pytest tests -q
..\.venv\Scripts\python -m ruff check gamescout tests
..\.venv\Scripts\python -m gamescout.jobs.sync_taxonomy
```

После синхронизации `select count(*) from taxonomy` вернёт 131.

Дальше — восстановление истории. Сначала пробный прогон без записи в БД:

```powershell
..\.venv\Scripts\python -m gamescout.jobs.backfill --limit 20 --dry-run
```

Если в логе видно осмысленные приросты отзывов по дням — запускать полный:

```powershell
..\.venv\Scripts\python -m gamescout.jobs.backfill
```

Это разовая операция примерно на час: сначала собирается глубокий список
релизов (около 200 запросов), потом по каждой отобранной игре выкачиваются
отзывы. Прогон можно прервать и запустить снова — уже восстановленные игры
пропускаются.

Затем первый ежедневный прогон:

```powershell
..\.venv\Scripts\python -m gamescout.jobs.daily
```

### Антивирус ломает HTTPS

На этой машине AVG подменяет сертификаты (`SSLKEYLOGFILE` указывает на
`avgMonFltProxy`), и `requests` отвергает соединение с ошибкой
`CERTIFICATE_VERIFY_FAILED`. Node про это уже знает через
`NODE_EXTRA_CA_CERTS`, Python — нет. Лечится один раз:

```powershell
.venv\Scripts\python -c "import certifi,pathlib; p=pathlib.Path.home()/'.game-scout-ca.pem'; p.write_bytes(pathlib.Path(certifi.where()).read_bytes()+b'\n'+pathlib.Path(r'C:\ProgramData\AVG\Antivirus\wscert.pem').read_bytes()); print(p)"
setx REQUESTS_CA_BUNDLE "%USERPROFILE%\.game-scout-ca.pem"
```

После `setx` открыть новый терминал. В GitHub Actions этого не требуется —
там антивируса нет.

То же самое ломает и веб: Node отвергает соединение с Supabase с ошибкой
`UNABLE_TO_VERIFY_LEAF_SIGNATURE`, а страницы при этом отдаются пустыми —
запрос падает молча. Лечится флагом, который заставляет Node доверять
системному хранилищу сертификатов, куда AVG свой корень и кладёт:

```powershell
setx NODE_OPTIONS "--use-system-ca"
```

В `.claude/launch.json` он уже прописан, так что запуск через preview
работает и без глобальной переменной.

---

## 4. GitHub

Secrets в **Settings → Secrets and variables → Actions → New repository secret**:

| Имя | Откуда |
|---|---|
| `SUPABASE_URL` | Supabase → Settings → API → Project URL |
| `SUPABASE_SERVICE_ROLE_KEY` | там же, ключ `service_role` |
| `ANTHROPIC_API_KEY` | console.anthropic.com → API Keys |
| `REDDIT_CLIENT_ID` | reddit.com/prefs/apps |
| `REDDIT_CLIENT_SECRET` | там же |

Workflow'ы:

- `.github/workflows/daily.yml` — ежедневно в 00:00 UTC (03:00 МСК) плюс
  ручной запуск. В поле `only` можно указать стадии через пробел, например
  `steam signals`.
- `.github/workflows/backfill.yml` — только вручную. Смысл запускать его в
  облаке, а не локально: час работы, чужой IP под лимитами Steam и никакого
  антивируса на пути.
- `.github/workflows/ci.yml` — тесты пайплайна и сборка веба на каждый push.

Первый запуск: **Actions → daily → Run workflow**. Логи стадий видны там же,
итог прогона — в таблице `pipeline_runs` и на странице `/archive`.

---

## 5. Vercel

1. New Project → импорт репозитория.
2. **Root Directory: `web`** (это обязательно, иначе сборка не найдёт
   package.json).
3. Framework preset определится сам (Next.js).
4. Environment Variables — все три без префикса `NEXT_PUBLIC_`:

   | Имя | Значение |
   |---|---|
   | `SUPABASE_URL` | тот же URL |
   | `SUPABASE_SERVICE_ROLE_KEY` | ключ `service_role` |
   | `APP_PASSWORD` | пароль на вход |

   `service_role` даёт полный доступ к базе. Он остаётся серверным:
   `web/lib/supabase/server.ts` начинается с `import "server-only"`, и
   сборка упадёт, если модуль утечёт в клиентский бандл.

5. Первый вход: `https://<домен>/?key=<APP_PASSWORD>` — пароль осядет в
   cookie, дальше просто по домену.

---

## 6. Что проверить после первого прогона

```sql
-- история восстановилась
select count(distinct game_id) as games, count(*) as snapshots
from game_snapshots where source = 'backfill';

-- сигналы за сегодня и аномалии
select count(*) filter (where is_anomaly) as anomalies, count(*) as total
from game_signals where date = current_date;

-- посты и разметка
select count(*) from reddit_posts;
select source, count(*) from reddit_post_taxonomy group by source;

-- механики: значимых должно быть заметно меньше, чем всего
select is_significant, count(*) from mechanic_snapshots
where date = current_date group by is_significant;

-- расход на модель
select started_at, status, llm_cost_usd, error from pipeline_runs
order by started_at desc limit 5;
```

Пустой радар в первый день — нормально. Статусы механик в первый день будут
`new`: подтверждение всплеска требует двух дней подряд, и выдумывать рост
на одной точке система не станет.
