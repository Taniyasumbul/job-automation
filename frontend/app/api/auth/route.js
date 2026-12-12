import { NextResponse } from "next/server";
import { accountCommand, visitorCookie } from "../../lib/visitor-auth";

export const runtime = "nodejs";
let active = 0;

export async function POST(request) {
  const host = request.headers.get("host");
  const origin = request.headers.get("origin");
  const length = Number(request.headers.get("content-length"));
  if (!origin || !host || ![ `http://${host}`, `https://${host}` ].includes(origin) ||
      !request.headers.get("content-type")?.startsWith("application/json") || length <= 0 || length > 4096) {
    return NextResponse.json({ error: "Invalid account request." }, { status: 400 });
  }
  if (active >= 3) return NextResponse.json({ error: "Please try again shortly." }, { status: 429 });
  active += 1;
  try {
    const { action, email, password } = await request.json();
    if (!["login", "register", "logout"].includes(action)) {
      return NextResponse.json({ error: "Unknown account action." }, { status: 400 });
    }
    const result = await accountCommand(action, { email, password, token: request.cookies.get(visitorCookie)?.value });
    if (result.error) return NextResponse.json({ error: result.error }, { status: action === "login" ? 401 : 400 });
    const response = NextResponse.json({ ok: true }, { headers: { "Cache-Control": "no-store" } });
    response.cookies.set(visitorCookie, result.token || "", {
      httpOnly: true, sameSite: "lax", path: "/", maxAge: result.maxAge || 0,
      secure: origin.startsWith("https:"),
    });
    return response;
  } catch {
    return NextResponse.json({ error: "Could not complete the account request." }, { status: 400 });
  } finally {
    active -= 1;
  }
}
