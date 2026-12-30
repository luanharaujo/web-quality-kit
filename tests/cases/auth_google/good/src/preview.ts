// Previews and local tests only: production's entry (src/index.ts) never
// imports this file, and CI looks for the marker in the production bundle.
import { createApp } from "./app";
import { startSession } from "./auth/session";

export const MARKER = "fake-login-7c1e";
const HOSTS = /^(?:localhost|127\.0\.0\.1|[a-z0-9-]+\.example-preview\.workers\.dev)$/;

const app = createApp();

app.post("/preview/enter", async (c) => {
  if (!HOSTS.test(new URL(c.req.url).hostname)) return c.notFound();
  await startSession(c, { sub: `${MARKER}:1`, email: "person@example.org", email_verified: true });
  return c.redirect("/", 303);
});

export default app;
