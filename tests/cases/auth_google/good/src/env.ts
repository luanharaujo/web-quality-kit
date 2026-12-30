export interface Env {
  DB: D1Database;
  RATELIMIT: { limit(o: { key: string }): Promise<{ success: boolean }> };
  GOOGLE_CLIENT_ID: string;
  GOOGLE_CLIENT_SECRET: string;
  GOOGLE_REDIRECT_URI: string;
  GOOGLE_OIDC_URL?: string;
}
