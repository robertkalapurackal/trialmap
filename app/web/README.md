# trialmap marketing site

Static HTML promotional site — no build step, no framework, no npm.

## Local preview

```bash
cd app/web
python -m http.server 8080
# open http://localhost:8080
```

Or open `index.html` directly in a browser.

## Deploy to GitHub Pages

Add `.github/workflows/deploy-web.yml` (see the repo for a template) to auto-publish
the `app/web/` folder to GitHub Pages on every merge to main.

Alternatively, drag the `app/web/` folder into Cloudflare Pages for instant free hosting
with a CDN and automatic HTTPS.

## Customise

| File | What to change |
|------|----------------|
| `index.html` | Content, links, demo URL once Streamlit Community Cloud is live |
| `style.css` | Colours (edit the `:root` variables at the top) |

The CSS uses `--brand-deep`, `--brand-blue`, etc. as tokens — swap them once to retheme the whole site.
Colors are also redefined for `prefers-color-scheme: dark`, so dark mode works automatically.
