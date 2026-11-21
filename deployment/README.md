# Deployment requirements

## Project File Storage uploads

The application accepts files up to 50 MiB and allows up to 1 MiB of multipart
request overhead. Configure the active ingress/reverse proxy to accept at least
51 MiB request bodies. For Nginx, include
[`nginx-upload-limits.conf`](./nginx-upload-limits.conf) in the active `http`,
`server`, or `location` configuration and verify the running configuration
with `nginx -T` after deployment. The fragment in this repository is not active
unless the deployment explicitly includes it.

The Django application also enforces a request-body limit; it does not replace
the ingress limit.

## Search indexing and outbox workers

When `MEILI_ENABLED=true`, configure `MEILI_URL`, `MEILI_MASTER_KEY`, and
`MEILI_SEARCH_KEY` as server-side environment variables. The master key is used
only for index configuration and writes. `MEILI_SEARCH_KEY` must be a
Meilisearch key limited to the `search` action and the `projectos_search`
index; search requests fail over to PostgreSQL when it is missing or invalid.

Run both a Celery worker and Celery Beat against the configured
`CELERY_BROKER_URL`. Beat dispatches pending search outbox events every
`SEARCH_OUTBOX_DISPATCH_INTERVAL_SECONDS` seconds (default 60; allowed range
10–3600). A worker alone does not run the watchdog. In production, set
`CELERY_TASK_ALWAYS_EAGER=false` and use a durable broker such as Redis.
After deploying URL sanitization, run `python manage.py reindex_search` to
replace existing indexed API request documents with sanitized versions.
To retry permanently failed outbox rows, run
`python manage.py replay_failed_search --limit 100` (the limit is capped at 500);
inspect failure records before replaying repeatedly.

## Cloudinary private delivery

Configure `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`,
`CLOUDINARY_API_SECRET`, and `CLOUDINARY_AUTH_TOKEN_KEY` as server-side
environment variables. Enable Cloudinary token-based authentication for the
product environment and provide its token signing key as
`CLOUDINARY_AUTH_TOKEN_KEY`. Do not expose this key to the frontend.

Delivery URLs use a 5-minute token by default. Configure
`CLOUDINARY_DELIVERY_URL_TTL_SECONDS` to a value from 30 through 900 seconds
only when the deployment has an explicit need. Missing or invalid token
configuration causes private URL generation to fail closed. Apply migrations
through `0007_remove_projectfile_file_url`; expiring delivery URLs are generated
on demand and are not stored in PostgreSQL.

After enabling Cloudinary token-based authentication and configuring its key,
the opt-in real delivery test can be run with
`RUN_CLOUDINARY_INTEGRATION_TESTS=1 python manage.py test workspaces.test_cloudinary_delivery_integration`.
It uploads a synthetic asset, checks valid/tampered/expired delivery, and
deletes the asset during test cleanup. This test makes real network requests
and should not be enabled in the default automated test suite.

Cloudinary CDN invalidation is requested when deleting an asset, but cached
copies may remain available temporarily. In a synthetic live test, a signed
authenticated URL continued returning `200` for 6.92 seconds after deletion;
the first `404` was observed on the next 0.5-second poll. This is one
environment-specific observation, not an upper bound or a revocation
guarantee. Do not rely on deletion as immediate revocation. If immediate
revocation is required, use an authenticated Django download proxy instead;
account for application egress bandwidth, proxy throughput, and
streaming/timeout limits before adopting that design.
