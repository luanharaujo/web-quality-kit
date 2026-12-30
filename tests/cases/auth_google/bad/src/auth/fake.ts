import type { Context } from "hono";
import { setCookie } from "hono/cookie";

export function fakeLogin(c: Context) {
  setCookie(c, "session", "person@example.org");
  return c.redirect("/");
}
