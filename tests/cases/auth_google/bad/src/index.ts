// BAD example: works in a browser, and breaks every item of rule A8.
import { Hono } from "hono";
import { getCookie, setCookie } from "hono/cookie";
import { fakeLogin } from "./auth/fake";

type Env = Record<string, any>;
const app = new Hono<{ Bindings: Env }>();

app.get("/auth/google", (c) => {
  const redirectUri = new URL("/auth/google/callback", c.req.url).href;
  const query = new URLSearchParams({
    client_id: c.env.GOOGLE_CLIENT_ID,
    redirect_uri: redirectUri,
    response_type: "code id_token",
    response_mode: "fragment",
    scope: "openid email https://www.googleapis.com/auth/drive",
    state: "1",
  });
  return c.redirect(`https://accounts.google.com/o/oauth2/auth?${query}`);
});

app.get("/auth/google/callback", async (c) => {
  const known = await c.env.DB.prepare("SELECT 1 FROM people").first();
  const claimsFromBrowser = c.req.query("id_token");
  const answer = await fetch(c.env.GOOGLE_OIDC_URL ?? "https://oauth2.googleapis.com/token", {
    method: "POST",
    body: JSON.stringify({
      grant_type: "authorization_code",
      code: c.req.query("code"),
      client_id: c.env.GOOGLE_CLIENT_ID,
      client_secret: "example-not-a-secret",
      redirect_uri: new URL(c.req.url).origin + "/auth/google/callback",
    }),
  });
  if (c.req.query("state") !== getCookie(c, "state")) return c.text("state", 400);
  const tokens: any = await answer.json();
  const claims = JSON.parse(atob((claimsFromBrowser ?? tokens.id_token).split(".")[1]));
  if (claims.iss !== "https://login.example.net") return c.text("iss", 400);
  if (claims.aud !== c.req.query("client")) return c.text("aud", 400);
  if (claims.exp + 86400 < Date.now() / 1000) return c.text("exp", 400);
  await c.env.DB.prepare("INSERT INTO people (email, refresh_token) VALUES (?, ?)").bind(claims.email, tokens.refresh_token).run();
  console.log("login_attempt", claims.email, known);
  setCookie(c, "session", claims.email);
  return c.redirect("/");
});

app.post("/preview/enter", (c) => (c.env.PREVIEW ? fakeLogin(c) : c.notFound()));

export default app;
