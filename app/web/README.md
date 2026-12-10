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

`.github/workflows/pages.yml` publishes this folder to
https://robertkalapurackal.github.io/trialmap/ whenever a change under `app/web/` reaches `main`
(or run the "Website" workflow by hand). The PyPI page links to it as the project's Homepage.

## Customise

| File | What to change |
|------|----------------|
| `index.html` | Content, links, demo URL once Streamlit Community Cloud is live |
| `style.css` | Colours (edit the `:root` variables at the top) |

The CSS uses `--brand-deep`, `--brand-blue`, etc. as tokens — swap them once to retheme the whole site.
Colors are also redefined for `prefers-color-scheme: dark`, so dark mode works automatically.
