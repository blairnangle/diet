# diet

Aggregating the content I've consumed.

## Prerequisites

- [Black](https://github.com/psf/black)
- [Terraform](https://developer.hashicorp.com/terraform/downloads)

## Mechanism

- Fetch data from Instapaper/Goodreads public pages/Letterboxd RSS feed
- Parse and format
- Write to an S3 bucket that has public read access

## Instapaper

I have registered "diet" as an OAuth application against the [Instapaper API](https://www.instapaper.com/api).

## Goodreads

Since shelf RSS feeds stopped working on 28 October 2026, the Lambda scrapes authenticated shelves using
`requests` and Beautiful Soup: up to 20 books, sorted by `date_read` / `date_started` descending.
JSON contains `title`, `url`, `author`, and `finished` / `started`. Missing dates are `""`; partial dates retain
their precision (`2026-09` or `2026`).

If the cookie is unavailable or authenticated scraping fails, both shelves fall back to public sources:

- `read`: the [custom widget](https://www.goodreads.com/review/custom_widget/74431442?shelf=read&num_books=20&order=d&sort=date_read) (up to 20 books).
- `currently-reading`: the [profile](https://www.goodreads.com/user/show/74431442) preview (**currently only 3 books**, not the whole shelf).

Fallback dates are empty; currently-reading URLs point to books rather than reviews.
Both shelves are validated before publishing. If fallback also fails, existing S3 data stays untouched.
Storage errors fail the invocation, but the two uploads are not atomic. Logs identify source mode and book counts,
never cookies or response bodies.

### Cookie setup and local runs

While signed in, copy the shelf request's full `Cookie` header value from DevTools → Network (without `Cookie:`).
Treat it as a password. Read it without echoing or saving to shell history (zsh):

```zsh
read -rs 'GOODREADS_COOKIE?Paste Goodreads Cookie header value: '; echo
export GOODREADS_COOKIE
```

Dry scrape (no AWS credentials or S3 writes):

```sh
PYTHONPATH=src venv/bin/python -c 'import json, goodreads; print(json.dumps(goodreads.fetch_books(), indent=2))'
```

Use `GOODREADS_COOKIE='invalid=1'` to test fallback, or `GOODREADS_COOKIE=''` to force public-only mode.
Check logs for `Goodreads source: authenticated shelves` to confirm cookie success.

Publish (overwrites latest JSON and today's archives):

```sh
AWS_PROFILE=personal AWS_DEFAULT_REGION=eu-west-2 PYTHONPATH=src venv/bin/python -c 'import goodreads; goodreads.lambda_handler({}, None)'
```

Production: GitHub Actions `GOODREADS_COOKIE` → Terraform → Secrets Manager `diet-goodreads-cookie`
(`{"cookie":"..."}`) → Lambda at runtime. Rotate expired cookies in GitHub and reapply infrastructure.
**The cookie also resides in Terraform state; restrict access.** An empty GitHub secret selects public fallback.
Locally, the exported variable overrides Secrets Manager; run `unset GOODREADS_COOKIE` afterward.

### Tests

With Python 3.11 and `requirements.txt` installed:

```sh
PYTHONPATH=src python -m unittest discover -s tests -v
```

Tests mock HTTP/S3 (no credentials or network) and run before deployment.

## Letterboxd

At the time of writing, Letterboxd's API is not available for public signups, *but* they do expose an RSS feed for each
member. E.g., [mine](https://letterboxd.com/blairnangle/rss/). This is straightforward to parse.

## Secrets

Stored as GitHub Actions secrets.

```yaml
# implicitly used by AWS Terraform provider
AWS_ACCESS_KEY_ID
AWS_SECRET_ACCESS_KEY

# explicitly declared in infra/variables.tf
AWS_ACCOUNT_NUMBER

INSTAPAPER_OAUTH_CONSUMER_ID
INSTAPAPER_OAUTH_CONSUMER_SECRET
INSTAPAPER_PASSWORD
GOODREADS_COOKIE # optional: authenticated shelves, falls back to public data when absent/expired
```
