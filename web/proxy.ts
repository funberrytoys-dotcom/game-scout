import { NextResponse, type NextRequest } from "next/server";

/**
 * Пароль на весь сайт. Пользователь один — полноценный Supabase Auth
 * на этом этапе только добавит экранов.
 *
 * Как войти: открыть /?key=<APP_PASSWORD> один раз, дальше держится кука.
 * Когда пользователей станет больше — заменить на Supabase Auth,
 * RLS-политики для роли authenticated уже написаны в миграции 0002.
 */

const COOKIE = "gs_auth";

export function proxy(request: NextRequest) {
  const password = process.env.APP_PASSWORD;

  // Пароль не задан — гейт выключен (локальная разработка).
  if (!password) return NextResponse.next();

  const cookie = request.cookies.get(COOKIE)?.value;
  if (cookie === password) return NextResponse.next();

  const key = request.nextUrl.searchParams.get("key");
  if (key === password) {
    const url = request.nextUrl.clone();
    url.searchParams.delete("key");
    const response = NextResponse.redirect(url);
    response.cookies.set(COOKIE, password, {
      httpOnly: true,
      sameSite: "lax",
      secure: true,
      maxAge: 60 * 60 * 24 * 365,
      path: "/",
    });
    return response;
  }

  return new NextResponse("Нужен ключ доступа: добавь ?key=... к адресу", {
    status: 401,
    headers: { "content-type": "text/plain; charset=utf-8" },
  });
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"],
};
