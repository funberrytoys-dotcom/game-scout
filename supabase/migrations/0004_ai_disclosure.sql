-- Раскрытие про генеративный ИИ.
--
-- Steam требует от разработчиков описывать, что в игре сделано ИИ. Раздел
-- лежит на странице игры — той самой, которую мы и так качаем ради
-- пользовательских тегов, так что сбор бесплатен по запросам.
--
-- Зачем отдельным полем: для проекта, где прототипы делаются одним человеком
-- с ИИ, это прямой ориентир. Видно, какие игры с генеративным контентом
-- реально продаются, что именно разработчики отдают ИИ (озвучку, арт, тексты)
-- и как на это реагирует рейтинг.
--
-- NULL означает «раздела на странице нет» либо «страницу ещё не смотрели»;
-- второе отличается по пустому steam_tags.

alter table games add column if not exists ai_disclosure text;

create index if not exists games_ai_idx on games(id) where ai_disclosure is not null;

-- Витрина быстрорастущих игр: добавляем колонку в конец, чтобы существующая
-- вьюха заменилась без пересоздания.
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
  g.ai_disclosure
from game_signals s
join games g on g.id = s.game_id
left join game_snapshots snap on snap.game_id = s.game_id and snap.date = s.date;
