type Attempt = { result: "ok" | "fail" | "limited"; risk: "low" | "medium" | "high"; reason: string };

/** One event per attempt, with fixed words only. */
export function logAttempt({ result, risk, reason }: Attempt): void {
  console.log(JSON.stringify({ event: "login_attempt", auth_method: "google_oidc", result, risk, reason }));
}
