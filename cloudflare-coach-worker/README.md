# RAILCLI Coach API — Cloudflare Worker

This Worker is the server-side proxy used by the GitHub Pages Coach Position UI.
It requests the current TrainMate page on demand and only caches successful
responses briefly (2 minutes). It does not contain static train compositions.

## Deploy with Cloudflare Git integration

1. Open https://dash.cloudflare.com/ and sign in or create a free account.
2. Go to **Workers & Pages** → **Create application** → **Import a repository**.
3. Connect GitHub and choose `raveendra47/RAILCLI`.
4. Set the Worker root directory to `cloudflare-coach-worker`.
5. Keep the Worker name `railcli-coach`. The `wrangler.toml` in this folder
   defines the entry point, compatibility date, and allowed website origin.
6. Deploy. Cloudflare will provide a URL similar to
   `https://railcli-coach.<your-subdomain>.workers.dev`.

If the build settings ask for a deploy command, use `npx wrangler deploy`.
No build command or output directory is required for this plain Worker.

## Test the deployed endpoint

Open:

```text
https://railcli-coach.<your-subdomain>.workers.dev/coach?train=17210
```

A successful response is JSON with `success: true`, `train_number`,
`coaches`, `coach_count`, and `source_url`. Errors are returned as JSON;
incomplete sequences are rejected when TrainMate's reported coach count does
not match the parsed sequence.

## Connect the GitHub Pages frontend

After the Worker is deployed, copy its exact `workers.dev` origin and put it
in the existing tag in `railtools-web/index.html`:

```html
<meta name="rail-coach-api" content="https://railcli-coach.YOUR-SUBDOMAIN.workers.dev">
```

The frontend calls `/coach?train=...`, which matches this Worker.

## Notes

- The allowed browser origin defaults to `https://raveendra47.github.io`.
- To serve a different GitHub Pages origin, edit `ALLOWED_ORIGIN` in
  `wrangler.toml` and redeploy.
- This Worker cannot guarantee TrainMate availability or stable HTML markup.
  It returns an explicit error instead of inventing coach positions.
