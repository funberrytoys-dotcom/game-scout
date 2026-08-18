-- Вьюхи для веба и политики доступа.
-- Веб читает ТОЛЬКО вьюхи из этого файла. Если фронту нужен новый срез —
-- добавляется вьюха здесь, а не запрос с джойнами в компоненте.

-- ---------------------------------------------------------------------------
-- Daily Radar
-- ---------------------------------------------------------------------------

create view v_daily_radar with (security_invoker = true) as
select
  o.id,
  o.date,
  o.rank,
  o.title,
  o.opportunity_score,
  o.trend_score,
  o.demand_score,
  o.buildability_score,
  o.clone_score,
  o.competition_score,
  o.suggested_decision,
  o.reasoning,
  o.concept,
  o.concept_pitch,
  o.evidence,
  t.slug        as taxonomy_slug,
  t.label       as taxonomy_label,
  ms.status     as mechanic_status,
  cr.core_loop,
  cr.abstract_pattern,
  cr.concepts,
  cr.prototype_days_min,
  cr.prototype_days_max,
  d.decision    as user_decision,
  d.note        as user_note,
  d.decided_at  as user_decided_at
from opportunities o
left join taxonomy t on t.id = o.taxonomy_id
left join mechanic_snapshots ms
       on ms.taxonomy_id = o.taxonomy_id and ms.date = o.date
left join clone_reports cr on cr.id = o.clone_report_id
left join decisions d on d.opportunity_id = o.id;

-- ---------------------------------------------------------------------------
-- Быстрорастущие игры
-- ---------------------------------------------------------------------------

create view v_fast_growing_games with (security_invoker = true) as
select
  g.id            as game_id,
  g.steam_appid,
  g.name,
  g.url,
  g.header_image,
  g.release_date,
  g.price_cents,
  g.steam_tags,
  s.date,
  s.velocity_24h,
  s.velocity_7d,
  s.acceleration,
  s.velocity_pct,
  s.days_since_release,
  s.is_anomaly,
  s.anomaly_reason,
  snap.reviews_total,
  snap.positive_percent,
  snap.followers
from game_signals s
join games g on g.id = s.game_id
left join game_snapshots snap on snap.game_id = s.game_id and snap.date = s.date;

-- ---------------------------------------------------------------------------
-- Доска механик: последний срез + дельта к неделе назад
-- ---------------------------------------------------------------------------

create view v_mechanic_board with (security_invoker = true) as
with latest as (
  select max(date) as d from mechanic_snapshots
)
select
  t.id            as taxonomy_id,
  t.slug,
  t.label,
  t.kind,
  t.build_prior,
  m.date,
  m.trend_score,
  m.status,
  m.steam_score,
  m.reddit_score,
  m.google_score,
  m.competition_score,
  m.steam_games_n,
  m.reddit_mentions,
  m.reddit_demand_n,
  m.is_significant,
  prev.trend_score as trend_score_7d_ago,
  case
    when prev.trend_score is null or prev.trend_score = 0 then null
    else round(m.trend_score - prev.trend_score, 2)
  end as trend_delta_7d,
  c.saturation,
  c.releases_90d
from mechanic_snapshots m
join latest l on m.date = l.d
join taxonomy t on t.id = m.taxonomy_id
left join mechanic_snapshots prev
       on prev.taxonomy_id = m.taxonomy_id
      and prev.date = m.date - 7
left join competition_snapshots c
       on c.taxonomy_id = m.taxonomy_id and c.date = m.date;

-- ---------------------------------------------------------------------------
-- История одной механики (для графика)
-- ---------------------------------------------------------------------------

create view v_mechanic_history with (security_invoker = true) as
select
  t.slug,
  t.label,
  m.date,
  m.trend_score,
  m.steam_score,
  m.reddit_score,
  m.google_score,
  m.competition_score,
  m.reddit_mentions,
  m.steam_games_n,
  m.status,
  m.is_significant
from mechanic_snapshots m
join taxonomy t on t.id = m.taxonomy_id;

-- ---------------------------------------------------------------------------
-- Точность прогнозов — метрика здоровья системы
-- ---------------------------------------------------------------------------

create view v_prediction_scorecard with (security_invoker = true) as
select
  p.id,
  t.slug,
  t.label,
  p.made_on,
  p.horizon_days,
  p.resolve_on,
  p.claim,
  p.observable,
  p.score_at_making,
  p.outcome,
  p.observed_value,
  p.resolved_at
from predictions p
join taxonomy t on t.id = p.taxonomy_id;

-- ---------------------------------------------------------------------------
-- RLS
--
-- service_role (пайплайн) обходит RLS автоматически.
-- authenticated (веб) — только чтение, кроме таблицы decisions.
-- ---------------------------------------------------------------------------

alter table taxonomy              enable row level security;
alter table games                 enable row level security;
alter table game_snapshots        enable row level security;
alter table game_signals          enable row level security;
alter table game_reviews          enable row level security;
alter table review_insights       enable row level security;
alter table game_taxonomy         enable row level security;
alter table reddit_posts          enable row level security;
alter table reddit_post_taxonomy  enable row level security;
alter table trend_keywords        enable row level security;
alter table trend_snapshots       enable row level security;
alter table competition_snapshots enable row level security;
alter table mechanic_snapshots    enable row level security;
alter table clone_reports         enable row level security;
alter table opportunities         enable row level security;
alter table decisions             enable row level security;
alter table predictions           enable row level security;
alter table pipeline_runs         enable row level security;

-- Политики читателя расписаны явно, а не циклом в анонимном do-блоке:
-- SQL-редактор Supabase режет скрипт по точкам с запятой и на долларовых
-- кавычках падает с «syntax error at end of input».
create policy taxonomy_read on public.taxonomy
  for select to authenticated using (true);
create policy games_read on public.games
  for select to authenticated using (true);
create policy game_snapshots_read on public.game_snapshots
  for select to authenticated using (true);
create policy game_signals_read on public.game_signals
  for select to authenticated using (true);
create policy game_reviews_read on public.game_reviews
  for select to authenticated using (true);
create policy review_insights_read on public.review_insights
  for select to authenticated using (true);
create policy game_taxonomy_read on public.game_taxonomy
  for select to authenticated using (true);
create policy reddit_posts_read on public.reddit_posts
  for select to authenticated using (true);
create policy reddit_post_taxonomy_read on public.reddit_post_taxonomy
  for select to authenticated using (true);
create policy trend_keywords_read on public.trend_keywords
  for select to authenticated using (true);
create policy trend_snapshots_read on public.trend_snapshots
  for select to authenticated using (true);
create policy competition_snapshots_read on public.competition_snapshots
  for select to authenticated using (true);
create policy mechanic_snapshots_read on public.mechanic_snapshots
  for select to authenticated using (true);
create policy clone_reports_read on public.clone_reports
  for select to authenticated using (true);
create policy opportunities_read on public.opportunities
  for select to authenticated using (true);
create policy predictions_read on public.predictions
  for select to authenticated using (true);
create policy pipeline_runs_read on public.pipeline_runs
  for select to authenticated using (true);

create policy decisions_read on decisions
  for select to authenticated using (true);

create policy decisions_write on decisions
  for insert to authenticated with check (true);

create policy decisions_update on decisions
  for update to authenticated using (true) with check (true);
