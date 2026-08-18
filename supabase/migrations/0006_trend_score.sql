-- Недостающая четвёртая компонента оценки.
--
-- В 0005 заведены build_score, solo_fit_score и solo_score, а расчёт отдаёт
-- ещё и trend_score — перцентиль скорости, приподнятый ускорением. Считать
-- его во вьюхе нельзя: это бизнес-логика, а она живёт в пайплайне.

alter table game_signals add column if not exists trend_score numeric(5,2);

create or replace view v_fast_growing_games with (security_invoker = true) as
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
  snap.followers,
  g.ai_disclosure,
  s.build_score,
  s.solo_fit_score,
  s.solo_score,
  g.short_desc,
  g.developer,
  s.trend_score
from game_signals s
join games g on g.id = s.game_id
left join game_snapshots snap on snap.game_id = s.game_id and snap.date = s.date;
