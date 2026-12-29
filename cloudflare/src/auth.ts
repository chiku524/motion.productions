import type { Env } from "./env";
import { err } from "./http";

const MUTATING = new Set(["POST", "PUT", "PATCH", "DELETE"]);

/**
 * When MOTION_API_SECRET is set, mutating requests must present it via
 * Authorization: Bearer <secret> or X-Motion-Api-Key: <secret>.
 * When unset (local wrangler), writes are allowed for DX.
 *
 * Public exceptions: thumbs feedback on completed jobs (human mini-scene review).
 */
export function requireApiSecret(request: Request, env: Env): Response | null {
  const path = new URL(request.url).pathname;
  // The renderer's bulk registry feed is private even though it is read-only.
  if (!MUTATING.has(request.method.toUpperCase()) && path !== "/api/knowledge/catalog") return null;
  // Allow unauthenticated thumbs up/down so /mini-scenes/ can teach the loop
  if (
    request.method.toUpperCase() === "POST" &&
    /^\/api\/jobs\/[a-f0-9-]+\/feedback$/.test(path)
  ) {
    return null;
  }
  const secret = (env.MOTION_API_SECRET || "").trim();
  if (!secret) return null;

  const auth = request.headers.get("Authorization") || "";
  const bearer = auth.toLowerCase().startsWith("bearer ") ? auth.slice(7).trim() : "";
  const headerKey = (request.headers.get("X-Motion-Api-Key") || "").trim();
  if (bearer === secret || headerKey === secret) return null;
  return err("Unauthorized", 401);
}

export function isMutatingMethod(method: string): boolean {
  return MUTATING.has(method.toUpperCase());
}
