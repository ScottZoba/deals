# Deal tracker

Live at **[deals.scottzoba.com](https://deals.scottzoba.com)**. It watches prices at Best Buy and eBay, shows the best current deal for each item, and emails me when an item drops below my target price.

## How it works

- **`items.json`** is the watch list. I add and remove items on the site after signing in with a GitHub token. The page saves the change here through the GitHub API.
- **`.github/workflows/track.yml`** runs every 4 hours, and whenever the list changes. It runs `tracker/track.py`, which looks up each item with the Best Buy Products API and the eBay Browse API, sends any price-drop emails, and publishes the site to GitHub Pages.
- **`index.html`** is the whole front end: plain HTML, CSS and JavaScript.

## Data retention

Best Buy's API terms allow caching its data for up to 72 hours. eBay's allow only limited temporary copies. So prices:

- are kept for at most **68 hours**,
- are **never committed to git**, because git history would keep them forever,
- exist only in the published site's `data.json`, which each run rebuilds. The workflow's copy expires after 1 day.

The page also hides any price older than 68 hours.

## Setup

Add these as repository secrets (**Settings → Secrets and variables → Actions**):

| Secret | What it is |
|---|---|
| `BESTBUY_API_KEY` | From [developer.bestbuy.com](https://developer.bestbuy.com) |
| `EBAY_CLIENT_ID` | eBay production App ID, from [developer.ebay.com](https://developer.ebay.com) |
| `EBAY_CLIENT_SECRET` | eBay production Cert ID |
| `SMTP_USER` | Gmail address that sends the alerts |
| `SMTP_PASSWORD` | A Gmail [app password](https://myaccount.google.com/apppasswords), not the account password |
| `ALERT_TO` | Optional: where alerts go. Defaults to `SMTP_USER` |

Under **Settings → Pages**, set the source to **GitHub Actions** and the custom domain to `deals.scottzoba.com`.
