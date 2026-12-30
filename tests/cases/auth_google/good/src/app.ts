import { Hono } from "hono";
import type { Env } from "./env";
import { google } from "./auth/google";
import { endSession } from "./auth/session";

export function createApp() {
  const app = new Hono<{ Bindings: Env }>();
  app.get("/", (c) => c.html("<h1>Example</h1>"));
  app.route("/auth", google);
  app.post("/logout", async (c) => {
    if (c.req.header("origin") !== new URL(c.env.GOOGLE_REDIRECT_URI).origin) return c.text("refused", 403);
    await endSession(c);
    return c.redirect("/", 303);
  });
  return app;
}
