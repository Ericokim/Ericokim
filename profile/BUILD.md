# Build the profile README

Install Python 3.12, then run these commands from the root of the repository.

```sh
python -m pip install fonttools pillow
python profile/render.py
```

The renderer updates `README.md` and the 26 images in `profile/cards/`. It reads your bio, featured projects, contact links, and programming profiles from `profile/profile.json`. For each coding site, set `url` to your profile, `count` to your current total, and optionally `goal` to show progress. A missing count shows “Solved count pending.” A missing URL opens the platform homepage.

### GitHub data

With `GITHUB_TOKEN` set, the renderer queries GitHub GraphQL. Commits, PRs, issues, the calendar and streaks use a rolling 365-day window. Stars sum the stars earned by owned public repositories. Language percentages aggregate byte counts across public non-fork repositories. The rank coin and trophies use the thresholds in `render.py`.

The daily GitHub Actions job runs at 05:23 UTC, or 08:23 in Nairobi. You can also run **Refresh profile cards** manually in the Actions tab. The workflow tries the built-in token by default. If GitHub rejects profile data queries for that token, set an Actions repository secret named `PROFILE_DATA_TOKEN` with a token that can read the public profile data. Checkout and push still use the workflow token.

The bundled render includes the public contribution calendar through December 2, 2026, a public achievement snapshot and your GitHub avatar. Metrics without a live GraphQL response are labelled “Sample GitHub data.” On subsequent refreshes the renderer fetches public badges and the avatar again. A GraphQL failure after a successful live render preserves the last live output in CI.

### Static and offline builds

```sh
STATIC=1 OFFLINE=1 python profile/render.py
```

`STATIC=1` writes settled cards with no CSS keyframes or SMIL elements. Animated cards switch to settled content when the viewer has reduced motion enabled. `OFFLINE=1` uses bundled snapshots and labelled samples. For a separate preview, point `PROFILE_OUT` and `PROFILE_README` to temporary paths.

### Asset sources

- Fonts are Latin WOFF inputs from [@fontsource/bricolage-grotesque 5.3.0](https://www.npmjs.com/package/@fontsource/bricolage-grotesque/v/5.3.0) and [@fontsource/fragment-mono 5.3.0](https://www.npmjs.com/package/@fontsource/fragment-mono/v/5.3.0). Their licenses are in `fonts/`. The renderer embeds per-card subsets and uses the fonts’ horizontal metrics to size text.
- Brand paths are from [Simple Icons](https://simpleicons.org/) 16.39.0 and, for LinkedIn, 11.15.0. The GitHub achievement glyphs are drawn in the renderer.
