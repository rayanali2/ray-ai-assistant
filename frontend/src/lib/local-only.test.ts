import { describe, expect, it } from "vitest";
import { isLocalHost, isOwnRequest } from "./local-only";

const own = (headers: Record<string, string>) => isOwnRequest(new Headers(headers));

describe("who may use Ray's token", () => {
  it("accepts Ray's own page", () => {
    expect(own({ host: "localhost:3000", origin: "http://localhost:3000", "sec-fetch-site": "same-origin" })).toBe(true);
    expect(own({ host: "127.0.0.1:3000", origin: "http://127.0.0.1:3000" })).toBe(true);
    expect(own({ host: "127.0.0.1:3000" })).toBe(true);
  });
  it("refuses a request another website made", () => {
    expect(own({ host: "localhost:3000", origin: "https://evil.example", "sec-fetch-site": "cross-site" })).toBe(false);
    expect(own({ host: "localhost:3000", origin: "null" })).toBe(false);
    expect(own({ host: "localhost:3000", "sec-fetch-site": "cross-site" })).toBe(false);
    expect(own({ host: "localhost:3000", origin: "http://localhost:5173", "sec-fetch-site": "same-site" })).toBe(false);
  });
  it("refuses a name that only points at this machine", () => {
    expect(own({ host: "evil.example:3000", origin: "http://evil.example:3000" })).toBe(false);
    expect(isLocalHost(new Headers({ host: "127.0.0.1.evil.example" }))).toBe(false);
    expect(isLocalHost(new Headers({ host: "localhost:3000" }))).toBe(true);
  });
});
