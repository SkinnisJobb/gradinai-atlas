---
audience: operations-security
---

# 0006. The product website is not part of an install

- **Status:** Accepted (2026-12-25)
- **Tags:** website, public surface, deployment

## Context and Problem Statement

An install answers a stranger at `/`. Until now that page described Atlas as a product, and with
`ATLAS_LANDING=v2` it was the whole product website: its page, style, script and pictures were
built into the `atlas-api` image and added to the routes that need no sign-in.

The people who reach an install are the ones who are going to sign in to it. They do not need to be
told what the product is. And the website could only change with a release of Atlas and an upgrade
of the install that served it.

**Question:** where does the product website live, and what does an install show a stranger?

## Decision Drivers

- An install shows what its own users need, and as little as possible without sign-in.
- The website can change without a release, and a release does not depend on the website.
- What the website says is checked against the code it describes.
- No new service to run or pay for.

## Considered Options

1. **The website apart from the install**, in this repository, published as static files.
2. **Keep it in the image** behind a setting.
3. **A repository of its own.**

## Decision Outcome

Chosen option: **the website apart from the install**.

- The website is the directory `site/`. No image copies it. `.github/workflows/site.yml` checks it
  on every pull request that touches it and publishes it to GitHub Pages from the default branch.
- An install serves one small page at `/`: the name, one sentence, "Log in" and the privacy notice.
  It has no script and requests nothing. A signed-in browser is sent to the board, as before.
- `ATLAS_LANDING` and the `/site/` routes are gone. The setting is ignored where it is still set.

### Consequences

- Good: fewer paths answer without sign-in, and the image is smaller.
- Good: a change to the website is live minutes after it is merged.
- Bad: static hosting sends no headers of ours. The page carries its Content-Security-Policy as a
  meta tag, which covers everything but `frame-ancestors`. The page has no form and no sign-in, so
  framing it gains nobody anything.
- Bad: visitors to the website reach GitHub, which logs addresses under its own terms. Visitors to
  an install do not.

## Pros and Cons of the Options

### Keep it in the image

- Good: one thing to deploy.
- Bad: every install carries an advertisement, and every correction to it needs a release.

### A repository of its own

- Good: the cleanest split.
- Bad: the check of the text, the screenshots and the code they describe would live in two places.
