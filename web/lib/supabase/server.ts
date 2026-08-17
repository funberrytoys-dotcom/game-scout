import "server-only";

import { createClient, type SupabaseClient } from "@supabase/supabase-js";

/**
 * Клиент только для серверных компонентов.
 *
 * `import "server-only"` — не декорация: он ломает сборку, если этот модуль
 * попадёт в клиентский бандл. Ключ service_role даёт полный доступ к базе,
 * и утечь он не должен ни при каких обстоятельствах.
 *
 * Почему вообще service_role, а не anon + Supabase Auth: пользователь один,
 * все чтения идут в server components, а вход закрыт паролем в middleware.
 * Когда пользователей станет больше — переключиться на Supabase Auth,
 * RLS-политики для роли authenticated уже написаны в миграции 0002.
 */

let cached: SupabaseClient | null = null;

export function db(): SupabaseClient {
  if (cached) return cached;

  const url = process.env.SUPABASE_URL;
  const key = process.env.SUPABASE_SERVICE_ROLE_KEY;

  if (!url || !key) {
    throw new Error(
      "не заданы SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY — см. .env.example",
    );
  }

  cached = createClient(url, key, {
    auth: { persistSession: false, autoRefreshToken: false },
  });
  return cached;
}

/** Последняя дата, за которую есть данные. Нужна почти всем страницам. */
export async function latestRadarDate(): Promise<string | null> {
  const { data } = await db()
    .from("opportunities")
    .select("date")
    .order("date", { ascending: false })
    .limit(1);
  return data?.[0]?.date ?? null;
}
