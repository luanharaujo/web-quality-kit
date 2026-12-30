import type { Env } from "../env";

const TOKEN_URL = "https://oauth2.googleapis.com/token";
const ISSUERS = ["https://accounts.google.com", "accounts.google.com"];
const SKEW_SECONDS = 60;

export interface Claims {
  iss: string;
  aud: string;
  exp: number;
  nonce: string;
  sub: string;
  email?: string;
  email_verified?: boolean;
}

/** GOOGLE_OIDC_URL is for tests: only a local http address is accepted, so it
 * can never point production's login somewhere else. */
export function googleAddress(address: string, override?: string): string {
  if (override) {
    const u = new URL(override);
    if (u.protocol === "http:" && (u.hostname === "127.0.0.1" || u.hostname === "localhost")) {
      return u.origin + new URL(address).pathname;
    }
  }
  return address;
}

export async function exchangeCode(env: Env, code: string, verifier: string): Promise<string | null> {
  const answer = await fetch(googleAddress(TOKEN_URL, env.GOOGLE_OIDC_URL), {
    method: "POST",
    redirect: "manual",
    signal: AbortSignal.timeout(5000),
    body: new URLSearchParams({
      grant_type: "authorization_code",
      code,
      code_verifier: verifier,
      client_id: env.GOOGLE_CLIENT_ID,
      client_secret: env.GOOGLE_CLIENT_SECRET,
      redirect_uri: env.GOOGLE_REDIRECT_URI,
    }),
  }).catch(() => null);
  if (!answer || answer.status !== 200) return null;
  const { id_token } = (await answer.json()) as { id_token?: string };
  return id_token ?? null;
}

/** The token came straight from Google over TLS, with the client secret: its
 * signature needs no check here, its claims do. */
export function checkClaims(idToken: string, clientId: string, savedNonce: string): Claims | null {
  let claims: Claims;
  try {
    const part = idToken.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
    claims = JSON.parse(new TextDecoder().decode(Uint8Array.from(atob(part), (x) => x.charCodeAt(0))));
  } catch {
    return null;
  }
  if (!ISSUERS.includes(claims.iss)) return null;
  if (claims.aud !== clientId) return null;
  if (typeof claims.exp !== "number" || claims.exp + SKEW_SECONDS < Date.now() / 1000) return null;
  if (!savedNonce || claims.nonce !== savedNonce) return null;
  return claims.sub ? claims : null;
}
