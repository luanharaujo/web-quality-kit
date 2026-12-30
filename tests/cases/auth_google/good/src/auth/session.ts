import type { Context } from "hono";
import { deleteCookie, getCookie, setCookie } from "hono/cookie";
import type { Env } from "../env";
import type { Claims } from "./oidc";
import { randomToken, sha256url } from "./random";

const COOKIE = "__Host-session";
const FLAGS = { path: "/", httpOnly: true, secure: true, sameSite: "Lax" } as const;
const DAYS = 30;

/** The account is the `sub`; the e-mail is only kept when Google verified it. */
export async function startSession(c: Context<{ Bindings: Env }>, claims: Pick<Claims, "sub" | "email" | "email_verified">) {
  const email = claims.email_verified === true ? claims.email : null;
  await c.env.DB.prepare("INSERT INTO people (sub, email) VALUES (?1, ?2) ON CONFLICT (sub) DO UPDATE SET email = ?2")
    .bind(claims.sub, email).run();
  const token = randomToken();
  await c.env.DB.prepare("INSERT INTO sessions (token_hash, sub, expires_at) VALUES (?, ?, ?)")
    .bind(await sha256url(token), claims.sub, Date.now() + DAYS * 86_400_000).run();
  setCookie(c, COOKIE, token, { ...FLAGS, maxAge: DAYS * 86_400 });
}

export async function endSession(c: Context<{ Bindings: Env }>) {
  const token = getCookie(c, COOKIE);
  if (token) await c.env.DB.prepare("DELETE FROM sessions WHERE token_hash = ?").bind(await sha256url(token)).run();
  deleteCookie(c, COOKIE, FLAGS);
}
