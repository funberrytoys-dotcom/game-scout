-- Game Scout — базовая схема
-- Контракт между /pipeline (пишет) и /web (читает).
-- Менять только миграциями. Веб НИКОГДА не пишет ничего, кроме таблицы decisions.

create extension if not exists "pg_trgm";

-- ---------------------------------------------------------------------------
-- Перечисления
-- ---------------------------------------------------------------------------

create type mechanic_status as enum (
  'new', 'watch', 'rising', 'strong', 'hot', 'declining', 'dead'
);

create type decision_kind as enum (
  'ignore', 'watch', 'research', 'prototype'
);

create type taxonomy_kind as enum (
  'mechanic', 'theme', 'setting', 'session_shape'
);

create type prediction_outcome as enum (
  'pending', 'correct', 'wrong', 'unresolvable'
);

create type run_status as enum ('running', 'ok', 'failed');

-- ---------------------------------------------------------------------------
-- Таксономия — закрытый справочник.
--
-- Это самая важная таблица во всей системе. Классификатор обязан выбирать
-- ТОЛЬКО из существующих здесь строк и не имеет права придумывать новые.
-- Свободная генерация тегов размазывает сигнал ("bug collecting" /
-- "insect collection" / "collecting bugs" как три сущности) и убивает
-- кросс-сигнальный анализ. Пополняется вручную, ревью через миграцию.
-- ---------------------------------------------------------------------------

create table taxonomy (
  id          bigint generated always as identity primary key,
  slug        text not null unique,
  kind        taxonomy_kind not null,
  label       text not null,
  aliases     text[] not null default '{}',   -- для матчинга, не для генерации
  description text,
  -- родитель для иерархии: creature-collecting -> collecting
  parent_id   bigint references taxonomy(id) on delete set null,
  -- сложность производства «по умолчанию» для этого паттерна, 1..10
  build_prior smallint check (build_prior between 1 and 10),
  active      boolean not null default true,
  created_at  timestamptz not null default now()
);

create index taxonomy_kind_idx on taxonomy(kind) where active;
create index taxonomy_aliases_idx on taxonomy using gin(aliases);

-- ---------------------------------------------------------------------------
-- Steam
-- ---------------------------------------------------------------------------

create table games (
  id             bigint generated always as identity primary key,
  steam_appid    integer not null unique,
  name           text not null,
  url            text,
  release_date   date,
  is_released    boolean not null default true,
  price_cents    integer,
  currency       text default 'USD',
  developer      text,
  publisher      text,
  steam_tags     text[] not null default '{}',
  short_desc     text,
  header_image   text,
  first_seen_at  timestamptz not null default now(),
  updated_at     timestamptz not null default now()
);

create index games_release_idx on games(release_date desc nulls last);
create index games_tags_idx on games using gin(steam_tags);

-- Ежедневный срез. Абсолютные величины; все производные считаются из них.
create table game_snapshots (
  id                bigint generated always as identity primary key,
  game_id           bigint not null references games(id) on delete cascade,
  date              date not null,

  reviews_total     integer,
  reviews_positive  integer,
  reviews_negative  integer,
  positive_percent  numeric(5,2),

  followers         integer,       -- опережающий сигнал, особенно у невышедших
  price_cents       integer,
  rank_top_sellers  integer,
  concurrent_peak   integer,

  -- сколько отзывов появилось за сутки; для исторических дат заполняется
  -- бэкфиллом по timestamp_created отзывов
  reviews_delta_24h integer,
  source            text not null default 'live',  -- 'live' | 'backfill'

  created_at        timestamptz not null default now(),
  unique (game_id, date)
);

create index game_snapshots_date_idx on game_snapshots(date desc);
create index game_snapshots_game_date_idx on game_snapshots(game_id, date desc);

-- Производные сигналы. Отдельная таблица, чтобы пересчитывать
-- без перезаписи сырых снимков.
create table game_signals (
  game_id             bigint not null references games(id) on delete cascade,
  date                date not null,

  velocity_24h        numeric,     -- отзывов в сутки
  velocity_7d         numeric,     -- среднесуточно за 7 дней
  velocity_28d        numeric,
  acceleration        numeric,     -- velocity_7d / velocity_prev_7d - 1
  rating_change_7d    numeric,
  rank_change_7d      integer,
  days_since_release  integer,

  -- Нормировка. Абсолютные величины несопоставимы между жанрами и датами,
  -- поэтому в скоринг идёт перцентиль внутри когорты текущего дня.
  velocity_pct        numeric(5,4),   -- 0..1
  acceleration_pct    numeric(5,4),

  -- Флаг «маленькая игра с аномальным ростом» — основная цель системы.
  is_anomaly          boolean not null default false,
  anomaly_reason      text,

  primary key (game_id, date)
);

create index game_signals_date_vel_idx on game_signals(date desc, velocity_7d desc nulls last);
create index game_signals_anomaly_idx on game_signals(date desc) where is_anomaly;

-- Выборка отзывов для майнинга. Не храним всё — только то, что читали.
create table game_reviews (
  id                bigint generated always as identity primary key,
  game_id           bigint not null references games(id) on delete cascade,
  steam_review_id   text not null,
  language          text,
  body              text,
  voted_up          boolean,
  votes_helpful     integer,
  playtime_minutes  integer,
  created_at_steam  timestamptz,
  fetched_at        timestamptz not null default now(),
  unique (game_id, steam_review_id)
);

create index game_reviews_game_created_idx on game_reviews(game_id, created_at_steam desc);

-- Результат LLM-разбора отзывов.
create table review_insights (
  id                   bigint generated always as identity primary key,
  game_id              bigint not null references games(id) on delete cascade,
  date                 date not null,
  reviews_analyzed     integer not null,
  likes                jsonb not null default '[]',
  complaints           jsonb not null default '[]',
  requested_features   jsonb not null default '[]',
  retention_problems   jsonb not null default '[]',
  interesting_mechanics jsonb not null default '[]',
  language_patterns    jsonb not null default '[]',
  model                text,
  created_at           timestamptz not null default now(),
  unique (game_id, date)
);

-- Привязка игры к таксономии. Заполняет классификатор.
create table game_taxonomy (
  game_id     bigint not null references games(id) on delete cascade,
  taxonomy_id bigint not null references taxonomy(id) on delete cascade,
  confidence  numeric(3,2) not null check (confidence between 0 and 1),
  is_primary  boolean not null default false,
  source      text not null default 'llm',   -- 'llm' | 'steam_tag' | 'manual'
  created_at  timestamptz not null default now(),
  primary key (game_id, taxonomy_id)
);

create index game_taxonomy_tax_idx on game_taxonomy(taxonomy_id);

-- ---------------------------------------------------------------------------
-- Reddit
-- ---------------------------------------------------------------------------

create table reddit_posts (
  id             bigint generated always as identity primary key,
  post_id        text not null unique,
  subreddit      text not null,
  title          text not null,
  body           text,
  author         text,
  score          integer,
  num_comments   integer,
  permalink      text,
  created_at_utc timestamptz not null,
  -- флаг «формулировка неудовлетворённого спроса»
  is_demand      boolean not null default false,
  demand_phrase  text,
  fetched_at     timestamptz not null default now()
);

create index reddit_posts_created_idx on reddit_posts(created_at_utc desc);
create index reddit_posts_sub_idx on reddit_posts(subreddit, created_at_utc desc);
create index reddit_posts_demand_idx on reddit_posts(created_at_utc desc) where is_demand;

create table reddit_post_taxonomy (
  post_id     bigint not null references reddit_posts(id) on delete cascade,
  taxonomy_id bigint not null references taxonomy(id) on delete cascade,
  confidence  numeric(3,2) not null check (confidence between 0 and 1),
  primary key (post_id, taxonomy_id)
);

create index reddit_post_taxonomy_tax_idx on reddit_post_taxonomy(taxonomy_id);

-- ---------------------------------------------------------------------------
-- Google Trends (контур опциональный — см. CLAUDE.md, официальный API в alpha)
-- ---------------------------------------------------------------------------

create table trend_keywords (
  id          bigint generated always as identity primary key,
  keyword     text not null unique,
  taxonomy_id bigint references taxonomy(id) on delete set null,
  active      boolean not null default true,
  added_by    text not null default 'seed',   -- 'seed' | 'expansion'
  created_at  timestamptz not null default now()
);

create table trend_snapshots (
  keyword_id bigint not null references trend_keywords(id) on delete cascade,
  date       date not null,
  -- ВАЖНО: Google Trends отдаёт относительную величину 0..100 внутри окна
  -- запроса. Сравнивать между разными запросами и окнами нельзя.
  interest   numeric,
  -- не `window`: это зарезервированное слово в Postgres
  window_span text not null,         -- '7d' | '30d' | '90d' | '12m' | 'daily'
  source     text not null,          -- 'trends_api' | 'serpapi' | 'wikipedia'
  primary key (keyword_id, date, window_span, source)
);

-- ---------------------------------------------------------------------------
-- Конкуренция / насыщение ниши.
-- Растущий спрос без проверки предложения — не возможность.
-- ---------------------------------------------------------------------------

create table competition_snapshots (
  taxonomy_id           bigint not null references taxonomy(id) on delete cascade,
  date                  date not null,
  releases_90d          integer not null default 0,
  releases_365d         integer not null default 0,
  median_reviews_90d    numeric,
  top_reviews_90d       integer,
  -- 0..1, где 1 = ниша забита
  saturation            numeric(5,4),
  primary key (taxonomy_id, date)
);

-- ---------------------------------------------------------------------------
-- Скоринг механик по дням
-- ---------------------------------------------------------------------------

create table mechanic_snapshots (
  taxonomy_id      bigint not null references taxonomy(id) on delete cascade,
  date             date not null,

  -- сырые объёмы: нужны для порогов минимального объёма
  steam_games_n    integer not null default 0,
  reddit_mentions  integer not null default 0,
  reddit_demand_n  integer not null default 0,

  -- нормированные 0..1 компоненты
  steam_score      numeric(5,4),
  reddit_score     numeric(5,4),
  google_score     numeric(5,4),
  competition_score numeric(5,4),   -- выше = свободнее ниша

  trend_score      numeric(5,2),    -- 0..100
  status           mechanic_status not null default 'new',

  -- true, если объёма хватило для статистически осмысленного вывода
  is_significant   boolean not null default false,
  notes            text,

  primary key (taxonomy_id, date)
);

create index mechanic_snapshots_date_score_idx
  on mechanic_snapshots(date desc, trend_score desc nulls last);

-- ---------------------------------------------------------------------------
-- Clone Hunter
-- ---------------------------------------------------------------------------

create table clone_reports (
  id                    bigint generated always as identity primary key,
  game_id               bigint not null references games(id) on delete cascade,
  date                  date not null,

  core_loop             text,
  meta_loop             text,
  progression           text,
  retention_mechanics   text,
  monetization          text,

  gameplay_complexity   smallint check (gameplay_complexity between 1 and 10),
  graphics_complexity   smallint check (graphics_complexity between 1 and 10),
  animation_complexity  smallint check (animation_complexity between 1 and 10),
  backend_complexity    smallint check (backend_complexity between 1 and 10),
  content_complexity    smallint check (content_complexity between 1 and 10),

  prototype_days_min    smallint,
  prototype_days_max    smallint,
  buildability          smallint check (buildability between 1 and 10),
  why_commercial        text,

  -- Originality Layer: снятая оболочка + альтернативные концепции
  abstract_pattern      text,
  concepts              jsonb not null default '[]',

  model                 text,
  created_at            timestamptz not null default now(),
  unique (game_id, date)
);

-- ---------------------------------------------------------------------------
-- Возможности (выход Chief Analyst) и решения пользователя
-- ---------------------------------------------------------------------------

create table opportunities (
  id                 bigint generated always as identity primary key,
  date               date not null,
  rank               smallint not null,
  title              text not null,
  taxonomy_id        bigint references taxonomy(id) on delete set null,

  trend_score        numeric(5,2),
  demand_score       numeric(5,2),
  buildability_score numeric(5,2),
  clone_score        numeric(5,2),
  competition_score  numeric(5,2),
  opportunity_score  numeric(5,2) not null,

  suggested_decision decision_kind not null,
  reasoning          text not null,
  concept            text,
  concept_pitch      text,

  evidence           jsonb not null default '{}',   -- ссылки на игры/посты/ключи
  source_game_ids    bigint[] not null default '{}',
  clone_report_id    bigint references clone_reports(id) on delete set null,

  created_at         timestamptz not null default now(),
  unique (date, rank)
);

create index opportunities_date_idx on opportunities(date desc, opportunity_score desc);

-- Единственная таблица, в которую пишет веб.
-- Это обучающая выборка для калибровки скоринга: через два месяца видно,
-- какие сигналы ты сам принимал, а какие игнорировал.
create table decisions (
  id             bigint generated always as identity primary key,
  opportunity_id bigint not null references opportunities(id) on delete cascade,
  decision       decision_kind not null,
  note           text,
  decided_by     text,
  decided_at     timestamptz not null default now(),
  unique (opportunity_id)
);

-- ---------------------------------------------------------------------------
-- Прогнозы.
-- Проверять прогноз собственным будущим score — автокорреляция, а не
-- валидация. Поэтому прогноз обязан зафиксировать ВНЕШНЕЕ наблюдаемое
-- событие в момент постановки.
-- ---------------------------------------------------------------------------

create table predictions (
  id              bigint generated always as identity primary key,
  taxonomy_id     bigint not null references taxonomy(id) on delete cascade,
  made_on         date not null,
  horizon_days    smallint not null,           -- 7 | 30
  resolve_on      date not null,

  claim           text not null,
  -- проверяемая метрика, например:
  -- {"metric":"new_games_with_1000_reviews","op":">=","value":2}
  observable      jsonb not null,
  score_at_making numeric(5,2),

  outcome         prediction_outcome not null default 'pending',
  observed_value  jsonb,
  resolved_at     timestamptz
);

create index predictions_resolve_idx on predictions(resolve_on) where outcome = 'pending';

-- ---------------------------------------------------------------------------
-- Журнал запусков
-- ---------------------------------------------------------------------------

create table pipeline_runs (
  id           bigint generated always as identity primary key,
  started_at   timestamptz not null default now(),
  finished_at  timestamptz,
  status       run_status not null default 'running',
  stage_stats  jsonb not null default '{}',
  llm_tokens   integer,
  llm_cost_usd numeric(10,4),
  error        text
);

create index pipeline_runs_started_idx on pipeline_runs(started_at desc);
