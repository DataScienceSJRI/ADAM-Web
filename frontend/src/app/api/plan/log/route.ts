import { NextRequest, NextResponse } from "next/server";
import { BACKEND_URL, getBackendAccessToken } from "@/lib/backend";

export async function GET(req: NextRequest) {
  const token = await getBackendAccessToken();
  const auth = req.headers.get("authorization") ?? (token ? `Bearer ${token}` : null);
  const userId = req.nextUrl.searchParams.get("user_id") ?? "";
  try {
    const upstream = await fetch(`${BACKEND_URL}/api/v2/plan/log?user_id=${encodeURIComponent(userId)}`, {
      headers: auth ? { Authorization: auth } : {},
      cache: "no-store",
    });
    const json = await upstream.json().catch(() => ({ detail: "Unreadable response" }));
    return NextResponse.json(json, { status: upstream.status });
  } catch {
    return NextResponse.json({ detail: "Could not reach backend" }, { status: 503 });
  }
}
