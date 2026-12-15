# Game deal tracker

Live at **[deals.scottzoba.com](https://deals.scottzoba.com)**. Search any PC game to compare prices across stores like Steam, GOG, Humble and Fanatical, see the best current deal and the lowest price ever, and keep a watch list with email alerts when a game hits a target price.

Prices come from the [CheapShark API](https://apidocs.cheapshark.com/).

## How it works

- **`index.html`** is the whole app: plain HTML, CSS and JavaScript, with no build step.
- **Prices load live in the visitor's browser.** CheapShark asks apps to call its API directly from the browser, in response to what the user does, rather than collecting data in bulk. There are no API keys and no server.
- **Store links go through CheapShark's redirect page**, as its terms require.
- **`items.json`** is my watch list. After signing in with a GitHub token limited to this repo, I add and remove games on the site, and the page saves the change here through the GitHub API.
- **Price alerts** use CheapShark's own alert service, which emails me when a watched game reaches its target price.
- **`.github/workflows/publish.yml`** publishes the site to GitHub Pages on every push.
