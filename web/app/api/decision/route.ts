import { NextResponse } from "next/server";

import { db } from "@/lib/supabase/server";
import type { DecisionKind } from "@/lib/types";

const ALLOWED: DecisionKind[] = ["ignore", "watch", "research", "prototype"];

export async function POST(request: Request) {
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "невалидный JSON" }, { status: 400 });
  }

  const { opportunityId, decision, note } = (body ?? {}) as {
    opportunityId?: number;
    decision?: DecisionKind;
    note?: string;
  };

  if (typeof opportunityId !== "number" || !Number.isInteger(opportunityId)) {
    return NextResponse.json({ error: "нужен opportunityId" }, { status: 400 });
  }
  if (!decision || !ALLOWED.includes(decision)) {
    return NextResponse.json({ error: "неизвестное решение" }, { status: 400 });
  }

  const { error } = await db()
    .from("decisions")
    .upsert(
      {
        opportunity_id: opportunityId,
        decision,
        note: note?.slice(0, 2000) || null,
        decided_by: "web",
      },
      { onConflict: "opportunity_id" },
    );

  if (error) {
    return NextResponse.json({ error: error.message }, { status: 500 });
  }
  return NextResponse.json({ ok: true });
}
