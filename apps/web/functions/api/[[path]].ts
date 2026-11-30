interface Env {
  API_ORIGIN: string;
}

export const onRequest = async ({ request, env }: { request: Request; env: Env }) => {
  if (!env.API_ORIGIN) {
    return new Response("API_ORIGIN is not configured", { status: 503 });
  }

  const target = new URL(request.url);
  const origin = new URL(env.API_ORIGIN);
  target.protocol = origin.protocol;
  target.hostname = origin.hostname;
  target.port = origin.port;

  // Keep the incoming path/query and signed Access header while sending the request
  // directly to the public Cloud Run origin. The API independently verifies the JWT.
  const upstreamRequest = new Request(target, request);
  return fetch(upstreamRequest);
};
