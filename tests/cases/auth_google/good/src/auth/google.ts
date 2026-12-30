import { Hono, type Context } from "hono";
import { deleteCookie, getCookie, setCookie } from "hono/cookie";
import type { Env } from "../env";
import { checkClaims, exchangeCode, googleAddress } from "./oidc";
import { logAttempt } from "./log";
import { randomToken, sameText, sha256url } from "./random";
import { startSession } from "./session";

type Ctx = Context<{ Bindings: Env }>;

const COOKIE = "__Host-oauth";
const FLAGS = { path: "/", httpOnly: true, secure: true, sameSite: "Lax" } as const;

export const google = new Hono<{ Bindings: Env }>();

/** The cheap filter: before anything else in both routes. */
async function limited(c: Ctx, route: string): Promise<boolean> {
  const { success } = await c.env.RATELIMIT.limit({ key: `${route}:${c.req.header("cf-connecting-ip") ?? ""}` });
  if (!success) logAttempt({ result: "limited", risk: "high", reason: "ratelimit" });
  return !success;
}

google.get("/google", async (c) => {
  if (await limited(c, "start")) return c.text("Try again in a minute.", 429, { "Retry-After": "60" });
  const state = randomToken();
  const nonce = randomToken();
  const verifier = randomToken();
  setCookie(c, COOKIE, [state, nonce, verifier].join("."), { ...FLAGS, maxAge: 600 });
  const url = new URL(googleAddress("https://accounts.google.com/o/oauth2/v2/auth", c.env.GOOGLE_OIDC_URL));
  url.search = new URLSearchParams({
    client_id: c.env.GOOGLE_CLIENT_ID,
    redirect_uri: c.env.GOOGLE_REDIRECT_URI,
    response_type: "code",
    scope: "openid email profile",
    state,
    nonce,
    code_challenge: await sha256url(verifier),
    code_challenge_method: "S256",
  }).toString();
  logAttempt({ result: "ok", risk: "low", reason: "sent" });
  return c.redirect(url.href, 302);
});

google.get("/google/callback", async (c) => {
  c.header("Cache-Control", "no-store");
  c.header("Referrer-Policy", "no-referrer");
  if (await limited(c, "callback")) return c.text("Try again in a minute.", 429, { "Retry-After": "60" });
  const [savedState, savedNonce, verifier] = (getCookie(c, COOKIE) ?? "").split(".");
  deleteCookie(c, COOKIE, FLAGS);
  const refuse = (reason: string) => {
    logAttempt({ result: "fail", risk: "medium", reason });
    return c.text("Could not sign in.", 400);
  };
  const state = c.req.query("state");
  const code = c.req.query("code");
  if (!state || !savedState || !sameText(state, savedState)) return refuse("state");
  if (!code || !verifier) return refuse("no_grant");
  const idToken = await exchangeCode(c.env, code, verifier);
  if (!idToken) return refuse("exchange");
  const claims = checkClaims(idToken, c.env.GOOGLE_CLIENT_ID, savedNonce);
  if (!claims) return refuse("claims");
  await startSession(c, claims);
  logAttempt({ result: "ok", risk: "low", reason: "signed_in" });
  return c.redirect("/", 303);
});
