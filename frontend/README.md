# Placement Alerts: frontend

A static website (plain HTML, CSS and JavaScript, no build step). It shows the landing page, the privacy policy and
terms, and the "you're connected" page. It also reads the number of free pilot places from the backend (`/api/status`).

## Files
- `index.html` landing page, `privacy.html`, `terms.html`, `done.html`
- `assets/style.css`, `assets/app.js`, `assets/favicon.svg`
- `config.js` the two settings you edit before deploying
- `vercel.json` clean URLs and security headers

## Configure
Edit `config.js`:
```js
API_BASE: "https://YOUR-BACKEND-URL",   // no trailing slash
BOT: "place_vara_bot",                  // bot username without @
```
Fill in the `[YOUR-CONTACT-EMAIL]`, `[YOUR NAME OR ORGANISATION]` and `[DATE]` placeholders in `privacy.html` and
`terms.html`.

## Run locally
```
cd frontend
python -m http.server 5173
```
Open http://localhost:5173. Set `FRONTEND_URL=http://localhost:5173` in `backend/.env` and restart the backend.

## Deploy (Vercel, free)
1. Push the project to GitHub, or run `npx vercel` inside `frontend/`.
2. In Vercel set the **Root Directory** to `frontend` and **Framework Preset** to "Other". There is no build command
   and no output directory.
3. Copy the site's address (for example `https://placementalerts.vercel.app`) into the backend's `FRONTEND_URL`.
4. Netlify and Cloudflare Pages work the same way.

## How it connects to the backend
- "Start on Telegram" buttons open the bot. The student then connects Gmail through the backend's `/connect` and
  Google sign-in pages.
- After sign-in the backend redirects to `FRONTEND_URL/done.html`.
- The status pill calls `GET API_BASE/api/status`. The backend allows this through CORS only for the address in
  `FRONTEND_URL`.
