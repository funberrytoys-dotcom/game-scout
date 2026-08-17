-- Три поля, которых не хватало контракту агентов.
--
-- 1. review_insights.unmet_need_strength.
--    ReviewMiner возвращает это число, и оно прямо названо в scoring.yaml как
--    вход компоненты demand («по complaints/requested_features из отзывов»).
--    Без колонки самая ценная часть разбора отзывов улетала в никуда.
--
-- 2. clone_reports.differentiation.
--    Компонента differentiation в OpportunityScore берётся именно отсюда.
--    Без неё вес 10% молча перераспределялся на остальные компоненты.
--
-- 3. clone_reports.disqualified / disqualified_reason.
--    Дисквалифицированная игра (AAA, MMO, большой открытый мир) завтра не
--    станет подходящей. Храним факт, чтобы не платить за повторный разбор
--    той же игры каждый день, пока она держится в аномалиях.

alter table review_insights
  add column if not exists unmet_need_strength numeric(3,2)
  check (unmet_need_strength between 0 and 1);

alter table clone_reports
  add column if not exists differentiation numeric(3,2)
  check (differentiation between 0 and 1);

alter table clone_reports
  add column if not exists disqualified boolean not null default false;

alter table clone_reports
  add column if not exists disqualified_reason text;

-- Отчёты по дисквалифицированным играм в радар не идут, но остаются в базе
-- как история решений системы.
create index if not exists clone_reports_active_idx
  on clone_reports(date desc) where not disqualified;
