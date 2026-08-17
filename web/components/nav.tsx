import Link from "next/link";

const LINKS = [
  { href: "/", label: "Радар" },
  { href: "/mechanics", label: "Механики" },
  { href: "/games", label: "Игры" },
  { href: "/archive", label: "Архив" },
];

export function Nav() {
  return (
    <header className="border-b border-[var(--color-hairline)]">
      <nav className="mx-auto flex max-w-6xl items-center gap-6 px-5 py-3">
        <Link href="/" className="text-sm font-semibold tracking-tight">
          Game Scout
        </Link>
        <ul className="flex gap-4 text-sm text-[var(--color-ink-2)]">
          {LINKS.map((link) => (
            <li key={link.href}>
              <Link href={link.href} className="hover:text-[var(--color-ink)]">
                {link.label}
              </Link>
            </li>
          ))}
        </ul>
      </nav>
    </header>
  );
}
