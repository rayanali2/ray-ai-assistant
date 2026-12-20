import { NextResponse, type NextRequest } from "next/server";

import { isLocalHost, isOwnRequest } from "@/lib/local-only";

/** Pages carry private data and `/api` carries Ray's token, so both stay on this machine. */
export function middleware(request: NextRequest) {
  const allowed = request.nextUrl.pathname.startsWith("/api/")
    ? isOwnRequest(request.headers)
    : isLocalHost(request.headers);
  return allowed
    ? NextResponse.next()
    : NextResponse.json({ detail: "Ray only answers its own page on this computer." }, { status: 403 });
}

export const config = { matcher: ["/((?!_next/).*)"] };
