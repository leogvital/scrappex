# X Video Scraper

*[Leia em português](README.pt-BR.md)*

Local web application to search and download videos from **X (Twitter)**, **XHamster**, **XVideos**, **xFree**, **Pornhub**, **XNXX**, **TNAFlix**, **RedTube**, **YouPorn**, **Tube8**, **Thumbzilla**, **Eporner**, **YouJizz**, **Nuvid**, **HellPorno**, **AnyPorn**, **AnySex** and **HClips**.

> See [ROADMAP.md](ROADMAP.md) for what's already done and what's planned next.

## Architecture Overview

```
scrapperx/
├── app.py               # Flask backend (REST API)
├── index.html            # React frontend (SPA, no build step)
├── setup.sh              # Linux/Mac — installs dependencies
├── start.sh              # Linux/Mac — starts the server (foreground, Gunicorn)
├── restart.sh             # Linux/Mac — restarts in background, with log
├── pwa/                   # manifest, service worker and icons (installable app + Android share target)
├── setup_windows.bat      # Windows — installs dependencies
├── start_windows.bat      # Windows — starts the server (foreground, Waitress)
├── restart_windows.bat    # Windows — restarts in background, with log
└── venv/                 # Python virtual environment
```

The backend serves both the API (`/api/*`) and the frontend (`/`) in the same process — no separate server.

---

## Stack

| Layer | Technology |
|---|---|
| Server | Flask 3 + Gunicorn (1 worker, `gthread`, 4 threads, 600 s timeout) — **Linux/Mac**. On **Windows**, Gunicorn doesn't run (it uses `fork()`, which doesn't exist there); Waitress is used instead, with `--threads 4` for the same reason |
| X and xFree scraping | Selenium + headless Chrome (WebDriver Manager) |
| XHamster/XVideos/Pornhub/XNXX scraping | `requests` (direct HTTP) |
| Video download | yt-dlp |
| Frontend | React 18 + standalone Babel (zero build step) |
| Cookie storage | Netscape-format file at `/tmp/x_cookies.txt` |
| Downloaded videos | `~/Downloads/X-Videos/` by default — configurable, see [Download Folder](#download-folder) |

**Why `gthread` + `--threads 4`**: Gunicorn's default `sync` worker processes **one request at a time** — while a slow search is in progress (Selenium scrolling on X/xFree, for example), no other request is even accepted, including `/api/download/start`. That's exactly what caused downloads to hang when clicked while more videos were auto-loading. `gthread` keeps a single process (preserving the in-memory global state — `_SS`, `_XF_SS`, `_SITE_SS`, `download_progress` — which isn't shareable across processes without an external store like Redis) but processes up to 4 requests in parallel within it, since most of the work here is I/O (waiting on Selenium, waiting on HTTP responses) and releases the GIL during those waits.

---

## Installation and Setup

Pick the section for your OS. Both use the same `app.py`/`index.html` — only the setup/start scripts differ.

### 🐧 Linux (Ubuntu/Debian) — step by step

**1. Prerequisites:**
```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip git

# Google Chrome (needed for Selenium-based scraping — X and xFree)
wget -q -O - https://dl.google.com/linux/linux_signing_key.pub | sudo gpg --dearmor -o /usr/share/keyrings/google-chrome.gpg
echo "deb [arch=amd64 signed-by=/usr/share/keyrings/google-chrome.gpg] http://dl.google.com/linux/chrome/deb/ stable main" | sudo tee /etc/apt/sources.list.d/google-chrome.list
sudo apt update
sudo apt install -y google-chrome-stable
```

**2. Get the project** (if you don't already have the `scrapperx/` folder):
```bash
git clone https://github.com/leogvital/scrappex.git scrapperx
cd scrapperx
```

**3. Install dependencies** (creates `venv/` and installs everything inside it — doesn't touch the system Python):
```bash
bash setup.sh
```

**4. Configure the app login** (see the [App Login](#app-login) section below):
```bash
cp .env.local.example .env.local
# edit .env.local and set SCRAPPERX_APP_USER / SCRAPPERX_APP_PASS
```

**5. Start:**
```bash
# Foreground (stays attached to the terminal, Ctrl+C to stop) — good for watching logs/debugging
bash start.sh

# OR background (keeps running after closing the terminal) — good for everyday use
bash restart.sh
# Logs: tail -f /tmp/scrapperx.log
```

**6. Open**: [http://localhost:5000](http://localhost:5000)

**Requirements:**
- Python 3.10+
- Google Chrome installed (for Selenium-based scraping of X and xFree)
- `python3-venv` (included in step 1 above)

**If running under systemd** (a unit like `/etc/systemd/system/scrapperx.service` with `ExecStart=.../start.sh` and `Restart=always`): don't run `restart.sh` by hand once that unit exists and is enabled. `restart.sh` only knows about whatever's bound to port 5000 at the moment it runs — it has no idea a systemd unit is also trying to manage that same process, so the two fight over the port (systemd's `Restart=always` respawning `start.sh` the instant `restart.sh` kills the old one, `restart.sh`'s own fresh gunicorn then failing to bind because the systemd-spawned one got there first, `curl`'s health check in `restart.sh` still passing against *that* one and reporting success even though nothing changed). Restart with `sudo systemctl restart scrapperx.service` instead — `restart.sh`/`start.sh` remain what that unit's `ExecStart` actually runs under the hood, so they're still the right thing to read to understand *how* the server starts, just not the right *command* to run directly once systemd owns the process.

---

### 🪟 Windows — step by step

**1. Install Python:**
- Download from [python.org/downloads](https://www.python.org/downloads/) (3.10 or newer)
- On the installer screen, check **"Add python.exe to PATH"** before clicking Install — this is easy to miss, and without it the `.bat` scripts won't find Python
- Confirm by opening **Command Prompt** (`cmd`) and running `python --version`

**2. Install Google Chrome:**
- Download and install from [google.com/chrome](https://www.google.com/chrome/) (needed for Selenium-based scraping of X and xFree — `webdriver-manager` downloads the matching `chromedriver` automatically, you just need Chrome itself installed)

**3. Get the project** (if you don't already have the `scrapperx/` folder):
- Via Git: `git clone https://github.com/leogvital/scrappex.git scrapperx`
- Or download the repository `.zip` and extract it to a folder

**4. Install dependencies** — open **Command Prompt** inside the `scrapperx` folder (click the Explorer address bar, type `cmd`, press Enter) and run:
```bat
setup_windows.bat
```
This creates `venv\` and installs everything inside it (doesn't touch the system Python).

**5. Configure the app login** (see the [App Login](#app-login) section below) — copy `.env.local.example` to `.env.local` and edit the `SCRAPPERX_APP_USER`/`SCRAPPERX_APP_PASS` values in a text editor.

**6. Start:**
```bat
REM Foreground (stays attached to the window, close it to stop) — good for watching logs/debugging
start_windows.bat

REM OR background (keeps running after closing this terminal) — good for everyday use
restart_windows.bat
REM Logs: %TEMP%\scrapperx.log
```

**7. Open**: [http://localhost:5000](http://localhost:5000)

**Requirements:**
- Python 3.10+ with "Add to PATH" checked during install
- Google Chrome installed
- Windows 10/11 (the `.bat` scripts use built-in `netstat`/`taskkill`/PowerShell, nothing extra to install)

**Differences from Linux**: on Windows the server runs via **Waitress** instead of **Gunicorn** (Gunicorn depends on `fork()`, which doesn't exist on Windows) — same idea, equivalent result. Automatic Chrome/Edge cookie extraction also works differently under the hood (Windows uses DPAPI for decryption; Linux uses a fixed key or the keyring via `secretstorage`), but that's already handled automatically by `yt-dlp` as a fallback — nothing extra to do.

> **Alternative**: if you'd rather run the exact same commands as Linux on Windows, install **WSL2** (`wsl --install` in an administrator PowerShell) with Ubuntu, then follow the 🐧 Linux section above from inside WSL.

**Note on `--no-control-socket`**: `start.sh`/`restart.sh` pass this flag to Gunicorn 26+ to disable the *control socket* (an admin feature used only by `gunicornc`, which this project doesn't use). Without it, Gunicorn tries to create `$XDG_RUNTIME_DIR/gunicorn.ctl` — if that variable leaked from a previous root session (common when switching users with `su user -c '...'` without the `-`, or `sudo -u user` without resetting the environment), it tries to write to `/run/user/0/` and fails with `PermissionError`. The HTTP server itself still comes up fine despite this error (only the control socket fails), but `--no-control-socket` eliminates the whole class of problem.

---

## App Login

The whole app sits behind its own login screen (independent from the X cookies below), with username and password configured via environment variable — **not** hardcoded in the source (the repository is public):

```bash
# 1. Copy the template
cp .env.local.example .env.local

# 2. Edit .env.local and set:
SCRAPPERX_APP_USER=admin
SCRAPPERX_APP_PASS=your-password-here
```

`.env.local` is in `.gitignore` — it stays only on your machine/server; `start.sh`/`restart.sh` (and the Windows `.bat` files) load these variables automatically before starting the server. Without `.env.local` (or without `SCRAPPERX_APP_PASS` set), login is blocked for everyone — the backend warns about this in the log on startup.

- Backend (`app.py`): `before_request` blocks any `/api/*` route (except `/api/auth/app-login`, `/api/auth/app-status` and `/api/health`) while `session["app_logged_in"]` isn't set.
- **Persistent session**: `app.secret_key` is generated once and saved to `.flask_secret_key` (permission `600`) — loaded from that file on every subsequent start, so restarting the server does **not** log anyone out. On login, `session.permanent = True` + `PERMANENT_SESSION_LIFETIME = 30 days` make the cookie survive closing the browser (without this it would be a session cookie, wiped on close). If `.flask_secret_key` gets recreated by a different system user (a different owner than the server process), loading it fails with `PermissionError` on boot — delete the file so the current process recreates it with the right owner.
- **X login also survives restarts**: on boot, if `x_cookies.txt` already exists, the backend runs `validate_cookies()` automatically and restores `session_state["logged_in"]` — without this, even with valid X cookies intact on disk, a restart would force the X auth screen again every time.
- Endpoints: `POST /api/auth/app-login`, `POST /api/auth/app-logout`, `GET /api/auth/app-status`.
- Frontend (`index.html`): `Root` gates rendering before `App` — shows `AppLoginScreen` if not authenticated, otherwise renders `App` with a floating "🔒 Sair" (Log out) button in the bottom-left corner.
- **Rate limited**: `/api/auth/app-login` allows `_LOGIN_RATE_LIMIT` (5) failed attempts per IP within `_LOGIN_RATE_WINDOW` (300s), then returns `429` — including for the *correct* password, until the window clears — with a "wait Xs" message the frontend already surfaces via the existing `err` state (no frontend changes needed; `fetch` doesn't throw on a 429, so `d.error` from the JSON body renders exactly like a wrong-password message). Tracked in-memory only (`_LOGIN_ATTEMPTS`, a plain dict — no Redis) since `--workers 1` means there's no cross-process state to synchronize anyway, and losing the counter on a restart is harmless here, not a security hole. A successful login clears that IP's failure history immediately. `_login_rate_limited()` prunes attempts older than the window as a side effect of every check, so both the per-IP list and the dict itself (once a key's list empties) stay naturally bounded — no separate cleanup job. Validated with 7 cases: the 5th attempt still succeeds and the 6th is blocked (off-by-one is deliberate — the window fills on attempts 1-5, so the check on attempt 6 is the first to see `len >= 5`), a blocked IP can't get through even with the right password, a different IP is unaffected, a correct login clears the history, a fresh 5 failures are required to re-trigger after a reset, and attempts outside the time window are pruned and stop counting.

---

## Authentication

Access to X requires valid session cookies. Three methods available:

### 1. Auto-detection (recommended for Linux)
Detects and imports cookies directly from Chrome, Firefox or Edge's SQLite database.
- Chrome on Linux doesn't encrypt cookies by default
- Automatic fallback via yt-dlp if direct reading fails

### 2. Via yt-dlp
Uses yt-dlp's native extractor, which handles the system keyring's encryption.
Supports: Chrome, Firefox, Edge, Opera, Brave.
> Close the browser before using this method.

### 3. Paste cookies manually
Paste the JSON exported by the [Cookie-Editor](https://chrome.google.com/webstore/detail/cookie-editor/hlkenndednhfkekhgcdicdfddnkalmdm) extension, or Netscape-format text.

After importing, cookies are validated via a `POST` to a `media/upload.json` INIT call (`total_bytes=1`) — the same endpoint tweet publishing actually uses.

> **Historical note**: until 2026-08, validation used `GET /i/api/1.1/account/verify_credentials.json`. That endpoint started always returning `404 {"message":"Sorry, that page does not exist","code":34}` — including for genuinely valid cookies (confirmed: the same cookies worked fine against the `media/upload.json` INIT call). In other words, it's no longer a reliable signal of an expired session — X discontinued the endpoint itself for this kind of auth. This caused a false logout: `session_state["logged_in"]` would get stuck at `False` (or worse, stuck at a previous `True` — `/api/auth/validate` only *flipped the flag on* on success, never *off* on failure) even with working cookies, and the user would see raw X API errors (`"Failed to authenticate. API Error: 401 OAuth access token has expired."`) instead of the re-auth screen. Swapping the validation endpoint fixed both issues.

---

## Search Features

### X (Twitter) — via Selenium
| Mode | Description |
|---|---|
| For You | Main feed (`/home`) — starts automatically when the tab is clicked |
| Following | "Following" feed (clicks the tab via Selenium) — starts automatically |
| Keyword | Search with `filter:videos` |
| Hashtag | Search for `#tag filter:videos` |
| User | Profile's `/media` tab |

Keyword and hashtag searches use the Top tab (`f=top`) with `filter:videos`. The Videos tab (`f=video`) renders a grid without the `<article>` elements Selenium uses to read posts.

Selenium keeps **one persistent Chrome session** across pagination — the driver isn't restarted on every "Load more", avoiding re-scrolling and duplicates. The session expires after 600 s of inactivity or 60 scrolls.

**Infinite auto-scroll:** upon reaching 700 px from the bottom of the page, new results load automatically (no button click), mimicking X's native navigation.

**Clickable username/hashtags on each card**: `_parse_tweet_object` now also pulls `hashtags` from the tweet's own `entities.hashtags` (a structured list X already attaches to the tweet, not a regex over the text — avoids false positives from a `#` inside a URL/mention) alongside the existing `uploader_id`/`duration`/etc. fields. `VideoCard` uses `hashtags !== undefined` (present, possibly empty) as the signal "this is an X result" — platform isn't otherwise threaded down to that component, and that check works the same whether the card came from a single-platform X search or a "buscar em tudo" aggregate result. When it's an X card, `@uploader_id` becomes a link to `x.com/<user>/media` and each `#hashtag` becomes a link to `x.com/hashtag/<tag>?...&f=video`, each opening in a new tab (`target="_blank"`, with `e.stopPropagation()` so clicking one doesn't also trigger the card's own play-preview handler). Other platforms' cards are unaffected — no `hashtags` field, so the username stays plain, non-clickable text exactly as before.

**Thumbnail extraction hardened against X's DOM, in two rounds**. A user-submitted screenshot showed several blank `For You` cards (no thumbnail image at all, not a broken-image icon) — round 1 found `_extract_video_thumbnail`'s most reliable tier (reading `<video poster>`) only looked inside `[data-testid="videoPlayer"]`/`[data-testid="videoComponent"]`, missing `[data-testid="animatedMediaPlayer"]` (the container X uses for GIFs, which are real `<video poster>` elements underneath too) — fixed, but didn't fully resolve the report. Round 2 made the extraction considerably more defensive instead of enumerating more specific container names one at a time:
- **Tier 0** is now a plain `video` selector scanning the whole article for *any* `<video poster>`, independent of whichever specific `data-testid` X currently wraps it in — the exact kind of container-name assumption that broke once already (X's own frontend changes its DOM fairly often, and this class of bug is easy to reintroduce by only patching the one container name a particular report happens to surface).
- Every img-based tier now resolves through `_img_url()`, which checks `data-src`/`data-image-url`/the first `srcset` candidate before falling back to `src` — a tweet's preview image can be genuinely lazy-loaded, with `src` sitting on a blank placeholder (a `data:` URI, confirmed via a local fixture) until an attribute swap happens, so reading `src` directly on those misses the real URL entirely.

Verified mechanically against local HTML fixtures (no live X session was available in the environment doing this work, so this couldn't be confirmed against the real site directly): tier 0 correctly finds a `<video poster>` under a container name it has no specific knowledge of, and `_img_url()` correctly prefers `data-src` over a blank-placeholder `src`.

**Round 3 — the real root cause turned out to be unrelated to extraction.** The user reported the blank cards persisted unchanged after rounds 1 and 2 deployed. A temporary on-screen debug overlay (`DEBUG thumb=... err=...`, since removed) confirmed `video.thumbnail` was never actually empty — every blank card had a valid `pbs.twimg.com` URL, but the `<img>` fired `onError` anyway. A direct server-side fetch of one of the exact failing URLs, no auth or `Referer` header, returned `200` with `Access-Control-Allow-Origin: *` — so unlike RedTube's `pix-cdn77` case, the CDN itself isn't hotlink-blocking these. That points at something on the *client's own connection* blocking `twimg.com` (carrier/DNS/ad-blocker content filtering — common for domains known to host NSFW media) rather than anything wrong in the scraping. Fix: the same proxy pattern already used for RedTube. `_tw_thumb_url()` routes every X thumbnail (both the Selenium `_ss_parse` path and the API-based `_parse_tweet_object` path) through `GET /api/thumb-proxy?url=...`, whose SSRF allowlist now accepts `twimg.com`/`*.twimg.com` alongside the existing `*.rdtcdn.com` suffix check — the client's browser never talks to `twimg.com` directly, sidestepping whichever layer was actually blocking it.

**Duration badge missing for X videos — same narrowing mistake as the thumbnail bug, round 1.** `_extract_video_duration` only scanned `<span>` elements inside the three `videoPlayer`/`videoComponent`/`animatedMediaPlayer` containers for the small "M:SS" badge X overlays on a thumbnail — the exact container-name-specific assumption that broke thumbnail extraction before it was widened to "any `<video poster>` in the article." Widened the same way here: scans every `<span>` in the whole tweet article instead. Safe to do broadly because `_DURATION_TEXT_RE` is anchored against the *entire* span text (`^(\d{1,2}):(\d{2})(?::(\d{2}))?$`), so it can't false-positive on view/like/retweet counts or dates — none of those ever render as a bare "M:SS" string. Verified against a local fixture with exactly those decoys present plus a duration span placed outside all three testids.

**X stopped shipping `data-testid` attributes — every X flow came back "no videos found".** Home, Following, keyword, hashtag and user searches all started failing at once with "Nenhum resultado encontrado para esta busca." even though the account was logged in and the timeline rendered fine in the headless browser. A temporary on-screen debug readout (since removed) showed the session was valid (`auth_token`/`ct0` present, title "(1) Home / X", a screenshot of the real timeline) but the page had **zero `data-testid` attributes at all**: 10 plain `<article>` elements (`class="flex flex-col gap-1" role="none"`) and 8 `<video>` tags. The scraper waited 30 s for `article[data-testid="tweet"]` — which never matches now — then gave up. The same selector was also used to enumerate tweets in `_ss_parse`. Fix: a single `_TWEET_SEL = "article"` constant replaces every `article[data-testid="tweet"]` (still matches the old markup too), and tweet text falls back from `[data-testid="tweetText"]` to the first `div[lang]`. Everything else the parser needs never depended on a testid: the tweet link (`a[href*="/status/"]` wrapping a `<time>`), the video check (plain `<video>`) and the thumbnail (`video[poster]`, tier 0). This is the third time a hard-coded `data-testid` has broken X scraping, so new X selectors should prefer structural/semantic hooks (`article`, `time`, `video`, `[lang]`, `href` patterns) over testids. Confirmed live by the user after deploy; it could not be reproduced locally because no X session is available in the dev environment.

### XHamster and XVideos — via HTTP
Direct HTML page scraping, no headless browser. Two tabs — Home and Search — plus an orientation category (❤️ Straight / 🏳️‍🌈 Gay / 🏳️‍⚧️ Trans), using the same simple URL-prefix scheme on both sites:

| Category | Prefix (XHamster and XVideos) |
|---|---|
| ❤️ Straight | *(none)* |
| 🏳️‍🌈 Gay | `/gay` |
| 🏳️‍⚧️ Trans | `/shemale` |

- **XHamster**: both Home (`{prefix}?page=N`) and Search (`{prefix}/search/{query}?page=N`) use the same embedded JSON blob (`window.initials`) — Search keeps items in `searchResult.videoThumbProps`, Home in `layoutPage.videoListProps.videoThumbProps`. `_scrape_xhamster` tries both paths.
- **XVideos**: Search (`{prefix}/?k=...&p=N`) paginates normally, but **Home doesn't paginate** — `{prefix}/` always returns the same featured set regardless of `page`/`p` (confirmed by testing directly over HTTP, outside the app). Because of this, XVideos Home always reports `has_more=false` — no "load more" — and the UI shows a notice about it.
- Sorting (Search only): relevance, newest, views, top rated, longest
- Duration filter (client-side): short (<10 min), medium (10–30 min), long (>30 min)

### XHamster — Subscriptions and creator pages

A third tab, **👤 Inscrições**, sits next to Home/Busca on the XHamster platform. It does two things: **open any creator or channel** by pasting its URL or name (`https://br.xhamster.com/creators/alice-lima`, `channels/brazzers`, or just `alice-lima`), and **list the creators/channels the logged-in XHamster account is subscribed to**, one click away from that creator's own video list. A creator's list uses the normal results grid, selection, download buttons, "carregar mais" and search history ("xHamster · Criador: alice-lima"); a "← Inscrições" bar goes back.

**How a creator page is scraped**: it rides on the existing search plumbing instead of a parallel code path — `/api/search` with `platform=xhamster`, `type="creator"` rewrites the query to `creator:<slug>`, which `_scrape_xhamster` hands to `_scrape_xhamster_creator()`; because the sentinel lives in the query string, `/api/search/more`, dedup, the empty-streak guard and history all work unchanged. URL scheme (same for creators and channels): `/<creators|channels>/<slug>[/newest][/<page>]`. The video list isn't under the same key everywhere — creators keep the paged list in `window.initials.trendingVideoSectionComponent.videoListProps.videoThumbProps`, channels in `layoutPage.videoListProps` (like the home feed); the page's other lists (moments, a 4-item "newest" teaser, popular) are extras and ignored. **Newest-first is the default on purpose**: the site's default "rated" ordering exposes only ~11 pages of a creator that has ~19 pages newest-first (confirmed live on alice-lima), and page 1 of the default ordering holds 42 items instead of 46 because the newest teaser is split out. Past the last page the site answers `404` with a "popular videos" body — treated as end-of-results (not as results, which would loop), while a 404 on page 1 means the creator doesn't exist.

**Subscriptions need the account's cookies**: the list lives at `/my/subscriptions`, which is per-account. The tab shows a paste box (Cookie-Editor JSON, Netscape `cookies.txt`, or a raw `Cookie:` header; only `xhamster.com` cookies are kept); `POST /api/xhamster/cookies` verifies them against the page's own `isUserAuthorized` flag *before* saving, then stores them in `.xh_cookies.json` next to `app.py` (mode `660`, git-ignored; not `/tmp` — unlike the X cookies it should survive a reboot) and sends them only to `xhamster.com`. "Remover sessão" deletes the file. Wrong/expired cookies show "Sessão do XHamster inválida ou expirada".

**Honest caveat — the subscriptions parser is unverified against a real logged-in page.** It was written without an XHamster account to inspect: logged out, `/my/subscriptions` only exposes a `subscriptionsPageComponent` shell plus a "suggested channels" section whose entries have the shape `{channelName, channelURL, siteLogoURL, subscriptionModel: {subscribed: false}}`. `_xh_extract_entities()` therefore walks the whole payload for any dict with a `/creators/<slug>` or `/channels/<slug>` URL plus a name and keeps those flagged `subscribed: true`, falling back to everything inside `subscriptionsPageComponent` (entries there are subscribed by definition), and also follows the page's own sub-tab links. If it still finds nothing on an authorized page, the UI shows the page's top-level keys under the error so the real shape can be read off a screenshot and the parser fixed (the AGENTS.md "visible debug" approach). The creator pages themselves (everything except the subscription list) were verified live.

Validated with Flask's test client against the live site (creator page 1/2 → 46 videos each, zero overlap; page 99 → empty without error; unknown creator → "não encontrado"; channel pages parse; `/api/search` + `/api/search/more` paginate a creator; cookie parsing for all three formats; fake cookies rejected and *not* saved; extractor unit-tested on synthetic logged-in-shaped data) and Playwright against a scratch copy (tab and paste box render, query/category/sort controls hidden in this mode, a mocked subscription list renders cards, clicking one loads its 46 videos with the "← Inscrições" bar, going back clears the grid, "Abrir" by URL works, no JS errors). Not testable here: the real subscription list, since no XHamster account was available.

### XHamster — Video page

Clicking an XHamster result's **title** (Home, Busca, creator lists and the XHamster part of "🌐 Tudo" — the title turns into a link; nothing changes on other platforms) opens that video's own page as a full-screen view: the video **centered and paused**, its title/duration/views, a manual **Baixar** button (the usual `FormatModal` quality picker), and under it **Vídeos indicados** — the site's related videos in **two columns**, each with the select checkbox, the manual download button, and a clickable title that goes one level deeper. Related cards deliberately have **no in-card player or play button** (`VideoCard`'s `noPlay`) — playback only happens on the video page. Selecting several related videos shows the usual bulk-download bar inside the page.

**Navigation is a stack**: every opened page is pushed on `xhStack` *and* as a browser-history entry (`history.pushState`), so the **← Voltar** button, the browser's back button and the Android back gesture all do the same thing — pop one level, down to the results grid, which stays mounted underneath with its scroll position. Going back to a page already seen is instant (per-page cache of its details/related/player URL, dropped when the view closes). Without the history entry, the Android back gesture would have left the installed app instead of going back a page.

**Backend**: `POST /api/xhamster/video` accepts only `xhamster.com`/`*.xhamster.com` URLs whose path starts with `/videos/` (plus the usual public-address SSRF check — a lookalike such as `evilxhamster.com` is rejected), parses the page's `window.initials` — `videoModel` for the video itself, `relatedVideosComponent.videoTabInitialData.videoListProps.videoThumbProps` for the related list — and flags already-downloaded ones. The player URL isn't part of that response: the page asks the existing `/api/preview` (yt-dlp) in parallel, so the page shows right away with the poster and a spinner while the player resolves; if the player can't be resolved the manual download is still offered. The `<video>` has `controls preload="metadata"` and **no autoplay**.

**More related videos — the site's own paging API, reproduced.** The page embeds only 11 related items and loads the rest while you scroll, through `GET /api/front/video/related?videoId=<id>&page=<n>&params=<json>` (found by scrolling a real video page in headless Chrome and capturing the request). Observed live: it needs **no cookies, Referer or CSRF header** — only `videoId`, `page` and a `params` JSON built from the page's own `relatedVideosComponent.pagingRequestData` (+ `tabType:"video"`, `isDesktop:true`); page 1 is just the embedded batch re-ranked (9 of 11 overlap), pages 2…`maxPages` (8 on the test video) return ~26–30 *new* items each (~190–200 distinct in total), and anything past `maxPages` is empty. `/api/xhamster/video` therefore also returns a `related_paging` object (`video_id`, `params`, `max_pages`, `next_page`) and `POST /api/xhamster/related` takes it back plus a `page` — **stateless on the server** (nothing to keep or evict per video), validated (integer `video_id`, `page` 2–50, `params` a dict under 4 KB) and only ever talking to `xhamster.com`. The video page loads the next batch **by infinite scroll** (an `IntersectionObserver` on a sentinel inside the page's own scroll container) with a visible "Carregar mais" fallback, a **1.2s minimum gap** between loads (an observer re-attached right after a load would otherwise chain pages back to back — the same trap as the RedTube loop in the roadmap), dedup by id against what's already listed, and a stop after two batches in a row add nothing new. The loaded list and paging cursor are kept in the per-page cache, so "← Voltar" restores it without refetching; navigating away mid-load discards the stale response. The header shows the running count, and the end of the list is marked "— fim dos vídeos indicados —".

Validated with Flask's test client against the live site (video + 11 related parsed; non-XHamster, loopback, creator-page and lookalike-domain URLs all rejected with 400) and Playwright against a scratch copy using the real site: titles are links on the grid, the page opens with the player present and **paused** (no `autoplay`), related cards render in a 2-column grid with no play button, selecting one shows the bulk bar, clicking a related title goes to "Página 2", **Baixar** opens the quality picker above the page, "← Voltar" returns to page 1, the browser back button closes the view with the results grid still there, no JS errors.

Leaving an XHamster tab or creator view discards pending search and pagination responses for that view. The browser’s Back and Forward buttons restore the video page stack for the selected history entry. The sticky Back bar stays above the related-video selection boxes while scrolling. Imported cookies replace the stored session only after XHamster confirms authorization, including for accounts with no subscriptions. If session removal fails, the subscriptions panel stays open and displays the error.

### XVideos, Pornhub and XNXX — Video page

Click a result title in Home, Search, or “🌐 Tudo” to open the same video page used by XHamster. The player opens paused, and the related grid supports individual and bulk downloads. Opening another title adds a level to the browser history. Back and Forward restore the corresponding page, and the fixed Back bar stays above the card selection boxes.

XVideos and XNXX embed their recommendations in `video_related`. The Pornhub page embeds them in `relatedVideosListing`. The server reads each list from the public video page, and the browser displays it in batches of 24 as you scroll or use “Carregar mais”. XVideos Home and Search can include extra path segments in their video links. The related-video lookup follows their redirects within the XVideos video pages.

### Tags and creator profiles

On XHamster, XVideos and XNXX, the video page shows available tags and the creator or channel that published the video. A tag runs a normal search on the same platform. Clicking the name opens the profile’s own videos in the results grid, with the usual pagination and download controls.

XHamster reads the tags and uploader from `window.initials` and uses the existing creator and channel lists or the user’s public videos. XVideos and XNXX read the tags and uploader from the video page and fetch the profile grid from the platform’s paginated video list.

### Video pages across platforms

Click a title in any platform tab to open the individual video page. When the source publishes tags and a public creator link, they open a same-platform search and the creator’s videos, respectively. Related cards show their duration when the source supplies it. A dash indicates missing duration data.

X uses the hashtags and account from the post. Its similar videos come from the current results, matched by uploader or shared title words. Other tabs prefer the source’s related list and can use matches from the current results when the list is unavailable. A source may restrict access to its public profiles or video metadata.

XHamster also resolves uploader links in the form `/users/profiles/<name>` to the public video list at `/users/<name>/videos`.

### xFree — Selenium (home and search)
Scrapes xfree.com (Vue.js/Nuxt SSR) via headless Chrome, for both Home and Search.

- **Why Selenium for everything**: neither xfree.com's Home nor its Search paginate reliably over plain HTTP — content loads via client-side infinite scroll, calling an internal JSON endpoint (`/api/2/search?...&offset=N`) protected by Cloudflare that blocks direct HTTP requests (404). The Gay/Trans categories (`/gay`, `/trans`) are additionally blocked by a bot-specific Cloudflare challenge that only a real browser can pass. So everything — Home and Search, across all 4 categories — opens a headless Chrome session (`_XF_SS`, analogous to X's `_SS`) and simulates scrolling (`_xf_scroll_down`) until it accumulates `page_size` new items, with ID-based dedup (`seen_ids`).
- **Category (Straight / Gay / Trans / All)**: the category is Vuex state on the site (not a query param), set by actually navigating to its dedicated route — `/`, `/gay`, `/trans`, `/all`. So the session always starts with `driver.get()` on the chosen category's route; for search, the query is typed into the page's own search box (`input[name=q]`) and submitted with Enter, preserving the already-loaded category state (navigating straight to a `/search?q=...` URL resets that state back to "Straight").
- Video links carry a category-specific suffix — `/video?id=` (straight/all), `/video-gay?id=`, `/video-trans?id=` — preserved by the parser (`_parse_xfree_blocks`) to keep the playback URL correct.
- No server-side sort support (sorting is client-side in Vue.js)
- **No duration shown** (unlike every other platform): confirmed xfree.com doesn't display video length anywhere on its listing pages, neither in the server-rendered HTML nor after Vue hydrates — checked both. The real per-video duration does exist, but only inside the page's embedded Nuxt/Vue state blob, keyed by an internal UUID that has no traceable link back to the public numeric video ID shown in the card — correlating the two would mean reverse-engineering that minified state format with no stable key to rely on, fragile against any frontend rebuild on their end. Decided against it (user confirmed) rather than risk a parser that silently mismatches durations to the wrong videos.

### Pornhub (pt.pornhub.com) — via HTTP
Direct HTML page scraping, no headless browser (`_scrape_pornhub`). Two tabs — Home and Search — plus an orientation category:

| Category | Site vertical (Home) | Keyword search |
|---|---|---|
| ❤️ Straight | `/` | `/video/search?search=...` |
| 🏳️‍🌈 Gay | `/gayporn` | `/gay/video/search?search=...` |
| 🏳️‍🌈 Sapphic | `/lesbian` | `/lesbian/video/search?search=...` |
| 🏳️‍⚧️ Trans | `/transgender` | **no dedicated endpoint** |

- **Home** doesn't require a query — it loads the featured videos for the selected category's vertical (the same URL used as Trans's search fallback).
- Gay and Sapphic are the site's own "verticals" (same domain, SSR HTML already filtered by orientation) with a dedicated search endpoint — they work over plain HTTP, no blocking.
- Trans has no keyword-search endpoint on the site — the category browses `/transgender`'s featured feed for both Home and Search, and **ignores the typed text** in Search, warning the user in the UI (an info message when "Trans" is selected).
- Pagination via `?page=N`, the same for every category and for Home/Search.
- **Cross-page dedup**: Pornhub's category pagination repeats a few promoted items across consecutive pages (confirmed directly over HTTP, outside the app). Because of this, `_SITE_SS` (also used by XHamster/XVideos) gained a `seen_ids` set that filters out already-seen IDs before returning each page.
- **Thumbnail**: Home/trending cards use a different attribute (`data-mediumthumb`) than search cards (`data-image`) — `_scrape_pornhub` tries both before falling back to the `<img>`'s plain `src`, otherwise several previews would show up blank on Home.
- **Duration showing as 0 for some cards**: the premium/suggested cards mixed into search results use `<var class="bgShadeEffect duration tooltipTrig">` instead of the plain search cards' `<var class="duration">` — the regex required an exact class match, so those specific cards silently got `duration=0` (hiding the duration badge entirely, since it's conditional on `duration > 0`). Fixed by matching `\bduration\b` anywhere inside the class value instead of an exact match, so both templates resolve correctly.

### XNXX (www.xnxx.com) — via HTTP
Direct HTML page scraping, no headless browser (`_scrape_xnxx`). Two tabs — Home and Search — plus a category, all funneled through the same `/search/...` path (unlike Pornhub's per-orientation subdomains/paths):

| Category | Browse (Home) | Keyword search |
|---|---|---|
| ❤️ Straight | `/search/straight` | `/search/<query>` |
| 🏳️‍🌈 Gay | `/search/gay` | `/search/gay/<query>` |
| 🏳️‍🌈 Sapphic | `/search/lesbian` | **no dedicated endpoint** |
| 🏳️‍⚧️ Trans | `/search/shemale` | `/search/shemale/<query>` |

- **Category as a path segment, not a subdomain**: Gay and Trans are recognized "orientation filter" segments the search endpoint understands — prepending `gay` or `shemale` before the query narrows results to that orientation. "Sapphic" maps to the `lesbian` *tag* instead, which the site only recognizes as a lone segment — combining it with a second query segment gets silently dropped (the site falls back to a plain, unfiltered search on the query alone), confirmed by testing directly against the site outside the app.
- **Sapphic ignores the typed query** for the same reason Pornhub's Trans does: no combinable keyword-search endpoint exists, so Search browses the `lesbian` tag's feed and warns the user in the UI instead of silently losing the category filter.
- Pagination is 1-based via an extra trailing segment (`/search/<query>/2`, `/search/gay/2`, etc.), the same for every category and for Home/Search.
- **Card selector matters**: the page mixes real video cards (`class="thumb-block  with-uploader"`) with decorative/suggestion placeholder blocks (`class="thumb-block thumb-cat"`, no video data) — `_scrape_xnxx` matches on the more specific `with-uploader` class specifically to skip those; matching the bare `thumb-block` class would parse zero real results on Home/category pages, where placeholders can outnumber (or on some pages, entirely replace) actual cards.
- **Views use pt-BR number formatting** (comma as decimal separator, e.g. `12,7M`) unlike Pornhub's English formatting (`1.1M`) — `_parse_xnxx_views` handles this separately from `_parse_pornhub_views`.
- **Sort and duration are further combinable segments** — confirmed against the live site: `/search/gay/hits/10min+/<query>` chains orientation + sort + duration + query together in one request, in that order, for both Home and Search. `sort` maps to `hits` (most viewed) / `month` / `year` / `random`; `duration` maps to `0-10min` / `10-20min` / `20min+`. Sapphic is the one exception — being a lone tag (see above), it drops *any* second segment, sort/duration included, not just a query, so both selects are disabled in the UI when it's chosen.
- **Not double-filtered**: since XNXX already filters duration server-side with its own bands (`medium` = 10-20min here, vs. xHamster/XVideos' shared client-side filter using 10-30min for the same label), `search_site_page` skips its generic post-fetch duration filter entirely for `xnxx`/`tnaflix` — running both would silently drop results the site had already correctly returned (e.g. a 29-minute video correctly placed in XNXX's "Longo" bucket would get cut by the generic filter's `>30min` threshold for "long").
- **Fixed: duplicate "Ordenar por"/"Duração" selects on screen for XNXX and TNAFlix**. A separate, generic block (`siteSort`/`siteDuration`, meant for "xHamster and XVideos only" per its own comment) was gated by `platform!=="x"&&platform!=="xfree"` — broad enough to also render for Pornhub, XNXX, and TNAFlix, none of which that comment meant to include. For XNXX/TNAFlix specifically, this meant their dedicated sort/duration selects (above) rendered *alongside* this second, redundant pair — two visually identical-looking "Ordenar por"/"Duração" selects stacked on the page. Tightened the condition to `platform==="xhamster"||platform==="xvideos"`, matching the comment's actual intent.

### TNAFlix (www.tnaflix.com) — via HTTP
Direct HTML page scraping, no headless browser (`_scrape_tnaflix`). Two tabs — Home and Search — plus a category:

| Category | Browse (Home) | Keyword search |
|---|---|---|
| ❤️ Straight | homepage (`/`) | `/search?what=<query>` |
| 🏳️‍🌈 Gay | `/gay-porn` | **no dedicated endpoint** |
| 🏳️‍🌈 Sapphic | `/lesbian-porn` | **no dedicated endpoint** |
| 🏳️‍⚧️ Trans | `/shemale-porn` | **no dedicated endpoint** |

- **No category+keyword combination at all**, unlike XNXX (where 2 of 3 non-default categories combine with a query) or Pornhub (where only Trans lacks it) — confirmed against the live site: `/<tag>/search?what=...` 404s, and the search box rendered on every category page still posts to the same site-wide `/search`. So here, **any** non-straight category always browses its tag page and ignores whatever was typed, not just one edge case.
- **Home/category pages don't paginate at all** — confirmed directly against the site: the homepage and every `/<tag>-porn` page return byte-for-byte the same 60 cards on `?page=2` as `?page=1`. Only straight keyword search (`/search?what=...`) actually paginates with new results per page. `search_task_start`'s route forces `has_more=False` whenever `not q or category != "straight"`, mirroring the same fix already in place for XVideos' non-paginating category landing page.
- **Card selector**: each result is a `<div data-vid="...">` wrapper — split directly on that attribute rather than a generic content class, since the id is already sitting right there in the marker being matched on.
- **Views use English dot-decimal formatting** (e.g. `33.2K`) — same as Pornhub, so `_scrape_tnaflix` reuses `_parse_pornhub_views` instead of a third near-identical parser.
- **Sort and duration exist, but only apply to Home/category browsing** — confirmed against the live site: the search results page renders the exact same "Duration"/"Uploaded" dropdowns as a category page, but `?d=`/`?u=` have zero effect there (identical result IDs with or without them on the same `what=` query); only a Home/category request actually honors `?d=` (its sort is a path segment instead — `featured`/`new`/`toprated` on the homepage vs. `featured`/`most-recent`/`top-rated` on a `/<tag>-porn` page, two different slug sets for the same three options). So the frontend only shows the sort/duration selects while the Home tab is active, and `search()` doesn't send them at all for a keyword search.

### RedTube (www.redtube.com) — via HTTP
Direct HTML page scraping, no headless browser (`_scrape_redtube`). Two tabs — Home and Search — plus a category:

| Category | Browse (Home) | Keyword search |
|---|---|---|
| ❤️ Straight | homepage (`/`) | `/?search=<query>` |
| 🏳️‍🌈 Gay | `/gay` | `/gay?search=<query>` |
| 🏳️‍🌈 Sapphic | `/redtube/lesbian` | **no dedicated endpoint** |
| 🏳️‍⚧️ Trans | `/redtube/transgender` | **no dedicated endpoint** |

- **Straight and Gay genuinely combine with a query** — confirmed against the live site: 0-1 shared video IDs between two different search terms under the same category, for both. Sapphic and Trans are tag-only pages — a typed query is silently dropped (100% identical results regardless of the term), same limitation as Pornhub's Trans/XNXX's Sapphic.
- **Sort (`relevance`/`new`/`top`/`mostviewed`/`longest`) and the `min_duration`/`max_duration` range filter (in minutes) only reliably combine with Straight** — confirmed against the live site that most sort values silently fall back to plain `/gay` when combined with Gay (only `/top/gay` survives as a distinct URL) and that `min_duration`/`max_duration` barely narrows Gay results at all (55 of 65 ids still shared with the unfiltered page). Rather than offer selects that quietly no-op or barely do anything for Gay/Sapphic/Trans, both are shown in the UI only while the category is Straight.
- **Card selector**: the `<li>` wrapper's own `id` prefix differs by page template (`tags_videos_<id>` on search results, `browse_<id>` on Home/category listings, confirmed against both live) — splitting on either alone misses the other template entirely. `class="js-pop thumbnail-card` is identical across both and appears exactly once per real card, so `_scrape_redtube` splits on that instead; `data-video-id` itself isn't a safe split marker since it appears twice per card (once on the `<li>`, once on the nested `<a>`).
- **Views use English dot-decimal formatting** (e.g. `123K`) — same as Pornhub/TNAFlix, so `_scrape_redtube` reuses `_parse_pornhub_views`.
- **Some thumbnails need a server-side proxy**: certain videos only have a dynamic, generated-from-a-video-frame thumbnail served from `pix-cdn77.rdtcdn.com`, instead of the older static `ei-ph.rdtcdn.com` jpg. Confirmed against the site: the exact same `pix-cdn77` URL returns `200` with a `Referer: https://www.redtube.com/` header and `403` without one — a browser's own `<img>` request, loading the thumbnail directly from our page, never sends that header, so those specific videos showed up with a broken preview image. `GET /api/thumb-proxy?url=<thumb_url>` fetches the image server-side with the right header and streams it back; `_rt_thumb_url()` only routes `pix-cdn77` URLs through it (also unescaping the `&amp;` HTML entity `data-o_thumb` carries around its `validto` param, which breaks the query string if passed through raw) — `ei-ph.rdtcdn.com` thumbnails already load fine with no header and are left as plain URLs, skipping the extra hop. The proxy itself allowlists by hostname *suffix* (`.rdtcdn.com`), not substring, to avoid being usable as an open SSRF relay for an arbitrary URL.

### YouPorn, Tube8 and Thumbzilla — via HTTP
All three are the same Aylo-network property, sharing one identical card template (`<article class="video-box" data-video-id="...">`) — scraped through a single shared parser, `_scrape_youporn_family()`, with a small per-site config (domain, search param name, search path). Two tabs — Home and Search — plus a category:

- **Tube8 and Thumbzilla are hidden from the platform tabs and from "buscar em tudo"** (as of this writing) — their search/browse works exactly like YouPorn's, but yt-dlp can't actually download from either right now: Tube8's dedicated extractor doesn't recognize the site's current slug-less video URLs, and even after working around that URL-pattern mismatch (a synthetic slug segment, e.g. `/porn-video/video/<id>/`, still resolves to the real page and matches `Tube8IE`'s regex) the extractor itself reports "No video formats found" — broken against the current site, not just a URL-matching issue. Thumbzilla has no yt-dlp extractor at all (`Unsupported URL`). Neither is a bug in this app's scraping — confirmed by reproducing both failures directly against yt-dlp, independent of our code. The backend scraping/dispatch for both is untouched and still fully functional (`_scrape_tube8`/`_scrape_thumbzilla`, `_SITE_SS`, `search_site_page`) — only the two UI entry points were removed, so re-enabling them later (once yt-dlp's extractors catch up) is just restoring their tab entries in `index.html`.
- **YouPorn's quality picker used to offer formats that silently 404/410'd — and so could "Melhor qualidade (auto)" itself**: its dedicated extractor reports direct-MP4 formats (e.g. `1080p-4000k`, `protocol: https`, `vcodec`/`acodec` both unset) alongside HLS ones — the direct URLs confirmed `410 Gone` regardless of quality (a yt-dlp extractor bug). The first fix only filtered `get_video_formats()`'s output (the picker modal); a user then reported a 14-video bulk download from YouPorn failing 100% — bulk download and the plain `/api/download/start` default both go through `format_id="best"`, and yt-dlp's own "best" ranking doesn't reliably avoid the broken formats (it happened to prefer HLS for the one video used to build the first fix, which wasn't representative). The detection logic (`_is_broken_youporn_direct`) is now a single shared helper applied in all three places that pick or list a format for a video: the quality picker, the in-browser "assistir" preview (`preview_video()` had the exact same blind spot — sorts by height/bitrate with no liveness check), and the actual download itself, where `_pick_safe_youporn_format()` resolves a literal `"best"` to a specific working `format_id` via a light extraction *before* the real download, rather than trusting yt-dlp's selector to land somewhere safe.

| Category | Browse (Home) | Keyword search |
|---|---|---|
| ❤️ Straight | homepage (`/`) | YouPorn/Thumbzilla: `/search/?query=<q>`, Tube8: `/searches.html?q=<q>` |
| 🏳️‍🌈 Gay | `/gay/` | same path prefixed with `/gay` |

- **Sapphic/Trans aren't offered**: unlike RedTube/XNXX/TNAFlix, these two categories weren't verified against the live sites for this family (time constraints when the integration was built) — rather than claim support that might silently no-op, only Straight/Gay are in the UI.
- **Three small differences between the three sites, despite the identical card markup**: the search box's `name` attribute is `query` on YouPorn/Thumbzilla but `q` on Tube8 (confirmed by reading each site's own search form); the search path is `/search/` on YouPorn/Thumbzilla but `/searches.html` on Tube8; and the watch-page URL segment is `/watch/<id>/` on YouPorn/Thumbzilla but `/porn-video/<id>/` on Tube8. `_YPF_SITES` holds the first two per site; the URL-segment difference is handled by one regex matching either form.
- **The search backend intermittently serves a stale "Down for Maintenance" node** instead of real results — confirmed not tied to any specific query, page, or site in the family (a fresh identical request moments later succeeds); it's a normal-looking `200`, so `_scrape_youporn_family` detects it by content (`<title>YouPorn - Down for Maintenance`). Originally just reported as an error, but `/api/search/more`'s external-sites branch has no way to tell "a page genuinely came back empty" from "the scrape itself failed" — both show up as `raw_count == 0` — so a single unlucky hit got treated as "this session has no more results" and silently, permanently marked it finished, with the error never reaching the frontend (a user report: "carregar mais" spins and returns to the same state a few times, then jumps straight to "fim dos resultados" despite the site having many more pages for that search). Rather than teach that caller about this one site's quirk, the flakiness is hidden at the source: `_scrape_youporn_family` retries up to 3 times (1.5s apart) on detecting the maintenance page, only reporting the error once all three hit it.
- **Dynamic thumbnails need the same server-side proxy as RedTube**: some videos only have a dynamic, generated-from-a-video-frame thumbnail served from `pix-cdn77.<brand>cdn.com` (`ypncdn.com` for YouPorn/Thumbzilla, `t8cdn.com` for Tube8) instead of a static one — confirmed `200` with a `Referer` from anywhere in the Aylo family (any of the three sites' own domain works for any of the three) and `403` without one. `_ypf_thumb_url()` routes those through `/api/thumb-proxy`, whose allowlist now also accepts that specific `pix-cdn77.` subdomain on those two CDN domains (not a bare suffix match, so a crafted `pix-cdn77.evil.com` can't slip through). The raw HTML attribute also carries a literal `&amp;` between the signed URL's `hash`/`validto` params — same gotcha as RedTube's `data-o_thumb` — left un-unescaped, the malformed query string 403s the signature check regardless of Referer.
- **Some cards had an empty `url`, making them unusable**: the href regex required the closing quote immediately after the numeric id (matching newer videos' `/watch/190206671/`), but older/legacy-id videos carry a title slug after the id too (`/watch/17155999/my-stepsister-tests.../`) — silently missed entirely, leaving `url` empty for exactly those cards. Found while investigating a "pagination still doesn't show anything useful" report — the pagination itself turned out to be working fine, but several of the newly-loaded cards had no URL at all and were effectively dead. Fixed by capturing everything up to the next quote instead of assuming the id is the href's last path segment.

### Eporner (www.eporner.com) — via HTTP
Direct HTML page scraping, no headless browser (`_scrape_eporner`). Two tabs — Home and Search — plus a category, all four confirmed against the live site:

| Category | Browse (Home) |
|---|---|
| ❤️ Straight | homepage (`/`) |
| 🏳️‍🌈 Gay | `/cat/gay/` |
| 🏳️‍🌈 Sapphic | `/cat/lesbian/` |
| 🏳️‍⚧️ Trans | `/cat/trans/` |

- **Category only applies to Home, not Search**: Eporner's keyword search always hits the same general `/tag/<query>/<page>/` page regardless of category — confirmed against the site, there's no `/cat/<x>/tag/<query>/`-style combined URL. Rather than silently drop the filter, the UI shows an info note when a non-Straight category is combined with Search.
- **Card selector**: `<div class="mb" data-id="...">` — clean and complete per card (title/url/thumbnail/duration/views/uploader all present directly in attributes, not split across a lazy-load data attribute like most other sites here).
- **Thumbnail regex was too strict, not a lazy-load issue**: the real URL is always in a plain `src` on every card, but the site's own template adds `loading="lazy"` before `src` on some cards (not tied to position — both forms appear mixed throughout a single page) — a regex requiring `src` immediately after `<img ` missed exactly those, leaving the thumbnail field empty for them. Fixed by matching `src` anywhere inside the `<img ...>` tag instead.
- **Pagination has real, if noticeable, overlap**: consecutive `/tag/<query>/<page>/` pages shared roughly half their IDs in testing — same shape of issue as Pornhub's category pagination, handled the same way (the existing `seen_ids` dedup in `/api/search/more`).

### YouJizz (www.youjizz.com) — via HTTP
Direct HTML page scraping, no headless browser (`_scrape_youjizz`). Two tabs — Home and Search.

- **No category support**: YouJizz's Gay/Trans filters are set via a cookie-based `/setFilter?filter=gay` endpoint, not a navigable URL with a query param or path segment — there's nothing to combine with a plain `requests.get()`. Documented as a limitation (no category selector shown) rather than silently ignored.
- **Card selector**: `<div class="video-thumb" data-videoId="...">`.
- **Thumbnail is protocol-relative** (`//cdne-pics.youjizz.com/...`, no explicit `https:`) — `_scrape_youjizz` prepends it, otherwise the browser would resolve it against whatever scheme the page itself loaded under.
- **Search URL is path-based with the page number baked in**: `/search/<query>-<page>.html` (1-based) — confirmed via the site's own pagination links rather than guessed.
- **"Carregar mais" could get stuck in a silent runaway loop**: a user report ("primeira busca funciona, carregar mais não") traced through several rounds of debug instrumentation (client and server-side, since isolated backend tests of the exact same query/category/duration kept paginating correctly and couldn't reproduce it) down to `has_more` being computed purely from raw scraped page size (`raw_count >= 10`), with no check for what actually survived the `seen_ids` dedup. Server-side debug data from the user's own session showed a single test run reaching page 7 with content byte-identical to page 1, with `has_more` staying `true` regardless. Combined with the infinite-scroll effect, which re-fires the instant it's reattached whenever the grid is still "near the bottom" (trivially true once a page adds 0 new cards, since the page never grows), this turned into a fast, invisible loop silently burning through page numbers before the user could see anything happen — a debug trace caught 6 auto-fired calls completing faster than the user could react to the first one. The first fix treated any single all-duplicate page as "the site ran out of real results" and permanently stopped offering more — but a direct 25-page scrape (and the user confirming, on RedTube's own site, that paging "solo" by hand keeps showing different videos) found genuinely fresh content well past that point, so the page-7 duplicate was a transient hiccup, not an actual end-of-results. Settled on two changes together: `_SITE_SS` now tracks `empty_streak` (consecutive all-duplicate-after-dedup pages) and only gives up after 3 in a row, tolerating an isolated blip while still protecting against a genuinely-stuck site; and the infinite-scroll effect enforces a 1.2s minimum gap between auto-triggered loads, which is also what most plausibly caused the original hiccup (RedTube's cache/anti-bot layer reacting to an unthrottled burst of requests). The `empty_streak` guard applies to every site sharing that `/api/search/more` code path (XHamster/XVideos/Pornhub/XNXX/TNAFlix), not just RedTube.

### Nuvid (www.nuvid.com) — via HTTP
Direct HTML page scraping, no headless browser (`_scrape_nuvid`). Two tabs — Home and Search.

- **No category support**: no navigable gay/trans path was found from the site's own nav — documented as a limitation rather than guessed at.
- **Domain mismatch with yt-dlp**: the site 301-redirects `www.nuvid.com` to `www.nuvid.club`, and that's what's actually scraped from — but yt-dlp's `NuvidIE` only matches the literal `nuvid.com` domain. The stored `url` is rewritten to `nuvid.com` before being returned (confirmed yt-dlp still extracts fine hitting that host directly, the redirect notwithstanding — it just can't follow a browser-style redirect to recognize `.club` on its own).
- **Card selector**: `<div class="box-tumb related_vid">`.
- **Home doesn't paginate**: `?page=N` returns the exact same set regardless of N (confirmed against the live site) — same shape of limitation as XVideos' Home. Search paginates normally.

### HellPorno (hellporno.com) — via HTTP
Direct HTML page scraping, no headless browser (`_scrape_hellporno`). Two tabs — Home and Search.

- **No category support**: no navigable gay/trans path was found either.
- **Card selector**: `<div class="video-thumb">`.
- **Search doesn't paginate at all**: `/search/N/?q=...` returns identical content for every N — confirmed this isn't a caching artifact (no CDN cache headers present on the response; a cache-busting query param made no difference either). Home browsing, however, paginates correctly (confirmed only 7 of 60 ids shared between page 1 and page 2) — so only Search is restricted to its first page.
- **Home cards carry extra tracking attributes that broke a too-strict regex**: Home's `<a class="title" data-rt="..." onClick="...">` has extra attributes between `class="title"` and the closing `>` that search-result cards' plain `<a class="title">` don't — a regex requiring the `>` immediately after `class="title"` matched Search fine but silently found 0 cards on Home. Same mistake, same fix, as the Eporner/Pornhub `loading="lazy"`/class-ordering issues earlier in this doc: match up to the next `>` instead of requiring strict adjacency.
- **Hidden from the platform tabs and from "buscar em tudo"** (as of this writing): the whole domain started returning `403` behind a Cloudflare Turnstile challenge — confirmed with `curl` against Home, search, and pagination paths alike, and even a bare request with no custom headers at all still gets `403` with a `cf-mitigated: challenge` response header, ruling out anything fixable by adjusting our request headers. Worked fine the day it was implemented; this showed up as a user-reported error the next day. Same failure class already diagnosed and declined for SpankBang (full JS challenge, no captcha-solving in this app's toolset). Could be Cloudflare reacting to this server's IP from the volume of testing traffic generated while building this scraper, or an independent site-side protection change — not distinguishable without testing from a different network. The backend scraper and dispatch (`_scrape_hellporno`, `_SITE_SS`, `search_site_page`) are untouched and still fully functional if hit directly; only the tab entry and the aggregate-search list entry were removed, so re-enabling it later (if the block clears) is just restoring those two lines.

### AnyPorn (anyporn.com) — via HTTP
Direct HTML page scraping, no headless browser (`_scrape_anyporn`). Two tabs — Home and Search. Unlike most of the other recently-added HTTP sites, AnyPorn has real category support on both — Straight/Gay/Sapphic/Trans, confirmed against the live site.

- **No dedicated yt-dlp extractor** — falls back to the generic one, which resolves the page's JSON-LD `contentUrl` to the real CDN host (`ahcdn.com`). That redirect drops the Referer it used for the first hop, and the CDN 403s without one (confirmed with `curl`: same CDN URL, `200` with `Referer: https://anyporn.com/...`, `403` without any Referer at all regardless of User-Agent). Fixed the same way as Pornhub's TLS-impersonation case above — `build_ydl_opts` now sets `http_headers: {"Referer": "https://anyporn.com/"}` whenever the url is an anyporn.com one.
- **Only one quality is ever offered (confirmed 360p, not the site's best)** — the video page actually embeds two signed CDN links in an inline JS object (`360: '...', 720: '...'`), but only the 360p one is also mirrored into the JSON-LD block the generic extractor reads; the 720p one exists only in JS the extractor never parses. Not a bug to fix here — yt-dlp's generic extractor has no way to see a site-specific JS variable — just a real ceiling on the quality this platform can offer through this app, documented in Known Limitations below.
- **Card selector**: positions split on `<div class='item  '>` (note the literal double space before the closing quote — present in the site's own markup).
- **Home/category browsing** is plain numbered paths that paginate normally (`/newest/`, `/newest/2/`, `/categories/gay/`, `/categories/gay/2/`, `/categories/lesbian/`, `/categories/shemale/`, ...) — confirmed only a handful of ids shared between consecutive pages.
- **Search pagination has no plain URL past page 1** — `/search/<q>/2/` 301-redirects somewhere nonsensical (concatenates the query and the page number into one path segment). The site's own "load more"/sort links are AJAX only (`data-action="ajax"`), reverse-engineered from the site's `main.min.js`: `?mode=async&function=get_block&block_id=<id>&from_videos=<page>&from_albums=<page>&q=<query>&category_ids=<id>&sort_by=`. The `block_id` (`list_videos_v2_v530_videos_list_search_result_v530`) looked like it might be a per-session token at first, but confirmed it's a static template id — stable across repeated requests and across different queries — so it's hardcoded (`_AP_SEARCH_BLOCK_ID`) rather than needing a page-1 fetch just to scrape it back out first.
- **A `+`-joined key in `data-parameters` is two separate params, not one literal key** — the pagination links' `data-parameters` attribute has entries like `from_videos+from_albums:02`; the site's own JS (`h()` in `main.min.js`) splits the key on `+` and assigns the *same* value to both `from_videos` and `from_albums` as independent query params. The first attempt at reverse-engineering this sent `from_videos%2Bfrom_albums=02` as one URL-encoded key and silently got page 1 back again every time — looked like "page 2 is broken" until reading the actual parsing function.
- **Search's category filter is real, but easy to mistake for broken** — confirmed genuine (a `category_ids=92` "Shemale" filter surfaces a result titled "...Teen Shemale..." that the unfiltered search doesn't, and vice-versa), but on a 40-result "most relevant" page, filtering by category typically only swaps out 1-3 results — the site's own relevance ranking weighs the typed keyword far more heavily than the category checkbox. Documented as a known limitation (discreet, not absent) rather than a bug, in the UI's own info box and in Known Limitations below.

### AnySex (pt.anysex.com) — via HTTP
Direct HTML page scraping, no headless browser (`_scrape_anysex`). Two tabs — Home and Search. Plain numbered paths throughout — no AJAX reverse-engineering needed here, unlike AnyPorn.

- **No dedicated yt-dlp extractor, but the generic one works perfectly out of the box** — the video page embeds all 3 qualities (240p/480p/720p) as plain `<video><source>` tags on the same domain (`pt.anysex.com/get_file/...`), which is exactly the shape the generic extractor's standard `<video>`-tag parsing handles natively. No Referer fix needed (unlike AnyPorn's CDN-redirect case) — confirmed all 3 formats extract and the stream is live.
- **Asymmetric category support — no "gay" option at all**: confirmed against the site's full `/videos/categories/` list (70+ tags) that no gay path exists anywhere (there's "bisexual", which isn't the same thing), so it's simply not offered as a choice, unlike every other category-aware site in this app where every confirmed orientation gets a dropdown entry. Sapphic ("lesbian") has its own Home category page but **no combinable search** — the site's search form is the same generic `/search/` regardless of which category page opened it, so a sapphic keyword search silently falls back to the unfiltered catalog (same shape of limitation as Eporner's category-ignored-in-search, confirmed: identical result sets between a "straight" and a "sapphic" search for the same query). Trans ("shemale") is the one exception — it's a near-twin subsection (`/shemale/...`) with its own fully combinable `/shemale/search/`.
- **Card selector**: positions split on `data-video-id="(\d+)"`.
- **The shemale section prefixes its own watch-page URLs** — `/shemale/video/<id>/<slug>/`, not plain `/video/<id>/...` (a bare `/video/<id>/` 404s for those ids, confirmed against the live site). The href regex allows an optional `shemale/` segment to handle both shapes rather than assuming one fixed path, same "broaden instead of narrow" lesson as several earlier regex fixes in this doc.
- **Home/category pagination**: `/videos/new/`, `/videos/new/2/`, `/videos/categories/lesbian/`, `/videos/categories/lesbian/2/`, `/shemale/videos/new/`, `/shemale/videos/new/2/`, ... — all plain numbered paths, confirmed distinct ids between consecutive pages.
- **Search pagination**: `/search/?q=<query>` (page 1) and `/search/2/?q=<query>` (page 2+, number inserted as its own path segment before the query string) — likewise plain and simple; the trans-combinable variant is the same shape under `/shemale/search/`.

### HClips (hclips.com) — via HTTP (JSON API)
Handled by `_scrape_hclips`. Two tabs — Home and Search — plus a Straight/Gay/Trans selector, 60 videos per page.

- **The site is a client-rendered SPA — the HTML has no results.** Instead of a headless browser, the scraper calls the same JSON API the site's own JavaScript uses (found by reading `assets/app.js`): `/api/videos2.php?params=<ttl>/<gender>/relevance/60/search..<page>.all..&s=<query>` for search and `/api/json/videos2/<ttl>/<gender>/latest-updates/60/..<page>.all...json` for Home. A plain `GET` with a `Referer` works; no cookies or auth. (The Txxx entry in the ROADMAP stalled on the same network's API — the missing piece there was the parameter format.)
- **Gender codes**: `str`, `gay`, `she`. Trans is `she` — `shemale`/`trans` come back as `invalid_gender`.
- **Download and preview work through yt-dlp's generic path** — the video page exposes a plain MP4 (`hq.mp4`). No quality picker beyond that single file; the preview player was confirmed playing in a real browser, and a download was started and ran with normal progress.
- **Empty results**: an unmatched query returns `videos_not_found`, which is mapped to "Nenhum resultado encontrado." rather than shown as an error. The API occasionally drops a connection with no reply, so the request is retried once.
- **`<meta name="referrer" content="no-referrer">` in `index.html`**: HClips' CDN answers `403` to thumbnails *and* video when the request's `Referer` is this app. Without it every thumbnail was blank. It applies to all platforms; thumbnails on the other platforms were re-checked after the change and still load.
- **No video page / related videos** for HClips yet: the title is not a link, since `/api/video-page/<site>` has no HClips support.

### A cross-search race in shared session state (found while testing Nuvid's "carregar mais" through the real UI, not just backend calls)
Clicking a platform's tab auto-fires a background Home search (the existing auto-search-on-Home-tab effect), and `_SITE_SS[platform]` is a single dict shared across every request for that platform with no generation guard. If a user switches to Search and submits a real query before that auto-fired Home search's background thread finishes, the slower Home search's later writes (`page`/`seen_ids`/`finished`) can land *after* the real search already completed and returned results — silently corrupting its session state with no error anywhere. Root-caused by capturing every `/api/search*` request and response during a scripted UI interaction and finding two overlapping `/api/search/start` calls where the slower one mutated shared state after the faster one's response had already gone out. Fixed generically (not just for Nuvid) in `search()`'s external-sites branch: after the scrape call returns, if `ss["id"]` no longer matches this request's own `sid`, a newer search has since reset the session — the results already fetched are still returned to this specific caller (harmless), but none of the follow-up mutations run, since they'd only stomp a newer search's state with stale data.

---

## Background Search

A fresh search — especially X/xFree via Selenium, or "buscar em tudo" running all 8 platforms one after another — can take anywhere from a few seconds to well over a minute. That used to mean the whole wait lived inside one blocking `fetch()` on the client; if the tab got backgrounded (phone screen locks, user switches app), mobile browsers throttle or fully suspend JS and networking, and the in-flight request either stalls indefinitely or gets dropped outright, losing the search. Same fix as [background downloads](#video-download): the actual work moves into a server-side thread that keeps running regardless of what the client tab does.

`/api/search/start` and `/api/search/start_all` kick off the real work in a background thread and return a `task_id` immediately; the client polls `GET /api/search/task/<tid>` every 1.5s until it reports `"complete"` or `"error"`. The `task_id` is persisted to `localStorage` (`scrapperx_search_task` / `scrapperx_search_all_task`) while a search is in flight, and a mount-time effect in `App` checks for one and resumes polling if found — closing the tab, or the OS killing a backgrounded one outright, and reopening later reconnects to a search that kept running server-side the entire time, with results ready as soon as it finishes. `/api/search` itself is untouched and still works exactly as before for a synchronous call — nothing was removed, only added.

**Reusing the existing view instead of duplicating it**: `_call_search_view(body)` invokes the existing `search()` Flask view function via `app.test_request_context(...)`, which synthesizes a real request/app context so `request.json` etc. work normally inside — then `app.make_response()` normalizes whatever the view returned (a bare `Response`, or a `(body, status)` tuple, exactly like Flask's own dispatcher would for a real HTTP request) into a consistent `(status_code, dict)` pair. This reuses every branch of the existing search logic (xfree/xhamster/xvideos/pornhub/X, retry logic, session bookkeeping) verbatim from a background thread, rather than re-implementing any of it for async execution.

**The aggregate case moved server-side entirely**, not just wrapped: `_run_aggregate_search_task()` loops through all 8 platforms sequentially *inside the background thread*, calling `_call_search_view()` for each and accumulating tagged results, per-platform `search_id`s, and per-platform `has_more` into the task's state as it goes — mirroring exactly what the old client-side `for` loop used to do, just moved off the tab. This mattered specifically because a client-side `await`-based loop is JS running in the tab, which is exactly what gets suspended when a mobile browser backgrounds it; keeping the loop client-side while only the individual `/api/search` calls became async would have defeated the whole point for the slowest, most-likely-to-be-left-running search mode. A platform that errors doesn't abort the run — the loop just moves on to the next one, same tolerance the old client-side version had.

**Deliberately out of scope**: `/api/search/more` (pagination / "load more") stays synchronous. It's typically fast (one page, not a fresh multi-scroll gather) and triggered by explicit engagement (scrolling near the bottom, or clicking a button) while the user is already looking at results on screen — a different situation from "I started a search and want to walk away," which is what this feature targets.

Finished tasks are swept by the existing watchdog (`_watchdog_sweep`, every 120s) once older than `_SEARCH_TASK_MAX_AGE` (1 hour), the same pattern already used for idle Selenium sessions and orphaned chromedriver processes, so `_search_tasks` doesn't grow unbounded over a long server uptime.

Validated at three levels: a Python test using Flask's test client confirming a background task completes with the right results, an unknown task_id returns `not_found` rather than crashing, the aggregate task accumulates results while tolerating individual platform failures, per-platform `search_id`/`has_more` end up correctly recorded for later "load more", and the watchdog sweep prunes old finished tasks; a headless render test confirming the client starts a task (not a direct search call), persists and clears the `localStorage` entry at the right moments, and populates the UI once polling detects completion, for both single-platform and aggregate search; and a dedicated resume scenario — `localStorage` pre-populated with a pending task *before* the app even mounts, confirming it immediately shows "buscando" on reconnect, stays in that state across polls while the (mocked) task is still running, and renders results once it completes, exactly as if the search had run in the foreground the whole time.

---

## Download by Link and Android Share

Anything yt-dlp supports can be downloaded without a scraper here: paste a video-page URL into **🔗 Link** (header button) and it goes straight into the regular `FormatModal` (quality picker, progress, pause/cancel/resume, duplicate-download history — nothing re-implemented). The button is also reachable from the "connect your X account" gate (a floating "Baixar por link" pill), because only X search/posting need the X session — link downloads don't, and before this the whole app sat behind that gate even for a download that never touches X.

**Android Share target**: `pwa/manifest.webmanifest` declares a `share_target` (`GET /?title=&text=&url=`), so once the app is installed as a PWA, sharing a page from the mobile browser offers *scrapperx*. `extractUrl()` pulls the first `http(s)://` link out of `url`, then `text`, then `title` (Chrome usually puts the link in `text`), `App` opens the `FormatModal` for it on mount, and cleans the query string from the address bar so a reload doesn't re-trigger it. GET (not POST) is deliberate: the session cookie is `SameSite=Lax`, which is sent on top-level GET navigations but not cross-site POSTs. Downloads are **server-only** (this applies to every download started from the quality picker, not just link ones): the picker used to auto-open the finished file in the browser (`window.open(/api/download/file/…)`), which is harmless on a desktop that *is* the server but on a phone saved a second copy onto the device on top of the server folder. It now just reports "Salvo na pasta do servidor" and keeps a manual "Baixar no aparelho" link for when a copy on the phone is wanted. `pwa/sw.js` is a deliberately do-nothing service worker (no caching — the app is dynamic and loads React from a CDN); it only exists because browsers require one to treat the site as installable.

**Secure-context requirement** (the one real obstacle): Chrome only installs a PWA — and Android only lists it in the share sheet — on a secure origin (https, `localhost`, or an origin explicitly flagged). The app runs over plain `http://<LAN-IP>:5000`, so on the phone: open `chrome://flags/#unsafe-treat-insecure-origin-as-secure`, enable it, add `http://<LAN-IP>:5000`, relaunch Chrome, then "Install app". Because the flag is tied to that exact origin, give the PC a fixed IP (DHCP reservation in the router). It's an experimental flag — if a future Chrome drops it, the fallbacks are a local certificate (`mkcert`) or Tailscale's HTTPS (`tailscale serve`). Desktop Chrome treats `localhost` as secure already, so no flag there. Chrome on Android has **no extension support**, which is why a share target was chosen over a browser extension; a desktop extension remains a possible follow-up (it could also push X cookies to `/api/auth/paste-cookies`).

PWA files are served by an explicit allowlist (`_PWA_FILES` in `app.py`: manifest, service worker, two icons from `pwa/`) — never a catch-all static route, which would expose `app.py`, `.env.local` and the databases.

**Security hardening shipped with it** (findings SEG-01/SEG-02 of the audit in `docs/auditoria/`):
- **CORS removed.** `CORS(app, supports_credentials=True)` let *any* website open in the user's browser call the authenticated API. Nothing legitimate is cross-origin (the frontend is served by the same app, `API="/api"`), so it was dropped entirely instead of narrowed; the session cookie is also `SameSite=Lax` + `HttpOnly` now. `flask-cors` was removed from the setup scripts.
- **SSRF guard.** `_check_public_url()` (http(s) only; every address the host resolves to must be globally routable, IPv4-mapped IPv6 unwrapped) runs on the three routes that hand a user-supplied URL to yt-dlp: `/api/preview`, `/api/formats`, `/api/download/start`. Without it the server could be pointed at `localhost`, the LAN (router admin page, this app's own API) or cloud metadata. Known limit: redirects yt-dlp follows afterwards aren't re-checked.
- `FormatModal.startDl` used to poll `/api/download/progress/undefined` forever when `/api/download/start` answered with an error (no `task_id`); it now shows the server's error message instead.

Validated with Flask's test client (every private/loopback/link-local/mapped-IPv6/`file://`/`ftp://` URL rejected with 400 on all three routes; a public URL passes the guard; PWA routes serve the right MIME types while `/app.py` and `/.env.local` 404; no `Access-Control-Allow-Origin` header on a cross-origin request) and Playwright against a scratch copy (header button and gate button open the modal, a link buried in prose is extracted, an invalid entry shows an inline error, a simulated share `/?title=…&text=…` opens the quality picker with the URL and cleans the address bar, an internal URL surfaces the guard's error, service worker registers, no JS errors). Not testable from here: the actual Android install/share flow on a real phone.

---

## REST API

| Method | Route | Description |
|---|---|---|
| GET | `/api/health` | Health check |
| POST | `/api/auth/app-login` | App login (configured username/password) |
| POST | `/api/auth/app-logout` | App logout |
| GET | `/api/auth/app-status` | App login session state |
| GET | `/api/session` | Current session state (requires app login) |
| POST | `/api/auth/auto-import` | Import cookies from the browser |
| POST | `/api/auth/yt-dlp-browser` | Import cookies via yt-dlp |
| POST | `/api/auth/paste-cookies` | Import pasted cookies |
| POST | `/api/auth/validate` | Validate active cookies |
| POST | `/api/upload/init` | Start chunked upload (Twitter INIT) |
| POST | `/api/upload/chunk` | Send a 5 MB segment (Twitter APPEND) |
| POST | `/api/upload/finalize` | Finalize upload and wait for processing |
| POST | `/api/tweet/create` | Publish a tweet with text and/or video |
| POST | `/api/auth/logout` | End session and delete cookies |
| POST | `/api/search` | Search videos (first page), synchronous |
| POST | `/api/search/more` | Load next page, synchronous |
| POST | `/api/search/start` | Start a single-platform search as a background task |
| POST | `/api/search/start_all` | Start a "buscar em tudo" (all 8 platforms) search as a background task |
| GET | `/api/search/task/<tid>` | Poll a background search task's status/results |
| GET | `/api/xhamster/subscriptions` | List the creators/channels the XHamster account is subscribed to (needs saved cookies) |
| POST | `/api/xhamster/video` | An XHamster video's own details plus its related videos (+ `related_paging` cursor) |
| POST | `/api/xhamster/related` | Next batch of an XHamster video's related list (the site's own paging API; body = `related_paging` + `page`) |
| POST | `/api/xhamster/cookies` | Verify and save the XHamster session cookies (`.xh_cookies.json`) |
| POST | `/api/xhamster/logout` | Delete the saved XHamster session cookies |
| GET | `/api/history` | List search history/favorites (server-side, SQLite) |
| POST | `/api/history` | Record a search into history (dedups by platform+type+query+category) |
| POST | `/api/history/<id>/favorite` | Toggle an entry's favorite flag |
| DELETE | `/api/history/<id>` | Remove one history entry |
| POST | `/api/history/clear` | Clear non-favorite history entries |
| POST | `/api/preview` | Direct URL for in-browser preview (public http(s) URLs only) |
| POST | `/api/formats` | List available formats (yt-dlp) (public http(s) URLs only) |
| POST | `/api/download/start` | Start an async download (public http(s) URLs only) |
| GET | `/api/download/progress/<tid>` | Download progress |
| POST | `/api/download/pause/<tid>` | Pause a running download |
| POST | `/api/download/cancel/<tid>` | Cancel a running or paused download |
| GET | `/api/download/file/<tid>` | Serve the downloaded file |
| GET | `/api/settings/download-dir` | Current download folder, plus the default one |
| POST | `/api/settings/download-dir` | Change the download folder (validates it exists/is writable) |
| GET | `/api/library` | List videos in the downloads folder, plus free disk space |
| GET | `/api/library/video/<name>` | Serve a library video (streaming) |
| POST | `/api/library/delete` | Delete a video from the library |

---

## Frontend (React SPA)

The entire interface lives in `index.html` as inline JSX compiled by Babel in the browser — no `npm build`. Main components:

| Component | Purpose |
|---|---|
| `Root` | App login gate — decides between `AppLoginScreen` and `App` |
| `AppLoginScreen` | App login screen (configured username/password) |
| `AuthScreen` | Login screen with the 3 X cookie-import tabs |
| `VideoCard` | Result card with embedded preview and selection checkbox |
| `FormatModal` | Quality selection and download progress modal |
| `BulkActionBar` | Fixed bulk-download bar (multi-selection) |
| `BulkProgressModal` | Modal with simultaneous progress for several downloads |
| `BgTray` | Floating pill for background downloads |
| `PostModal` | Modal for composing and publishing a tweet with video (chunked upload with real progress) |
| `LibraryGrid` | Grid of downloaded videos, with the disk-usage bar |
| `LibraryCard` | One library grid item — hover-to-play preview via local streaming |
| `LibraryModal` | "Meus Vídeos" as a modal over the search page (wraps `LibraryGrid`) |
| `DiskUsageBar` | Free/used space bar for the folder backing `DOWNLOAD_DIR` |
| `HistoryModal` | Search history/favorites as a modal — filter by platform/searched term, paginated |
| `DownloadDirModal` | Modal to change the download folder (free-text path, no native picker) |
| `PlayerModal` | Fullscreen player with seek, play/pause, next/previous, delete |

### Search history and favorites

Every successful search (any platform, including Home-feed loads) is recorded into `searchHistory`, persisted **server-side** in `search_history.db` (SQLite, next to `app.py` — same rationale/pattern as `download_history.db`: not under `tempfile.gettempdir()`, so it survives reboots and OS `/tmp` cleanups) via the `/api/history*` endpoints. This used to live only in the browser's `localStorage` (`scrapperx_search_history`); moving it server-side means the admin user's history/favorites are now shared across browsers/devices and survive a browser data wipe, instead of being tied to one browser profile. A history entry is identified by `platform+type+query+category`; re-running the same search moves it to the top (server-side `ts` bump) instead of duplicating, and preserves an existing favorite flag rather than replacing it with a fresh unstarred entry. Non-favorite entries are capped at `HISTORY_MAX` (30, oldest dropped first, enforced server-side in `_prune_search_history`); favorites are exempt from the cap and from "Limpar histórico" (which only clears non-favorite entries). The frontend no longer computes dedup/cap logic itself — every `/api/history*` call returns the full, current list, and the client just renders it.

Clicking a history entry (`runHistoryEntry`) needs to both update the visible platform/type/query/category selectors *and* fire the search immediately — but React state setters are async, so `search()` reading `platform`/`query`/etc. from its own closure would still see the *previous* values on that same call. `search()` therefore accepts an optional `overrides` object that takes precedence over current state for that one invocation, while every existing caller (the search button, `Enter` in the query field, the auto-search effect on tab change) keeps calling `search()` with no arguments and behaves exactly as before. One consequence worth knowing if touching this code: `search` is called directly as `onClick={()=>search()}`, never bare as `onClick={search}` — React would pass the click's `SyntheticEvent` as `overrides` in that case, and since events carry a real `.type` property (`"click"`), `eType` would silently become the string `"click"` instead of falling back to state.

Validated with a Python test using Flask's test client: adding an entry, re-adding the same platform+type+query+category (dedup — count stays at 1, `ts` bumps), favoriting, "Limpar histórico" preserving the favorite, and deleting an entry.

**History as a modal, with filtering and pagination**: the history panel used to render inline above the search form, only while on the "search" tab (`Meus Vídeos` used to be a whole separate page/`view`, so the two couldn't be open together anyway). Both are now modals (`HistoryModal`/`LibraryModal`) layered over the search page like `FormatModal`/`PostModal` already were, so the search state underneath stays mounted and the "Meus Vídeos" button no longer needs a `view` toggle at all — clicking it just opens the modal. `HistoryModal` adds two client-side filters — a text input matching against `historyLabel(h)` (the same label already shown per entry, so filtering by typed query text and by platform name both work through one field) and a platform `<select>` built from `PLATFORM_LABEL` — plus pagination at `HISTORY_PAGE_SIZE` (10) entries per page. No new backend endpoint was needed for this: `search_history.db` is already capped at `HISTORY_MAX` (30) non-favorites server-side, so the full list `GET /api/history` returns is small enough to filter/paginate entirely client-side; only the current page's rows exist in the DOM at once, the same practical effect a server-paginated endpoint would give here.

Validated end-to-end with a headless Playwright run against a live Flask instance seeded with 15 history entries across two platforms: the panel opens as an overlay (not inline) with the search page still visible/interactive behind it, pagination reads "Página 1 de 2" for the full unfiltered list, filtering down to one platform (~7-8 entries) drops back to a single page with no pagination controls shown, and clicking an entry closes the modal. Also caught and fixed during that same pass: `DownloadDirModal` was rendered as a descendant of the sticky header (which has `backdropFilter`) instead of at `App`'s top level alongside the other modals — an element with `backdrop-filter` establishes a new containing block for `position:fixed` descendants, so the modal's overlay was being confined to the header's own ~56px bounding box instead of the viewport. All modals (`HistoryModal`/`LibraryModal` included) are now rendered at the same top level as `FormatModal`/`PostModal`/`PlayerModal`, never inside the header.

### "Buscar em tudo" — searching every platform at once

A 6th button in the platform selector, "🌐 Tudo", switches into `searchAllMode`: a single query box searches X, xHamster, XVideos, xFree, Pornhub, and XNXX with `searchAllPlatforms()`. Each platform's `/api/search` call runs **sequentially inside a `for` loop, not `Promise.all`** — this is deliberate, not an oversight. Unlike X and xFree (each with their own dedicated session dict, `_SS`/`_XF_SS`), xHamster, XVideos, Pornhub, and XNXX are plain HTTP scrapers sharing the `_SITE_SS` machinery; firing two of those concurrently would have the second response's session update clobber the first one's in-flight pagination state mid-write. Running everything sequentially sidesteps that race entirely rather than special-casing which platform pairs are actually safe to parallelize.

**Category selector (Tudo | Heterosexual | Trans | Lesbian)**: `_body_for_all_platform` translates the choice per platform. *Tudo* keeps the old behaviour — each platform uses the category already selected in its own tab, i.e. the "main search". For the other three, `_ALL_CAT_NATIVE` lists where trans/sapphic exist as a **real category that also combines with a keyword**: xHamster, XVideos, xFree, XNXX, AnySex and HClips (trans), Pornhub (lesbian), AnyPorn (both). On those the site's own category is used, exactly as the single-platform tab would. Everywhere else — no such category (X, YouJizz, Nuvid, YouPorn, HClips lesbian…) *or* a category whose search silently drops the keyword (Pornhub Trans, TNAFlix, RedTube, XNXX Sapphic, AnySex Sapphic, Eporner) — the category is forced to straight and the word is appended to the query (`trans` / `lesbian`), because browsing a category page that ignores what was typed would return unrelated videos. Heterosexual forces straight everywhere and adds no word. The choice is stored in the history entry (`🌐 Tudo · Sáfica · Busca: …`) so replaying it restores the selector, and in the pending-task `localStorage` key so a reload mid-search keeps it. Checked live with a real aggregate run for trans and lesbian: 13 platforms returned results for each (X needs a session; YouPorn was already returning nothing).

Results stream in as each platform finishes (`setAllResults(prev => [...prev, ...tagged])` after every platform, not once at the end) rather than waiting for all 6 before showing anything. Each result is tagged with `_platform` on the way in; `VideoCard` renders a small badge from `PLATFORM_LABEL` when that field is present, and is otherwise unaffected — the card, `FormatModal`, and the download flow all only ever depended on `video.url`, never on the outer `platform` state, so mixing results from five different platforms in one grid needed no changes there.

**Per-platform "load more"**: `allSearchIds`/`allHasMore`/`allLoadingMore` track each platform's own `search_id` and pagination state independently, and `loadMoreAllPlatform(platform)` calls `/api/search/more` with that specific platform's `search_id`. This only became reliable once `_SITE_SS` on the backend changed from one shared dict to a dict keyed by site (`_SITE_SS["xhamster"]`, `_SITE_SS["xvideos"]`, `_SITE_SS["pornhub"]`), each looked up by matching `search_id` instead of assumed to be "whichever site searched most recently." With the old single shared slot, two of the three site platforms would *always* have an already-evicted session by the time the aggregate search finished (whichever ran before the last one in the sequential loop), making their "load more" permanently broken rather than just occasionally racy — this wasn't visible before "buscar em tudo" existed, since only one platform's results were ever on screen at a time.

**Bulk select in aggregate mode**: a separate `checkedAll` Set from the single-platform `checked`, keyed by `` `${platform}-${id}` `` rather than the bare video id — ids aren't guaranteed unique across five unrelated sites, so a composite key avoids one platform's selection accidentally toggling a same-id item from another. `VideoCard` gained an optional `checkKey` prop (falls back to `video.id`) so the same component serves both modes without duplication. `startBulkDownloadAll()` reuses the exact same `bulkTasks`/`BulkProgressModal` pipeline as single-platform bulk download — it only needs `url`/`title`/`uploader`/`fmt` per item, which aggregate results already carry regardless of source platform.

A run is recorded into search history as one `platform:"all"` entry (not five separate ones) — `historyLabel()` and `runHistoryEntry()` both special-case it, the latter setting `searchAllMode` and calling `searchAllPlatforms(qOverride)` the same way single-platform history entries use `search(overrides)`.

Validated by extending the same headless render test: switching into aggregate mode, submitting a query, confirming exactly one `/api/search` POST fires per platform (five total, one each for x/xhamster/xvideos/xfree/pornhub), confirming results from all five render together with the correct summary count, confirming the run collapses into a single history entry, confirming a platform-specific "load more" button fetches and appends more results then disappears once that platform is exhausted, and confirming selecting all aggregate results and bulk-downloading starts one `/api/download/start` call per item.

### Easter egg: "Entrega Expressa"

A hidden canvas runner mini-game (`EasterEggGame`), themed on the gap between what every tube site's thumbnail promises ("satisfação instantânea!") and what you actually get — buffering, an age gate, a pop-up, a spinner that never ends — the exact flavor of friction this whole app exists to route around. Jump over those obstacles (⏳🔞📵🙈🐌), collect flame/kiss pickups for points, get a random snarky "promise vs. delivery" line when you finally hit something.

- **Trigger**: click the header logo 7 times within 2 seconds of the last click (`eggClicksRef`/`eggTimerRef`, counter resets on timeout) — no visible hint anywhere, it's meant to be found, not advertised.
- **Implementation**: a single `startGame()` function builds the game state and runs the `requestAnimationFrame` loop, called identically on first mount and on "Tentar de novo" — avoids keeping two copies of the same loop logic in sync (an earlier draft duplicated it between the mount effect and the restart handler).
- **No backend involved at all** — pure canvas drawing, difficulty (scroll speed) ramps with score. High score persists to `localStorage` only (`scrapperx_egg_best`), same as the theme choice and background-task tracking elsewhere in this file — scoped to one browser, not synced anywhere.

### Light theme

Every color in the app was originally a hardcoded hex literal inline in `style={{...}}` objects — no CSS classes, no theme system, ~1700 lines. Rewriting each one to read from a JS theme object would mean touching (and risking) hundreds of individual style blocks, and would force a full re-render of the tree on every toggle. Instead, only the **neutral palette** (11 tokens: page/card/input/selected/hover/placeholder backgrounds, 2 border shades, 3 text shades) became CSS custom properties — defined once in a `:root`/`html[data-theme="light"]` block in the `<style>` tag — and every occurrence of those specific hex values elsewhere in the file was mechanically replaced with the matching `var(--token)` string. Toggling the theme is just flipping one HTML attribute (`document.documentElement.setAttribute("data-theme", ...)`); the browser's own CSS cascade updates every inline style referencing a token instantly, with zero React re-render.

Accent/semantic colors (the brand blue, danger red, success green, warning yellow) and their translucent tinted variants (`rgba(29,155,240,.15)` and friends) were deliberately left untouched in both themes — same approach X/Twitter's own official light and dark themes use: blue is blue regardless of theme, only the neutrals flip. `PlayerModal` (the fullscreen video player) was excluded from the substitution entirely and keeps its literal dark colors — a "cinema mode" surface conventionally stays dark even in light-themed apps, and its overlaid controls (scrubber, delete button) are styled specifically for legibility against a black backdrop.

The theme choice persists to `localStorage` (`scrapperx_theme`); state lives in `Root` (above `App`) so it also applies to the login/loading screens rendered before `App` ever mounts, not just the main UI. A tiny inline `<script>` runs before React loads and applies `data-theme="light"` early if that's the stored choice, avoiding a flash of dark on first paint for light-theme users — `Root`'s own `useEffect` then normalizes the attribute on every mount regardless.

Contrast was checked programmatically (WCAG relative-luminance formula) rather than eyeballed, since this environment has no way to visually render a browser: primary text is 18.5:1 against the card background and 16.6:1 against the page background (WCAG AAA), secondary text is 6.2:1/5.6:1 (AA), well above the 4.5:1 minimum for body text. Validated end-to-end with the same headless render harness: the toggle switches `data-theme` and persists the choice to `localStorage`, and switching back restores dark.

---

## Video Download

- **Single download**: pick a specific format (quality, codec, estimated size) via yt-dlp
- **Batch download**: starts all of them in parallel, shows individual progress
- **Background**: closing the modal during a download lets the task keep running, shown in the `BgTray`
- **Survives closing the browser**: the download runs in a `threading.Thread` on the server process (`download_task` in `app.py`), fully decoupled from the HTTP connection — closing the tab/browser doesn't interrupt it. What was missing was the *frontend* remembering which tasks were in progress: `bgRef`/`bgTasks` are now mirrored to `localStorage` (`scrapperx_bg_tasks`) on every progress update, and a `useEffect` on `App`'s mount reads that list back and resumes polling — reopening the browser reconnects to the real progress. If the *server* restarts mid-download (not just the browser), the in-memory progress (`download_progress`) is lost; the UI detects this (a `not_found` response) and marks the task as an error instead of polling forever.
- Supported formats: `best`, up to 1080p, up to 720p, up to 480p
- Output: `<DOWNLOAD_DIR>/<title>_<id>.mp4` — `~/Downloads/X-Videos/` by default, but configurable (see below)

### Codec: H.264 over AV1

Downloads are steered to **H.264 (AVC1)**, because AV1 files don't play properly in many ordinary players, TVs and older phones. The trigger was XHamster: it offers **every quality twice** (e.g. `avc1.4d4015` and `av1` at 1080p, 720p, 480p…), and the quality picker listed the AV1 variant *before* its AVC1 twin — `FormatModal` pre-selects the first entry, so the default download of a video came out as AV1. Three changes (all in `app.py`):

- **Quality picker** (`get_video_formats`): AV1 streams (`_is_av1`: vcodec starting `av01`/`av1`) are no longer listed when anything else exists, and the list is sorted by height *then bitrate* (it used to be height only, which kept the site's original order among equal heights). The first, pre-selected entry is now the best compatible one — AVC1 1080p on the test video.
- **Download** (`download_task`): `format_sort: ["vcodec:h264"]`, so the `"best"` / `"best[height<=N]/best"` selectors used by the picker's default and the bulk-download bar prefer H.264 among candidates. An explicit `format_id` is untouched, and a site that only has non-H.264 streams still downloads (nothing is refused or transcoded).
- **In-browser player** (`/api/preview`): AV1 is picked only as a last resort — it's the variant that stutters or fails on phones without an AV1 decoder.

Validated against the live site: on the XHamster test video the picker went from 30 entries with AV1 mixed in to 20 with none, the pre-selected entry is `avc1` 1080p, and a real download through `download_task` (`best[height<=240]/best`) was probed with `ffprobe` as `h264, High profile` in an MP4. **Limits**: videos already in the library keep whatever codec they were saved with (nothing is converted retroactively), and if a site ever offers *only* AV1 for a video it is still downloaded as AV1 — a post-download `ffmpeg` transcode to H.264 would cover that but costs real CPU on this desktop, so it was left out unless such a case shows up.

### XHamster: stream URLs are encrypted, so the browser resolves them

XHamster stopped exposing playable URLs to yt-dlp. In `window.initials.xplayerSettings.sources` every URL (HLS and standard) is now an opaque ciphertext — not the hex + xorshift scheme yt-dlp's extractor knows — so yt-dlp fails with `No video formats found!` on **every** XHamster video, including on the newest release (2026.12.6; upgrading yt-dlp does not fix it). The UI made it look like a different problem: the generic `extract_info() -> None` branch in `download_task` says "Nenhum vídeo encontrado neste tweet", regardless of the site.

Instead of reverse-engineering the obfuscated player JS (which changes), `_xh_prepare(url)` lets the site's own player do the decryption:

1. Headless Chrome (`_ss_driver`, the same helper X/xFree use) opens the video page.
2. It polls `performance.getEntriesByType('resource')` for the `.m3u8` request the player makes to `xhcdn.com` (HLS master playlist, normally within ~2 s) and reads title / id / duration / thumbnail from `window.initials`.
3. The page loads the AV1 renditions; the URL's `.av1.mp4.m3u8` is swapped for `.h264.mp4.m3u8` (checked with a GET → 200) so the H.264 default above still holds.
4. `get_video_formats`, `download_task` and `/api/preview` pass that plain m3u8 (with `Referer: https://xhamster.com/`) to yt-dlp. Since yt-dlp no longer sees the page, the title/id are baked into the literal filename template: `<title>_<id>.mp4`, same shape as before.

Resolved URLs are cached for 10 minutes (the format picker and the download that follows share one browser run), at most 2 Chrome sessions run at once, and any failure returns `None` so the old direct-URL path is still tried. Verified live: format list (1080/480/240/144p), a real download (H.264 High + AAC, checked with ffprobe) and the preview.

- **H.264 holds on this path**: every quality offered comes from the `.h264` playlist, so no AV1 is listed. yt-dlp sees a bare HLS playlist and reports no `vcodec`, which means `_is_av1` has nothing to filter (and `format_sort: vcodec:h264` is a no-op) — the guarantee comes from the URL swap itself. If the swap check doesn't return 200, the AV1 URL is kept and the download silently comes out as AV1.
- **Upstream status (checked 2026-12-09)**: the cause is tracked in yt-dlp issue #18209 (hex → base64 with a custom table); the fix is PR #18213, still open/unmerged, with no release newer than 2026.12.06. Tested its branch in an isolated venv: extraction works and a real download came out H.264 + AAC, but the format list balloons to ~36 entries (duplicate `hls-X-0/1`, some without height, some AV1 — the existing AV1 filter covers the latter). Not installed in the service venv; once an official release has it, call yt-dlp directly and keep the browser only as fallback.

### Download Folder

`DOWNLOAD_DIR` used to be a constant computed once at import time; it's now a module-level global that can be changed at runtime and persists across restarts — via `.download_dir`, a plain text file next to `app.py`, read on boot the same way `.flask_secret_key` is (falling back to the default `~/Downloads/X-Videos` — and creating it — if nothing was ever saved, or if the saved path isn't usable right now, e.g. a USB drive that's unplugged at boot).

- `GET /api/settings/download-dir` returns the current folder plus the default one (so the UI has something to offer as a "reset" option without hardcoding it a second time on the frontend).
- `POST /api/settings/download-dir` with `{"path": "..."}` validates the new folder — `os.makedirs(path, exist_ok=True)` (creates it if missing, catching a mounted-but-read-only or a genuinely invalid path as an `OSError`), confirms it's actually a directory, and confirms `os.access(path, os.W_OK)` — before reassigning the `DOWNLOAD_DIR` global and persisting the choice. Any of those checks failing returns a specific error message instead of a generic failure.
- **Reassigning the global is enough** — every consumer (`download_task`'s thread arg, `/api/library`, the disk-usage `disk` field, `_library_path`) reads `DOWNLOAD_DIR` as a plain global lookup at call time, not at import time, so nothing else needed to change to make the switch take effect immediately for anything started *after* the change.
- **Doesn't move anything**: switching folders only changes where new downloads land and what the Library/disk-usage bar look at — files already sitting in the old folder stay exactly where they are, they just stop showing up in "Meus Vídeos" until you switch back.
- Frontend: the download-folder path in the header (previously just static text) is now a button — clicking it opens `DownloadDirModal`, a free-text path input (not a native folder picker, since the server may be headless with no desktop of its own to browse from) with a "usar padrão" shortcut and the same not-a-move warning inline.

### Pause, cancel, and resume

yt-dlp has no native "pause." The trick: yt-dlp's `FileDownloader._hook_progress()` calls every registered `progress_hook` with **no `try/except` around it** — any exception a hook raises propagates straight out of `extract_info()`, uncaught. `download_task()`'s hook checks a per-task `threading.Event` (`_download_control[task_id]["stop"]`) on every call; when set, it raises, and `download_task`'s own `except` blocks distinguish *why* via `_download_control[task_id]["action"]` (`"pause"` vs `"cancel"`, set by `/api/download/pause/<tid>` / `/api/download/cancel/<tid>` right before setting the event):

- **Pause** leaves the `.part` file on disk untouched. **Resume** is nothing more than calling `/api/download/start` again with the same `url`/`format_id` — since `outtmpl` (`%(title)s_%(id)s.%(ext)s`) is deterministic, yt-dlp lands on the exact same destination path, finds the existing `.part` file, and continues via HTTP Range requests using its own default resume behavior (`continuedl=True`) — no custom resume code needed at all.
- **Cancel** does the same signal, but the `except` handler removes the `.part` (and `.ytdl`, for fragmented downloads) via `_remove_partial_files()`, using the exact filename the hook last reported (`d["filename"]`) — not a directory-wide glob, so a concurrent, unrelated download's partial file is never at risk.
- Cancelling an **already-paused** task (no thread left to signal — `download_task` already returned, `_download_control[tid]` was popped in its `finally`) is handled as a distinct branch in `/api/download/cancel/<tid>`: it deletes the file recorded in `download_progress[tid]["filename"]` directly, no signaling involved.

Pause/cancel/resume controls appear everywhere download progress is shown — `FormatModal` (single download), `BulkProgressModal` (batch), and `BgTray` (background) — each managing its own polling independently but hitting the same three endpoints. `bgTasks`/`localStorage` (`scrapperx_bg_tasks`) now also persist `url`/`format_id`/`prog` per task (previously just `taskId`/`title`), which is what makes a paused download resumable even after reopening the browser.

Validated with a Python-level test that fakes `yt_dlp.YoutubeDL` to drive the hook directly (no real network): pausing mid-download preserves the `.part` file and records `url`/`format_id` for resume; cancelling mid-download removes it; cancelling an already-paused task removes it through the thread-less path; and re-invoking `download_task` with a paused task's `url`/`format_id` completes normally. Also validated end-to-end through the actual UI with the same headless render harness used for search history: starting a download, pausing it (progress bar and buttons update to a "Pausado" state), resuming it (fires a fresh `/api/download/start` and returns to "Baixando"), and cancelling it (immediately shows "Cancelado").

### Duplicate-download history (survives deleting the file)

`download_history.db` (SQLite, next to `app.py` — deliberately *not* under `tempfile.gettempdir()`, since the whole point is remembering a video was already downloaded long after the file itself was deleted, which rules out anywhere that gets wiped by a reboot or an OS `/tmp` cleanup; see the disk-leak fix in `ROADMAP.md` for why that's not hypothetical here) records every completed download by URL, along with its title, filename, and size. It's an append-only history (not one row per URL) rather than a single dedup table, so downloading the same URL again later — including a second time after deleting the first copy — stays fully recorded rather than silently overwriting the earlier entry.

`/api/download/start` checks this history by URL before doing anything; if there's a match, it returns `{"already_downloaded": true, "info": {...}}` instead of starting a new download, unless the request explicitly includes `"force": true`. Nothing is auto-blocked forever — `FormatModal` shows the recorded title/size/date and a "Baixar mesmo assim" button that retries the same call with `force:true`; `BulkProgressModal` does the same per-item (identified by array index rather than `taskId`, since an unstarted "already downloaded" item has no task yet — several could otherwise collide on a `null` key). Search results are also flagged: `_mark_downloaded(results)` runs a single batched `WHERE url IN (...)` query (not one lookup per result) at every point `/api/search`/`/api/search/more` returns results, adding `already_downloaded: bool` to each item — `VideoCard` shows a small "✓ Já baixado" badge when set. Since `/api/search/start_all` reuses the same `search()` view internally (see [Background Search](#background-search)), aggregate results get the same flag automatically, with no extra code.

`download_task()` records history on completion — after confirming the file exists on disk, it reads the real size with `os.path.getsize()` and inserts `(url, title, filename, filesize_bytes, downloaded_at)`. A fresh `sqlite3.connect()` per call (not one shared connection) is the standard-safe pattern here, since gunicorn runs 4 request threads (`--worker-class gthread`) and sqlite3 connections aren't safe to share across threads by default.

Validated with a Python test covering: a recorded download is found by URL lookup and persists independent of whether the file still exists on disk; a URL with no history returns `None`/starts normally; the batched bulk lookup used for marking search results returns exactly the matching URLs; `/api/download/start` blocks a known duplicate by default and proceeds with `force:true`; and `download_task`'s actual completion path (with a faked `yt_dlp.YoutubeDL`, no real network) records the real title and file size. Also validated through the UI: a search result shows the "já baixado" badge, opening the download modal and starting a download shows the warning with the recorded size instead of downloading, and "Baixar mesmo assim" retries with `force:true` and proceeds normally.

### Library preview

Each card in "Meus Vídeos" used to show only a static play icon on a blank background — no indication at all of which video it was without opening it. `LibraryCard` now renders a `<video preload="metadata">` pointed directly at `/api/library/video/<name>` (the same range-request-capable streaming endpoint the fullscreen `PlayerModal` already used) — `preload="metadata"` alone makes the browser display the first frame as a static thumbnail without downloading the whole file, even before any interaction, and hovering plays it (muted, looped) for a real live preview. Unlike `VideoCard`'s remote-preview flow, which needs a `POST /api/preview` round-trip to resolve a playable URL for a video hosted on someone else's site, a library item's own file already *is* the direct playable URL, so there's no extra request involved at all.

Validated with a headless render test (jsdom doesn't implement real media decoding, so `HTMLMediaElement.prototype.play`/`pause` are spied on rather than exercised for real): each library card renders a `<video>` pointed at the correct streaming URL, hovering a card calls `.play()`, and un-hovering calls `.pause()`.

### Free disk space in the Library

`GET /api/library` now also returns a `disk` field — `shutil.disk_usage(DOWNLOAD_DIR)` converted to GB (total/used/free) plus a `free_pct` — computed for whichever filesystem actually backs `DOWNLOAD_DIR`, not the server's root filesystem, so it stays correct even if downloads live on a separate mount (an external drive, a bind-mounted volume, etc.). `DiskUsageBar` renders it as a small usage bar above the video grid in "Meus Vídeos" — shown on the loading/empty states too, not just once there are videos, since low free space is exactly the kind of thing worth seeing before you've downloaded anything. The bar turns amber under 20% free and red under 10%, as an early low-space warning.

### Pornhub needs TLS impersonation
yt-dlp's native Pornhub extractor gets `403 Forbidden` when downloading the video page — it's a TLS *fingerprint* block (JA3/JA4), not an HTTP-header block (confirmed: the same headers via plain `requests` work fine; only yt-dlp's network stack gets blocked). The fix is making yt-dlp mimic a real Chrome TLS handshake via `curl_cffi`:
- `setup.sh` installs `curl_cffi` (pinned to `>=0.10,<0.15` — v0.15 breaks the API that yt-dlp `2026.03.17` expects)
- `build_ydl_opts(extra, url)` detects `pornhub.com` URLs and injects `impersonate=ImpersonateTarget.from_str("chrome")` (yt-dlp's Python API requires the `ImpersonateTarget` object, unlike the CLI's `--impersonate chrome` which accepts a plain string)
- Applies to `/api/formats`, `/api/download/start` and `/api/preview`

---

## Selenium Session Flow

```
POST /api/search
  └─ _ss_close()           # closes any previous session
  └─ _ss_driver()          # creates headless Chrome
  └─ _ss_inject_cookies()  # injects cookies via CDP
  └─ navigates to the URL
  └─ _ss_fetch_page()      # parses visible articles, scrolls if needed
  └─ stores the driver in _SS{}

POST /api/search/more
  └─ checks _SS["id"] and timeout
  └─ _ss_fetch_page()      # continues where it left off
```

xFree's Home and Search use the same session pattern (no cookies, no X involved):

```
POST /api/search  (platform=xfree, category=straight|gay|trans|all)
  └─ _xf_close()           # closes any previous session
  └─ _ss_driver()          # creates headless Chrome (reused from X)
  └─ navigates to /, /gay, /trans or /all      # sets the category (Vuex state)
  └─ if there's a query: types it into the page's own input[name=q] and presses Enter
  └─ _xf_fetch_page()      # parses visible wall__item cards, scrolls if needed
  └─ stores the driver in _XF_SS{}

POST /api/search/more
  └─ checks _XF_SS["id"] and timeout
  └─ _xf_fetch_page()      # continues where it left off
```

The session is closed automatically via `atexit` when the server stops.

### Robust cleanup of stuck processes (`_hard_kill_driver`)

When a session's Chrome/chromedriver crashes on its own (`tab crashed`, `Connection refused` in `_ss_fetch_page`/`_xf_fetch_page`), `driver.quit()` doesn't help — it needs a working WebDriver connection to ask Chrome to close, and that's exactly the connection that's broken. Left untreated, the entire process tree (chromedriver + Chrome + zygote/gpu/renderer) is orphaned and keeps running forever — **~1-1.5 GB of RAM per stuck session** (a ~15h-old orphaned session was found consuming server memory to the point of nearly exhausting swap).

`_ss_close()`/`_xf_close()` now call `_hard_kill_driver()`, which:
1. Tries `driver.quit()` normally (best effort)
2. Kills the chromedriver process directly by PID (`drv.service.process.pid`)
3. Scans **every** process on the system for that session's unique `--user-data-dir` (tagged onto `drv._user_data_dir` at creation, in `_ss_driver()`) and kills any process whose cmdline contains that path

Step 3 exists because a parent→child walk (`psutil.Process(pid).children()`) **doesn't work** once chromedriver is already dead: its children get reparented away immediately (out of the dead chromedriver's tree), so asking "what are this PID's children" after the crash finds nothing — confirmed by simulating the crash and testing it (0 of 9 orphaned processes killed via the walk; 9 of 9 killed via the `--user-data-dir` scan). It doesn't use `killpg` — chromedriver shares Gunicorn's own process group, and killing the group would take the server down with it.

### Automatic retry on transient browser crashes

The same `tab crashed`/`Connection refused` errors above don't just leak processes — without retry, they also surface as a raw Python exception straight to the user for whatever they were doing when Chrome died. `_x_open_session()`/`_xf_open_session()` (X and xFree respectively) factor the "create a Chrome session, log in / pick a category, wait for content" flow out of the route handlers so it can be reused by:

- **A fresh search** (`/api/search`): wrapped in a loop of up to `_BROWSER_RETRY_ATTEMPTS` (2) attempts — on a transient failure, the dead session is cleaned up (`_ss_close()`/`_xf_close()`, which now also runs `_hard_kill_driver()`) and the whole flow retries from scratch with a new Chrome instance.
- **"Load more"** (`/api/search/more`): a crash mid-scroll can't just retry the same call (the driver is gone), so instead it **reopens** a session for the same search (same URL/type for X; same category/query for xFree) and resumes — `seen_ids` and `scroll_count` are carried over into the new session first, so the resumed fetch naturally skips everything already shown instead of returning duplicates.

`_is_transient_browser_error()` matches the exception message against known crash signatures (`connection refused`, `tab crashed`, `errno 5`, `invalid session id`, etc.) — only these get retried; a `TimeoutException` from Selenium genuinely finding no results (or X asking to log in again) raises `_NoResultsError` instead and is never retried, since retrying wouldn't change that outcome. Validated by monkeypatching `_xf_open_session`/`_x_open_session`/`_ss_fetch_page`/`_xf_fetch_page` to fail once with the exact error strings seen in production, confirming: the retry fires exactly once, non-transient errors fail immediately without retrying, and a "load more" resume correctly preserves `seen_ids`/`category`/`query` (or `url`/`type` for X) across the reopened session.

`_x_open_session()`/`_xf_open_session()` themselves used to leak the driver they create on any failure that wasn't the one `TimeoutException` path they explicitly handled — a crash mid-open (e.g. `invalid session id: session deleted as the browser has closed the connection`, seen live in production) meant the caller's own `driver` variable never got assigned, so the caller's usual `if driver: driver.quit()` cleanup was a no-op, and the orphaned `chromedriver` process stuck around (until the watchdog below eventually reaped it, up to 15 min later). Both functions now wrap their whole body in `try/except Exception: driver.quit(); raise`, so any failure during session setup quits the driver immediately, before the exception ever reaches the caller.

This box is the user's own desktop, not a dedicated server — VSCode, a personal Chrome window, MariaDB, and the desktop shell are all competing for the same RAM as scrapperx's headless Chrome sessions, and swap was seen sitting completely full. Under that kind of pressure, `tab crashed` can happen on both the first attempt *and* the immediate retry, seconds apart — real production logs showed exactly that (X and xFree both crashing on attempt 2/2 within the same minute). Two changes address it: `_BROWSER_RETRY_ATTEMPTS` went from 2 to 3, and every retry (fresh search and "load more" resume alike) now does `time.sleep(2)` first, giving a momentary memory/CPU spike a chance to pass before spinning up another Chrome instance.

A flat 2s backoff still wasn't enough for a longer dip: production logs later showed three separate searches (X, X again, xFree) all exhausting 3 attempts within a ~40s window before recovering on their own, and a personal Chrome tab was found pinning ~32% CPU continuously for 3.6h in the background — real, sustained contention, not a one-off blip. The backoff is now escalating (3s → 6s → 9s between attempts) and `_BROWSER_RETRY_ATTEMPTS` went from 3 to 4, giving up to ~25-30s of total retry window to ride out a longer dip before giving up.

### Self-heal: worker restart after retries are fully exhausted

Even with 4 escalating attempts, sustained contention can still exhaust all of them — at that point `_self_heal_restart()` does one more thing beyond just surfacing the error: it sends `SIGTERM` to the worker process itself (`os.kill(os.getpid(), signal.SIGTERM)`). This is exactly the mechanism gunicorn's own `--max-requests` worker recycling uses internally, so it's standard, well-supported behavior, not a hack — the worker finishes any in-flight response, exits, and gunicorn's arbiter (a separate, always-alive process — confirmed via `ps`: arbiter and worker are parent/child) immediately spawns a fresh one to replace it. The app runs under a `systemd` unit (`Type=simple`, `Restart=always`) that tracks the *arbiter's* PID via `start.sh`'s `exec gunicorn ...`, not the worker's — so this is fully transparent to systemd, which never even notices a worker-level restart happened.

Skipped entirely if a download is in progress (`download_progress` has any entry with `status == "downloading"`) — `download_task()` runs as a background thread inside this same worker process and would be killed along with it. Before restarting, it also runs `_ss_close()`, `_xf_close()`, and `_watchdog_sweep()` for a best-effort cleanup of any tracked session or orphaned chromedriver.

**Important caveat**: this does not fix the actual root cause of contention-driven crashes (e.g. another process on the host hogging CPU) — restarting scrapperx's own worker has no effect on an unrelated Chrome tab or VSCode process. It only guarantees scrapperx's own internal state gets a clean slate faster than the watchdog sweep (up to 120s later) would, right after a crash pattern strong enough to exhaust every retry. Validated by monkeypatching `os.kill` and toggling `download_progress`: confirmed the restart is skipped while a download is active, and proceeds (calling `os.kill` with `SIGTERM`) when none is.

### Critical fix: every Chrome session was leaking its profile directory on disk

While investigating why crashes kept happening even after all of the above, `/tmp` was found completely full (7.3 GB, 100% used). Root cause: `_ss_driver()` creates a unique `tempfile.mkdtemp()` directory as each session's `--user-data-dir`, but **no cleanup path ever deleted it** — not `_ss_close()`, not `_hard_kill_driver()`, not the watchdog. Chrome only auto-cleans a profile directory it creates itself; one supplied via `--user-data-dir` is never touched. Every single search this app has ever run leaked one of these directories permanently — found ~27 leftover ones (2 MB–870 MB each) once `/tmp` was inspected directly. With the disk full, any *new* Chrome session fails to write its profile and crashes immediately — this is very likely the actual (or at least a major) cause of the "tab crashed" pattern chased through the sections above, not purely external CPU contention.

Fixed at every level: `_hard_kill_driver()` now `shutil.rmtree()`s the tagged `--user-data-dir` after killing the process tree; the watchdog's orphan sweep extracts and removes the `--user-data-dir` from each orphaned chromedriver's child Chrome process before moving on; every remaining ad-hoc `driver.quit()` in the `/api/search` failure-cleanup paths was replaced with `_hard_kill_driver()` so it also cleans up the directory instead of just quitting the WebDriver session. Also removed `_selenium_search()`/`search_x_videos()` — a second, dead X-search code path (unreferenced by any active route) that built its own `--user-data-dir` inline and leaked it completely outside `_hard_kill_driver`'s reach. Validated with three tests: `_hard_kill_driver` removes a tagged directory, a simulated crash inside `_x_open_session` leaves nothing behind, and the watchdog's orphan sweep cleans up a real spawned process carrying a `--user-data-dir` argument.

### Background watchdog for sessions the reactive cleanup can't reach

Retry and `_hard_kill_driver` both only run when a request handler actually notices something's wrong — neither helps if no new request ever comes in for the dead session. Two real gaps:

- A user starts a search, then just closes the tab without ever calling "load more" again — that Chrome session would otherwise idle forever; nothing reactively checks `_SS_TIMEOUT`/`_XF_SS_TIMEOUT` unless a *new* request happens to reference that session ID.
- The server process itself gets killed (`kill -9`, OOM) — the next process's `_SS`/`_XF_SS` start out empty, with no idea the old chromedriver/Chrome tree even exists. This is exactly the ~15h/~1.5GB leak that motivated `_hard_kill_driver` in the first place, just from a different trigger (the tracking state itself being lost, not a crash `_ss_close()` gets called for).

`_watchdog_sweep()` runs in a daemon thread (`_watchdog_loop`, every `_WATCHDOG_INTERVAL` = 120s, started once at module import) and does two independent things: closes `_SS`/`_XF_SS` if tracked but idle past their timeout (same `_ss_close()`/`_xf_close()` used everywhere else), and separately scans **every** `chromedriver` process on the system — killing (with its children) any one that isn't backing a currently-tracked session and has been running longer than `_WATCHDOG_ORPHAN_AGE` (900s, generously past how long real navigation ever takes, so nothing legitimate is ever "untracked" for that long). Validated against real spawned `chromedriver` processes: a tracked one survived a sweep with the orphan-age check forced to trigger on everything, an untracked one didn't — and in the same run it also caught and killed a genuinely orphaned `chromedriver` left over from earlier testing, confirming the scan works against real leaks, not just the synthetic case.

### Periodic X cookie revalidation

Before this, `session_state["logged_in"]` was only (re)checked at server boot and when the user manually clicked "Validar" — if the X session expired while the server just kept running (the common case, since restarts are infrequent), the app kept believing it was logged in until an actual search or upload hit a raw X API error (this is what caused the earlier `"Failed to authenticate. API Error: 401 OAuth access token has expired."` incident reaching the user instead of the re-auth screen).

`_cookie_revalidate_check()` reruns the same `validate_cookies()` used at boot/"Validar" and syncs `session_state["logged_in"]` to the result either direction, called every `_COOKIE_REVALIDATE_INTERVAL` (1800s / 30 min — cookies don't expire fast enough to justify hitting X's API more often) by its own daemon thread (`_cookie_revalidate_loop`), independent of the process watchdog above so a slow cookie check can never delay it. No-ops if there's no cookies file yet, and swallows network errors without touching the existing state (a transient failure to *check* isn't evidence the session is actually invalid). Validated with 4 cases: no cookies file (no-op), session expired (flips `True → False`), session valid again (flips `False → True`), and a network error during the check (doesn't crash, leaves state untouched).

### Alerting when a scraper silently stops returning results

An exception (network error, HTML parse error, Selenium crash) already surfaces immediately as an error message to the user — that's not a gap. The dangerous case is *silent*: the request "succeeds" (200 OK, no exception) but the parser extracts nothing, because the target site changed its HTML/JSON shape out from under a brittle selector or dict key path. A single zero-result search is normal (a rare query, a momentarily empty page); several of them **in a row on an endpoint that should reliably have content** is the actual signal something broke.

`_record_scraper_outcome(platform, got_results, context)` tracks a per-platform consecutive-zero-result streak in `_SCRAPER_HEALTH`, called from every fresh-search code path in `/api/search` (not `/api/search/more` — pagination has its own "finished"/"has_more" semantics that would just add noise here). Any call with `got_results=True` resets that platform's streak to 0. Deliberately scoped to **home/category-browse calls only, not keyword searches** — a narrow keyword can legitimately return zero on a fully-working parser, but a category landing page or an active account's own feed should always have content:

- **xHamster / XVideos / Pornhub**: only recorded when `query` is empty (home/category browsing).
- **X**: only recorded for `type in ("home", "following")`, and explicitly excludes the "X solicitou login" case from `_NoResultsError` — that's an auth problem, not evidence the tweet-parsing logic broke.
- **xFree**: every `_NoResultsError` counts — xFree has no login wall, so a category page rendering with zero `.wall__item` elements has no legitimate explanation other than something being broken.

Once a platform's streak reaches `_SCRAPER_ZERO_ALERT_THRESHOLD` (5), it logs one clearly-tagged `[PARSER-ALERT]` line (easy to `grep` out of the logs) — then stays quiet until the streak grows by another `_SCRAPER_ZERO_ALERT_REPEAT` (10) failures before alerting again, so a scraper that stays broken for hours doesn't flood the log on every single call but also isn't forgotten. The message deliberately doesn't over-claim a single diagnosis ("parser broke" vs. "site is down") — both produce the same symptom from here, and the alert's job is just to flag "go look," not to guess which.

Validated with 6 cases: no alert below the threshold, exactly one alert fires the instant the streak hits 5, no repeat alert between 5 and 15, a repeat alert fires exactly at 15, a success resets the streak so a later failure run needs a fresh 5 to re-alert, and platforms are tracked fully independently of each other.
