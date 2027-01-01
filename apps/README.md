# LEO Video Creator Web App

The web app is independent of the published `leo-video-creator` package:

- FastAPI provides the web/API application and Uvicorn serves the ASGI app.
- `requirements-app.txt` owns the web app's runtime dependencies.
- The core Python package does not include FastAPI or Uvicorn, so installing
  `leo-video-creator` remains lightweight and does not change as a web deployment.

From the repository root:

```bash
python -m pip install -r requirements-app.txt
cd apps
uvicorn main:app --reload
```

Then open http://127.0.0.1:8000.
Demo sign-in: admin@leo.local / leo123.

## Files
- `web/js/api.js`: API client. Set `USE_MOCK:false` once the routes exist.
- `web/js/mock-backend.js`: demo data and workflow rules to port to Python.
- `web/js/views.js`, `app.js`: rendering and events.

## API contract (errors return `{"detail": "..."}`)
| Method and path | Body | Returns |
|---|---|---|
| POST /api/auth/login | email, password | token, user {name, email, role} |
| GET /api/state | | limit, goal, videos[] (State Schema v2, plus script.text and script.checks) |
| POST /api/videos | title, series | the new record |
| POST /api/videos/{id}/{action} | revision + fields | the record |
| PUT /api/settings | goal, limit | settings |
| POST /api/demo/reset | | {} (demo only) |

Actions: approve-idea, reject, draft, check (index, value), approve-script, produce,
record-post (channel, post_id), metrics (views, early_hold_pct, avg_watch_pct, shares),
script (text), variant (segment).

## Before real users
- Replace the hard-coded login with hashed passwords and expiring tokens.
- Check the token, the role and every workflow rule on the server.
- Replace the Tailwind CDN script with compiled CSS.
