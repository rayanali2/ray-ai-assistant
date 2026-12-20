const LOCAL = new Set(["localhost", "127.0.0.1", "[::1]"]);

function hostname(host: string): string {
  return host.replace(/:\d+$/, "").toLowerCase();
}

/**
 * Whether a request comes from Ray's own page on this machine.
 *
 * Every request that gets through is given Ray's token, so it must not be one that some
 * other website made the browser send. The host check stops a site that points its own name
 * at this machine; the origin checks stop the ordinary kind.
 */
export function isOwnRequest(headers: Headers): boolean {
  const host = headers.get("host") ?? "";
  if (!LOCAL.has(hostname(host))) return false;
  const site = headers.get("sec-fetch-site");
  if (site !== null && site !== "same-origin" && site !== "none") return false;
  const origin = headers.get("origin");
  return origin === null || origin === `http://${host}`;
}

/** A link from another site may open a page, but the name in the address must be local. */
export function isLocalHost(headers: Headers): boolean {
  return LOCAL.has(hostname(headers.get("host") ?? ""));
}
