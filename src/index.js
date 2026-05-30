/**
 * TrueTraining Cloudflare Worker
 * Edge entry point — routes requests to the appropriate backend service.
 */
export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);

    // Health check
    if (url.pathname === '/health') {
      return new Response(JSON.stringify({ status: 'ok', service: 'truetraining-worker' }), {
        headers: { 'Content-Type': 'application/json' },
      });
    }

    return new Response(JSON.stringify({ status: 'ok', path: url.pathname }), {
      headers: { 'Content-Type': 'application/json' },
    });
  },
};
