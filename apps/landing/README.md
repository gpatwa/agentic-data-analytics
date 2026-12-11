# Compass marketing site

Static site for the public landing page and persona pages. It is a separate deployable from the product apps
(`apps/analytics-web`) so marketing copy ships on its own cadence and carries no
product code, API URLs or keys.

- `npm run dev` serves on :5174. `npm run build` type-checks, builds, templates the sitemap/robots, and prerenders `/welcome`
  with Playwright (`npx playwright install chromium` once).
- Build-time settings: `VITE_SITE_URL` (canonical origin), `VITE_APP_URL` (where "Try Compass" and "Sign in" go; defaults to
  the analytics pilot app), `VITE_PILOT_MAILTO` (pilot-request link; defaults to demo@kavachiq.com).
- Deploy (Cloudflare): `.github/workflows/deploy-landing-cloudflare.yml` runs on every push to `main` that changes this
  site: it builds, publishes `dist/` as a Worker with static assets at https://analytics.koraiq.dev (`wrangler.jsonc`, plus
  `public/_redirects`, `public/_headers` and `public/.assetsignore`), then smoke-tests the live pages. One-time setup: the
  owner runs `scripts/bootstrap_cloudflare_landing.sh`, which stores the Cloudflare token and account ID in the
  `pilot-deploy` environment and starts the first deploy. Check locally after a build with `npx wrangler@4 dev`.
- Deploy (Azure, still in place): `.github/workflows/deploy-landing-azure.yml` (manual) publishes `dist/` to the landing Static
  Web App, reading its deployment token from Azure at run time; routing is in `public/staticwebapp.config.json`.
- Copy rule: claim only what the product demonstrably does. See `docs/LANDING_MESSAGING_REVIEW.md`. CI fails if the built page
  contains SOC 2 Type II, GDPR-ready, or aggregateRating strings.
