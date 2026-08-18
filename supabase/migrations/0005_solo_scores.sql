-- Оценка «потянет ли это один человек».
--
-- Три ортогональные величины, каждая 0..100:
--   build_score    — насколько прост паттерн (из build_prior справочника);
--   solo_fit_score — подъёмность одному человеку (из тегов Steam);
--   solo_score     — итог, взвешенная сумма с простотой, тренду и качеством.
--
-- Считаются без модели, поэтому доступны по всем играм сразу, а не только
-- по пятнадцати аномалиям, до которых доходит Clone Hunter.
--
-- Живут в game_signals, потому что это производные величины за дату: теги
-- игры не меняются, а перцентиль скорости и ускорение — каждый день.

alter table game_signals add column if not exists build_score numeric(5,2);
alter table game_signals add column if not exists solo_fit_score numeric(5,2);
alter table game_signals add column if not exists solo_score numeric(5,2);

create index if not exists game_signals_solo_idx
  on game_signals(date desc, solo_score desc nulls last);

-- Витрина для дашборда: к сигналам добавлены поля, без которых карточку
-- игры не показать — картинка, описание, теги, раскрытие про ИИ.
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
  g.developer
from game_signals s
join games g on g.id = s.game_id
left join game_snapshots snap on snap.game_id = s.game_id and snap.date = s.date;
