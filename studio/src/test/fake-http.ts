/** Response helpers shared by the fake Core's parts. */

export function json(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

export function problem(
  status: number,
  code: string,
  extra: Record<string, unknown> = {},
  headers: Record<string, string> = {},
): Response {
  return new Response(
    JSON.stringify({ type: "about:blank", title: `Problem ${code}`, status, code, ...extra }),
    { status, headers: { "Content-Type": "application/problem+json", ...headers } },
  );
}
