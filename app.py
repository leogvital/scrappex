from flask import Flask, jsonify, request, send_file, session
import yt_dlp, os, json, threading, uuid, tempfile, sqlite3, shutil, glob, time, secrets, psutil, signal, re
from pathlib import Path
from datetime import timedelta
from http.cookiejar import MozillaCookieJar

app = Flask(__name__)


def _load_or_create_secret_key():
    # Persisted to disk (not regenerated per process) so restarting the server
    # doesn't invalidate everyone's login session.
    here = os.path.abspath(os.path.dirname(os.path.realpath(__file__)))
    key_file = os.path.join(here, ".flask_secret_key")
    if os.path.exists(key_file):
        with open(key_file) as f:
            key = f.read().strip()
            if key:
                return key
    key = secrets.token_hex(32)
    with open(key_file, "w") as f:
        f.write(key)
    os.chmod(key_file, 0o600)
    return key


app.secret_key = _load_or_create_secret_key()
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=30)
# No CORS on purpose: the frontend is served by this same app (same origin,
# API="/api"), so nothing legitimate needs cross-origin access. The previous
# CORS(app, supports_credentials=True) let *any* website open in the user's
# browser call this authenticated API (audit SEG-01). Lax also keeps the
# session cookie off cross-site POSTs; top-level GET navigations (the PWA
# share target) still carry it.
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_HTTPONLY"] = True

# ── Download folder — configurable at runtime (e.g. a USB drive), persisted
# to disk so the choice survives a restart, same pattern as .flask_secret_key.
_DEFAULT_DOWNLOAD_DIR = str(Path.home() / "Downloads" / "X-Videos")
_DOWNLOAD_DIR_FILE = os.path.join(
    os.path.abspath(os.path.dirname(os.path.realpath(__file__))), ".download_dir"
)


def _load_download_dir():
    """Reads the last saved custom folder, falling back to the default if
    none was ever saved, or if the saved one isn't usable right now (a USB
    drive unplugged, permissions changed since) — silently, rather than
    failing to boot over a missing external drive."""
    if os.path.exists(_DOWNLOAD_DIR_FILE):
        with open(_DOWNLOAD_DIR_FILE) as f:
            saved = f.read().strip()
        if saved and os.path.isdir(saved) and os.access(saved, os.W_OK):
            return saved
    os.makedirs(_DEFAULT_DOWNLOAD_DIR, exist_ok=True)
    return _DEFAULT_DOWNLOAD_DIR


def _set_download_dir(path):
    """Validates and switches the active download folder, persisting the
    choice so it survives a restart. Doesn't move any already-downloaded
    files — only affects where new downloads land and what the Library
    listing/disk-usage bar look at from now on. Returns (ok, error_or_None)."""
    global DOWNLOAD_DIR
    path = os.path.abspath(os.path.expanduser(path))
    try:
        os.makedirs(path, exist_ok=True)
    except OSError as e:
        return False, f"Não foi possível usar essa pasta: {e}"
    if not os.path.isdir(path):
        return False, "O caminho informado não é uma pasta."
    if not os.access(path, os.W_OK):
        return False, "Sem permissão de escrita nessa pasta."
    DOWNLOAD_DIR = path
    with open(_DOWNLOAD_DIR_FILE, "w") as f:
        f.write(path)
    return True, None


DOWNLOAD_DIR = _load_download_dir()
COOKIES_FILE = os.path.join(tempfile.gettempdir(), "x_cookies.txt")  # Netscape format
download_progress = {}

# ── Persistent download history ───────────────────────────────────────────────
# Lives next to app.py (like .flask_secret_key), not under tempfile.gettempdir()
# — the whole point is remembering a video was already downloaded even long
# after the file itself was deleted, so it can't live somewhere that gets
# wiped by a reboot or an OS /tmp cleanup (a real one hit this app's /tmp
# earlier — see the disk-leak fix in ROADMAP.md).
DOWNLOAD_HISTORY_DB = os.path.join(
    os.path.abspath(os.path.dirname(os.path.realpath(__file__))), "download_history.db"
)


def _download_history_conn():
    # A fresh connection per call rather than one shared across threads —
    # sqlite3 connections aren't safe to share across threads by default, and
    # gunicorn runs 4 request threads here (--worker-class gthread). Opening/
    # closing per call is the standard-safe pattern at this traffic scale.
    conn = sqlite3.connect(DOWNLOAD_HISTORY_DB)
    conn.execute("""CREATE TABLE IF NOT EXISTS downloads (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        url TEXT NOT NULL,
        title TEXT,
        filename TEXT,
        filesize_bytes INTEGER,
        downloaded_at REAL NOT NULL
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_downloads_url ON downloads(url)")
    return conn


def _record_download_history(url, title, filename, filesize_bytes):
    if not url:
        return
    conn = _download_history_conn()
    try:
        conn.execute(
            "INSERT INTO downloads (url, title, filename, filesize_bytes, downloaded_at) VALUES (?,?,?,?,?)",
            (url, title, filename, filesize_bytes, time.time()),
        )
        conn.commit()
    finally:
        conn.close()


def _lookup_download_history(url):
    """Most recent history entry for `url`, or None. Kept as a history (not
    one row per url) so downloading the same video again later — including
    after deleting the file — is still recorded, not silently overwritten."""
    if not url:
        return None
    conn = _download_history_conn()
    try:
        row = conn.execute(
            "SELECT title, filename, filesize_bytes, downloaded_at FROM downloads "
            "WHERE url=? ORDER BY downloaded_at DESC LIMIT 1",
            (url,),
        ).fetchone()
        if not row:
            return None
        return {"title": row[0], "filename": row[1], "filesize_bytes": row[2], "downloaded_at": row[3]}
    finally:
        conn.close()


def _lookup_download_history_bulk(urls):
    """Set of urls (from the input) with at least one history entry — one
    batched query instead of one per result, used to flag search results."""
    urls = [u for u in urls if u]
    if not urls:
        return set()
    conn = _download_history_conn()
    try:
        placeholders = ",".join("?" for _ in urls)
        rows = conn.execute(f"SELECT DISTINCT url FROM downloads WHERE url IN ({placeholders})", urls).fetchall()
        return {r[0] for r in rows}
    finally:
        conn.close()


def _mark_downloaded(results):
    """Mutates `results` in place, adding already_downloaded:bool to each item."""
    seen = _lookup_download_history_bulk([r.get("url") for r in results])
    for r in results:
        r["already_downloaded"] = r.get("url") in seen
    return results


# ── Persistent search history / favorites ──────────────────────────────────
# Same rationale/pattern as download_history.db above: lives next to app.py
# (not tempfile.gettempdir()) so it survives reboots and OS /tmp cleanups.
# Previously this lived only in the browser's localStorage — closing the
# browser on one device meant the history/favorites weren't visible from
# another, and a browser data wipe lost them entirely.
SEARCH_HISTORY_DB = os.path.join(
    os.path.abspath(os.path.dirname(os.path.realpath(__file__))), "search_history.db"
)
HISTORY_MAX = 30  # non-favorite entries kept; favorites are exempt from the cap


def _search_history_conn():
    conn = sqlite3.connect(SEARCH_HISTORY_DB)
    conn.execute("""CREATE TABLE IF NOT EXISTS search_history (
        id TEXT PRIMARY KEY,
        platform TEXT NOT NULL,
        type TEXT,
        query TEXT,
        category TEXT,
        favorite INTEGER NOT NULL DEFAULT 0,
        ts REAL NOT NULL
    )""")
    return conn


def _list_search_history():
    conn = _search_history_conn()
    try:
        rows = conn.execute(
            "SELECT id, platform, type, query, category, favorite, ts FROM search_history ORDER BY ts DESC"
        ).fetchall()
        return [
            {"id": r[0], "platform": r[1], "type": r[2], "query": r[3],
             "category": r[4] or None, "favorite": bool(r[5]), "ts": r[6]}
            for r in rows
        ]
    finally:
        conn.close()


def _prune_search_history(conn):
    """Keeps every favorite plus the HISTORY_MAX most recent non-favorites,
    deleting anything older — mirrors the cap the frontend used to enforce
    itself against localStorage."""
    rows = conn.execute("SELECT id FROM search_history WHERE favorite=0 ORDER BY ts DESC").fetchall()
    stale = [r[0] for r in rows[HISTORY_MAX:]]
    if stale:
        placeholders = ",".join("?" for _ in stale)
        conn.execute(f"DELETE FROM search_history WHERE id IN ({placeholders})", stale)


def _add_search_history(entry):
    """Same platform+type+query+category counts as re-running an existing
    search: it moves to the top (ts bump) instead of duplicating, and keeps
    its existing favorite flag rather than resetting it."""
    platform = entry.get("platform") or ""
    etype = entry.get("type") or ""
    query = entry.get("query") or ""
    category = entry.get("category") or ""
    conn = _search_history_conn()
    try:
        row = conn.execute(
            "SELECT id FROM search_history WHERE platform=? AND type=? AND query=? AND category=?",
            (platform, etype, query, category),
        ).fetchone()
        ts = time.time()
        if row:
            conn.execute("UPDATE search_history SET ts=? WHERE id=?", (ts, row[0]))
        else:
            conn.execute(
                "INSERT INTO search_history (id, platform, type, query, category, favorite, ts) "
                "VALUES (?,?,?,?,?,0,?)",
                (str(uuid.uuid4()), platform, etype, query, category, ts),
            )
        _prune_search_history(conn)
        conn.commit()
    finally:
        conn.close()
    return _list_search_history()


session_state = {"logged_in": False, "username": "", "method": ""}

# ── App-level login (gates the whole app — separate from the X cookie session above) ──
# Credentials come from the environment (set in .env.local, which is gitignored —
# see .env.local.example) rather than being hardcoded, since this repo is public.
APP_USER = os.environ.get("SCRAPPERX_APP_USER", "admin")
APP_PASS = os.environ.get("SCRAPPERX_APP_PASS")
if not APP_PASS:
    print("⚠️  SCRAPPERX_APP_PASS não definida — login do app ficará bloqueado para todos. "
          "Copie .env.local.example para .env.local e defina uma senha.")
_APP_LOGIN_WHITELIST = {"/api/auth/app-login", "/api/auth/app-status", "/api/health"}

# ── Rate limiting for /api/auth/app-login ─────────────────────────────────
# In-memory only — fine for --workers 1 (no cross-process state to share) and
# a reset on server restart is harmless here (worst case: the counter starts
# fresh, not a security hole). No reverse proxy sits in front of gunicorn
# (confirmed via access logs showing real LAN IPs directly), so
# request.remote_addr is the real client IP, not a spoofable header.
_LOGIN_ATTEMPTS = {}       # ip -> [timestamp, ...] of recent failed attempts
_LOGIN_RATE_LIMIT = 5      # max failed attempts...
_LOGIN_RATE_WINDOW = 300   # ...within this many seconds (5 min)


def _login_rate_limited(ip):
    """
    Returns seconds until the next attempt is allowed, or 0 if not currently
    limited. Prunes attempts older than the window as a side effect, so both
    the per-IP list and the dict itself (once a key's list empties out) stay
    naturally bounded to "IPs with a failure in the current window" — no
    separate cleanup job needed.
    """
    now = time.time()
    attempts = [t for t in _LOGIN_ATTEMPTS.get(ip, []) if now - t < _LOGIN_RATE_WINDOW]
    if attempts:
        _LOGIN_ATTEMPTS[ip] = attempts
    else:
        _LOGIN_ATTEMPTS.pop(ip, None)
    if len(attempts) >= _LOGIN_RATE_LIMIT:
        return max(0, int(_LOGIN_RATE_WINDOW - (now - attempts[0])) + 1)
    return 0


@app.before_request
def _require_app_login():
    if request.path.startswith("/api/") and request.path not in _APP_LOGIN_WHITELIST:
        if not session.get("app_logged_in"):
            return jsonify({"error": "Não autenticado."}), 401


@app.route("/api/auth/app-login", methods=["POST"])
def app_login():
    ip = request.remote_addr or "unknown"
    retry_after = _login_rate_limited(ip)
    if retry_after:
        return jsonify({"success": False,
                         "error": f"Muitas tentativas — aguarde {retry_after}s antes de tentar de novo."}), 429

    d = request.json or {}
    if d.get("username") == APP_USER and d.get("password") == APP_PASS:
        _LOGIN_ATTEMPTS.pop(ip, None)   # a correct login clears this IP's failure history
        session.permanent = True   # cookie survives closing the browser (30-day lifetime)
        session["app_logged_in"] = True
        return jsonify({"success": True})
    _LOGIN_ATTEMPTS.setdefault(ip, []).append(time.time())
    return jsonify({"success": False, "error": "Usuário ou senha inválidos."})


@app.route("/api/auth/app-logout", methods=["POST"])
def app_logout():
    session.pop("app_logged_in", None)
    return jsonify({"success": True})


@app.route("/api/auth/app-status")
def app_status():
    return jsonify({"logged_in": bool(session.get("app_logged_in"))})


class _QuietLogger:
    """Suppress all yt-dlp console output."""
    def debug(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


# ── Cookie Import Helpers ────────────────────────────────────────────────────

def find_chrome_cookie_db():
    """Find Chrome/Chromium/Edge cookie database on Linux, Mac, Windows"""
    home = Path.home()
    candidates = [
        # Linux Chrome
        home / ".config/google-chrome/Default/Cookies",
        home / ".config/google-chrome-beta/Default/Cookies",
        home / ".config/chromium/Default/Cookies",
        # Linux Edge
        home / ".config/microsoft-edge/Default/Cookies",
        # Mac Chrome
        home / "Library/Application Support/Google/Chrome/Default/Cookies",
        home / "Library/Application Support/Chromium/Default/Cookies",
        # Mac Edge
        home / "Library/Application Support/Microsoft Edge/Default/Cookies",
        # Windows Chrome
        home / "AppData/Local/Google/Chrome/User Data/Default/Network/Cookies",
        home / "AppData/Local/Google/Chrome/User Data/Default/Cookies",
        # Windows Edge
        home / "AppData/Local/Microsoft/Edge/User Data/Default/Network/Cookies",
    ]
    for p in candidates:
        if p.exists():
            return str(p)
    return None


def find_firefox_cookie_db():
    """Find Firefox cookie database"""
    home = Path.home()
    profiles = [
        home / ".mozilla/firefox",
        home / "snap/firefox/common/.mozilla/firefox",   # Ubuntu snap
        home / "Library/Application Support/Firefox/Profiles",
        home / "AppData/Roaming/Mozilla/Firefox/Profiles",
    ]
    for base in profiles:
        if base.exists():
            for db in base.rglob("cookies.sqlite"):
                return str(db)
    return None


def extract_x_cookies_from_chrome(db_path):
    """Extract x.com/twitter.com cookies from Chrome SQLite DB"""
    tmp = db_path + ".tmp_copy"
    shutil.copy2(db_path, tmp)  # Copy because Chrome may lock the file
    
    try:
        conn = sqlite3.connect(tmp)
        cur = conn.cursor()
        
        # Try new schema (Cookies table with host_key)
        try:
            cur.execute("""
                SELECT host_key, name, value, path, expires_utc, is_secure, is_httponly, encrypted_value
                FROM cookies
                WHERE host_key LIKE '%.x.com' OR host_key LIKE '%.twitter.com'
                   OR host_key = 'x.com' OR host_key = 'twitter.com'
            """)
            rows = cur.fetchall()
        except Exception:
            rows = []
        
        conn.close()
        
        if not rows:
            return False, "Nenhum cookie do X encontrado no Chrome. Certifique-se de estar logado no X no Chrome."
        
        # Try to decrypt (Linux: no encryption by default; Mac/Win: needs keychain)
        cookies_text = ["# Netscape HTTP Cookie File\n# https://curl.se/docs/http-cookies.html\n"]
        count = 0
        for host, name, value, path, expires_utc, secure, httponly, enc_value in rows:
            # On Linux, value is usually plain text
            if not value and enc_value:
                # Try simple decryption for Linux (v10 prefix = AES-128-CBC with fixed key)
                try:
                    import base64
                    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
                    from cryptography.hazmat.backends import default_backend
                    key = b'peanuts' + b'\x00' * 9  # Linux Chrome default key (simplified)
                    # Actual Linux key: PBKDF2 with 'peanuts' and salt 'saltysalt'
                    enc = enc_value
                    if enc[:3] == b'v10':
                        enc = enc[3:]
                        # pad key
                        import hashlib
                        dk = hashlib.pbkdf2_hmac('sha1', b'peanuts', b'saltysalt', 1, dklen=16)
                        iv = b' ' * 16
                        cipher = Cipher(algorithms.AES(dk), modes.CBC(iv), backend=default_backend())
                        dec = cipher.decryptor()
                        raw = dec.update(enc) + dec.finalize()
                        value = raw[:-raw[-1]].decode('utf-8', errors='ignore')
                except Exception:
                    value = ""  # Skip if can't decrypt

            if not value:
                continue
            
            # Chrome stores expires as microseconds since Jan 1, 1601
            # Convert to Unix timestamp (seconds since Jan 1, 1970)
            if expires_utc > 0:
                unix_exp = (expires_utc - 11644473600000000) // 1000000
            else:
                unix_exp = 0
            
            domain = host if host.startswith(".") else "." + host
            secure_str = "TRUE" if secure else "FALSE"
            
            cookies_text.append(
                f"{domain}\tTRUE\t{path}\t{secure_str}\t{unix_exp}\t{name}\t{value}\n"
            )
            count += 1
        
        if count == 0:
            return False, "Cookies encontrados mas não foi possível ler os valores (podem estar criptografados). Tente exportar manualmente."
        
        with open(COOKIES_FILE, "w") as f:
            f.writelines(cookies_text)
        
        return True, f"{count} cookies importados do Chrome."
    
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def extract_x_cookies_from_firefox(db_path):
    """Extract x.com cookies from Firefox SQLite DB"""
    tmp = db_path + ".tmp_copy"
    shutil.copy2(db_path, tmp)
    
    try:
        conn = sqlite3.connect(tmp)
        cur = conn.cursor()
        cur.execute("""
            SELECT host, name, value, path, expiry, isSecure, isHttpOnly
            FROM moz_cookies
            WHERE host LIKE '%.x.com' OR host LIKE '%.twitter.com'
               OR host = 'x.com' OR host = 'twitter.com'
        """)
        rows = cur.fetchall()
        conn.close()
        
        if not rows:
            return False, "Nenhum cookie do X encontrado no Firefox. Certifique-se de estar logado no X no Firefox."
        
        cookies_text = ["# Netscape HTTP Cookie File\n"]
        count = 0
        for host, name, value, path, expiry, secure, httponly in rows:
            domain = host if host.startswith(".") else "." + host
            secure_str = "TRUE" if secure else "FALSE"
            cookies_text.append(f"{domain}\tTRUE\t{path}\t{secure_str}\t{expiry}\t{name}\t{value}\n")
            count += 1
        
        with open(COOKIES_FILE, "w") as f:
            f.writelines(cookies_text)
        
        return True, f"{count} cookies importados do Firefox."
    
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def extract_x_cookies_via_ytdlp(browser):
    """Use yt-dlp to extract x.com cookies from a browser (handles encryption/keyring)"""
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": True,
        "logger": _QuietLogger(),
        "cookiesfrombrowser": (browser,),
        "cookiefile": COOKIES_FILE,
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            try:
                ydl.extract_info("https://x.com/", download=False)
            except Exception:
                pass
    except Exception as e:
        return False, str(e)

    if os.path.exists(COOKIES_FILE):
        cookies = load_cookies_dict()
        if cookies.get("auth_token"):
            return True, f"Cookies extraídos via yt-dlp do {browser.capitalize()}."
        return False, "Cookies exportados mas sem token de autenticação. Verifique se está logado no X nesse navegador."
    return False, "Nenhum cookie foi salvo pelo yt-dlp."


def import_cookies_from_text(cookies_text):
    """Import cookies from pasted Netscape-format or JSON text"""
    text = cookies_text.strip()
    
    # Try JSON array (from browser extension like EditThisCookie / Cookie-Editor)
    if text.startswith("["):
        try:
            cookies = json.loads(text)
            lines = ["# Netscape HTTP Cookie File\n"]
            count = 0
            for c in cookies:
                domain = c.get("domain", ".x.com")
                if not domain.startswith("."):
                    domain = "." + domain
                secure = "TRUE" if c.get("secure", False) else "FALSE"
                expires = int(c.get("expirationDate", c.get("expires", 0)) or 0)
                path = c.get("path", "/")
                name = c.get("name", "")
                value = c.get("value", "")
                if name and value:
                    lines.append(f"{domain}\tTRUE\t{path}\t{secure}\t{expires}\t{name}\t{value}\n")
                    count += 1
            if count == 0:
                return False, "Nenhum cookie válido encontrado no JSON."
            with open(COOKIES_FILE, "w") as f:
                f.writelines(lines)
            return True, f"{count} cookies importados via JSON."
        except Exception as e:
            return False, f"Erro ao parsear JSON: {e}"
    
    # Try Netscape format (already formatted)
    if "Netscape HTTP Cookie File" in text or "\t" in text:
        # Validate it has x.com cookies
        if "x.com" not in text and "twitter.com" not in text:
            return False, "Arquivo de cookies não contém cookies do X/Twitter."
        with open(COOKIES_FILE, "w") as f:
            if not text.startswith("# Netscape"):
                f.write("# Netscape HTTP Cookie File\n")
            f.write(text)
        # Count valid lines
        count = sum(1 for l in text.splitlines() if l and not l.startswith("#") and "\t" in l)
        return True, f"{count} cookies importados (formato Netscape)."
    
    return False, "Formato não reconhecido. Cole cookies em formato JSON (Cookie-Editor) ou Netscape."


def validate_cookies():
    """
    Test if cookies still work. `account/verify_credentials.json` — X's classic
    validation endpoint — now returns 404 ("that page does not exist") even for
    perfectly valid sessions (confirmed: the same cookies succeed at the real
    media-upload INIT call the tweet-publishing feature depends on). So probe
    with that INIT call instead — total_bytes=1 keeps the reserved upload trivial,
    and it reflects what actually matters (can this session publish a tweet).
    """
    if not os.path.exists(COOKIES_FILE):
        return False, "Arquivo de cookies não encontrado."

    cookies = load_cookies_dict()
    auth_token = cookies.get("auth_token", "")

    if not auth_token:
        return False, "Cookie auth_token não encontrado. Faça login novamente no X e reimporte os cookies."

    session = _build_x_session(cookies)
    try:
        resp = session.post(_UPLOAD_URL, data={
            "command": "INIT", "total_bytes": 1,
            "media_type": "video/mp4", "media_category": "tweet_video",
        }, timeout=10)
        if resp.status_code == 202:
            return True, "Cookies válidos — login confirmado!"
        if resp.status_code == 401:
            return False, "Sessão expirada. Faça login novamente no X e reimporte os cookies."
        if resp.status_code == 403:
            return False, "Acesso negado (403). Cookies podem estar corrompidos ou expirados."
        return False, f"Cookies inválidos (HTTP {resp.status_code})."
    except Exception as e:
        return False, f"Erro de validação: {e}"


# ── Search ───────────────────────────────────────────────────────────────────

def build_ydl_opts(extra=None, url=None):
    # _QuietLogger suppresses ERROR:/WARNING: lines that quiet=True doesn't catch
    opts = {"quiet": True, "no_warnings": True, "ignoreerrors": True,
            "logger": _QuietLogger()}
    if os.path.exists(COOKIES_FILE):
        opts["cookiefile"] = COOKIES_FILE
    if url and "pornhub.com" in url:
        # yt-dlp's default request stack gets a 403 from Pornhub (TLS-fingerprint-based
        # block) — impersonating a real Chrome TLS handshake via curl_cffi bypasses it.
        # The Python API needs an ImpersonateTarget object, not the CLI's plain string.
        from yt_dlp.networking.impersonate import ImpersonateTarget
        opts["impersonate"] = ImpersonateTarget.from_str("chrome")
    if url and "anyporn.com" in url:
        # No dedicated yt-dlp extractor — the generic one resolves the page's
        # JSON-LD `contentUrl` to the real CDN host (ahcdn.com), but drops the
        # Referer it used for the first hop when following that redirect,
        # and the CDN 403s without one. Confirmed with curl: the same CDN URL
        # works fine with `Referer: https://anyporn.com/...` and 403s without
        # any Referer at all, regardless of User-Agent.
        opts["http_headers"] = {"Referer": "https://anyporn.com/"}
    if extra:
        opts.update(extra)
    return opts


def load_cookies_dict():
    """Load cookies from Netscape file into a dict for requests"""
    cookies = {}
    if not os.path.exists(COOKIES_FILE):
        return cookies
    with open(COOKIES_FILE) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) >= 7:
                cookies[parts[5]] = parts[6]
    return cookies


BEARER = "AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs%3D1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA"


def _build_x_session(cookies):
    import requests as req
    s = req.Session()
    s.cookies.update(cookies)
    s.headers.update({
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Authorization": f"Bearer {BEARER}",
        "X-Csrf-Token": cookies.get("ct0", ""),
        "X-Twitter-Auth-Type": "OAuth2Session",
        "X-Twitter-Active-User": "yes",
        "Referer": "https://x.com/",
        "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8",
    })
    return s


def _parse_tweet_object(tweet_raw, users_map=None):
    """Parse a tweet dict (v1.1 embedded user or v2 adaptive users_map)."""
    tweet_id = tweet_raw.get("id_str", "")
    # v1.1: user embedded directly; v2 adaptive: lookup by user_id_str
    if "user" in tweet_raw:
        user = tweet_raw["user"]
    elif users_map:
        uid = tweet_raw.get("user_id_str", "")
        user = users_map.get(uid, {})
    else:
        user = {}
    screen_name = user.get("screen_name", "unknown")
    text = tweet_raw.get("full_text", tweet_raw.get("text", ""))

    extended = tweet_raw.get("extended_entities", {}).get("media", [])
    media_list = tweet_raw.get("entities", {}).get("media", [])
    all_media = extended or media_list
    has_video = any(m.get("type") in ("video", "animated_gif") for m in all_media)
    if not has_video:
        return None

    thumbnail, duration = "", 0
    for m in all_media:
        if m.get("type") in ("video", "animated_gif"):
            thumbnail = m.get("media_url_https", "")
            duration = m.get("video_info", {}).get("duration_millis", 0) / 1000
            break

    # Structured entity, not a regex over `text` — avoids false positives from
    # URLs/mentions that happen to contain a "#", and matches what X itself
    # considers a hashtag for that tweet. Present (possibly empty) only for X
    # results — the frontend uses that to gate the clickable username/hashtag
    # UI, which doesn't make sense for the other platforms.
    hashtags = [h["text"] for h in tweet_raw.get("entities", {}).get("hashtags", []) if h.get("text")]

    return {
        "id": tweet_id,
        "url": f"https://x.com/{screen_name}/status/{tweet_id}",
        "title": text[:120] + ("..." if len(text) > 120 else ""),
        "uploader": user.get("name", screen_name),
        "uploader_id": screen_name,
        "duration": int(duration),
        "thumbnail": _tw_thumb_url(thumbnail),
        "view_count": tweet_raw.get("view_count", 0),
        "like_count": tweet_raw.get("favorite_count", 0),
        "hashtags": hashtags,
    }


def twitter_api_search(query, count=20):
    """Search tweets with videos — tries v1.1 then v2 adaptive endpoints."""
    cookies = load_cookies_dict()
    if not cookies.get("auth_token"):
        return [], "Cookie auth_token não encontrado. Faça login novamente."

    session = _build_x_session(cookies)
    base_params = {
        "q": query,
        "count": count,
        "tweet_mode": "extended",
        "result_type": "recent",
        "include_entities": "true",
        "include_ext_media_availability": "true",
    }

    endpoints = [
        ("https://x.com/i/api/1.1/search/tweets.json", {}),
        ("https://x.com/i/api/2/search/adaptive.json",
         {"cards_platform": "Web-12", "include_cards": "1"}),
    ]

    data = None
    last_err = None
    for url, extra_params in endpoints:
        params = {**base_params, **extra_params}
        try:
            resp = session.get(url, params=params, timeout=15)
            body = resp.text.strip() if resp.text else ""
            if resp.status_code == 403:
                last_err = "Acesso negado (403) — cookies expirados ou inválidos."
                continue
            if resp.status_code == 401:
                last_err = "Não autorizado (401) — reimporte os cookies."
                continue
            if resp.status_code != 200:
                last_err = f"HTTP {resp.status_code} de {url}"
                print(f"Search {url} → {resp.status_code}: {body[:200]}")
                continue
            if not body:
                last_err = f"Resposta vazia de {url}"
                print(f"Search {url} → resposta vazia (status 200)")
                continue
            data = resp.json()
            print(f"Search OK via {url} (keys: {list(data.keys())[:5]})")
            break
        except Exception as e:
            last_err = str(e)
            print(f"Search {url} → erro: {e}")

    if data is None:
        return [], last_err or "Todos os endpoints de busca falharam."

    results = []
    try:
        # v1.1 format: {"statuses": [...]}
        if "statuses" in data:
            for tweet_raw in data["statuses"]:
                item = _parse_tweet_object(tweet_raw)
                if item:
                    results.append(item)
        # v2 adaptive format: {"globalObjects": {"tweets":{}, "users":{}}}
        elif "globalObjects" in data:
            tweets_map = data["globalObjects"].get("tweets", {})
            users_map  = data["globalObjects"].get("users", {})
            for tweet_raw in tweets_map.values():
                item = _parse_tweet_object(tweet_raw, users_map)
                if item:
                    results.append(item)
        results.sort(key=lambda x: int(x["id"]) if x["id"].isdigit() else 0, reverse=True)
    except Exception as e:
        print(f"Parse error: {e}")

    return results, None


def twitter_api_user_media(username, count=20):
    """Get media tweets from a user via the adaptive search API."""
    uname = username.lstrip("@")
    return twitter_api_search(f"from:{uname} filter:videos", count)


# ── Selenium persistent-session scraper ──────────────────────────────────────
#
# One Chrome instance stays open between requests so pagination genuinely
# continues from where the user left off — no re-scraping, no duplicates.

import atexit

_SS = {           # active scrape session (one at a time — personal tool)
    "id": None, "driver": None, "seen_ids": set(),   # dedup by tweet ID
    "need_video_check": False, "duration_filter": "any", "finished": False,
    "scroll_count": 0, "no_new_streak": 0, "last_used": 0,
    "url": None, "type": None,   # kept so a crashed session can be reopened and
                                  # resumed (see _is_transient_browser_error)
}
_SS_TIMEOUT  = 600   # seconds before an idle session is considered stale
_SS_MAX_SCROLL = 60  # absolute scroll limit per session

# ── yt-dlp site session (XHamster / XVideos / Pornhub) ───────────────────────
# page: next page to fetch. XHamster/Pornhub 1-based, XVideos 0-based (both stored as-is).
# One independent slot per site (not a single shared dict) — "buscar em tudo"
# searches all three sequentially in the same request cycle, and a shared slot
# would have each site's search silently evict the previous one's session,
# making "carregar mais" permanently broken for whichever two sites didn't run
# last. Each slot is looked up by search_id, so cross-site lookups stay O(3).
def _new_site_ss():
    return {
        "id": None, "site": None, "query": None,
        "page": 1, "sort": "relevance", "duration": "any", "category": "straight",
        "seen_ids": set(),   # dedup across pages — some sites (e.g. Pornhub category
                             # browsing) repeat a handful of promoted items per page
        "empty_streak": 0,   # consecutive pages that scraped fine but had 0 new
                             # ids after dedup — see has_more logic in /api/search/more
        "finished": False, "last_used": 0,
    }


_SITE_SS = {site: _new_site_ss() for site in ("xhamster", "xvideos", "pornhub", "xnxx", "tnaflix", "redtube", "youporn", "tube8", "thumbzilla", "eporner", "youjizz", "nuvid", "hellporno", "anyporn", "anysex", "hclips")}
_SITE_SS_TIMEOUT = 600

# ── xFree session (Selenium — both home and search load/paginate via client-side
# infinite scroll hitting a Cloudflare-gated JSON API that plain HTTP requests can't
# reach, so results are scrolled into the DOM by a real browser instead). Category
# (straight/gay/trans/all) is set by loading its dedicated route before searching —
# it's Vuex state, not a query param, so it must be set via real navigation. ──
_XF_SS = {
    "id": None, "driver": None, "seen_ids": set(),
    "duration": "any", "finished": False,
    "scroll_count": 0, "no_new_streak": 0, "last_used": 0,
    "category": "straight", "query": "",   # kept so a crashed session can be
                                            # reopened and resumed
}
_XF_SS_TIMEOUT    = 600
_XF_SS_MAX_SCROLL = 40

_XF_CATEGORY_PATH = {"straight": "/", "gay": "/gay", "trans": "/trans", "all": "/all"}


class _NoResultsError(Exception):
    """A Selenium search that legitimately found nothing (or needs a fresh X
    login) — as opposed to the browser/chromedriver crashing, which is the
    retryable case _is_transient_browser_error()/the search routes handle."""


# Substrings seen in real crashes so far: chromedriver dying mid-session leaves
# Selenium unable to reach it ("Connection refused" on its local control port —
# see README's "Robust cleanup of stuck processes" section) or the tab itself
# crashing under memory pressure. Matched case-insensitively against str(exc).
_TRANSIENT_BROWSER_ERRORS = (
    "connection refused", "tab crashed", "errno 5", "chrome not reachable",
    "session not created", "invalid session id", "disconnected",
    "no such window", "target window already closed", "broken pipe",
    "connection aborted", "remote end closed connection", "connection reset",
)

_BROWSER_RETRY_ATTEMPTS = 4  # 1 initial try + 3 retries with a fresh Chrome session


# ── Scraper health: alert when a scraper silently stops returning results ────
# A raised exception (network error, HTML parse error, Selenium crash) already
# surfaces immediately as an error message — that's not the gap. The dangerous
# case is *silent*: the request "succeeds" (200 OK, no exception) but the
# parser extracts nothing, because the target site changed its HTML/JSON shape
# out from under a brittle selector/key path. A single zero-result search is
# normal (a rare query, a momentarily empty page); several IN A ROW on an
# endpoint that should reliably have content (a category/home feed, not an
# arbitrary keyword search) is the actual signal something broke. Restricted
# to home/category-browse calls specifically to avoid false positives from
# genuinely narrow keyword searches returning zero legitimately.
_SCRAPER_HEALTH = {}
_SCRAPER_ZERO_ALERT_THRESHOLD = 5   # consecutive zero-result home/category calls before the first alert
_SCRAPER_ZERO_ALERT_REPEAT    = 10  # re-alert every N further consecutive failures, so a long-broken
                                     # scraper isn't spammed every call but also isn't forgotten


def _record_scraper_outcome(platform, got_results, context=""):
    h = _SCRAPER_HEALTH.setdefault(platform, {"zero_streak": 0, "last_alert_streak": 0})
    if got_results:
        h["zero_streak"] = 0
        h["last_alert_streak"] = 0
        return
    h["zero_streak"] += 1
    streak = h["zero_streak"]
    first_alert  = streak == _SCRAPER_ZERO_ALERT_THRESHOLD
    repeat_alert = streak > _SCRAPER_ZERO_ALERT_THRESHOLD and (streak - h["last_alert_streak"]) >= _SCRAPER_ZERO_ALERT_REPEAT
    if first_alert or repeat_alert:
        h["last_alert_streak"] = streak
        print(f"[PARSER-ALERT] platform={platform} zero_result_streak={streak} context={context!r} — "
              f"{_SCRAPER_ZERO_ALERT_THRESHOLD}+ buscas seguidas sem nenhum resultado num endpoint que "
              f"deveria sempre ter conteúdo. Provável mudança no HTML/JSON do site (parser quebrado) "
              f"ou o site fora do ar — vale checar manualmente.")


def _is_transient_browser_error(exc):
    """True if `exc` looks like a dead/crashed Chrome or chromedriver — worth
    silently retrying with a fresh session instead of surfacing a raw Python
    exception to the user."""
    return any(marker in str(exc).lower() for marker in _TRANSIENT_BROWSER_ERRORS)


_SITE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
    "Accept": "text/html,application/xhtml+xml,*/*;q=0.9",
}

# ── XHamster sort/duration param maps ────────────────────────────────────────
# sort values accepted by xhamster.com: relevance | newest | views | best | longest
_XH_SORT = {
    "relevance": "",
    "newest":    "newest",
    "views":     "views",
    "best":      "best",
    "longest":   "longest",
}

# ── XVideos sort param map ────────────────────────────────────────────────────
# sort values: relevance | uploaddate | rating | length
_XV_SORT = {
    "relevance": "",
    "newest":    "uploaddate",
    "views":     "rating",
    "best":      "rating",
    "longest":   "length",
}

# ── Orientation → URL prefix (XHamster and XVideos both use the same scheme:
# a plain path prefix in front of the normal search/browse URL). ──────────────
_XH_CATEGORY_PATH = {"straight": "", "gay": "/gay", "trans": "/shemale"}
_XV_CATEGORY_PATH = {"straight": "", "gay": "/gay", "trans": "/shemale"}


def _scrape_xhamster(query, page=1, sort="relevance", category="straight"):
    """
    Scrape one page of XHamster results (~46-51 videos per page, 1-based).
    query=''/None → home/channel feed for the category (e.g. /gay, /shemale).
    category: straight | gay | trans. Returns (results_list, error_or_None).
    """
    import re, json, urllib.parse, requests
    from html import unescape

    if query and query.startswith(_XH_CREATOR_PREFIX):
        return _scrape_xhamster_creator(query[len(_XH_CREATOR_PREFIX):], page=page, sort=sort)

    prefix = _XH_CATEGORY_PATH.get(category, "")

    if query:
        params = {"page": page}
        sort_val = _XH_SORT.get(sort, "")
        if sort_val:
            params["sort"] = sort_val
        qs = urllib.parse.urlencode(params)
        url = f"https://xhamster.com{prefix}/search/{urllib.parse.quote(query)}?{qs}"
    else:
        url = f"https://xhamster.com{prefix}/?page={page}" if prefix else f"https://xhamster.com/?page={page}"

    try:
        r = requests.get(url, headers=_SITE_HEADERS, timeout=20)
        r.raise_for_status()
    except Exception as ex:
        return [], f"Erro ao acessar XHamster: {ex}"

    m = re.search(r"window\.initials\s*=\s*(\{.+?\});\s*</script>", r.text, re.DOTALL)
    if not m:
        return [], "Não foi possível extrair dados do XHamster."
    try:
        data = json.loads(m.group(1))
    except Exception:
        return [], "Erro ao interpretar JSON do XHamster."

    # Search results live under searchResult; home/channel feeds live under
    # layoutPage.videoListProps — same item shape either way.
    items = (
        data.get("searchResult", {}).get("videoThumbProps")
        or data.get("layoutPage", {}).get("videoListProps", {}).get("videoThumbProps")
        or []
    )
    results = []
    for e in items:
        vid_url = e.get("pageURL", "")
        if not vid_url:
            continue
        results.append({
            "id":          str(e.get("id", "")),
            "url":         vid_url,
            "title":       unescape(e.get("title") or "Vídeo"),
            "uploader":    "",
            "uploader_id": "",
            "duration":    int(e.get("duration") or 0),
            "thumbnail":   e.get("imageURL") or e.get("thumbURL") or "",
            "view_count":  int(e.get("views") or 0),
            "like_count":  0,
        })

    # XHamster's default "relevance" ranking pins a handful of heavily-promoted
    # premium videos (huge view counts, e.g. VIP4K/CoupleForFun2023-style channels)
    # near the top of almost every search, regardless of the query — making
    # different keywords look like they return "the same" results. Re-rank so
    # videos whose title actually matches the query come first (stable sort
    # keeps XHamster's original relative order as a tiebreaker).
    if sort == "relevance" and query.strip():
        q_words = [w for w in re.findall(r"\w+", query.lower()) if len(w) >= 2]
        if q_words:
            def _relevance(r):
                title = r["title"].lower()
                return sum(1 for w in q_words if w in title)
            results.sort(key=_relevance, reverse=True)

    return results, None


# ── XHamster creators / channels ─────────────────────────────────────────────
# A creator's (or channel's) own video list, reached through the normal search
# plumbing: /api/search with platform=xhamster, type="creator", query=<slug or
# URL> is rewritten to query="creator:<slug>", which _scrape_xhamster hands to
# _scrape_xhamster_creator. Riding on the query string (instead of a new
# parameter) keeps /api/search/more, the dedup/empty-streak logic and the search
# history working for it with no changes of their own.
_XH_CREATOR_PREFIX = "creator:"
_XH_ENTITY_RE = r"/(creators|channels)/([A-Za-z0-9._~%-]+)"


def _xh_parse_entity(text):
    """'https://br.xhamster.com/creators/alice-lima/newest/2' | 'alice-lima' |
    'channels/brazzers' | 'users/profiles/name' → (kind, slug), or (None, None)."""
    import re
    text = (text or "").strip()
    path = "/" + text.lstrip("/")
    m = re.search(_XH_ENTITY_RE, path) or re.search(r"/(users)/(?:profiles/)?([A-Za-z0-9._~%-]+)", path)
    if m:
        return m.group(1), m.group(2)
    if re.fullmatch(r"[A-Za-z0-9._~%-]+", text):
        return "creators", text
    return None, None


def _scrape_xhamster_creator(entity, page=1, sort="relevance"):
    """One page of a creator's/channel's videos (46-48 per page, 1-based).
    Creators and channels use /<kind>/<slug>[/newest][/<page>]. Users use
    /users/<slug>/videos[/<page>]. "newest" is the
    default because the site's default ('rated') ordering only exposes ~11 of the
    ~19 pages of the same creator (confirmed live). Returns (results, error)."""
    import re, json, requests
    from html import unescape

    kind, slug = _xh_parse_entity(entity)
    if not slug:
        return [], "Criador inválido — informe a URL do perfil ou o nome (ex: alice-lima)."
    url = f"https://xhamster.com/{kind}/{slug}"
    if kind == "users":
        url += "/videos"
    elif sort in ("relevance", "newest", ""):
        url += "/newest"
    if page > 1:
        url += f"/{page}"
    try:
        r = requests.get(url, headers=_SITE_HEADERS, timeout=20)
    except Exception as ex:
        return [], f"Erro ao acessar XHamster: {ex}"
    if r.status_code == 404:
        # Past the last page the site answers 404 (with a "popular videos" page
        # body that must not be mistaken for results). On page 1 it means the
        # creator doesn't exist.
        return [], (None if page > 1 else "Criador não encontrado no XHamster.")
    try:
        r.raise_for_status()
    except Exception as ex:
        return [], f"Erro ao acessar XHamster: {ex}"

    m = re.search(r"window\.initials\s*=\s*(\{.+?\});\s*</script>", r.text, re.DOTALL)
    if not m:
        return [], "Não foi possível extrair dados do XHamster."
    try:
        data = json.loads(m.group(1))
    except Exception:
        return [], "Erro ao interpretar JSON do XHamster."

    # Creators keep the paged list under trendingVideoSectionComponent, channels
    # under layoutPage.videoListProps (like the home feed) — the other lists on
    # the page (moments, "newest" teaser, popular...) are extras, not the page.
    items = (
        data.get("videoListComponent", {}).get("videoThumbProps") if kind == "users" else None
    ) or (
        data.get("trendingVideoSectionComponent", {}).get("videoListProps", {}).get("videoThumbProps")
        or data.get("layoutPage", {}).get("videoListProps", {}).get("videoThumbProps")
        or []
    )
    results = []
    for e in items:
        vid_url = e.get("pageURL", "")
        if not vid_url:
            continue
        results.append({
            "id":          str(e.get("id", "")),
            "url":         vid_url,
            "title":       unescape(e.get("title") or "Vídeo"),
            "uploader":    "",
            "uploader_id": "",
            "duration":    int(e.get("duration") or 0),
            "thumbnail":   e.get("imageURL") or e.get("thumbURL") or "",
            "view_count":  int(e.get("views") or 0),
            "like_count":  0,
        })
    return results, None


# ── XHamster account (needed only for the "Inscrições" list) ─────────────────
# The subscriptions page is per-account, so it needs the user's xhamster.com
# session cookies — pasted once in the UI, kept in a 0600 file next to app.py
# (not /tmp: it should survive a reboot) and never sent anywhere but xhamster.com.
_XH_COOKIES_FILE = os.path.join(
    os.path.abspath(os.path.dirname(os.path.realpath(__file__))), ".xh_cookies.json"
)


def _xh_load_cookies():
    try:
        with open(_XH_COOKIES_FILE) as f:
            c = json.load(f)
        return c if isinstance(c, dict) else {}
    except Exception:
        return {}


def _xh_parse_cookies_text(text):
    """Accepts a Cookie-Editor-style JSON array, a Netscape cookies.txt, or a raw
    'name=value; name2=value2' header string. Returns {name: value} for
    xhamster.com only (cookies of other domains in a pasted export are dropped)."""
    text = (text or "").strip()
    out = {}
    if text.startswith("["):
        try:
            for c in json.loads(text):
                dom = (c.get("domain") or "xhamster.com")
                if "xhamster" in dom and c.get("name") and c.get("value") is not None:
                    out[c["name"]] = str(c["value"])
        except Exception:
            return {}
        return out
    if "\t" in text:
        for line in text.splitlines():
            parts = line.split("\t")
            if len(parts) >= 7 and "xhamster" in parts[0] and not line.startswith("# "):
                out[parts[5]] = parts[6].strip()
        return out
    for piece in text.replace("\n", ";").split(";"):
        if "=" in piece:
            k, v = piece.split("=", 1)
            if k.strip():
                out[k.strip()] = v.strip()
    return out


def _xh_get_initials(url, cookies):
    import re, requests
    r = requests.get(url, headers=_SITE_HEADERS, cookies=cookies, timeout=20)
    r.raise_for_status()
    m = re.search(r"window\.initials\s*=\s*(\{.+?\});\s*</script>", r.text, re.DOTALL)
    if not m:
        raise ValueError("window.initials não encontrado")
    return json.loads(m.group(1))


_XH_NAME_KEYS = ("name", "title", "channelName", "pornstarName", "modelName", "userName", "displayName")
_XH_URL_KEYS = ("pageURL", "pageUrl", "url", "link", "href", "channelURL", "profileURL", "profileUrl")
_XH_THUMB_KEYS = ("thumbURL", "thumbUrl", "avatarURL", "avatarUrl", "imageURL", "imageUrl", "siteLogoURL", "avatar")


def _xh_extract_entities(node, only_subscribed, out, depth=0):
    """Walk a window.initials subtree collecting creator/channel entries: any
    dict carrying a /creators/<slug> or /channels/<slug> URL plus a name.
    With only_subscribed, require the site's own `subscribed: true` flag (found
    on the dict itself or inside its subscription*-model child) so the "suggested
    channels" sections the page also renders don't leak in."""
    import re
    if depth > 14:
        return
    if isinstance(node, dict):
        url = next((node[k] for k in _XH_URL_KEYS if isinstance(node.get(k), str)
                    and re.search(_XH_ENTITY_RE + r"/?$", node[k].split("?")[0])), None)
        name = next((node[k] for k in _XH_NAME_KEYS if isinstance(node.get(k), str) and node[k].strip()), None)
        if url and name:
            flag = node.get("subscribed")
            for k, v in node.items():
                if isinstance(v, dict) and "subscri" in k.lower() and "subscribed" in v:
                    flag = v["subscribed"]
            if not only_subscribed or flag is True:
                kind, slug = _xh_parse_entity(url)
                if slug:
                    thumb = next((node[k] for k in _XH_THUMB_KEYS if isinstance(node.get(k), str) and node[k]), "")
                    out.setdefault((kind, slug), {
                        "kind": kind, "slug": slug, "name": name.strip(), "url": url,
                        "thumbnail": thumb,
                        "video_count": int(node.get("videoCount") or node.get("videosCount") or 0),
                    })
        for v in node.values():
            _xh_extract_entities(v, only_subscribed, out, depth + 1)
    elif isinstance(node, list):
        for v in node:
            _xh_extract_entities(v, only_subscribed, out, depth + 1)


def _xh_fetch_subscriptions(cookies):
    """Returns (creators, error, diag, authorized). `diag` is a short description of the page
    structure, only filled when nothing could be extracted from an authorized
    page — the real logged-in markup couldn't be inspected when this was written
    (no account available), so a mismatch needs to be diagnosable from the UI."""
    try:
        data = _xh_get_initials("https://xhamster.com/my/subscriptions", cookies)
    except Exception as ex:
        return [], f"Erro ao acessar a página de inscrições do XHamster: {ex}", None, False
    page = data.get("subscriptionsPageComponent") or {}
    if not page.get("isUserAuthorized"):
        return [], "Sessão do XHamster inválida ou expirada — cole os cookies de novo.", None, False

    found = {}
    _xh_extract_entities(data, True, found)
    if not found:
        # Fallback: everything inside the subscriptions component itself (entries
        # there are subscribed by definition even if no explicit flag is present).
        _xh_extract_entities(page, False, found)
    # Other tabs of the same page (e.g. creators vs channels), if the page links them.
    try:
        hrefs = []
        for tab in (page.get("headerFiltersTabs", {}).get("tabItems") or []):
            h = (tab.get("link") or {}).get("href") if isinstance(tab, dict) else None
            if h and "subscriptions" in h and h not in hrefs:
                hrefs.append(h)
        for h in hrefs[:5]:
            if not h.startswith("http"):
                h = "https://xhamster.com" + h
            if h.split("?")[0].rstrip("/") == "https://xhamster.com/my/subscriptions":
                continue
            try:
                sub = _xh_get_initials(h, cookies)
            except Exception:
                continue
            n = {}
            _xh_extract_entities(sub, True, n)
            if not n:
                _xh_extract_entities(sub.get("subscriptionsPageComponent") or {}, False, n)
            for k, v in n.items():
                found.setdefault(k, v)
    except Exception:
        pass

    creators = sorted(found.values(), key=lambda e: e["name"].lower())
    if creators:
        return creators, None, None, True
    diag = "chaves: " + ", ".join(list(data.keys())[:12]) + " | subscriptionsPageComponent: " + ", ".join(list(page.keys())[:12])
    return [], "Nenhuma inscrição encontrada nessa conta.", diag, True


# ── XHamster video page ("página do vídeo" in the UI) ────────────────────────
# Clicking an XHamster result's title opens that video centered (paused) with the
# site's own "related videos" list under it. This returns the video's own details
# plus the related list; the in-browser player URL comes from the existing
# /api/preview, and downloads go through the usual /api/formats + /api/download.
# The page embeds the first 11 related items; the rest come from the site's own
# paging API, GET /api/front/video/related?videoId=<id>&page=<n>&params=<json>
# (reproduced in /api/xhamster/related below). Observed live: page 1 is just
# the embedded batch again (re-ranked), pages 2..maxPages (8 here) return ~26-30
# NEW items each (~199 distinct in total), anything past maxPages is empty. It
# needs no cookies, Referer or CSRF header — only `videoId`, `page` and a `params`
# JSON built from the page's own `relatedVideosComponent.pagingRequestData`.
def _xh_thumb_to_result(e):
    from html import unescape
    return {
        "id":          str(e.get("id", "")),
        "url":         e.get("pageURL", ""),
        "title":       unescape(e.get("title") or "Vídeo"),
        "uploader":    "",
        "uploader_id": "",
        "duration":    int(e.get("duration") or 0),
        "thumbnail":   e.get("imageURL") or e.get("thumbURL") or "",
        "view_count":  int(e.get("views") or 0),
        "like_count":  0,
    }


@app.route("/api/xhamster/video", methods=["POST"])
def xhamster_video_page():
    from urllib.parse import urlparse
    url = ((request.json or {}).get("url") or "").strip()
    u = urlparse(url)
    host = u.hostname or ""
    if u.scheme not in ("http", "https") or not (host == "xhamster.com" or host.endswith(".xhamster.com")) \
            or not u.path.startswith("/videos/"):
        return jsonify({"error": "Não é uma página de vídeo do XHamster."}), 400
    bad = _check_public_url(url)
    if bad:
        return jsonify({"error": bad}), 400
    try:
        data = _xh_get_initials(url, None)
    except Exception as ex:
        return jsonify({"error": f"Erro ao acessar a página do vídeo: {ex}"}), 502
    vm = data.get("videoModel") or {}
    rc = data.get("relatedVideosComponent") or {}
    vt = rc.get("videoTabInitialData") or {}
    related_raw = (vt.get("videoListProps") or {}).get("videoThumbProps") or []
    related = [r for r in (_xh_thumb_to_result(e) for e in related_raw) if r["url"]]
    video = {
        "id":         str(vm.get("id", "")),
        "url":        vm.get("pageURL") or url,
        "title":      _xh_thumb_to_result(vm)["title"] if vm else "Vídeo",
        "duration":   int(vm.get("duration") or 0),
        "thumbnail":  vm.get("thumbURL") or "",
        "view_count": int(vm.get("views") or 0),
    }
    # Everything the client must hand back to /api/xhamster/related to continue
    # the list (stateless on our side — no per-video session to keep or evict).
    paging = {
        "video_id":  rc.get("videoId") or vm.get("id"),
        "params":    {"tabType": "video", "tabId": None, "isDesktop": True, **(rc.get("pagingRequestData") or {})},
        "max_pages": int(vt.get("maxPages") or 1),
        "next_page": 2,
    }
    tags, creator = _xh_video_metadata(data, vm)
    return jsonify({"video": video, "related": _mark_downloaded(related), "related_paging": paging,
                    "tags": tags, "creator": creator})


def _xh_video_metadata(data, video):
    from html import unescape
    from urllib.parse import urlsplit

    entries = (data.get("videoTagsComponent") or {}).get("tags") or []
    tags = []
    creator = None
    for item in entries:
        name = unescape(item.get("name") or "").strip()
        if not name:
            continue
        if item.get("isTag") or item.get("isCategory"):
            tags.append(name)
        if item.get("isUploader") and not creator:
            path = urlsplit(item.get("url") or "").path
            kind, slug = _xh_parse_entity(path)
            if slug:
                creator = {"name": name, "query": f"{kind}/{slug}"}
    if not creator:
        channel = video.get("channelModel") or {}
        author = video.get("author") or {}
        path = urlsplit(channel.get("channelURL") or author.get("pageURL") or "").path
        kind, slug = _xh_parse_entity(path)
        name = unescape(channel.get("channelName") or author.get("name") or "").strip()
        if slug and name:
            creator = {"name": name, "query": f"{kind}/{slug}"}
    return list(dict.fromkeys(tags)), creator


@app.route("/api/xhamster/related", methods=["POST"])
def xhamster_related_more():
    """Next batch of an XHamster video's related list. Body: the `related_paging`
    object from /api/xhamster/video plus `page`. Only ever talks to xhamster.com."""
    import requests, urllib.parse
    d = request.json or {}
    vid, page, params = d.get("video_id"), d.get("page"), d.get("params")
    if (not isinstance(vid, int) or isinstance(vid, bool)
            or not isinstance(page, int) or isinstance(page, bool) or not 2 <= page <= 50
            or not isinstance(params, dict)):
        return jsonify({"error": "Parâmetros inválidos."}), 400
    params_json = json.dumps(params, separators=(",", ":"))
    if len(params_json) > 4000:
        return jsonify({"error": "Parâmetros inválidos."}), 400
    url = "https://xhamster.com/api/front/video/related?" + urllib.parse.urlencode(
        {"videoId": vid, "page": page, "params": params_json})
    try:
        r = requests.get(url, headers={**_SITE_HEADERS, "Accept": "application/json, text/plain, */*",
                                       "X-Requested-With": "XMLHttpRequest", "Referer": "https://xhamster.com/"},
                         timeout=20)
        r.raise_for_status()
        j = r.json()
    except Exception as ex:
        return jsonify({"error": f"Erro ao carregar mais vídeos indicados: {ex}"}), 502
    items = [x for x in (_xh_thumb_to_result(e) for e in (j.get("videoThumbProps") or [])) if x["url"]]
    max_pages = int(j.get("maxPages") or 0)
    return jsonify({"related": _mark_downloaded(items), "has_more": page < max_pages and bool(items),
                    "max_pages": max_pages})



@app.route("/api/xhamster/subscriptions")
def xhamster_subscriptions():
    cookies = _xh_load_cookies()
    if not cookies:
        return jsonify({"has_cookies": False, "creators": []})
    creators, err, diag, _ = _xh_fetch_subscriptions(cookies)
    return jsonify({"has_cookies": True, "creators": creators, "error": err, "diag": diag})


@app.route("/api/xhamster/cookies", methods=["POST"])
def xhamster_save_cookies():
    cookies = _xh_parse_cookies_text((request.json or {}).get("cookies", ""))
    if not cookies:
        return jsonify({"success": False, "error": "Nenhum cookie do xhamster.com encontrado no texto colado."})
    # Verify before keeping: the subscriptions page reports isUserAuthorized.
    creators, err, _, authorized = _xh_fetch_subscriptions(cookies)
    if not authorized:
        return jsonify({"success": False, "error": err})
    from tempfile import NamedTemporaryFile
    temp_path = None
    try:
        with NamedTemporaryFile(mode="w", dir=os.path.dirname(_XH_COOKIES_FILE),
                                delete=False) as f:
            temp_path = f.name
            os.chmod(temp_path, 0o660)
            json.dump(cookies, f)
        os.replace(temp_path, _XH_COOKIES_FILE)
    except OSError:
        return jsonify({"success": False, "error": "Não foi possível salvar a sessão do XHamster."}), 500
    finally:
        if temp_path and os.path.exists(temp_path):
            os.unlink(temp_path)
    return jsonify({"success": True, "message": f"{len(cookies)} cookies salvos.", "count": len(creators)})


@app.route("/api/xhamster/logout", methods=["POST"])
def xhamster_logout():
    try:
        os.remove(_XH_COOKIES_FILE)
    except FileNotFoundError:
        pass
    except OSError:
        return jsonify({"success": False, "error": "Não foi possível remover a sessão do XHamster."}), 500
    return jsonify({"success": True})



def _scrape_xvideos(query, page=0, sort="relevance", category="straight"):
    """
    Scrape one page of XVideos results (~27-100 videos per page, 0-based).
    query=''/None → home/channel feed for the category (e.g. /gay, /shemale) —
    that landing page returns the same trending set regardless of `page`
    (confirmed: no query-param pagination on it), so home is always a single page.
    category: straight | gay | trans. Returns (results_list, error_or_None).
    """
    import re, requests, urllib.parse
    from html import unescape

    prefix = _XV_CATEGORY_PATH.get(category, "")

    if query:
        params = {"k": query, "p": page}
        sort_val = _XV_SORT.get(sort, "")
        if sort_val:
            params["sort"] = sort_val
        url = f"https://www.xvideos.com{prefix}/?" + urllib.parse.urlencode(params)
    else:
        url = f"https://www.xvideos.com{prefix}/"

    try:
        r = requests.get(url, headers=_SITE_HEADERS, timeout=20)
        r.raise_for_status()
    except Exception as ex:
        return [], f"Erro ao acessar XVideos: {ex}"

    text = r.text
    block_re = re.compile(
        r'data-id="(\d+)"\s+data-eid="([a-z0-9]+)".*?'
        r'<a href="(/video\.[a-z0-9]+/[^"]*)"[^>]*>'
        r'<img[^>]+data-src="([^"]+)"',
        re.DOTALL,
    )
    title_re    = re.compile(r'class="title"[^>]*>.*?title="([^"]+)"', re.DOTALL)
    dur_re      = re.compile(r'<span class="duration">([^<]+)</span>')
    uploader_re = re.compile(r'class="name">([^<]+)</span>')

    results = []
    for bm in block_re.finditer(text):
        vid_id, eid, path, thumb = bm.groups()
        block_start = bm.start()
        next_m      = block_re.search(text, bm.end())
        block_end   = next_m.start() if next_m else len(text)
        block       = text[block_start:block_end]

        title_m    = title_re.search(block)
        dur_m      = dur_re.search(block)
        uploader_m = uploader_re.search(block)

        title    = unescape(title_m.group(1))    if title_m    else path.split("/")[-1].replace("_", " ")
        duration = dur_m.group(1).strip()        if dur_m      else ""
        uploader = unescape(uploader_m.group(1)) if uploader_m else ""

        dur_sec = 0
        if duration:
            if ":" in duration:
                parts = duration.split(":")
                try:
                    dur_sec = int(parts[0]) * 60 + int(parts[1])
                except (ValueError, IndexError):
                    pass
            else:
                nums = re.findall(r'\d+', duration)
                if nums:
                    val = int(nums[0])
                    low = duration.lower()
                    if "hora" in low or "hour" in low:
                        dur_sec = val * 3600
                    elif "seg" in low or "sec" in low:
                        dur_sec = val
                    else:
                        dur_sec = val * 60

        results.append({
            "id":          eid,
            "url":         "https://www.xvideos.com" + path,
            "title":       title,
            "uploader":    uploader,
            "uploader_id": "",
            "duration":    dur_sec,
            "thumbnail":   thumb,
            "view_count":  0,
            "like_count":  0,
        })
    return results, (None if results else "Nenhum resultado encontrado.")


# ── Pornhub orientation → dedicated vertical (Gay/Sáfica are separate site
# skins with their own search endpoint; Trans is a category page with no
# keyword-search endpoint, so it's browsed and filtered client-side). ──
_PH_CATEGORY = {
    "straight": {"search": "/video/search",       "browse": "/"},
    "gay":      {"search": "/gay/video/search",    "browse": "/gayporn"},
    "sapphic":  {"search": "/lesbian/video/search", "browse": "/lesbian"},
    "trans":    {"search": None,                    "browse": "/transgender"},
}


def _parse_pornhub_views(s):
    """Convert '80.9K' / '1.1M' / '46,966' → int."""
    s = (s or "").strip().upper()
    try:
        if s.endswith("M"):
            return int(float(s[:-1].replace(",", "")) * 1_000_000)
        if s.endswith("K"):
            return int(float(s[:-1].replace(",", "")) * 1_000)
        return int(s.replace(",", ""))
    except Exception:
        return 0


def _scrape_pornhub(query, page=1, category="straight"):
    """
    Scrape one page of pt.pornhub.com results (~35-50 videos per page, 1-based).
    category: straight | gay | sapphic | trans.
    Trans has no dedicated keyword-search endpoint on the site (only straight/gay/
    sapphic do) — for trans, `query` is ignored and this always browses the
    /transgender vertical (trending feed) instead of erroring.
    Returns (results_list, error_or_None).
    """
    import requests, urllib.parse

    cat = _PH_CATEGORY.get(category, _PH_CATEGORY["straight"])

    if query and cat["search"]:
        params = {"search": query, "page": page}
        url = f"https://pt.pornhub.com{cat['search']}?{urllib.parse.urlencode(params)}"
    else:
        url = f"https://pt.pornhub.com{cat['browse']}?page={page}"

    try:
        r = requests.get(url, headers=_SITE_HEADERS, timeout=20)
        r.raise_for_status()
    except Exception as ex:
        return [], f"Erro ao acessar Pornhub: {ex}"

    results = _parse_pornhub_cards(r.text)
    return results, (None if results else "Nenhum resultado encontrado.")


def _parse_pornhub_cards(html):
    import re
    from html import unescape

    positions = [m.start() for m in re.finditer(r'class="pcVideoListItem', html)]
    results = []
    for i, start in enumerate(positions):
        end   = positions[i + 1] if i + 1 < len(positions) else len(html)
        block = html[start:end]

        id_m  = re.search(r'data-video-id="(\d+)"', block)
        key_m = re.search(r'viewkey=([a-z0-9]+)', block)
        if not id_m or not key_m:
            continue
        vkey = key_m.group(1)

        title_m = re.search(r'viewkey=' + re.escape(vkey) + r'"\s+title="([^"]+)"', block)
        # Card markup differs between search-result and trending/home cards —
        # try each known thumbnail attribute in turn, falling back to the <img src>.
        thumb_m = (
            re.search(r'data-image="([^"]+)"', block)
            or re.search(r'data-mediumthumb="([^"]+)"', block)
            or re.search(r'<img[^>]+src="([^"]+)"', block)
        )
        # Class is an exact "duration" on plain search-result cards, but
        # "bgShadeEffect duration tooltipTrig" on the premium/suggested cards
        # mixed into results — matching on \bduration\b inside the class
        # value (not just an exact match) catches both templates.
        dur_m   = re.search(r'<var class="[^"]*\bduration\b[^"]*"[^>]*>([^<]+)</var>', block)
        views_m = re.search(r'class="views"[^>]*>\s*<var>([^<]+)</var>', block)
        user_m  = re.search(r'class="usernameLink">([^<]+)</a>', block)

        title = unescape(title_m.group(1)) if title_m else f"Pornhub #{id_m.group(1)}"

        dur_sec = 0
        if dur_m:
            try:
                parts = [int(p) for p in dur_m.group(1).strip().split(":")]
                if len(parts) == 3:
                    dur_sec = parts[0] * 3600 + parts[1] * 60 + parts[2]
                elif len(parts) == 2:
                    dur_sec = parts[0] * 60 + parts[1]
            except ValueError:
                pass

        results.append({
            "id":          id_m.group(1),
            "url":         f"https://pt.pornhub.com/view_video.php?viewkey={vkey}",
            "title":       title,
            "uploader":    unescape(user_m.group(1)) if user_m else "",
            "uploader_id": "",
            "duration":    dur_sec,
            "thumbnail":   thumb_m.group(1) if thumb_m else "",
            "view_count":  _parse_pornhub_views(views_m.group(1)) if views_m else 0,
            "like_count":  0,
        })

    return results


_EMBEDDED_RELATED_PATHS = {
    "xvideos": r"/video\.([a-z0-9]+)(?:/[^/?#]+)+/?",
    "xnxx": r"/video-([a-z0-9]+)/[^/?#]+",
}


def _parse_embedded_related(html, site):
    import re

    marker = re.search(r"\bvar\s+video_related\s*=\s*(?=\[)", html)
    if not marker:
        return []
    items, _ = json.JSONDecoder().raw_decode(html, marker.end())
    return _embedded_video_cards(items, site)


def _embedded_video_cards(items, site):
    import re
    from html import unescape

    related = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("u"), str):
            continue
        path = item["u"]
        if path.startswith("/prof-video-click/"):
            # Creator feeds use tracking links. Use the same video ID and slug
            # they redirect to so previews and nested pages can reuse their routes.
            eid = item.get("eid")
            if not isinstance(eid, str) or not re.fullmatch(r"[a-z0-9]+", eid):
                continue
            prefix = "/video." if site == "xvideos" else "/video-"
            path = f"{prefix}{eid}/{path.rsplit('/', 1)[-1]}"
        match = re.fullmatch(_EMBEDDED_RELATED_PATHS[site], path)
        if not match:
            continue
        duration = str(item.get("d") or "")
        duration_match = re.fullmatch(r"(?:(\d+)\s*h\s*)?(\d+)\s*(min|sec)", duration)
        seconds = _parse_duration_str(duration)
        if duration_match:
            hours, amount, unit = duration_match.groups()
            seconds = int(hours or 0) * 3600 + int(amount) * (60 if unit == "min" else 1)
        video_id = item.get("id") if site == "xnxx" else match[1]
        related.append({
            "id": str(video_id or match[1]),
            "url": f"https://www.{site}.com{path}",
            "title": unescape(item.get("t") or "Vídeo"),
            "thumbnail": item.get("i") or "",
            "duration": seconds,
            "view_count": 0,
        })
    return related


_PROFILE_PATHS = {
    "xvideos": r"/([A-Za-z0-9_-]+)",
    "xnxx": r"/porn-maker/([A-Za-z0-9_-]+)",
}


def _scrape_embedded_creator(site, profile, page):
    import re
    import requests

    match = re.fullmatch(_PROFILE_PATHS[site], profile)
    if not match:
        return [], "Perfil inválido para esta plataforma."
    kind = "profiles" if site == "xvideos" else "porn-maker"
    index = page if site == "xvideos" else page - 1
    url = f"https://www.{site}.com/{kind}/{match[1]}/videos/best/{index}"
    try:
        response = requests.post(url, headers={**_SITE_HEADERS, "X-Requested-With": "XMLHttpRequest"},
                                 timeout=20, allow_redirects=False)
        if index > 0 and response.status_code == 404:
            return [], None
        if response.status_code == 200:
            data = response.json()
            if data.get("result") is True and isinstance(data.get("videos"), list):
                return _embedded_video_cards(data["videos"], site), None
    except (requests.RequestException, ValueError):
        pass
    return [], "Não foi possível carregar os vídeos deste perfil."


def _embedded_video_metadata(html, site):
    import re
    from html import unescape
    from urllib.parse import urlsplit

    tags = []
    creator = None
    for attrs, body in re.findall(r"<a\b([^>]+)>(.*?)</a>", html, re.DOTALL | re.IGNORECASE):
        classes = re.search(r'\bclass=["\']([^"\']*)', attrs)
        if not classes:
            continue
        tokens = classes[1].split()
        if "is-keyword" in tokens:
            name = unescape(re.sub(r"<[^>]+>", "", body)).strip()
            if name:
                tags.append(name)
        if creator or ("uploader-tag" if site == "xvideos" else "free-plate") not in tokens:
            continue
        link = re.search(r'\bhref=["\']([^"\']+)', attrs)
        match = re.fullmatch(_PROFILE_PATHS[site], urlsplit(unescape(link[1])).path) if link else None
        if match:
            if site == "xvideos":
                body = body.split('<span class="user-subscribe"', 1)[0]
            name = unescape(re.sub(r"<[^>]+>", "", body)).strip()
            creator = {"name": name or match[1], "query": match[0]}
    return list(dict.fromkeys(tags)), creator


# Video and profile pages on these platforms expose cards in the site's
# listing markup. Reuse the same parsers as the Home and Search views.
_PUBLIC_VIDEO_SITES = {
    "pornhub": ("pt.pornhub.com", r"/view_video\.php", "videoUploaderBlock", "tagsWrapper"),
    "tnaflix": ("www.tnaflix.com", r"/(?:[^/]+/)*[^/]*video\d+/?", "badge-video-info", "video-detail-badges"),
    "redtube": ("www.redtube.com", r"/\d+/?", "video-infobox-uploader-info", "#video_tags_carousel"),
    "youporn": ("www.youporn.com", r"/watch/\d+(?:/[^/]*)*/?", "submitByLink", "videoTags"),
    "eporner": ("www.eporner.com", r"/video-[\w-]+(?:/[^/]*)*/?", "vit-uploader", "video-info-tags"),
    "youjizz": ("www.youjizz.com", r"/videos/[^/]+", "#videoUploader", "video-info"),
    "nuvid": ("www.nuvid.com", r"/video/\d+(?:/[^/]*)*/?", "add-by", "tags-box"),
    "anyporn": ("anyporn.com", r"/\d+/?", "username", ""),
    "anysex": ("pt.anysex.com", r"/(?:shemale/)?video/\d+(?:/[^/]*)*/?", "video-info", "video-tags"),
    "xfree": ("www.xfree.com", r"/video[^/]*", "video-info", "video-tags"),
}
_PUBLIC_PROFILE = r"/(?:users?|channels?|models?|pornstars?|profiles?|members?|performers?|amateur)/[\w%+~-]+(?:/(?:[\w%+~-]+/)?videos(?:/public)?)?/?"
_PUBLIC_RELATED = {
    "tnaflix": "additional-related", "redtube": "related_videos_center",
    "youporn": "tm_relatedVideos", "eporner": "relateddiv", "youjizz": "related",
    "anyporn": "list_videos_related_videos_items", "anysex": "list_videos_custom_related_sphinx_videos_items",
}


def _public_video_cards(site, html):
    if site == "youporn":
        return _parse_youporn_family_cards(html, site)
    parsers = {
        "pornhub": _parse_pornhub_cards, "tnaflix": _parse_tnaflix_cards,
        "redtube": _parse_redtube_cards, "eporner": _parse_eporner_cards,
        "youjizz": _parse_youjizz_cards, "nuvid": _parse_nuvid_cards,
        "anyporn": _parse_anyporn_cards, "anysex": _parse_anysex_cards,
        "xfree": _parse_xfree_blocks,
    }
    return parsers[site](html)


def _public_page_metadata(site, html):
    import re
    from urllib.parse import urlsplit
    from yt_dlp.utils import (clean_html, extract_attributes, get_element_html_by_class,
                              get_element_html_by_id, parse_duration)

    def section(selector):
        if not selector:
            return ""
        if selector.startswith("#"):
            return get_element_html_by_id(selector[1:], html) or ""
        return get_element_html_by_class(selector, html) or ""

    _, _, profile_selector, tag_selector = _PUBLIC_VIDEO_SITES[site]
    tags = []
    creator = None
    duration = 0
    for meta in re.findall(r"<meta\b[^>]*>", html, re.IGNORECASE):
        fields = extract_attributes(meta)
        key = (fields.get("property") or fields.get("name") or "").lower()
        value = fields.get("content") or ""
        if key in ("keywords", "video:tag", "og:video:tag"):
            tags.extend(t.strip() for t in value.split(",") if t.strip())
        elif key in ("video:duration", "og:video:duration", "og:duration"):
            duration = parse_duration(value) or duration
    for snippet in re.findall(r'<script\b[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', html, re.S | re.I):
        try:
            value = json.loads(snippet)
        except ValueError:
            continue
        if isinstance(value, dict) and value.get("@type") == "VideoObject":
            duration = parse_duration(value.get("duration")) or duration
            keywords = value.get("keywords") or []
            tags.extend(keywords.split(",") if isinstance(keywords, str) else keywords if isinstance(keywords, list) else [])
    for anchor, inner in re.findall(r"(<a\b[^>]*>)(.*?)</a>", section(tag_selector), re.S | re.I):
        href = extract_attributes(anchor).get("href") or ""
        if site == "nuvid" or re.search(r"/(?:tags?|porntags|categories|category|video/search)(?:/|\?)|[?&](?:search|what)=", href):
            name = clean_html(inner)
            if name:
                tags.append(name)
    profile_html = section(profile_selector)
    for anchor, inner in re.findall(r"(<a\b[^>]*>)(.*?)</a>", profile_html, re.S | re.I):
        href = extract_attributes(anchor).get("href") or ""
        path = urlsplit(href).path
        name = clean_html(inner)
        if name and re.fullmatch(_PUBLIC_PROFILE, path):
            creator = {"name": name, "query": path}
            break
    clean_tags = [t.strip() for t in tags if isinstance(t, str) and t.strip()]
    return list(dict.fromkeys(clean_tags))[:40], creator, duration


def _is_public_video_host(site, host):
    # These regional hosts are destinations of the providers' own links.
    aliases = {"redtube": "www.redtube.com.br", "nuvid": "www.nuvid.club"}
    return host == f"{site}.com" or host.endswith(f".{site}.com") or host == aliases.get(site)


def _get_public_page(site, url, pattern):
    import re
    import requests
    from urllib.parse import urljoin, urlsplit

    for _ in range(5):
        response = requests.get(url, headers=_SITE_HEADERS, timeout=12, allow_redirects=False)
        if not response.is_redirect:
            return response
        target = urlsplit(urljoin(url, response.headers["Location"]))
        host = target.hostname or ""
        if (target.scheme not in ("http", "https") or target.netloc != host
                or not _is_public_video_host(site, host)
                or not re.fullmatch(pattern, target.path)):
            return response
        url = target.geturl()
    return response


def _scrape_youjizz_creator(profile_path, page):
    import re
    import requests
    from html import unescape

    match = re.fullmatch(r"/profile/[\w%+~-]+/(\d+)/videos/?", profile_path)
    if not match:
        return [], "Perfil inválido para esta plataforma."
    base = "https://www.youjizz.com"
    headers = {**_SITE_HEADERS, "X-Requested-With": "XMLHttpRequest"}
    page_size = 24
    start = (page - 1) * page_size
    try:
        index = requests.get(f"{base}/api/socialVideos/{match[1]}", headers=headers,
                             timeout=12, allow_redirects=False)
        if index.status_code != 200:
            return [], "Não foi possível carregar os vídeos deste perfil."
        ids = index.json()[start:start + page_size]
        ids = [str(video_id) for video_id in ids if isinstance(video_id, int)]
        if not ids:
            return [], None
        response = requests.get(f"{base}/api/thumbs", params={"ids": "-".join(ids)},
                                headers=headers, timeout=12, allow_redirects=False)
        if response.status_code != 200:
            return [], "Não foi possível carregar os cartões deste perfil."
        payload = response.json()
        entries = payload.values() if isinstance(payload, dict) else payload
        by_id = {str(card.get("record_num")): card for card in entries if isinstance(card, dict)}
        cards = []
        for video_id in ids:
            card = by_id.get(video_id)
            if not card:
                continue
            cards.append({
                "id": video_id,
                "url": f"{base}/videos/video-{video_id}.html",
                "title": unescape(card.get("title") or "Vídeo"),
                "thumbnail": card.get("thumb_url") or "",
                "duration": card.get("lengthsec") or 0,
                "view_count": card.get("views_display") or 0,
            })
        return cards, None
    except (requests.RequestException, ValueError, TypeError, AttributeError):
        return [], "Não foi possível carregar os vídeos deste perfil."


def _scrape_public_creator(site, path, page):
    import re
    import requests
    from urllib.parse import urlencode

    if site == "youjizz":
        return _scrape_youjizz_creator(path, page)
    if not re.fullmatch(_PUBLIC_PROFILE, path):
        return [], "Perfil inválido para esta plataforma."
    if site in ("pornhub", "eporner", "anysex") and not path.rstrip("/").endswith("/videos"):
        path = path.rstrip("/") + "/videos"
    domain = _PUBLIC_VIDEO_SITES[site][0]
    query = "?" + urlencode({"page": page}) if page > 1 else ""
    try:
        response = _get_public_page(site, f"https://{domain}{path}{query}", _PUBLIC_PROFILE)
        if response.status_code == 200:
            return [v for v in _public_video_cards(site, response.text) if v.get("url")], None
    except (requests.RequestException, ValueError):
        pass
    return [], "Não foi possível carregar os vídeos deste perfil."


@app.route("/api/video-page/<site>", methods=["POST"])
def video_page(site):
    """Return the related list embedded in the platform's public video page."""
    import re
    import requests
    from urllib.parse import parse_qs, urlparse

    body = request.get_json(silent=True)
    url = body.get("url") if isinstance(body, dict) else None
    try:
        parsed = urlparse(url) if isinstance(url, str) else None
        host = parsed.hostname if parsed else None
    except ValueError:
        host = None
    canonical = None
    if host and parsed.scheme in ("http", "https"):
        if site in _EMBEDDED_RELATED_PATHS and (host == f"{site}.com" or host.endswith(f".{site}.com")):
            if re.fullmatch(_EMBEDDED_RELATED_PATHS[site], parsed.path):
                canonical = f"https://www.{site}.com{parsed.path}"
        elif site == "pornhub" and (host == "pornhub.com" or host.endswith(".pornhub.com")):
            key = parse_qs(parsed.query).get("viewkey", [""])[0]
            if parsed.path == "/view_video.php" and re.fullmatch(r"[a-z0-9]+", key):
                canonical = "https://pt.pornhub.com/view_video.php?viewkey=" + key
    if not canonical and site in _PUBLIC_VIDEO_SITES and host and parsed.scheme in ("http", "https"):
        domain, pattern, _, _ = _PUBLIC_VIDEO_SITES[site]
        if _is_public_video_host(site, host) and re.fullmatch(pattern, parsed.path):
            canonical = f"https://{domain}{parsed.path}"
            if parsed.query:
                canonical += "?" + parsed.query
    if not canonical:
        return jsonify({"error": "Link de vídeo inválido para esta plataforma."}), 400

    page_url = canonical
    try:
        if site in _EMBEDDED_RELATED_PATHS:
            path_pattern = _EMBEDDED_RELATED_PATHS[site]
        else:
            path_pattern = _PUBLIC_VIDEO_SITES[site][1]
        response = _get_public_page(site, page_url, path_pattern)
        page_url = response.url or page_url
        if response.status_code != 200:
            return jsonify({"error": "A plataforma não retornou a página do vídeo."}), 502
        if site in _EMBEDDED_RELATED_PATHS:
            related = _parse_embedded_related(response.text, site)
        elif site == "pornhub":
            listing = re.search(r'<ul\b[^>]*\bid=["\']relatedVideosListing["\'][^>]*>(.*?)</ul>',
                                response.text, re.DOTALL)
            related = _parse_pornhub_cards(listing[1]) if listing else []
        else:
            from yt_dlp.utils import get_element_html_by_class, get_element_html_by_id
            selector = _PUBLIC_RELATED.get(site)
            content = (get_element_html_by_id(selector, response.text)
                       or get_element_html_by_class(selector, response.text)) if selector else response.text
            related = _public_video_cards(site, content or response.text)
    except (requests.RequestException, ValueError):
        return jsonify({"error": "Não foi possível carregar os vídeos indicados."}), 502

    unique = {item["id"]: item for item in related
              if item.get("url") and item["url"].rstrip("/") not in (canonical.rstrip("/"), page_url.rstrip("/"))}
    if site in _PROFILE_PATHS:
        tags, creator = _embedded_video_metadata(response.text, site)
        duration = 0
    else:
        tags, creator, duration = _public_page_metadata(site, response.text)
    return jsonify({"related": _mark_downloaded(list(unique.values())), "tags": tags,
                    "creator": creator, "video": {"duration": duration} if duration else {}})


# ── YouPorn / Tube8 / Thumbzilla — same Aylo-network card template
# (<article class="video-box">), differing only in domain, the search box's
# param name, and its path. Confirmed category support is limited to
# straight/gay (both just a /gay/ path prefix, same as several other sites
# here) — trans/sapphic weren't verified against the live sites, so they're
# not offered rather than claiming support that might silently no-op.
_YPF_SITES = {
    "youporn":   {"domain": "www.youporn.com",   "search_path": "/search/",      "param": "query"},
    "tube8":     {"domain": "www.tube8.com",      "search_path": "/searches.html", "param": "q"},
    "thumbzilla": {"domain": "www.thumbzilla.com", "search_path": "/search/",      "param": "query"},
}


def _scrape_youporn_family(site, query, page=1, category="straight"):
    """
    Shared scraper for the YouPorn/Tube8/Thumbzilla Aylo-network template.
    `site` is a key into _YPF_SITES. Returns (results_list, error_or_None).
    """
    import requests

    cfg = _YPF_SITES[site]
    domain = cfg["domain"]
    prefix = "/gay" if category == "gay" else ""

    params = {}
    if query:
        params[cfg["param"]] = query
    if page > 1:
        params["page"] = page

    if query:
        url = f"https://{domain}{prefix}{cfg['search_path']}"
    else:
        url = f"https://{domain}{prefix}/"

    # The search backend for this network occasionally serves a stale
    # "Down for Maintenance" node instead of real results (confirmed
    # intermittent, not tied to any specific query/page — a fresh identical
    # request moments later succeeds) — surfaced as a normal-looking 200, so
    # it has to be detected by content rather than status code. Retried a
    # couple times here, inside the scrape itself, rather than surfaced as
    # an error: /api/search/more's caller has no way to distinguish "site
    # genuinely out of results" from "transient scrape failure" (both show
    # up as raw_count == 0), and was treating this hiccup as the former —
    # silently marking the session permanently finished after just one or
    # two unlucky hits, with no error ever shown (confirmed via a live
    # report: "carregar mais" spins, returns to the same state a few times,
    # then jumps straight to "fim dos resultados" despite the site itself
    # having many more pages for the same search). Hiding the flakiness
    # here, where it's already understood, avoids having to teach every
    # caller about it.
    html = ""
    for attempt in range(3):
        try:
            r = requests.get(url, params=params, headers=_SITE_HEADERS, timeout=20)
            r.raise_for_status()
        except Exception as ex:
            return [], f"Erro ao acessar {site}: {ex}"
        html = r.text
        if "<title>YouPorn - Down for Maintenance" not in html and "Down for Maintenance" not in html[:2000]:
            break
        if attempt < 2:
            time.sleep(1.5)
    else:
        return [], f"{site}: serviço temporariamente fora do ar, tente de novo."

    results = _parse_youporn_family_cards(html, site)
    return results, (None if results else "Nenhum resultado encontrado.")


def _parse_youporn_family_cards(html, site):
    import re
    from html import unescape

    domain = _YPF_SITES[site]["domain"]
    positions = [m.start() for m in re.finditer(r'<article class="video-box', html)]
    results = []
    for i, start in enumerate(positions):
        end   = positions[i + 1] if i + 1 < len(positions) else len(html)
        block = html[start:end]

        id_m = re.search(r'data-video-id="(\d+)"', block)
        if not id_m:
            continue

        # Path segment differs per site in this family: "/watch/" on
        # YouPorn/Thumbzilla, "/porn-video/" on Tube8 — confirmed both forms
        # against the live sites. Newer videos' href ends right after the
        # numeric id (e.g. "/watch/190206671/"), but older/legacy-id videos
        # carry a title slug after it too (e.g.
        # "/watch/17155999/my-stepsister-tests.../") — a regex requiring the
        # closing quote immediately after the id matched the first shape and
        # silently missed the second, leaving `url` empty for those cards.
        href_m  = re.search(r'<a href="(/(?:watch|porn-video)/\d+/[^"]*)"', block)
        title_m = re.search(r'class="video-title-text[^"]*"[^>]*>\s*<span>([^<]+)</span>', block)
        thumb_m = re.search(r'data-src="([^"]+)"', block) or re.search(r'data-poster="([^"]+)"', block)
        dur_m   = re.search(r'class="video-duration[^"]*"[^>]*>\s*<span>\s*([\d:]+)\s*</span>', block, re.DOTALL)
        user_m  = re.search(r'data-uploader-name="([^"]*)"', block)
        views_m = re.search(r"class='info-views'>\s*<span[^>]*>([\d.,]+[MK]?)<", block)

        dur_sec = 0
        if dur_m:
            try:
                parts = [int(p) for p in dur_m.group(1).strip().split(":")]
                if len(parts) == 3:
                    dur_sec = parts[0] * 3600 + parts[1] * 60 + parts[2]
                elif len(parts) == 2:
                    dur_sec = parts[0] * 60 + parts[1]
            except ValueError:
                pass

        results.append({
            "id":          id_m.group(1),
            "url":         f"https://{domain}{href_m.group(1)}" if href_m else "",
            "title":       unescape(title_m.group(1)).strip() if title_m else f"{site} #{id_m.group(1)}",
            "uploader":    unescape(user_m.group(1)) if user_m else "",
            "uploader_id": "",
            "duration":    dur_sec,
            # The raw attribute carries a literal "&amp;" between the
            # signed URL's hash/validto params (same gotcha as RedTube's
            # data-o_thumb) — left un-unescaped, the query string is
            # malformed and the signature check 403s even with the right
            # Referer.
            "thumbnail":   _ypf_thumb_url(unescape(thumb_m.group(1))) if thumb_m else "",
            "view_count":  _parse_pornhub_views(views_m.group(1)) if views_m else 0,
            "like_count":  0,
        })

    return results


def _scrape_youporn(query, page=1, category="straight"):
    return _scrape_youporn_family("youporn", query, page, category)


def _scrape_tube8(query, page=1, category="straight"):
    return _scrape_youporn_family("tube8", query, page, category)


def _scrape_thumbzilla(query, page=1, category="straight"):
    return _scrape_youporn_family("thumbzilla", query, page, category)


def _scrape_eporner(query, page=1, category="straight"):
    """
    Scrape one page of www.eporner.com results (~59 videos per page, 1-based).
    category: straight | gay | sapphic | trans — all are plain path prefixes
    (/cat/gay/, /cat/lesbian/, /cat/trans/), confirmed against the live site.
    Returns (results_list, error_or_None).
    """
    import requests, urllib.parse

    cat_path = {"gay": "/cat/gay", "sapphic": "/cat/lesbian", "trans": "/cat/trans"}.get(category, "")

    if query:
        url = f"https://www.eporner.com/tag/{urllib.parse.quote(query)}/{page}/"
    else:
        url = f"https://www.eporner.com{cat_path or '/'}"
        if page > 1:
            url += f"{page}/" if url.endswith("/") else f"/{page}/"

    try:
        r = requests.get(url, headers=_SITE_HEADERS, timeout=20)
        r.raise_for_status()
    except Exception as ex:
        return [], f"Erro ao acessar Eporner: {ex}"

    results = _parse_eporner_cards(r.text)
    return results, (None if results else "Nenhum resultado encontrado.")


def _parse_eporner_cards(html):
    import re
    from html import unescape

    positions = [m.start() for m in re.finditer(r'<div class="mb[" ]', html)]
    results = []
    for i, start in enumerate(positions):
        end   = positions[i + 1] if i + 1 < len(positions) else len(html)
        block = html[start:end]

        id_m = re.search(r'data-id="(\d+)"', block)
        if not id_m:
            continue

        link_m  = re.search(r'<p class="mbtit"><a href="([^"]+)">([^<]+)</a>', block)
        # Some cards' <img> has a `loading="lazy"` attribute before `src` (the
        # site's own template adds it inconsistently — not tied to card
        # position) — matching `src` anywhere in the tag instead of requiring
        # it immediately after `<img ` catches those too.
        thumb_m = re.search(r'<img[^>]*\bsrc="([^"]+)"', block)
        dur_m   = re.search(r'class="mbtim"[^>]*>([^<]+)<', block)
        views_m = re.search(r'class="mbvie"[^>]*>([\d,]+)<', block)
        user_m  = re.search(r'title="Uploader">([^<]+)</a>', block)

        dur_sec = 0
        if dur_m:
            try:
                parts = [int(p) for p in dur_m.group(1).strip().split(":")]
                if len(parts) == 3:
                    dur_sec = parts[0] * 3600 + parts[1] * 60 + parts[2]
                elif len(parts) == 2:
                    dur_sec = parts[0] * 60 + parts[1]
            except ValueError:
                pass

        results.append({
            "id":          id_m.group(1),
            "url":         f"https://www.eporner.com{link_m.group(1)}" if link_m else "",
            "title":       unescape(link_m.group(2)).strip() if link_m else f"Eporner #{id_m.group(1)}",
            "uploader":    unescape(user_m.group(1)) if user_m else "",
            "uploader_id": "",
            "duration":    dur_sec,
            "thumbnail":   thumb_m.group(1) if thumb_m else "",
            "view_count":  _parse_pornhub_views(views_m.group(1)) if views_m else 0,
            "like_count":  0,
        })

    return results


def _scrape_youjizz(query, page=1, category="straight"):
    """
    Scrape one page of www.youjizz.com results (~24 videos per page, 1-based).
    No category support confirmed — the site's Gay/Trans filters are set via
    a cookie-based `/setFilter?filter=...` endpoint rather than a navigable
    URL, so this always browses/searches the unfiltered catalog regardless
    of `category` (same shape of limitation as Pornhub's Trans vertical
    having no keyword-search endpoint — documented rather than silently
    no-op'd).
    Returns (results_list, error_or_None).
    """
    import requests, urllib.parse

    if query:
        url = f"https://www.youjizz.com/search/{urllib.parse.quote(query)}-{page}.html"
    else:
        url = "https://www.youjizz.com/" if page == 1 else f"https://www.youjizz.com/newest-{page}.html"

    try:
        r = requests.get(url, headers=_SITE_HEADERS, timeout=20)
        r.raise_for_status()
    except Exception as ex:
        return [], f"Erro ao acessar YouJizz: {ex}"

    results = _parse_youjizz_cards(r.text)
    return results, (None if results else "Nenhum resultado encontrado.")


def _parse_youjizz_cards(html):
    import re
    from html import unescape

    positions = [m.start() for m in re.finditer(r'class="video-thumb" data-videoId="(\d+)"', html)]
    results = []
    for i, start in enumerate(positions):
        end   = positions[i + 1] if i + 1 < len(positions) else len(html)
        block = html[start:end]

        id_m = re.search(r'data-videoId="(\d+)"', block)
        if not id_m:
            continue

        href_m  = re.search(r'<a data-video-id="\d+"[^>]+href="([^"]+)"', block)
        title_m = re.search(r'class="agego-content-title">([^<]+)</a>', block)
        thumb_m = re.search(r'data-original="([^"]+)"', block)
        dur_m   = re.search(r'class="time">[^<]*<i[^>]*></i>&nbsp;([\d:]+)</span>', block)
        views_m = re.search(r'class="format-views">([\d,]+)</span>', block)

        dur_sec = 0
        if dur_m:
            try:
                parts = [int(p) for p in dur_m.group(1).strip().split(":")]
                if len(parts) == 3:
                    dur_sec = parts[0] * 3600 + parts[1] * 60 + parts[2]
                elif len(parts) == 2:
                    dur_sec = parts[0] * 60 + parts[1]
            except ValueError:
                pass

        thumb = thumb_m.group(1) if thumb_m else ""
        if thumb.startswith("//"):
            thumb = "https:" + thumb

        results.append({
            "id":          id_m.group(1),
            "url":         f"https://www.youjizz.com{href_m.group(1)}" if href_m else "",
            "title":       unescape(title_m.group(1)).strip() if title_m else f"YouJizz #{id_m.group(1)}",
            "uploader":    "",
            "uploader_id": "",
            "duration":    dur_sec,
            "thumbnail":   thumb,
            "view_count":  _parse_pornhub_views(views_m.group(1)) if views_m else 0,
            "like_count":  0,
        })

    return results


def _scrape_nuvid(query, page=1, category="straight"):
    """
    Scrape one page of Nuvid results (~40 videos per page, 1-based).
    No category support confirmed — no gay/trans path was found navigable
    from the site's own nav (unlike most other sites here, documented as a
    limitation rather than guessed at).

    The site itself 301-redirects www.nuvid.com to www.nuvid.club, and that's
    what's actually scraped from — but yt-dlp's NuvidIE only matches the
    literal nuvid.com domain, so the stored `url` is rewritten to nuvid.com
    (confirmed yt-dlp still extracts fine from that host directly, the
    redirect notwithstanding).

    Home (no query) doesn't paginate — `?page=N` returns the exact same
    set regardless of N (confirmed against the live site, same shape of
    limitation as XVideos' Home) — only Search pages through.
    Returns (results_list, error_or_None).
    """
    import requests, urllib.parse

    if query:
        url = f"https://www.nuvid.club/search/videos/{urllib.parse.quote(query)}"
        if page > 1:
            url += f"/{page}"
    else:
        url = "https://www.nuvid.club/"

    try:
        r = requests.get(url, headers=_SITE_HEADERS, timeout=20)
        r.raise_for_status()
    except Exception as ex:
        return [], f"Erro ao acessar Nuvid: {ex}"

    results = _parse_nuvid_cards(r.text)
    return results, (None if results else "Nenhum resultado encontrado.")


def _parse_nuvid_cards(html):
    import re
    from html import unescape

    positions = [m.start() for m in re.finditer(
        r'<div[^>]+class="box-tumb related_vid|<a\b[^>]+class="th vid_link related_vid', html)]
    results = []
    for i, start in enumerate(positions):
        end   = positions[i + 1] if i + 1 < len(positions) else len(html)
        block = html[start:end]

        href_m = re.search(r'<a href="(/video/(\d+)[^"#]*)[^"]*"[^>]*title="([^"]+)"', block)
        if not href_m:
            continue

        thumb_m = re.search(r'<img src="([^"]+)"', block)
        dur_m   = re.search(r'class="time">([^<]+)</i>', block)

        dur_sec = 0
        if dur_m:
            try:
                parts = [int(p) for p in dur_m.group(1).strip().split(":")]
                if len(parts) == 3:
                    dur_sec = parts[0] * 3600 + parts[1] * 60 + parts[2]
                elif len(parts) == 2:
                    dur_sec = parts[0] * 60 + parts[1]
            except ValueError:
                pass

        results.append({
            "id":          href_m.group(2),
            "url":         f"https://www.nuvid.com{href_m.group(1)}",
            "title":       unescape(href_m.group(3)).strip(),
            "uploader":    "",
            "uploader_id": "",
            "duration":    dur_sec,
            "thumbnail":   thumb_m.group(1) if thumb_m else "",
            "view_count":  0,
            "like_count":  0,
        })

    return results


def _scrape_hellporno(query, page=1, category="straight"):
    """
    Scrape one page of HellPorno results (~60 videos per page, 1-based).
    No category support confirmed — no gay/trans path was found navigable.

    Search doesn't paginate — `/search/N/?q=...` returns the exact same
    set regardless of N (confirmed against the live site: identical content,
    not a caching artifact — no CDN cache headers present, confirmed with a
    cache-busting query param too), so Search is effectively single-page
    here. Home (no query) browsing *does* paginate correctly via `/N/`
    (confirmed: only 7/60 ids shared between page 1 and page 2) — the split
    behavior is handled by only ever requesting page 1 for a keyword search.
    Returns (results_list, error_or_None).
    """
    import re, requests, urllib.parse
    from html import unescape

    if query:
        url = "https://hellporno.com/search/"
        params = {"q": query}
    else:
        url = "https://hellporno.com/" if page == 1 else f"https://hellporno.com/{page}/"
        params = {}

    try:
        r = requests.get(url, params=params, headers=_SITE_HEADERS, timeout=20)
        r.raise_for_status()
    except Exception as ex:
        return [], f"Erro ao acessar HellPorno: {ex}"

    html = r.text
    positions = [m.start() for m in re.finditer(r'<div class="video-thumb">', html)]
    results = []
    for i, start in enumerate(positions):
        end   = positions[i + 1] if i + 1 < len(positions) else len(html)
        block = html[start:end]

        # Home cards carry extra tracking attributes (data-rt=..., onClick=...)
        # between class="title" and the closing >, that search-result cards
        # don't — matching up to the next > instead of requiring it
        # immediately after class="title" handles both (learned from the
        # same "too-rigid regex" mistake on Eporner/Pornhub earlier).
        href_m  = re.search(r'<a href="(https://hellporno\.com/videos/[^"]+)" class="title"[^>]*>([^<]+)</a>', block)
        if not href_m:
            continue
        id_m    = re.search(r'<video[^>]+id="(\d+)"', block)
        # The <img> after the muted <video preview> tag has the real poster —
        # not the <video poster="..."> itself, which 404s on some cards.
        thumb_m = re.search(r'<img alt="[^"]*" src="([^"]+)">', block)
        dur_m   = re.search(r'class="time">([^<]+)</span>', block)
        views_m = re.search(r'<span>([\d,]+) views</span>', block)

        dur_sec = 0
        if dur_m:
            try:
                parts = [int(p) for p in dur_m.group(1).strip().split(":")]
                if len(parts) == 3:
                    dur_sec = parts[0] * 3600 + parts[1] * 60 + parts[2]
                elif len(parts) == 2:
                    dur_sec = parts[0] * 60 + parts[1]
            except ValueError:
                pass

        vid = id_m.group(1) if id_m else href_m.group(1)
        results.append({
            "id":          vid,
            "url":         href_m.group(1),
            "title":       unescape(href_m.group(2)).strip(),
            "uploader":    "",
            "uploader_id": "",
            "duration":    dur_sec,
            "thumbnail":   thumb_m.group(1) if thumb_m else "",
            "view_count":  _parse_pornhub_views(views_m.group(1)) if views_m else 0,
            "like_count":  0,
        })

    return results, (None if results else "Nenhum resultado encontrado.")


# AnyPorn category → URL path segment (Home/category browsing) and the
# numeric `category_ids` value the site's own search-filter checkboxes use
# (read straight off the search page's HTML: id="category_filter_44" labeled
# "Gay", etc.) — two different mechanisms for the same four orientations.
_AP_CATEGORY_SLUG = {"gay": "gay", "sapphic": "lesbian", "trans": "shemale"}
_AP_CATEGORY_ID    = {"gay": "44", "sapphic": "60", "trans": "92"}

# The search page's own "load more"/sort links are AJAX (`data-action="ajax"`),
# not plain URLs — confirmed the block id they target
# (`list_videos_v2_v530_videos_list_search_result_v530`) is a static template
# id, not a per-session/per-query token (same value across repeated requests
# and across different queries), so it's safe to hardcode rather than having
# to fetch page 1 first just to scrape it back out.
_AP_SEARCH_BLOCK_ID = "list_videos_v2_v530_videos_list_search_result_v530"


def _scrape_anyporn(query, page=1, category="straight"):
    """
    Scrape one page of AnyPorn (anyporn.com) results (~30-40 videos per
    page, 1-based). Unlike most of the other recently-added HTTP sites,
    AnyPorn has real category support on both Home and Search.

    Home/category browsing is plain numbered paths (`/newest/`, `/newest/2/`,
    `/categories/gay/`, `/categories/gay/2/`, ...) and paginates normally
    (confirmed: only a handful of ids shared between consecutive pages).

    Search page 1 is a plain GET (`/search/<q>/`, optionally with a
    `category_ids=<id>` query param — confirmed this actually filters
    results, not just echoed back unused). Search page 2+ has no plain URL
    at all (`/search/<q>/2/` 301-redirects somewhere nonsensical, concatenating
    the query and the page number) — the site only paginates search results
    via an internal AJAX endpoint (`?mode=async&function=get_block&block_id=
    ...&from_videos=<page>&from_albums=<page>`), reverse-engineered from the
    site's own `main.min.js` (function `v()` builds that URL, function `h()`
    parses the `data-parameters` attribute — notably splitting a key like
    `from_videos+from_albums` on `+` into two separate same-valued params,
    not a literal `+` in one key name, which is what the first attempt at
    this got wrong and silently got back page 1 again).
    Returns (results_list, error_or_None).
    """
    import requests, urllib.parse

    cat_slug = _AP_CATEGORY_SLUG.get(category)
    cat_id   = _AP_CATEGORY_ID.get(category, "")

    try:
        if query:
            if page == 1:
                url = f"https://anyporn.com/search/{urllib.parse.quote(query)}/"
                params = {"category_ids": cat_id} if cat_id else {}
                r = requests.get(url, params=params, headers=_SITE_HEADERS, timeout=20)
            else:
                url = f"https://anyporn.com/search/{urllib.parse.quote(query)}/"
                params = {
                    "mode": "async", "function": "get_block", "block_id": _AP_SEARCH_BLOCK_ID,
                    "q": query, "category_ids": cat_id, "sort_by": "",
                    "from_videos": str(page), "from_albums": str(page),
                }
                r = requests.get(url, params=params, headers=_SITE_HEADERS, timeout=20)
        else:
            base = f"https://anyporn.com/categories/{cat_slug}/" if cat_slug else "https://anyporn.com/newest/"
            url  = base if page == 1 else f"{base}{page}/"
            r = requests.get(url, headers=_SITE_HEADERS, timeout=20)
        r.raise_for_status()
    except Exception as ex:
        return [], f"Erro ao acessar AnyPorn: {ex}"

    results = _parse_anyporn_cards(r.text)
    return results, (None if results else "Nenhum resultado encontrado.")


def _parse_anyporn_cards(html):
    import re
    from html import unescape

    positions = [m.start() for m in re.finditer(r"<div class='item\s*'>", html)]
    results = []
    for i, start in enumerate(positions):
        end   = positions[i + 1] if i + 1 < len(positions) else len(html)
        block = html[start:end]

        href_m = re.search(r"href='/(\d+)/'", block)
        if not href_m:
            continue
        vid = href_m.group(1)

        thumb_m = re.search(r'data-original="([^"]+)"', block)
        title_m = re.search(r'<strong class="title">([^<]+)</strong>', block)
        dur_m   = re.search(r'element\.innerHTML = "(\d+)m:(\d+)s"', block)

        thumb = thumb_m.group(1) if thumb_m else ""
        if thumb.startswith("//"):
            thumb = "https:" + thumb

        results.append({
            "id":          vid,
            "url":         f"https://anyporn.com/{vid}/",
            "title":       unescape(title_m.group(1)).strip() if title_m else f"AnyPorn #{vid}",
            "uploader":    "",
            "uploader_id": "",
            "duration":    (int(dur_m.group(1)) * 60 + int(dur_m.group(2))) if dur_m else 0,
            "thumbnail":   thumb,
            "view_count":  0,
            "like_count":  0,
        })

    return results


# AnySex category → (Home base URL, combinable-Search base URL or None).
# No "gay" path was found anywhere on the site (confirmed against its full
# /videos/categories/ list — "bisexual" exists but isn't the same thing),
# so gay just isn't offered here at all (unlike most other category-aware
# sites in this app, where every confirmed orientation is at least browsable).
# Sapphic ("lesbian") has a Home category but no combinable search — the
# site's own search form posts to the same generic /search/ regardless of
# which category page it was opened from, so a sapphic search just falls
# back to the unfiltered catalog (same shape of limitation as Eporner's
# category-ignored-in-search). Trans ("shemale") is the one exception: it's
# a near-twin subsection with its own combinable /shemale/search/.
_AS_CATEGORY = {
    "straight": ("https://pt.anysex.com/videos/new/", "https://pt.anysex.com/search/"),
    "sapphic":  ("https://pt.anysex.com/videos/categories/lesbian/", None),
    "trans":    ("https://pt.anysex.com/shemale/videos/new/", "https://pt.anysex.com/shemale/search/"),
}


def _scrape_anysex(query, page=1, category="straight"):
    """
    Scrape one page of AnySex (pt.anysex.com) results (~24-50 videos per
    page, 1-based). Home/category browsing and Search are both plain
    numbered paths — no AJAX reverse-engineering needed here, unlike AnyPorn.

    Category support is asymmetric: straight and trans ("shemale") both
    paginate on Home *and* combine with a keyword search; sapphic
    ("lesbian") only has a Home landing page — its search falls back to the
    site's unfiltered /search/ (confirmed: the search form is identical
    regardless of which category page opened it). No gay path exists on the
    site at all (see `_AS_CATEGORY` above), so it's not offered as an option.
    Returns (results_list, error_or_None).
    """
    import requests, urllib.parse

    home_base, search_base = _AS_CATEGORY.get(category, _AS_CATEGORY["straight"])

    try:
        if query:
            base = search_base or _AS_CATEGORY["straight"][1]
            url = base if page == 1 else f"{base}{page}/"
            r = requests.get(url, params={"q": query}, headers=_SITE_HEADERS, timeout=20)
        else:
            url = home_base if page == 1 else f"{home_base}{page}/"
            r = requests.get(url, headers=_SITE_HEADERS, timeout=20)
        r.raise_for_status()
    except Exception as ex:
        return [], f"Erro ao acessar AnySex: {ex}"

    results = _parse_anysex_cards(r.text)
    return results, (None if results else "Nenhum resultado encontrado.")


def _parse_anysex_cards(html):
    import re
    from html import unescape

    positions = [m.start() for m in re.finditer(r'data-video-id="(\d+)"', html)]
    results = []
    for i, start in enumerate(positions):
        end   = positions[i + 1] if i + 1 < len(positions) else len(html)
        block = html[start:end]

        id_m = re.match(r'data-video-id="(\d+)"', block)
        vid = id_m.group(1)

        # The /shemale section prefixes its own watch-page URLs with
        # /shemale/ (e.g. /shemale/video/<id>/<slug>/, not plain /video/) —
        # a bare /video/<id>/ 404s for those ids, confirmed against the live
        # site. Allowing an optional "shemale/" segment handles both.
        href_m  = re.search(r'<a href="(https://pt\.anysex\.com/(?:shemale/)?video/\d+/[^"]*)"', block)
        # Some cards add a `loading="lazy"` attribute before `src` (same
        # inconsistent-template quirk seen on Eporner) — match `src=` anywhere
        # in the tag instead of assuming it's the first attribute.
        thumb_m = re.search(r'<img[^>]*\ssrc="([^"]+)"', block)
        title_m = re.search(r'<strong class="title">\s*([^<]+?)\s*</strong>', block)
        dur_m   = re.search(r'<div class="duration">([\d:]+)</div>', block)
        views_m = re.search(r'class="views">([\d.,]+[kKmM]?)\s*vistas', block)

        dur_sec = 0
        if dur_m:
            try:
                parts = [int(p) for p in dur_m.group(1).strip().split(":")]
                if len(parts) == 3:
                    dur_sec = parts[0] * 3600 + parts[1] * 60 + parts[2]
                elif len(parts) == 2:
                    dur_sec = parts[0] * 60 + parts[1]
            except ValueError:
                pass

        results.append({
            "id":          vid,
            "url":         href_m.group(1) if href_m else f"https://pt.anysex.com/video/{vid}/",
            "title":       unescape(title_m.group(1)).strip() if title_m else f"AnySex #{vid}",
            "uploader":    "",
            "uploader_id": "",
            "duration":    dur_sec,
            "thumbnail":   thumb_m.group(1) if thumb_m else "",
            "view_count":  _parse_pornhub_views(views_m.group(1)) if views_m else 0,
            "like_count":  0,
        })

    return results


# ── HClips (Txxx network) ────────────────────────────────────────────────────
# The pages are a client-rendered SPA with no results in the HTML, so this calls
# the same JSON API the site's own JavaScript uses (found in assets/app.js).
# "she" is the site's code for trans; "shemale" is rejected as invalid_gender.
_HC_GENDER = {"straight": "str", "gay": "gay", "trans": "she"}


def _scrape_hclips(query, page=1, category="straight"):
    """
    One page (60 videos, 1-based) of HClips. query='' → latest uploads for the
    category. Returns (results_list, error_or_None).
    """
    import requests, urllib.parse

    gender = _HC_GENDER.get(category, "str")
    if query:
        url = (f"https://hclips.com/api/videos2.php?params=259200/{gender}/relevance/60/"
               f"search..{page}.all..&s={urllib.parse.quote(query)}")
    else:
        url = f"https://hclips.com/api/json/videos2/7200/{gender}/latest-updates/60/..{page}.all...json"

    headers = {**_SITE_HEADERS, "Referer": "https://hclips.com/"}
    for attempt in (1, 2):   # the API occasionally drops a connection without replying
        try:
            r = requests.get(url, headers=headers, timeout=20)
            r.raise_for_status()
            data = r.json()
            break
        except Exception as ex:
            if attempt == 2:
                return [], f"Erro ao acessar HClips: {ex}"
            time.sleep(1)
    if data.get("code") == "videos_not_found":
        return [], "Nenhum resultado encontrado."
    if data.get("error"):
        return [], f"HClips recusou a busca ({data.get('code', 'erro desconhecido')})."

    results = []
    for v in data.get("videos") or []:
        vid, slug = str(v.get("video_id", "")), v.get("dir", "")
        if not vid or not slug or str(v.get("is_private", "0")) == "1":
            continue
        duration = 0
        try:
            for part in str(v.get("duration", "")).split(":"):
                duration = duration * 60 + int(part)
        except ValueError:
            duration = 0
        results.append({
            "id":          vid,
            "url":         f"https://hclips.com/videos/{vid}/{slug}/",
            "title":       v.get("title") or f"HClips #{vid}",
            "uploader":    "",
            "uploader_id": "",
            "duration":    duration,
            "thumbnail":   v.get("scr", ""),
            "view_count":  int(v.get("video_viewed") or 0),
            "like_count":  int(v.get("likes") or 0),
        })
    return results, (None if results else "Nenhum resultado encontrado.")


# ── XNXX category → URL segment. Unlike Pornhub (dedicated subdomain/path per
# orientation), XNXX filters everything through /search/<segments>: a single
# extra path segment before the query acts as a category filter for "gay" and
# "shemale", combining into /search/gay/<query>. "lesbian" is only a tag, not
# a recognized orientation filter — combining it with a second query segment
# gets silently dropped by the site (it falls back to plain-search on the
# query alone), so — like Pornhub's Trans vertical having no keyword-search
# endpoint — sapphic here always browses the /search/lesbian tag and ignores
# whatever was typed. "browse" (no query) works for all four via the bare
# filter segment: /search/straight, /search/gay, /search/shemale, /search/lesbian.
_XN_CATEGORY = {
    "straight": {"filter": None,      "browse": "straight"},
    "gay":      {"filter": "gay",     "browse": "gay"},
    "sapphic":  {"filter": None,      "browse": "lesbian"},
    "trans":    {"filter": "shemale", "browse": "shemale"},
}

# XNXX also exposes sort and duration as further combinable path segments —
# confirmed against the live site: /search/gay/hits/10min+/<query> chains
# orientation + sort + duration + query together in one request, in that
# order, for both Home (no query) and Search. Sapphic is the one exception:
# it's a lone tag that drops *any* second segment (sort/duration included,
# not just a query), so those don't apply there either.
_XN_SORT = {"relevance": None, "views": "hits", "month": "month", "year": "year", "random": "random"}
_XN_DURATION = {"any": None, "short": "0-10min", "medium": "10-20min", "long": "20min+"}


def _parse_xnxx_views(s):
    """Convert '12,7M' / '1M' / '46.966' (pt-BR: comma decimal, dot thousands) → int."""
    s = (s or "").strip().upper()
    try:
        if s.endswith("M"):
            return int(float(s[:-1].replace(",", ".")) * 1_000_000)
        if s.endswith("K"):
            return int(float(s[:-1].replace(",", ".")) * 1_000)
        return int(s.replace(".", "").replace(",", ""))
    except Exception:
        return 0


def _scrape_xnxx(query, page=1, category="straight", sort="relevance", duration="any"):
    """
    Scrape one page of www.xnxx.com results (~25-36 videos per page, 1-based).
    category: straight | gay | sapphic | trans. sort: relevance | views | month
    | year | random. duration: any | short | medium | long.
    Sapphic has no keyword-search endpoint (see _XN_CATEGORY above) and drops
    any second segment at all — `query`, `sort`, and `duration` are all
    ignored for it, and this always browses the bare lesbian tag instead of
    erroring or silently returning unfiltered results under that label.
    Returns (results_list, error_or_None).
    """
    import re, requests, urllib.parse
    from html import unescape

    cat = _XN_CATEGORY.get(category, _XN_CATEGORY["straight"])
    is_sapphic = category == "sapphic"
    q = "" if is_sapphic else query

    if is_sapphic:
        segments = [cat["browse"]]
    else:
        segments = []
        if cat["filter"]:
            segments.append(cat["filter"])   # gay/shemale — also doubles as the browse marker alone
        elif not q:
            segments.append(cat["browse"])   # straight browse marker; omitted once a query segment follows
        sort_seg = _XN_SORT.get(sort)
        if sort_seg:
            segments.append(sort_seg)
        dur_seg = _XN_DURATION.get(duration)
        if dur_seg:
            segments.append(dur_seg)
        if q:
            segments.append(q)
    if page > 1:
        segments.append(str(page))
    path = "/search/" + "/".join(urllib.parse.quote(s, safe="") for s in segments)
    url = f"https://www.xnxx.com{path}"

    try:
        r = requests.get(url, headers=_SITE_HEADERS, timeout=20)
        r.raise_for_status()
    except Exception as ex:
        return [], f"Erro ao acessar XNXX: {ex}"

    html = r.text
    # "  with-uploader" (not the bare "thumb-block") excludes decorative/
    # suggestion placeholder cards that carry no video data.
    positions = [m.start() for m in re.finditer(r'class="thumb-block  with-uploader', html)]
    results = []
    for i, start in enumerate(positions):
        end   = positions[i + 1] if i + 1 < len(positions) else len(html)
        block = html[start:end]

        id_m         = re.search(r'data-videoid="(\d+)"', block)
        href_title_m = re.search(r'href="(/video-[^"]+)" title="([^"]+)"', block)
        if not id_m or not href_title_m:
            continue

        thumb_m = re.search(r'data-src="([^"]+)"', block)
        user_m  = re.search(r'class="name">([^<]+)</span>', block)
        meta_m  = re.search(r'class="metadata">([\s\S]*?)</p>', block)
        dur_sec, views = 0, 0
        if meta_m:
            meta = meta_m.group(1)
            dur_m = re.search(r'(?:(\d+)h)?\s*(\d+)min', meta)
            if dur_m:
                h = int(dur_m.group(1)) if dur_m.group(1) else 0
                m = int(dur_m.group(2)) if dur_m.group(2) else 0
                dur_sec = h * 3600 + m * 60
            views_m = re.search(r'([\d.,]+[MK]?)\s*<span class="icon-f icf-eye"', meta)
            if views_m:
                views = _parse_xnxx_views(views_m.group(1))

        results.append({
            "id":          id_m.group(1),
            "url":         f"https://www.xnxx.com{href_title_m.group(1)}",
            "title":       unescape(href_title_m.group(2)),
            "uploader":    unescape(user_m.group(1)) if user_m else "",
            "uploader_id": "",
            "duration":    dur_sec,
            "thumbnail":   thumb_m.group(1) if thumb_m else "",
            "view_count":  views,
            "like_count":  0,
        })

    return results, (None if results else "Nenhum resultado encontrado.")


# ── TNAFlix category → URL. Unlike XNXX (a filter segment combinable with a
# query) or Pornhub (a dedicated vertical with its own search endpoint),
# TNAFlix's keyword search has *no* category filter at all — confirmed
# against the live site: `/<tag>/search?what=...` 404s, and the search box
# rendered on every category page still posts to the same site-wide
# `/search`. So here, ANY non-straight category always browses its tag page
# and ignores whatever was typed — not just one edge case like Pornhub's
# Trans or XNXX's Sapphic.
_TF_CATEGORY = {
    "straight": None,
    "gay":      "gay-porn",
    "sapphic":  "lesbian-porn",
    "trans":    "shemale-porn",
}

# TNAFlix's sort dropdown is only rendered on Home/category pages, and its
# URL slug differs between the plain homepage and a category tag page for two
# of the three options (confirmed against the site: "Most Recent" is
# tnaflix.com/new on the homepage but tnaflix.com/<tag>/most-recent on a tag
# page) — hence two separate maps. It does NOT exist on keyword search at
# all, so `sort` is simply unused whenever `_scrape_tnaflix` takes the
# `/search?what=...` branch below.
_TF_SORT_HOME = {"featured": "featured", "newest": "new", "top": "toprated"}
_TF_SORT_TAG  = {"featured": "featured", "newest": "most-recent", "top": "top-rated"}

# The Duration dropdown (`?d=`) does render on the search page too, but has
# zero effect there — confirmed against the site: identical result IDs with
# and without `&d=short` on the same `what=` query. It only actually filters
# Home/category browsing, so — like `sort` above — it's ignored whenever a
# straight keyword search is being performed.
_TF_DURATION = {"any": None, "short": "short", "medium": "medium", "long": "long", "full": "full"}


def _scrape_tnaflix(query, page=1, category="straight", sort="featured", duration="any"):
    """
    Scrape one page of www.tnaflix.com results (~60 videos per page, 1-based).
    category: straight | gay | sapphic | trans. sort: featured | newest | top
    (Home/category browsing only — no effect on keyword search, see
    _TF_SORT_HOME/_TF_SORT_TAG above). duration: any | short | medium | long |
    full (also Home/category only, see _TF_DURATION above).
    Only straight keyword search paginates — the homepage and every category
    tag page return byte-for-byte the same cards regardless of `?page=N`
    (confirmed against the site), so Home browsing for any category is always
    a single page; `search_site_page`'s caller is responsible for turning
    `has_more` off in that case (mirrors XVideos' category-landing quirk).
    Returns (results_list, error_or_None).
    """
    import requests

    tag = _TF_CATEGORY.get(category)

    if query and category == "straight":
        url, params = "https://www.tnaflix.com/search", {"what": query, "page": page}
    else:
        slug = (_TF_SORT_TAG if tag else _TF_SORT_HOME).get(sort, "featured")
        url = f"https://www.tnaflix.com/{tag}/{slug}" if tag else f"https://www.tnaflix.com/{slug}"
        params = {}
        dur_val = _TF_DURATION.get(duration)
        if dur_val:
            params["d"] = dur_val

    try:
        r = requests.get(url, params=params, headers=_SITE_HEADERS, timeout=20)
        r.raise_for_status()
    except Exception as ex:
        return [], f"Erro ao acessar TNAFlix: {ex}"

    results = _parse_tnaflix_cards(r.text)
    return results, (None if results else "Nenhum resultado encontrado.")


def _parse_tnaflix_cards(html):
    import re
    from html import unescape

    positions = [m.start() for m in re.finditer(r'<div data-vid="\d+"', html)]
    results = []
    for i, start in enumerate(positions):
        end   = positions[i + 1] if i + 1 < len(positions) else len(html)
        block = html[start:end]

        id_m    = re.search(r'data-vid="(\d+)"', block)
        title_m = re.search(r'class="video-title text-break">\s*([\s\S]*?)\s*</a>', block)
        if not id_m or not title_m:
            continue

        href_m  = re.search(r'class="thumb thumb-chrome video-thumb[^"]*" href="([^"]+)"', block)
        thumb_m = re.search(r'data-src="([^"]+)"', block) or re.search(r'<img[^>]+src="([^"]+)"', block)
        dur_m   = re.search(r'class="thumb-icon video-duration">([^<]+)<', block)
        user_m  = re.search(r'class="[^"]*badge-video-info[^"]*">\s*([\s\S]*?)\s*</a>', block)
        views_m = re.search(r'icon-eye"></i>([\d.,]+[MK]?)', block)

        dur_sec = 0
        if dur_m:
            try:
                parts = [int(p) for p in dur_m.group(1).strip().split(":")]
                if len(parts) == 3:
                    dur_sec = parts[0] * 3600 + parts[1] * 60 + parts[2]
                elif len(parts) == 2:
                    dur_sec = parts[0] * 60 + parts[1]
            except ValueError:
                pass

        results.append({
            "id":          id_m.group(1),
            "url":         href_m.group(1) if href_m else f"https://www.tnaflix.com/video{id_m.group(1)}",
            "title":       unescape(title_m.group(1)),
            "uploader":    unescape(user_m.group(1)) if user_m else "",
            "uploader_id": "",
            "duration":    dur_sec,
            "thumbnail":   thumb_m.group(1) if thumb_m else "",
            # Same English dot-decimal K/M formatting as Pornhub ("33.2K") —
            # reuses that parser instead of duplicating an identical one.
            "view_count":  _parse_pornhub_views(views_m.group(1)) if views_m else 0,
            "like_count":  0,
        })

    return results


# ── RedTube category/sort/duration. Confirmed against the live site: straight
# (no prefix) and gay (/gay) both genuinely combine with a search query — 0-1
# shared IDs between different search terms under the same category. Trans
# (/redtube/transgender) and Sapphic (/redtube/lesbian) are tag-only pages —
# the query is silently dropped (100% identical results regardless of the
# term typed), same limitation as Pornhub's Trans / XNXX's Sapphic. Sort
# (relevance/new/top/mostviewed/longest) and the min_duration/max_duration
# range filter were only confirmed to reliably combine with straight — most
# sort values silently fall back to plain /gay when combined with Gay (only
# "top" survives as its own URL), and duration barely narrows Gay results at
# all (55/65 ids still shared with the unfiltered page) — so both selectors
# are restricted to straight in the UI rather than offering options that
# quietly no-op or barely do anything for the other three categories.
_RT_CATEGORY = {
    "straight": {"prefix": None, "combinable": True},
    "gay":      {"prefix": "gay", "combinable": True},
    "sapphic":  {"prefix": "redtube/lesbian", "combinable": False},
    "trans":    {"prefix": "redtube/transgender", "combinable": False},
}
_RT_SORT = {"relevance": None, "newest": "new", "top": "top", "views": "mostviewed", "longest": "longest"}
_RT_DURATION = {"any": None, "short": (0, 10), "medium": (10, 20), "long": (20, None)}


def _rt_thumb_url(raw):
    """Some RedTube videos only have a dynamic thumbnail (generated on the fly
    from a video frame, served from pix-cdn77.rdtcdn.com) instead of the older
    static ei-ph.rdtcdn.com jpg. Confirmed against the site: the exact same
    pix-cdn77 URL returns 200 with a Referer: https://www.redtube.com/ header
    and 403 without one — the browser's own <img> request, loading from our
    page, never sends that header, so those thumbnails came back broken for
    the user ("vários vídeos não aparecem imagem de preview"). Routed through
    our own proxy (which adds the header server-side) only for that host;
    ei-ph.rdtcdn.com thumbnails already load fine with no special handling and
    are left as plain URLs to avoid the extra hop."""
    if raw and "pix-cdn77.rdtcdn.com" in raw:
        import urllib.parse
        return "/api/thumb-proxy?url=" + urllib.parse.quote(raw, safe="")
    return raw


def _tw_thumb_url(raw):
    """X video thumbnails (pbs.twimg.com) are publicly fetchable — confirmed
    with a direct server-side request returning 200 with no auth/Referer
    needed — so unlike RedTube this isn't a CDN hotlink block. But users
    report many thumbnails never rendering client-side (broken <img>, no
    network error visible to us) while the exact same URL loads fine when we
    fetch it ourselves. The common factor across the broken reports: the
    feed is NSFW/adult video content, and twimg.com is a frequent target of
    mobile-carrier/DNS/ad-blocker content filtering that a user wouldn't
    necessarily notice is active. Routing the bytes through our own domain
    sidesteps that without needing to know which layer is actually blocking
    it on the client's end."""
    if raw and "twimg.com" in raw:
        import urllib.parse
        return "/api/thumb-proxy?url=" + urllib.parse.quote(raw, safe="")
    return raw


def _ypf_thumb_url(raw):
    """Same pix-cdn77 hotlink block as RedTube (see _rt_thumb_url above),
    on the Aylo-network sites (YouPorn/Tube8/Thumbzilla): some videos only
    have a dynamic thumbnail served from pix-cdn77.<brand>cdn.com instead of
    a static one, and that specific host 403s without a Referer from
    anywhere in the family — confirmed any of youporn.com/tube8.com/
    thumbzilla.com works as the Referer regardless of which of the three
    the thumbnail itself came from, so one fixed value covers all three
    instead of threading the originating site through. The non-dynamic
    thumbnails (fi1-ph.ypncdn.com, ei-ph.t8cdn.com, etc.) load fine with no
    special handling and are left as plain URLs."""
    if raw and "pix-cdn77." in raw:
        import urllib.parse
        return "/api/thumb-proxy?url=" + urllib.parse.quote(raw, safe="")
    return raw


@app.route("/api/thumb-proxy")
def thumb_proxy():
    import requests
    from urllib.parse import urlparse
    from flask import Response as _ThumbResponse

    url = request.args.get("url", "")
    host = urlparse(url).hostname or ""
    # Allowlist by suffix, not prefix/substring — prevents someone passing an
    # arbitrary URL (SSRF) through this endpoint by crafting a hostname that
    # merely contains one of these strings somewhere. The pix-cdn77 case
    # additionally requires that exact subdomain label (not just the known
    # suffix) — "pix-cdn77.evil.com" would otherwise slip through on the
    # suffix check alone if evil.com ever matched one of these.
    is_ypf_pix = host.startswith("pix-cdn77.") and (host.endswith(".ypncdn.com") or host.endswith(".t8cdn.com"))
    allowed = host.endswith(".rdtcdn.com") or host == "twimg.com" or host.endswith(".twimg.com") or is_ypf_pix
    if not url.startswith("https://") or not allowed:
        return jsonify({"error": "Host não permitido"}), 400
    headers = dict(_SITE_HEADERS)
    if host.endswith(".rdtcdn.com"):
        headers["Referer"] = "https://www.redtube.com/"
    elif is_ypf_pix:
        headers["Referer"] = "https://www.youporn.com/"
    try:
        r = requests.get(url, headers=headers, timeout=15)
        r.raise_for_status()
    except Exception as ex:
        return jsonify({"error": str(ex)}), 502
    return _ThumbResponse(r.content, mimetype=r.headers.get("Content-Type", "image/jpeg"))


def _scrape_redtube(query, page=1, category="straight", sort="relevance", duration="any"):
    """
    Scrape one page of www.redtube.com results (~30-65 videos per page, 1-based).
    category: straight | gay | sapphic | trans. sort/duration only applied when
    category == "straight" (see _RT_CATEGORY above for why). Trans/Sapphic
    ignore `query` entirely and always browse their bare tag page.
    Returns (results_list, error_or_None).
    """
    import requests

    cat = _RT_CATEGORY.get(category, _RT_CATEGORY["straight"])
    q = query if cat["combinable"] else ""

    segments = []
    if not cat["combinable"]:
        segments = [cat["prefix"]]
    else:
        if category == "straight":
            sort_seg = _RT_SORT.get(sort)
            if sort_seg:
                segments.append(sort_seg)
        if cat["prefix"]:
            segments.append(cat["prefix"])
    path = "/" + "/".join(segments) if segments else "/"

    params = {}
    if q:
        params["search"] = q
    if page > 1:
        params["page"] = page
    if category == "straight":
        dur = _RT_DURATION.get(duration)
        if dur:
            lo, hi = dur
            if lo:
                params["min_duration"] = lo
            if hi:
                params["max_duration"] = hi

    url = f"https://www.redtube.com{path}"

    try:
        r = requests.get(url, params=params, headers=_SITE_HEADERS, timeout=20)
        r.raise_for_status()
    except Exception as ex:
        return [], f"Erro ao acessar RedTube: {ex}"

    results = _parse_redtube_cards(r.text)
    return results, (None if results else "Nenhum resultado encontrado.")


def _parse_redtube_cards(html):
    import re
    from html import unescape

    # The <li> wrapper's own id prefix differs by page template — "tags_videos_"
    # on search results, "browse_" on category/Home listings (confirmed against
    # both live) — so splitting on that id would miss one or the other. The
    # shared `class="js-pop thumbnail-card` is identical across both and
    # appears exactly once per real card (data-video-id itself appears twice —
    # once on this <li>, once on the nested <a> — so it isn't a safe marker).
    positions = [m.start() for m in re.finditer(r'<li[^>]*class="js-pop thumbnail-card', html)]
    results = []
    for i, start in enumerate(positions):
        end   = positions[i + 1] if i + 1 < len(positions) else len(html)
        block = html[start:end]

        id_m   = re.search(r'data-video-id="(\d+)"', block)
        href_m = re.search(r'class="video_link[^"]*"\s+href="(/\d+)"', block)
        if not id_m or not href_m:
            continue

        title_m = re.search(r'alt="([^"]+)"', block)
        thumb_m = re.search(r'data-o_thumb="([^"]+)"', block)
        dur_m   = re.search(r'video-properties tm_video_duration">([\d:]+)<', block)
        user_m  = re.search(r'class="author-title-text[^"]*"[^>]*>([^<]+)</a>', block)
        views_m = re.search(r"class='info-views'>([\d.,]+[MK]?)<", block)

        dur_sec = 0
        if dur_m:
            try:
                parts = [int(p) for p in dur_m.group(1).strip().split(":")]
                if len(parts) == 3:
                    dur_sec = parts[0] * 3600 + parts[1] * 60 + parts[2]
                elif len(parts) == 2:
                    dur_sec = parts[0] * 60 + parts[1]
            except ValueError:
                pass

        results.append({
            "id":          id_m.group(1),
            "url":         f"https://www.redtube.com{href_m.group(1)}",
            "title":       unescape(title_m.group(1)) if title_m else f"RedTube #{id_m.group(1)}",
            "uploader":    unescape(user_m.group(1)).strip() if user_m else "",
            "uploader_id": "",
            "duration":    dur_sec,
            "thumbnail":   _rt_thumb_url(unescape(thumb_m.group(1))) if thumb_m else "",
            # Same English dot-decimal K/M formatting as Pornhub ("123K") —
            # reuses that parser instead of duplicating an identical one.
            "view_count":  _parse_pornhub_views(views_m.group(1)) if views_m else 0,
            "like_count":  0,
        })

    return results


def _parse_xfree_views(s):
    """Convert '1.1M' / '66.8K' / '830' → int."""
    s = (s or "").strip().upper().replace(" ", "").replace(",", "")
    try:
        if s.endswith("M"):
            return int(float(s[:-1]) * 1_000_000)
        if s.endswith("K"):
            return int(float(s[:-1]) * 1_000)
        return int(s)
    except Exception:
        return 0


def _parse_xfree_blocks(html):
    """
    Parse all `wall__item` video cards out of a rendered xfree.com page (SSR or DOM).
    Video links carry a category suffix — `/video?id=`, `/video-gay?id=` or
    `/video-trans?id=` — which is preserved so playback URLs stay correct.
    """
    import re
    from html import unescape

    positions = [m.start() for m in re.finditer(r'class="wall__item"', html)]
    results = []
    for i, start in enumerate(positions):
        end   = positions[i + 1] if i + 1 < len(positions) else len(html)
        block = html[start:end]

        id_m    = re.search(r'/video(-gay|-trans)?\?id=(\d+)', block)
        if not id_m:
            continue
        suffix = id_m.group(1) or ""
        vid_id = id_m.group(2)

        thumb_m = re.search(r'<img[^>]+data-type="poster"[^>]+src="([^"]+)"', block)
        views_m = re.search(r'alt="Played"[^>]*>\s*<span[^>]*>([^<]+)</span>', block, re.DOTALL)
        slug_m  = re.search(r'href="/video(?:-gay|-trans)?\?id=\d+(?:&amp;|&)title=([^"&]+)', block)
        desc_m  = re.search(r'class="description line-clamp"[^>]*>([\s\S]*?)</div>', block)
        user_m  = re.search(r'class="user-caption__main"[\s\S]*?<span[^>]*>([\s\S]*?)</span>', block)

        # Title: prefer description text, fall back to URL slug
        title = ""
        if desc_m:
            raw = re.sub(r'<[^>]+>', '', desc_m.group(1)).strip()
            title = re.split(r'\s*#', raw)[0].strip()
        if not title and slug_m:
            title = unescape(slug_m.group(1)).replace("-", " ").title()
        title = unescape(title or f"xfree #{vid_id}")[:200]

        uploader = ""
        if user_m:
            uploader = re.sub(r'<[^>]+>', '', user_m.group(1)).strip()

        results.append({
            "id":          vid_id,
            "url":         f"https://www.xfree.com/video{suffix}?id={vid_id}",
            "title":       title,
            "uploader":    uploader,
            "uploader_id": "",
            "duration":    0,
            "thumbnail":   thumb_m.group(1) if thumb_m else "",
            "view_count":  _parse_xfree_views(views_m.group(1)) if views_m else 0,
            "like_count":  0,
        })

    return results


def search_site_page(site, query, page, sort="relevance", duration="any", category="straight"):
    """
    Fetch exactly one page of results for `site`, applying client-side duration filter.
    page is 1-based for XHamster/Pornhub, 0-based for XVideos.
    (xFree is handled separately via the Selenium-based _XF_SS session — its home and
    search feeds only paginate client-side, so a plain HTTP GET per page doesn't work.)
    Returns (results_list, raw_count, error_or_None).
    raw_count = number of items before duration filter (used to detect end-of-results).
    """
    if site in _PUBLIC_VIDEO_SITES and query.startswith(_XH_CREATOR_PREFIX):
        results, err = _scrape_public_creator(site, query[len(_XH_CREATOR_PREFIX):], page)
    elif site in _PROFILE_PATHS and query.startswith(_XH_CREATOR_PREFIX):
        results, err = _scrape_embedded_creator(site, query[len(_XH_CREATOR_PREFIX):], page)
    elif site == "xhamster":
        results, err = _scrape_xhamster(query, page=page, sort=sort, category=category)
    elif site == "xvideos":
        results, err = _scrape_xvideos(query, page=page, sort=sort, category=category)
    elif site == "pornhub":
        results, err = _scrape_pornhub(query, page=page, category=category)
    elif site == "xnxx":
        results, err = _scrape_xnxx(query, page=page, category=category, sort=sort, duration=duration)
    elif site == "tnaflix":
        results, err = _scrape_tnaflix(query, page=page, category=category, sort=sort, duration=duration)
    elif site == "redtube":
        results, err = _scrape_redtube(query, page=page, category=category, sort=sort, duration=duration)
    elif site == "youporn":
        results, err = _scrape_youporn(query, page=page, category=category)
    elif site == "tube8":
        results, err = _scrape_tube8(query, page=page, category=category)
    elif site == "thumbzilla":
        results, err = _scrape_thumbzilla(query, page=page, category=category)
    elif site == "eporner":
        results, err = _scrape_eporner(query, page=page, category=category)
    elif site == "youjizz":
        results, err = _scrape_youjizz(query, page=page, category=category)
    elif site == "nuvid":
        results, err = _scrape_nuvid(query, page=page, category=category)
    elif site == "hellporno":
        results, err = _scrape_hellporno(query, page=page, category=category)
    elif site == "anyporn":
        results, err = _scrape_anyporn(query, page=page, category=category)
    elif site == "anysex":
        results, err = _scrape_anysex(query, page=page, category=category)
    elif site == "hclips":
        results, err = _scrape_hclips(query, page=page, category=category)
    else:
        return [], 0, f"Plataforma não suportada: {site}"

    raw_count = len(results)

    # XNXX/TNAFlix already filter duration server-side, using their own band
    # definitions — XNXX's "medium" is 10-20min and TNAFlix's is 3-10min, not
    # this generic filter's 10-30min. Running the generic filter below on top
    # would double-filter with mismatched thresholds and silently drop
    # results the site already correctly returned.
    if site in ("xnxx", "tnaflix"):
        return results, raw_count, err

    # Duration filter (client-side — both scrapers return duration in seconds)
    if results and duration and duration != "any":
        if duration == "short":     # < 10 min
            results = [r for r in results if 0 < r["duration"] <= 600]
        elif duration == "medium":  # 10 – 30 min
            results = [r for r in results if 600 < r["duration"] <= 1800]
        elif duration == "long":    # > 30 min
            results = [r for r in results if r["duration"] > 1800]

    return results, raw_count, err


def _hard_kill_driver(drv):
    """
    Close a Selenium driver, guaranteeing the underlying chromedriver + Chrome
    process tree actually dies even if the WebDriver session is already broken
    (e.g. "tab crashed", or chromedriver itself stopped responding — the errors
    users see as "Connection refused" / "tab crashed"). `driver.quit()` alone
    needs a *working* WebDriver HTTP connection to ask Chrome to close; if that
    connection is what's broken, quit() silently no-ops and the whole process
    tree (chromedriver + Chrome + its zygote/gpu/renderer children — around
    1-1.5 GB per session) leaks until the machine reboots.

    Walking the tree by parent/child PID as a fallback (tried first) doesn't
    work here: once chromedriver has already died, its children are reparented
    away immediately, so asking "what are this (now-dead) PID's children"
    finds nothing even though they're still running — confirmed by testing
    (simulated a crashed chromedriver; a tree-walk snapshotted right before the
    kill still found 0 of the 9 orphaned Chrome processes afterwards). Instead,
    match every live process whose cmdline carries this session's unique
    --user-data-dir (tagged on `drv` by `_ss_driver()`) — immune to reparenting
    since it doesn't depend on the process tree shape at all, only on a cmdline
    argument that's stable for the life of every process in that Chrome
    instance. Not process-group signals either — chromedriver shares gunicorn's
    process group, so a killpg here would take the server down with it.
    """
    if not drv:
        return
    user_data_dir = getattr(drv, "_user_data_dir", None)
    service_pid = None
    try:
        service_pid = drv.service.process.pid
    except Exception:
        pass
    try:
        drv.quit()
    except Exception:
        pass
    if service_pid:
        try:
            psutil.Process(service_pid).kill()
        except psutil.NoSuchProcess:
            pass
    if user_data_dir:
        for proc in psutil.process_iter(["cmdline"]):
            try:
                if any(user_data_dir in arg for arg in (proc.info["cmdline"] or [])):
                    proc.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        # Chrome never deletes a --user-data-dir we passed in ourselves (that
        # auto-cleanup only applies to profiles Chrome creates on its own) — so
        # every session leaks this directory on disk unless we remove it here.
        # Give the just-killed processes a moment to release their file handles
        # before rmtree runs, so it doesn't lose a race with a lingering writer.
        time.sleep(0.3)
        shutil.rmtree(user_data_dir, ignore_errors=True)


def _ss_close():
    _hard_kill_driver(_SS.get("driver"))
    _SS.update({
        "id": None, "driver": None, "seen_ids": set(),
        "need_video_check": False, "duration_filter": "any", "finished": False,
        "scroll_count": 0, "no_new_streak": 0, "last_used": 0,
    })


atexit.register(_ss_close)   # clean up on server shutdown


def _ss_driver():
    """Return a configured headless Chrome WebDriver with anti-detection."""
    import tempfile
    from selenium import webdriver
    from selenium.webdriver.chrome.service import Service
    from selenium.webdriver.chrome.options import Options
    from webdriver_manager.chrome import ChromeDriverManager

    opts = Options()
    opts.add_argument("--headless=new")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--disable-software-rasterizer")
    opts.add_argument("--window-size=1920,1080")
    opts.add_argument("--disable-blink-features=AutomationControlled")
    opts.add_argument("--disable-features=IsolateOrigins,site-per-process")
    user_data_dir = tempfile.mkdtemp()
    opts.add_argument(f"--user-data-dir={user_data_dir}")
    opts.add_experimental_option("excludeSwitches", ["enable-automation", "enable-logging"])
    opts.add_experimental_option("useAutomationExtension", False)
    opts.add_argument(
        "--user-agent=Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )

    drv = webdriver.Chrome(
        service=Service(ChromeDriverManager().install()), options=opts
    )
    # Tag the session with its unique --user-data-dir so _hard_kill_driver can
    # find every Chrome process it spawned (zygote/gpu/renderer/...) by cmdline
    # match later, even if chromedriver itself has already died and can no
    # longer be asked "what are your children" (they'd have been reparented
    # away by then — see _hard_kill_driver).
    drv._user_data_dir = user_data_dir

    # Use CDP to mask webdriver BEFORE any page loads (more effective than JS post-load)
    drv.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {
        "source": """
            Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
            delete navigator.__proto__.webdriver;
            Object.defineProperty(navigator, 'languages', {get: () => ['pt-BR','pt','en-US','en']});
            Object.defineProperty(navigator, 'plugins', {get: () => [1,2,3,4,5]});
        """
    })
    return drv


def _ss_inject_cookies(driver):
    """Inject cookies from the Netscape cookie file into the running browser."""
    if not os.path.exists(COOKIES_FILE):
        return
    injected = 0
    with open(COOKIES_FILE) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) < 7:
                continue
            raw_domain, _, path, secure, expiry, name, value = parts[:7]
            # Normalize domain: Netscape format uses leading dot for host-match cookies
            # Selenium needs the domain WITHOUT the leading dot for same-origin cookies,
            # but WITH it for subdomains. Keep as-is; Chrome handles both.
            domain = raw_domain.lstrip(".")
            if not domain.endswith("x.com") and not domain.endswith("twitter.com"):
                continue
            try:
                cookie = {
                    "name": name,
                    "value": value,
                    "domain": "." + domain if not domain.startswith(".") else domain,
                    "path": path,
                    "secure": secure == "TRUE",
                }
                try:
                    cookie["expiry"] = int(expiry)
                except (ValueError, TypeError):
                    pass
                driver.add_cookie(cookie)
                injected += 1
            except Exception:
                pass
    print(f"  Injected {injected} cookies")


def _x_open_session(t, url, need_vc):
    """
    Create a headless Chrome session, log into X via cookie injection, and
    navigate to `url`, waiting for tweets to render (clicking the "Seguindo"
    tab first if `t == "following"`). Extracted out of the /api/search route
    so both the initial search and the crash-retry path (see
    _is_transient_browser_error) can reuse the exact same flow.

    Raises _NoResultsError if the page genuinely has no tweets or needs login
    (not retryable) — any other exception is a candidate transient browser
    crash for the caller to retry. Returns the driver on success.
    """
    import time
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.webdriver.common.by import By
    from selenium.common.exceptions import TimeoutException

    driver = _ss_driver()
    try:
        driver.get("https://x.com/")
        WebDriverWait(driver, 15).until(
            lambda d: d.execute_script("return document.readyState") == "complete"
        )
        time.sleep(1.5)
        _ss_inject_cookies(driver)

        driver.get("https://x.com/")
        WebDriverWait(driver, 15).until(
            lambda d: d.execute_script("return document.readyState") == "complete"
        )
        time.sleep(2)

        driver.get(url)

        try:
            WebDriverWait(driver, 30).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, _TWEET_SEL))
            )
        except TimeoutException:
            title, cur = "", ""
            try:
                title = driver.title
                cur   = driver.current_url
            except Exception:
                pass
            needs_login = "login" in cur.lower() or "login" in title.lower()
            _hard_kill_driver(driver)
            raise _NoResultsError(
                ("X solicitou login — reimporte os cookies." if needs_login
                 else "Nenhum resultado encontrado para esta busca.")
            )

        time.sleep(3)

        if t == "following":
            try:
                clicked = False
                for tab_el in driver.find_elements(By.CSS_SELECTOR, '[role="tab"]'):
                    label = (tab_el.text or "").strip().lower()
                    if "seguindo" in label or "following" in label:
                        driver.execute_script("arguments[0].click()", tab_el)
                        clicked = True
                        break
                if clicked:
                    time.sleep(3)
                    WebDriverWait(driver, 15).until(
                        EC.presence_of_element_located((By.CSS_SELECTOR, _TWEET_SEL))
                    )
                    time.sleep(2)
                else:
                    print('  Aba "Seguindo" não encontrada — usando "Para você".')
            except Exception as e:
                print(f'  Erro ao alternar para "Seguindo": {e}')

        return driver
    except _NoResultsError:
        raise
    except Exception:
        _hard_kill_driver(driver)
        raise


_STATUS_RE = __import__("re").compile(r"x\.com/([^/?#]+)/status/(\d+)")


# X now ships the timeline without any data-testid attributes (articles are
# plain <article> elements), so don't require data-testid="tweet". Plain
# `article` also still matches the old markup.
_TWEET_SEL = "article"


def _canonical_tweet_url(art, By):
    """
    Return (tweet_id, username, canonical_url) for the MAIN tweet inside an
    article, or (None, None, None) if it cannot be determined.

    Strategy:
      Primary — iterate <a href*="/status/"> elements and pick the first one
      that contains a <time> descendant. X puts the main tweet's timestamp link
      in the article header; quoted/embedded tweets appear lower in the DOM, so
      DOM order gives us the outer tweet first. We query the <a> directly instead
      of finding <time> and walking up with XPath "..", which fails when <time>
      is not an immediate child of <a> (e.g. wrapped in a <span>).
      Fallback — first /status/ link that isn't analytics/photo/video.
    """
    # --- primary: first <a> that wraps a <time> (= main tweet timestamp) ---
    for lnk in art.find_elements(By.CSS_SELECTOR, 'a[href*="/status/"]'):
        try:
            if not lnk.find_elements(By.CSS_SELECTOR, 'time'):
                continue
        except Exception:
            continue
        href = lnk.get_attribute("href") or ""
        m = _STATUS_RE.search(href)
        if m:
            username, tweet_id = m.group(1), m.group(2)
            return tweet_id, username, f"https://x.com/{username}/status/{tweet_id}"

    # --- fallback: first safe /status/ link ---
    for lnk in art.find_elements(By.CSS_SELECTOR, 'a[href*="/status/"]'):
        href = lnk.get_attribute("href") or ""
        if any(s in href for s in ("/analytics", "/photo/", "/video/")):
            continue
        m = _STATUS_RE.search(href)
        if m:
            username, tweet_id = m.group(1), m.group(2)
            return tweet_id, username, f"https://x.com/{username}/status/{tweet_id}"

    return None, None, None


def _img_url(el):
    """An X preview <img> isn't always eagerly loaded — `src` can be a blank
    placeholder with the real URL sitting in a lazy-load attribute instead
    (confirmed as a real, recurring cause of blank thumbnails: `src` present
    but pointing at a 1x1/data: placeholder while `data-src`/the first
    `srcset` candidate already held the actual image). Checked in the order
    a real browser would resolve them — explicit lazy-load attrs first, then
    the standard ones."""
    for attr in ("data-src", "data-image-url"):
        v = el.get_attribute(attr) or ""
        if v:
            return v
    srcset = el.get_attribute("srcset") or ""
    if srcset:
        # "url1 1x, url2 2x" → take the first candidate's URL
        first = srcset.split(",")[0].strip().split(" ")[0]
        if first:
            return first
    return el.get_attribute("src") or ""


def _extract_video_thumbnail(art, By):
    """
    Return the video thumbnail URL from a tweet article element.

    X's DOM puts the profile avatar (pbs.twimg.com/profile_images/…) first,
    so a naive img[src*="pbs.twimg.com"] selector always grabs the avatar.

    Strategy (in order of reliability):
      0. Any <video poster="…"> anywhere in the article — the actual video
         frame X chose, independent of which specific data-testid container
         wraps it (X's own container naming has already changed once under
         us — animatedMediaPlayer for GIFs was missing from an earlier,
         testid-scoped version of this tier — so this version doesn't bet on
         enumerating every current container name).
      1. <video poster="…"> inside a specifically-named video container, as
         a narrower fallback in case tier 0's broader scan misses a variant.
      2. Any img whose src/lazy-load attr contains a video-thumbnail path
         keyword.
      3. Any img inside the video-player container.
      4. Any pbs.twimg.com img whose URL does NOT contain "profile_images".
    """
    # 0. any <video poster> at all, anywhere in the article
    try:
        for v in art.find_elements(By.CSS_SELECTOR, "video"):
            poster = v.get_attribute("poster") or ""
            if poster:
                return poster
    except Exception:
        pass

    # 1. same idea, narrowed to the known video-container testids (kept as a
    # second attempt in case tier 0's plain "video" selector somehow misses
    # one X renders differently, e.g. inside a shadow root or iframe tier 0
    # can't see into but a more specific descendant combinator can)
    try:
        v = art.find_element(By.CSS_SELECTOR,
            '[data-testid="videoPlayer"] video, [data-testid="videoComponent"] video, '
            '[data-testid="animatedMediaPlayer"] video')
        poster = v.get_attribute("poster") or ""
        if poster:
            return poster
    except Exception:
        pass

    # 2. img with video-thumbnail path in its (possibly lazy-loaded) URL
    for kw in ("ext_tw_video_thumb", "tweet_video_thumb",
                "amplify_video_thumb", "card_img", "media_thumbnail"):
        for sel in (f'img[src*="{kw}"]', f'img[data-src*="{kw}"]'):
            try:
                el = art.find_element(By.CSS_SELECTOR, sel)
                url = _img_url(el)
                if url:
                    return url
            except Exception:
                pass

    # 3. any img inside the video player container
    for sel in ('[data-testid="videoPlayer"] img',
                '[data-testid="videoComponent"] img',
                '[data-testid="animatedMediaPlayer"] img'):
        try:
            el = art.find_element(By.CSS_SELECTOR, sel)
            url = _img_url(el)
            if url:
                return url
        except Exception:
            pass

    # 4. fallback: first pbs.twimg.com img that is NOT a profile picture
    for img in art.find_elements(By.CSS_SELECTOR, 'img[src*="pbs.twimg.com"], img[data-src*="pbs.twimg.com"]'):
        url = _img_url(img)
        if url and "profile_images" not in url:
            return url

    return ""


_DURATION_TEXT_RE = __import__("re").compile(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?$")


def _parse_duration_str(txt):
    """Convert 'M:SS', 'MM:SS' or 'H:MM:SS' to seconds. Returns 0 on mismatch."""
    m = _DURATION_TEXT_RE.match(txt.strip())
    if not m:
        return 0
    a, b, c = m.groups()
    if c is not None:
        return int(a) * 3600 + int(b) * 60 + int(c)
    return int(a) * 60 + int(b)


def _extract_video_duration(art, By):
    """
    Return the video duration (seconds) from the small "M:SS" badge X overlays
    on video thumbnails, or 0 if not found / not a timed video.

    Scans every <span> in the whole article rather than only inside specific
    `data-testid` containers — the same narrowing mistake that originally
    broke thumbnail extraction (fixed by widening to "any <video poster> in
    the article" instead of enumerating container names one at a time).
    `_DURATION_TEXT_RE` is anchored (`^...$`) against the *entire* span text,
    so this can't false-positive on view/like counts or dates — those never
    render as a bare "M:SS" string.
    """
    for el in art.find_elements(By.CSS_SELECTOR, "span"):
        sec = _parse_duration_str(el.text or "")
        if sec:
            return sec
    return 0


def _ss_parse(driver, seen_ids, results, page_size, need_video_check, duration_filter="any"):
    """Read all currently rendered articles; append new unseen video ones."""
    import re
    from selenium.webdriver.common.by import By

    for art in driver.find_elements(By.CSS_SELECTOR, _TWEET_SEL):
        if len(results) >= page_size:
            break
        try:
            tweet_id, username, tweet_url = _canonical_tweet_url(art, By)

            # Dedup by numeric tweet ID — immune to URL variants
            if not tweet_id or tweet_id in seen_ids:
                continue
            seen_ids.add(tweet_id)

            if need_video_check:
                if not art.find_elements(
                    By.CSS_SELECTOR,
                    '[data-testid="videoPlayer"],[data-testid="videoComponent"],'
                    '[data-testid="animatedMediaPlayer"],video'
                ):
                    continue

            text = ""
            # tweetText testid is gone in the new markup; the text block is
            # the element carrying a lang attribute.
            for tsel in ('[data-testid="tweetText"]', 'div[lang]'):
                try:
                    text = art.find_element(By.CSS_SELECTOR, tsel).text
                    if text:
                        break
                except Exception:
                    pass

            thumbnail = _tw_thumb_url(_extract_video_thumbnail(art, By))
            duration  = _extract_video_duration(art, By)

            # Duration filter — only skip when duration is known (>0);
            # unknown-duration videos are kept to avoid endless scrolling.
            if duration and duration_filter and duration_filter != "any":
                if duration_filter == "short" and not (0 < duration <= 600):
                    continue
                if duration_filter == "medium" and not (600 < duration <= 1800):
                    continue
                if duration_filter == "long" and not (duration > 1800):
                    continue

            results.append({
                "id": tweet_id, "url": tweet_url,
                "title": text[:120] or f"Vídeo de @{username}",
                "hashtags": list(dict.fromkeys(re.findall(r"#(\w+)", text))),
                "uploader": username, "uploader_id": username,
                "duration": duration, "thumbnail": thumbnail,
                "view_count": 0, "like_count": 0,
            })
        except Exception as e:
            print(f"  parse: {e}")


def _ss_scroll_down(driver):
    """
    Scroll down one viewport at a time (not to the absolute bottom).
    This keeps the intersection-observer triggers that X uses to lazy-load
    new tweets firing correctly, instead of jumping past all pending content.
    """
    driver.execute_script("window.scrollBy(0, window.innerHeight * 1.5)")


def _ss_fetch_page(page_size=20):
    """
    Collect `page_size` new results by parsing visible articles then scrolling
    as needed.  Returns (results_list, has_more).
    """
    import time
    driver    = _SS["driver"]
    seen_ids  = _SS["seen_ids"]
    need_vc   = _SS["need_video_check"]
    dur_filt  = _SS.get("duration_filter", "any")
    results   = []

    # Parse whatever is already visible (may already have new articles from prior scroll)
    _ss_parse(driver, seen_ids, results, page_size, need_vc, dur_filt)

    while len(results) < page_size and not _SS["finished"]:
        prev_seen = len(seen_ids)
        _ss_scroll_down(driver)
        time.sleep(3)          # give X's lazy-loader time to fetch and render
        _SS["scroll_count"] += 1
        _ss_parse(driver, seen_ids, results, page_size, need_vc, dur_filt)

        if len(seen_ids) == prev_seen:
            _SS["no_new_streak"] += 1
            if _SS["no_new_streak"] >= 4:   # 4 empty scrolls → truly end of feed
                _SS["finished"] = True
                break
        else:
            _SS["no_new_streak"] = 0

        if _SS["scroll_count"] >= _SS_MAX_SCROLL:
            _SS["finished"] = True
            break

    _SS["last_used"] = time.time()
    has_more = not _SS["finished"]
    print(f"  page: {len(results)} new, {len(seen_ids)} total seen, scrolls={_SS['scroll_count']}, has_more={has_more}")
    return results, has_more


def _xf_close():
    _hard_kill_driver(_XF_SS.get("driver"))
    _XF_SS.update({
        "id": None, "driver": None, "seen_ids": set(),
        "duration": "any", "finished": False,
        "scroll_count": 0, "no_new_streak": 0, "last_used": 0,
        "category": "straight", "query": "",
    })


atexit.register(_xf_close)   # clean up on server shutdown


def _xf_open_session(category, query):
    """
    Create a headless Chrome session, navigate to the given xFree category, and
    type `query` into the site's own search box if provided (see the category
    note in _XF_SS's definition for why this can't just be a query param).
    Extracted out of the /api/search route so both the initial search and the
    crash-retry path (see _is_transient_browser_error) can reuse the same flow.

    Raises _NoResultsError if the category page never renders any videos (not
    retryable) — any other exception is a candidate transient browser crash
    for the caller to retry. Returns the driver on success.
    """
    import time
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.webdriver.common.by import By
    from selenium.webdriver.common.keys import Keys
    from selenium.common.exceptions import TimeoutException

    driver = _ss_driver()
    try:
        driver.get(f"https://www.xfree.com{_XF_CATEGORY_PATH.get(category, '/')}")
        try:
            WebDriverWait(driver, 20).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, ".wall__item"))
            )
        except TimeoutException:
            _hard_kill_driver(driver)
            raise _NoResultsError("Nenhum vídeo encontrado no xfree.com.")
        time.sleep(1)

        if query:
            # Category is Vuex state set by the page we just loaded — searching via
            # the site's own search box (client-side nav) keeps that state, unlike
            # navigating straight to a /search?q=... URL, which resets it.
            inp = WebDriverWait(driver, 10).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, "input[name=q]"))
            )
            driver.execute_script("arguments[0].click()", inp)
            inp.send_keys(query)
            inp.send_keys(Keys.ENTER)
            WebDriverWait(driver, 15).until(lambda drv: "search" in drv.current_url)
            time.sleep(1.5)

        return driver
    except _NoResultsError:
        raise
    except Exception:
        _hard_kill_driver(driver)
        raise


def _xf_scroll_down(driver):
    """Scroll one viewport at a time so xfree's scroll-triggered XHR fires naturally."""
    driver.execute_script("window.scrollBy(0, window.innerHeight * 1.5)")


def _xf_parse(driver, seen_ids, results, page_size, duration_filter="any"):
    """Read all currently rendered wall__item cards; append new unseen ones."""
    for item in _parse_xfree_blocks(driver.page_source):
        if len(results) >= page_size:
            break
        if item["id"] in seen_ids:
            continue
        seen_ids.add(item["id"])

        if duration_filter and duration_filter != "any":
            d = item["duration"]
            if duration_filter == "short" and not (0 < d <= 600):
                continue
            if duration_filter == "medium" and not (600 < d <= 1800):
                continue
            if duration_filter == "long" and not (d > 1800):
                continue

        results.append(item)


def _xf_fetch_page(page_size=20):
    """
    Collect `page_size` new xfree search results by parsing rendered cards then
    scrolling to trigger the site's own infinite-scroll XHR as needed.
    Returns (results_list, has_more).
    """
    import time
    driver   = _XF_SS["driver"]
    seen_ids = _XF_SS["seen_ids"]
    dur_filt = _XF_SS.get("duration", "any")
    results  = []

    _xf_parse(driver, seen_ids, results, page_size, dur_filt)

    while len(results) < page_size and not _XF_SS["finished"]:
        prev_seen = len(seen_ids)
        _xf_scroll_down(driver)
        time.sleep(2.5)         # give xfree's XHR time to fetch and render
        _XF_SS["scroll_count"] += 1
        _xf_parse(driver, seen_ids, results, page_size, dur_filt)

        if len(seen_ids) == prev_seen:
            _XF_SS["no_new_streak"] += 1
            if _XF_SS["no_new_streak"] >= 4:   # 4 empty scrolls → truly end of results
                _XF_SS["finished"] = True
                break
        else:
            _XF_SS["no_new_streak"] = 0

        if _XF_SS["scroll_count"] >= _XF_SS_MAX_SCROLL:
            _XF_SS["finished"] = True
            break

    _XF_SS["last_used"] = time.time()
    has_more = not _XF_SS["finished"]
    print(f"  xfree page: {len(results)} new, {len(seen_ids)} total seen, scrolls={_XF_SS['scroll_count']}, has_more={has_more}")
    return results, has_more


def _is_broken_youporn_direct(info, f):
    """
    YouPorn's dedicated yt-dlp extractor reports direct-MP4 formats
    (format_id like "1080p-4000k", protocol "https", vcodec/acodec both
    unset) alongside HLS ones — confirmed the direct URLs 410 Gone
    regardless of quality (a yt-dlp extractor bug, not fixable on our
    side), while the HLS formats work fine. Shared by every place that
    picks/lists a format for a video (the quality picker, the in-browser
    "assistir" preview, and the actual download) so a fix to the
    detection logic can't drift between them — a report of "funcionou no
    preview mas falhou no download" or vice versa would mean exactly
    that kind of drift.
    """
    return (
        info.get("extractor") == "YouPorn"
        and f.get("protocol") == "https"
        and f.get("vcodec") is None
    )


def _pick_safe_youporn_format(url):
    """
    For a YouPorn URL, resolve "best" to a specific working format_id up
    front instead of letting yt-dlp's own quality-ranking choose — its
    highest-ranked candidate is sometimes one of the broken direct-MP4
    formats (see _is_broken_youporn_direct), not reliably always an HLS
    one. Returns a format_id string, or None if resolution fails for any
    reason (caller falls back to the plain "best" selector, same
    behavior as before this existed).
    """
    try:
        opts = build_ydl_opts({"skip_download": True}, url=url)
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
        if not info:
            return None
        candidates = [
            f for f in info.get("formats", [])
            if f.get("vcodec") != "none" and not _is_broken_youporn_direct(info, f)
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda f: (f.get("height") or 0, f.get("tbr") or 0), reverse=True)
        return candidates[0].get("format_id") or None
    except Exception:
        return None


def _is_av1(f):
    """True for an AV1 stream. AV1 downloads are a compatibility trap: many
    players/TVs/phones (and older hardware decoders) can't play it properly, while
    H.264/AVC1 plays everywhere. XHamster, for one, offers every quality twice —
    AVC1 and AV1 — and AV1 was listed first."""
    return (f.get("vcodec") or "").lower().startswith(("av01", "av1"))


# ── XHamster stream resolution ───────────────────────────────────────────────
# XHamster now ships every stream URL in window.initials as an opaque ciphertext
# (not the old hex+xorshift scheme yt-dlp knows), so yt-dlp's own extractor dies
# with "No video formats found!" on *every* video — even on the newest yt-dlp
# release. Rather than reverse-engineer the obfuscated player JS (it will change
# again), let the site's own player decrypt it: load the page in headless Chrome
# and read the HLS master-playlist URL the player requests. That URL is then
# handed to yt-dlp as a plain m3u8, which it handles fine. Falls back to the old
# direct-URL path (returns None) if anything goes wrong.
_XH_VIDEO_RE = re.compile(
    r"^https?://(?:[\w-]+\.)?(?:xhamster\d*\.(?:com|desi|one)|xhms\.pro|xhday\.com|xhvid\.com)/videos/",
    re.I)
_XH_STREAM_TTL = 600          # signed URLs are valid for hours; 10 min is plenty for pick-then-download
_xh_stream_cache = {}         # page url -> (timestamp, meta)
_xh_stream_cache_lock = threading.Lock()
_xh_browser_slots = threading.Semaphore(2)   # each Chrome session costs ~1 GB; cap concurrency


def _is_xhamster_video_url(url):
    return bool(url and _XH_VIDEO_RE.match(url))


def _xh_prepare(url):
    """For an XHamster video page URL, return {"url": <h264 HLS master m3u8>,
    "title", "id", "uploader", "duration", "thumbnail", "http_headers"} or None
    (not an XHamster URL, or the browser couldn't resolve it)."""
    if not _is_xhamster_video_url(url):
        return None
    now = time.time()
    with _xh_stream_cache_lock:
        hit = _xh_stream_cache.get(url)
        if hit and now - hit[0] < _XH_STREAM_TTL:
            return hit[1]
    drv = None
    try:
        with _xh_browser_slots:
            drv = _ss_driver()
            drv.set_page_load_timeout(25)
            try:
                drv.get(url)
            except Exception:
                pass   # slow ads/trackers can time the load out; the player may still have requested the stream
            m3u8 = None
            for _ in range(40):
                names = drv.execute_script(
                    "return performance.getEntriesByType('resource').map(e => e.name)"
                    ".filter(n => n.indexOf('.m3u8') > -1)") or []
                m3u8 = next((n for n in names if "xhcdn.com" in n), None)
                if m3u8:
                    break
                time.sleep(0.5)
            if not m3u8:
                print(f"  XHamster: nenhum m3u8 capturado em {url}")
                return None
            page = drv.execute_script(
                "var i = window.initials || {}, vm = i.videoModel || {}, xp = i.xplayerSettings || {}, "
                "vi = xp.videoInfo || {}; return {title: vm.title || vi.title || '', "
                "id: vi.idHash || vm.idHash || '', duration: vm.duration || xp.duration || 0, "
                "thumbnail: vm.thumbURL || '', uploader: ((vm.author || vm.user || {}).name) || ''}") or {}
    except Exception as ex:
        print(f"  XHamster: falha ao resolver stream: {ex}")
        return None
    finally:
        if drv is not None:
            _hard_kill_driver(drv)
    headers = {"Referer": "https://xhamster.com/"}
    # The page loads the AV1 renditions (this browser supports AV1); swap to the
    # H.264 twin, which plays everywhere, if it exists.
    h264 = re.sub(r"\.av1\.mp4\.m3u8(?=$|\?)", ".h264.mp4.m3u8", m3u8)
    if h264 != m3u8:
        try:
            import requests
            if requests.get(h264, headers=headers, timeout=15).status_code == 200:
                m3u8 = h264
        except Exception:
            pass
    m = re.search(r"-([A-Za-z0-9]+)/?$", url.split("?")[0])
    meta = {"url": m3u8, "http_headers": headers,
            "title": (page.get("title") or "").strip() or "xhamster_video",
            "id": page.get("id") or (m.group(1) if m else "video"),
            "uploader": page.get("uploader") or "", "duration": page.get("duration") or 0,
            "thumbnail": page.get("thumbnail") or ""}
    with _xh_stream_cache_lock:
        _xh_stream_cache[url] = (time.time(), meta)
        for k in [k for k, v in _xh_stream_cache.items() if time.time() - v[0] > _XH_STREAM_TTL]:
            _xh_stream_cache.pop(k, None)
    return meta


def get_video_formats(url):
    xh = _xh_prepare(url)
    opts = build_ydl_opts({"skip_download": True, **({"http_headers": xh["http_headers"]} if xh else {})}, url=url)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(xh["url"] if xh else url, download=False)
            if info and xh:
                info.update({"title": xh["title"], "uploader": xh["uploader"],
                             "duration": xh["duration"], "thumbnail": xh["thumbnail"]})
            if info:
                fmts = []
                for f in info.get("formats", []):
                    if f.get("vcodec") == "none":
                        continue
                    if _is_broken_youporn_direct(info, f):
                        continue
                    size_b = f.get("filesize") or f.get("filesize_approx") or 0
                    fmts.append({
                        "format_id": f.get("format_id", ""),
                        "ext": f.get("ext", "mp4"),
                        "width": f.get("width", 0),
                        "height": f.get("height", 0),
                        "fps": f.get("fps", 0),
                        "vcodec": f.get("vcodec", ""),
                        "filesize_mb": round(size_b / 1048576, 2) if size_b else 0,
                        "tbr": f.get("tbr", 0),
                    })
                # Never offer AV1 when anything else exists (see _is_av1), and rank
                # by height then bitrate so the first entry — which the UI
                # pre-selects — is the best *compatible* one. It used to be sorted
                # by height only, leaving the original site order among ties, which
                # put the AV1 variant of each quality ahead of its AVC1 twin.
                fmts = [x for x in fmts if not _is_av1(x)] or fmts
                fmts.sort(key=lambda x: (x["height"] or 0, x["tbr"] or 0), reverse=True)
                return {"title": info.get("title", ""), "uploader": info.get("uploader", ""),
                        "duration": info.get("duration", 0), "thumbnail": info.get("thumbnail", ""),
                        "formats": fmts}
    except Exception as ex:
        print(f"Formats error: {ex}")
    return None


# Live tasks only: task_id -> {"stop": threading.Event(), "action": "pause"|"cancel", "filename": str|None}.
# Popped once download_task's thread exits (paused/cancelled/complete/error alike) —
# a paused task has no entry here, since nothing is running for it anymore; its
# resumable state lives in download_progress instead (see _resume_hint below).
_download_control = {}


class _DownloadPaused(Exception):
    pass


class _DownloadCancelledByUser(Exception):
    pass


def _remove_partial_files(filename):
    """Best-effort delete of a yt-dlp destination file and its .part/.ytdl siblings."""
    if not filename:
        return
    for candidate in (filename, filename + ".part", filename + ".ytdl"):
        try:
            if os.path.exists(candidate):
                os.remove(candidate)
        except Exception:
            pass


def download_task(task_id, url, format_id, out_dir):
    download_progress[task_id] = {"status": "downloading", "percent": 0}
    ctrl = {"stop": threading.Event(), "action": None, "filename": None}
    _download_control[task_id] = ctrl

    def hook(d):
        if d.get("filename"):
            ctrl["filename"] = d["filename"]
        if ctrl["stop"].is_set():
            raise (_DownloadCancelledByUser if ctrl["action"] == "cancel" else _DownloadPaused)()
        if d["status"] == "downloading":
            try:
                pct = float(d.get("_percent_str", "0%").strip().replace("%", ""))
            except:
                pct = 0
            download_progress[task_id].update({"percent": pct, "speed": d.get("_speed_str", ""), "eta": d.get("_eta_str", "")})
        elif d["status"] == "finished":
            download_progress[task_id].update({"status": "finished", "percent": 100})

    if format_id == "best" and "youporn.com" in url:
        # Letting yt-dlp's own "best" selector choose isn't safe here — its
        # top-ranked candidate is sometimes one of the known-broken direct-MP4
        # formats (_is_broken_youporn_direct), not reliably always a working
        # HLS one, so a plain "best" download could fail unpredictably even
        # though the quality picker and preview already avoid offering that
        # format. Resolve to a specific working format_id up front instead;
        # falls through to plain "best" if resolution fails for any reason.
        format_id = _pick_safe_youporn_format(url) or format_id

    # format_sort: among otherwise-equal candidates (and for the "best"/"best[height<=N]"
    # selectors the UI sends), prefer H.264 over AV1/VP9/HEVC so the saved file
    # plays in any ordinary player. An explicit format_id from the picker is
    # unaffected; if a site only has non-H.264 streams, those are still used.
    outtmpl = os.path.join(out_dir, "%(title)s_%(id)s.%(ext)s")
    extra = {}
    xh = _xh_prepare(url)   # None for non-XHamster URLs / if resolution failed
    if xh:
        # yt-dlp is handed the bare m3u8, so it can't know the title/id — bake
        # them into the (literal) filename template instead.
        safe_title = yt_dlp.utils.sanitize_filename(xh["title"], restricted=False)[:150].replace("%", "%%")
        outtmpl = os.path.join(out_dir, f"{safe_title}_{xh['id']}.%(ext)s")
        extra["http_headers"] = xh["http_headers"]
    opts = build_ydl_opts({"format": format_id,
                            "format_sort": ["vcodec:h264"],
                            "outtmpl": outtmpl,
                            "progress_hooks": [hook], "merge_output_format": "mp4", **extra}, url=url)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(xh["url"] if xh else url, download=True)
            if info and xh:
                info.update({"title": xh["title"], "id": xh["id"]})
            if not info:
                download_progress[task_id] = {
                    "status": "error",
                    "error": "Nenhum vídeo encontrado neste tweet (pode ser embed externo ou tweet sem vídeo)",
                }
                return
            # prepare_filename may return path without final extension after merge;
            # look for the actual file on disk as fallback
            fp = ydl.prepare_filename(info)
            if not os.path.exists(fp):
                # yt-dlp might have merged into .mp4 — find the most recent file
                candidates = sorted(
                    glob.glob(os.path.join(out_dir, f"*{info.get('id', '')}*")),
                    key=os.path.getmtime, reverse=True,
                )
                fp = candidates[0] if candidates else fp
            if not os.path.exists(fp):
                # `ignoreerrors: True` (see build_ydl_opts) means yt-dlp can swallow a
                # failure in a later step — e.g. the HLS->MP4 remux/merge — and still
                # return `info` as if extraction succeeded, with no file actually on
                # disk. Reporting "complete" in that case lied to the user (seen with
                # a YouPorn download: UI said "concluído", /api/download/file/<id>
                # 404'd). Report it as the failure it actually is instead.
                download_progress[task_id] = {
                    "status": "error",
                    "error": "O download não produziu um arquivo final (pode ter falhado no merge do vídeo) — tente novamente.",
                }
                return
            download_progress[task_id].update({
                "status": "complete", "filepath": fp, "filename": os.path.basename(fp),
            })
            try:
                size = os.path.getsize(fp) if os.path.exists(fp) else 0
                _record_download_history(url, info.get("title") or os.path.basename(fp), os.path.basename(fp), size)
            except Exception as ex:
                print(f"  Erro gravando histórico de download: {ex}")
    except _DownloadPaused:
        # Deliberately leave the .part file on disk — yt-dlp resumes from it via
        # HTTP Range requests when download_task runs again with the same
        # url/format_id (same deterministic outtmpl -> same destination path).
        download_progress[task_id].update({
            "status": "paused", "url": url, "format_id": format_id, "filename": ctrl["filename"],
        })
    except _DownloadCancelledByUser:
        _remove_partial_files(ctrl["filename"])
        download_progress[task_id] = {"status": "cancelled"}
    except Exception as ex:
        download_progress[task_id] = {"status": "error", "error": str(ex)}
    finally:
        _download_control.pop(task_id, None)


# ── Routes ───────────────────────────────────────────────────────────────────

@app.route("/api/health")
def health():
    return jsonify({"status": "ok"})

@app.route("/api/session")
def session_info():
    has_cookies = os.path.exists(COOKIES_FILE)
    return jsonify({**session_state, "has_cookies": has_cookies, "download_dir": DOWNLOAD_DIR})


@app.route("/api/settings/download-dir")
def get_download_dir():
    return jsonify({"download_dir": DOWNLOAD_DIR, "default_download_dir": _DEFAULT_DOWNLOAD_DIR})


@app.route("/api/settings/download-dir", methods=["POST"])
def set_download_dir():
    d = request.json or {}
    path = (d.get("path") or "").strip()
    if not path:
        return jsonify({"success": False, "error": "Informe um caminho."}), 400
    ok, err = _set_download_dir(path)
    if not ok:
        return jsonify({"success": False, "error": err})
    return jsonify({"success": True, "download_dir": DOWNLOAD_DIR})

# ── Search history / favorites ─────────────────────────────────────────────
# Server-side (SQLite), replacing the old localStorage-only version — see
# _add_search_history/_list_search_history above. Every endpoint returns the
# full, up-to-date list so the frontend doesn't need to re-derive dedup/cap
# logic itself; the server is now the single source of truth.

@app.route("/api/history")
def get_history():
    return jsonify(_list_search_history())


@app.route("/api/history", methods=["POST"])
def add_history():
    entry = request.json or {}
    if not entry.get("platform"):
        return jsonify({"error": "platform é obrigatório."}), 400
    return jsonify(_add_search_history(entry))


@app.route("/api/history/<hid>/favorite", methods=["POST"])
def favorite_history(hid):
    conn = _search_history_conn()
    try:
        row = conn.execute("SELECT favorite FROM search_history WHERE id=?", (hid,)).fetchone()
        if not row:
            return jsonify({"error": "not_found"}), 404
        conn.execute("UPDATE search_history SET favorite=? WHERE id=?", (0 if row[0] else 1, hid))
        conn.commit()
    finally:
        conn.close()
    return jsonify(_list_search_history())


@app.route("/api/history/<hid>", methods=["DELETE"])
def delete_history(hid):
    conn = _search_history_conn()
    try:
        conn.execute("DELETE FROM search_history WHERE id=?", (hid,))
        conn.commit()
    finally:
        conn.close()
    return jsonify(_list_search_history())


@app.route("/api/history/clear", methods=["POST"])
def clear_history():
    """Clears only non-favorite entries — mirrors "Limpar histórico" in the UI,
    which has always preserved starred entries."""
    conn = _search_history_conn()
    try:
        conn.execute("DELETE FROM search_history WHERE favorite=0")
        conn.commit()
    finally:
        conn.close()
    return jsonify(_list_search_history())

# ── Auth endpoints ────────────────────────────────────────────────────────────

@app.route("/api/auth/auto-import", methods=["POST"])
def auto_import():
    """Try to auto-import cookies from installed browser"""
    data = request.json or {}
    browser = data.get("browser", "auto")

    if browser in ("chrome", "auto"):
        db = find_chrome_cookie_db()
        if db:
            ok, msg = extract_x_cookies_from_chrome(db)
            if ok:
                session_state.update({"logged_in": True, "method": "chrome"})
                return jsonify({"success": True, "message": msg, "browser": "Chrome"})
            # Chrome cookies likely encrypted by keyring — try yt-dlp as fallback
            ok2, msg2 = extract_x_cookies_via_ytdlp("chrome")
            if ok2:
                session_state.update({"logged_in": True, "method": "chrome"})
                return jsonify({"success": True, "message": msg2, "browser": "Chrome"})
            if browser == "chrome":
                return jsonify({"success": False, "error": f"{msg} | yt-dlp: {msg2}"})

    if browser in ("firefox", "auto"):
        db = find_firefox_cookie_db()
        if db:
            ok, msg = extract_x_cookies_from_firefox(db)
            if ok:
                session_state.update({"logged_in": True, "method": "firefox"})
                return jsonify({"success": True, "message": msg, "browser": "Firefox"})
            if browser == "firefox":
                return jsonify({"success": False, "error": msg})
        else:
            # Firefox not found via direct DB — try yt-dlp (also works for snap)
            ok2, msg2 = extract_x_cookies_via_ytdlp("firefox")
            if ok2:
                session_state.update({"logged_in": True, "method": "firefox"})
                return jsonify({"success": True, "message": msg2, "browser": "Firefox"})
            if browser == "firefox":
                return jsonify({"success": False, "error": "Firefox não encontrado ou sem cookies do X."})

    if browser == "auto":
        return jsonify({"success": False, "error": "Nenhum navegador com cookies do X encontrado. Tente a aba 'Via yt-dlp' ou cole os cookies manualmente."})

    return jsonify({"success": False, "error": "Navegador não encontrado."})


@app.route("/api/auth/paste-cookies", methods=["POST"])
def paste_cookies():
    """Import cookies from pasted text (JSON or Netscape format)"""
    data = request.json or {}
    text = data.get("cookies", "").strip()
    if not text:
        return jsonify({"success": False, "error": "Nenhum cookie fornecido."})
    
    ok, msg = import_cookies_from_text(text)
    if ok:
        session_state.update({"logged_in": True, "method": "paste"})
    return jsonify({"success": ok, "message": msg if ok else None, "error": msg if not ok else None})


@app.route("/api/auth/yt-dlp-browser", methods=["POST"])
def ytdlp_browser():
    """Use yt-dlp's built-in browser cookie extraction"""
    data = request.json or {}
    browser = data.get("browser", "chrome")  # chrome, firefox, edge, safari, opera

    # yt-dlp writes cookies to cookiefile during __init__ / __exit__, not during
    # extract_info — so the URL failing as "Unsupported" is fine; cookies are
    # still written. We ignore the URL error and check the file afterward.
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": True,
        "logger": _QuietLogger(),
        "cookiesfrombrowser": (browser,),
        "cookiefile": COOKIES_FILE,
        "playlistend": 1,
    }
    init_error = None
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            try:
                ydl.extract_info("https://x.com/", download=False)
            except Exception:
                pass  # URL may not be a supported extractor; cookies still exported on __exit__
    except Exception as e:
        init_error = str(e)

    if os.path.exists(COOKIES_FILE):
        cookies = load_cookies_dict()
        if cookies.get("auth_token"):
            session_state.update({"logged_in": True, "method": browser})
            return jsonify({"success": True, "message": f"Cookies extraídos do {browser.capitalize()}!"})
        return jsonify({
            "success": False,
            "error": f"Cookies exportados mas sem token de autenticação do X. Certifique-se de estar logado no X no {browser.capitalize()} e tente novamente."
        })

    err_msg = init_error or f"Não foi possível extrair cookies do {browser.capitalize()}. Verifique se está instalado e logado no X."
    return jsonify({"success": False, "error": err_msg})


@app.route("/api/auth/validate", methods=["POST"])
def validate():
    ok, msg = validate_cookies()
    # Always sync — previously this only flipped to True and never back to False,
    # so once cookies expired mid-session the app kept believing "logged_in: true"
    # until an explicit logout, and searches/uploads failed with X's raw API errors
    # instead of the app showing the re-auth screen.
    session_state["logged_in"] = ok
    return jsonify({"valid": ok, "message": msg})


@app.route("/api/auth/logout", methods=["POST"])
def logout():
    session_state.update({"logged_in": False, "username": "", "method": ""})
    if os.path.exists(COOKIES_FILE):
        os.remove(COOKIES_FILE)
    return jsonify({"success": True})


# ── Video endpoints ──────────────────────────────────────────────────────────

@app.route("/api/search", methods=["POST"])
def search():
    import urllib.parse, time

    d = request.json or {}
    q        = d.get("query", "").strip()
    t        = d.get("type", "keyword")
    platform = d.get("platform", "x").lower()
    page_size = max(5, min(int(d.get("count", 20)), 40))

    # ── xFree (home + search) — client-side infinite scroll, needs a real browser ──
    if platform == "xfree":
        category = d.get("category", "straight")
        if category not in _XF_CATEGORY_PATH:
            category = "straight"
        _xf_close()
        duration = d.get("duration", "any")
        last_err = None
        for attempt in range(_BROWSER_RETRY_ATTEMPTS):
            driver = None
            try:
                driver = _xf_open_session(category, q)

                sid = str(uuid.uuid4())[:12]
                _XF_SS.update({
                    "id": sid, "driver": driver, "seen_ids": set(),
                    "duration": duration, "finished": False,
                    "scroll_count": 0, "no_new_streak": 0, "last_used": time.time(),
                    "category": category, "query": q,
                })
                driver = None  # ownership transferred to _XF_SS; don't quit it below

                results, has_more = _xf_fetch_page(page_size)
                _record_scraper_outcome("xfree", bool(results), context=f"category={category} query={q!r}")
                if not results and not has_more:
                    return jsonify({"error": "Nenhum vídeo encontrado no xfree.com.",
                                    "results": [], "has_more": False})
                return jsonify({
                    "results": _mark_downloaded(results), "count": len(results),
                    "has_more": has_more, "search_id": sid,
                })
            except _NoResultsError as e:
                _hard_kill_driver(driver)
                # xFree has no login wall — every _NoResultsError here means the
                # category page rendered but no .wall__item ever appeared, which
                # a real category page should always have.
                _record_scraper_outcome("xfree", False, context=f"category={category} query={q!r}")
                return jsonify({"error": str(e), "results": [], "has_more": False})
            except Exception as e:
                _hard_kill_driver(driver)
                _xf_close()
                last_err = e
                if attempt + 1 < _BROWSER_RETRY_ATTEMPTS and _is_transient_browser_error(e):
                    delay = 3 * (attempt + 1)  # 3s, 6s, 9s — escalating, in case contention is a longer dip
                    print(f"  xfree: sessão do navegador travou ({e}) — tentativa {attempt+2}/{_BROWSER_RETRY_ATTEMPTS} em {delay}s...")
                    time.sleep(delay)
                    continue
                break
        if _is_transient_browser_error(last_err):
            _self_heal_restart(f"xfree esgotou {_BROWSER_RETRY_ATTEMPTS} tentativas: {last_err}")
        return jsonify({"error": f"Erro no navegador: {last_err}", "results": [], "has_more": False}), 500

    # ── External sites (XHamster, XVideos, Pornhub, XNXX, TNAFlix) ────────────
    if platform in ("xhamster", "xvideos", "pornhub", "xnxx", "tnaflix", "redtube",
                    "youporn", "tube8", "thumbzilla", "eporner", "youjizz",
                    "nuvid", "hellporno", "anyporn", "anysex", "hclips"):
        # query="" is valid now — it means "Home" (browse the category's landing feed)
        sort     = d.get("sort", "relevance")
        duration = d.get("duration", "any")
        category = d.get("category", "straight")
        if t == "creator" and (platform == "xhamster" or platform in _PROFILE_PATHS or platform in _PUBLIC_VIDEO_SITES):
            q = _XH_CREATOR_PREFIX + q
            duration = "any"
        # XHamster/Pornhub start at page 1; XVideos starts at page 0
        first_page = 0 if platform == "xvideos" else 1
        sid = str(uuid.uuid4())[:12]
        ss = _SITE_SS[platform]
        ss.update({
            "id": sid, "site": platform, "query": q,
            "page": first_page + 1,   # next page to fetch
            "sort": sort, "duration": duration, "category": category,
            "seen_ids": set(), "empty_streak": 0, "finished": False, "last_used": time.time(),
        })
        results, raw_count, err = search_site_page(platform, q, page=first_page, sort=sort, duration=duration, category=category)
        if not q:
            # Only home/category browsing, not keyword searches — a rare
            # keyword can legitimately return zero, but a category landing
            # page should always have content.
            _record_scraper_outcome(platform, raw_count > 0, context=f"category={category}")
        if err and not results:
            return jsonify({"error": err, "results": [], "has_more": False})
        # The scrape above is the slow part (a real network round-trip) — if a
        # newer search for this same platform started and reset `ss` while this
        # one was in flight (e.g. clicking a platform tab auto-fires a Home
        # search, then switching to Search and submitting before that first one
        # finishes), `ss["id"]` no longer matches our own `sid`. Returning the
        # results we already fetched to *this* caller is still correct — but
        # writing any of the mutations below would stomp the newer search's
        # state with stale data (confirmed reproducing this exact race: Nuvid's
        # auto Home search landed its `finished=True` after a Search had
        # already reset and returned real results, silently breaking that
        # search's "carregar mais" with no error at all). Skip straight to
        # returning this response instead.
        if ss["id"] != sid:
            return jsonify({
                "results": _mark_downloaded(results), "count": len(results),
                "has_more": raw_count >= 10, "search_id": sid,
            })
        # has_more based on raw page size: if the site returned a full page, there are likely more
        has_more = raw_count >= 10
        if raw_count == 0:
            ss["finished"] = True
            has_more = False
        # XVideos' category landing page returns the exact same set regardless of
        # page — there's no more to fetch, so don't offer a "load more" that would
        # just loop forever getting 0 new (deduped) results.
        if platform == "xvideos" and not q:
            has_more = False
            ss["finished"] = True
        # TNAFlix: same non-paginating-landing-page quirk as XVideos above, but
        # broader — it applies to Home (any category) AND to a keyword search
        # under any non-straight category, since _scrape_tnaflix silently falls
        # back to browsing that category's (non-paginating) tag page whenever
        # it can't combine the category with the typed query.
        if platform == "tnaflix" and (not q or category != "straight"):
            has_more = False
            ss["finished"] = True
        # Nuvid's Home landing page returns the exact same set regardless of
        # page (confirmed against the live site) — same non-paginating-landing-
        # page quirk as XVideos/TNAFlix above.
        if platform == "nuvid" and not q:
            has_more = False
            ss["finished"] = True
        # HellPorno's Search results don't paginate at all — `/search/N/?q=`
        # returns the exact same set for every N (confirmed against the live
        # site: identical content, not a caching artifact). Home browsing
        # paginates fine, so this only restricts keyword search.
        if platform == "hellporno" and q:
            has_more = False
            ss["finished"] = True
        # Dedup — some sites (e.g. Pornhub category browsing) repeat a handful of
        # promoted items across consecutive pages.
        results = [r for r in results if r["id"] not in ss["seen_ids"] and not ss["seen_ids"].add(r["id"])]
        return jsonify({
            "results": _mark_downloaded(results), "count": len(results),
            "has_more": has_more, "search_id": sid,
        })

    # ── X.com via Selenium ────────────────────────────────────────────────────
    if t not in ("home", "following") and not q:
        return jsonify({"error": "Query obrigatória"}), 400

    if t == "user":
        url, need_vc = f"https://x.com/{q.lstrip('@')}/media", True
    elif t == "home":
        url, need_vc = "https://x.com/home", True
    elif t == "following":
        # Same page as "home" — the "Seguindo" tab is selected via click below.
        url, need_vc = "https://x.com/home", True
    else:
        if t == "hashtag":
            q = "#" + q.lstrip("#")
        enc = urllib.parse.quote(f"{q} filter:videos")
        # The Videos tab renders a grid without tweet articles.
        url, need_vc = f"https://x.com/search?q={enc}&src=typed_query&f=top", False

    _ss_close()
    last_err = None
    for attempt in range(_BROWSER_RETRY_ATTEMPTS):
        driver = None
        try:
            driver = _x_open_session(t, url, need_vc)

            sid = str(uuid.uuid4())[:12]
            _SS.update({
                "id": sid, "driver": driver, "seen_ids": set(),
                "need_video_check": need_vc, "duration_filter": d.get("duration", "any"),
                "finished": False,
                "scroll_count": 0, "no_new_streak": 0, "last_used": time.time(),
                "url": url, "type": t,
            })
            driver = None  # ownership transferred to _SS; don't quit it below

            results, has_more = _ss_fetch_page(page_size)
            if t in ("home", "following"):
                # Only the feed types, not keyword/hashtag/user searches — a
                # narrow keyword search can legitimately return zero results,
                # but an active account's own feed should always have tweets.
                _record_scraper_outcome("x", bool(results), context=f"type={t}")
            return jsonify({
                "results": _mark_downloaded(results), "count": len(results),
                "has_more": has_more, "search_id": sid,
            })
        except _NoResultsError as e:
            _hard_kill_driver(driver)
            # Exclude the "needs login" case — that's an auth problem, not a
            # sign the tweet-parsing logic broke.
            if t in ("home", "following") and "solicitou login" not in str(e):
                _record_scraper_outcome("x", False, context=f"type={t}")
            return jsonify({"error": str(e), "results": [], "has_more": False})
        except Exception as e:
            # If the crash happened before `driver` was handed off to _SS (e.g.
            # during initial navigation), _ss_close() below won't see it — clean
            # it up here so the Chrome/chromedriver process and its --user-data-dir
            # don't leak.
            _hard_kill_driver(driver)
            _ss_close()
            last_err = e
            if attempt + 1 < _BROWSER_RETRY_ATTEMPTS and _is_transient_browser_error(e):
                delay = 3 * (attempt + 1)  # 3s, 6s, 9s — escalating, in case contention is a longer dip
                print(f"  X: sessão do navegador travou ({e}) — tentativa {attempt+2}/{_BROWSER_RETRY_ATTEMPTS} em {delay}s...")
                time.sleep(delay)
                continue
            break
    if _is_transient_browser_error(last_err):
        _self_heal_restart(f"X esgotou {_BROWSER_RETRY_ATTEMPTS} tentativas: {last_err}")
    return jsonify({"error": f"Erro no navegador: {last_err}", "results": [], "has_more": False}), 500


# ── Background search tasks ───────────────────────────────────────────────────
# A fresh search (especially X/xFree via Selenium, or "buscar em tudo" running
# all 5 platforms one after another) can take from several seconds to over a
# minute. Previously that whole time lived inside a single blocking fetch() on
# the client — if the tab got backgrounded (phone screen off, user switches
# app) mobile browsers throttle or fully suspend JS/networking, and the
# in-flight request either stalls or is dropped, losing the search entirely.
# Same fix as downloads: the actual work moves into a server-side thread that
# keeps running regardless of what the client tab does, tracked in
# _search_tasks and polled by task_id — /api/search itself is untouched and
# still works exactly as before for anything that wants a synchronous call.
_search_tasks = {}
_SEARCH_TASK_MAX_AGE = 3600  # seconds — stale finished tasks get swept by the watchdog
# tube8/thumbzilla deliberately excluded — yt-dlp can't actually download from
# either right now (Tube8's extractor is broken against the site's current URL
# scheme, Thumbzilla has no extractor at all), so "buscar em tudo" would surface
# results the user can't do anything with. hellporno is excluded too: the whole
# domain started returning 403 with "cf-mitigated: challenge" (Cloudflare Turnstile
# blocking Home, search and pagination alike) after working fine the day it was
# implemented — may be IP-reputation-based from testing traffic, may be permanent.
# All three still work as single-platform search/browse if hit directly
# (search_site_page, _SITE_SS) — only excluded from this aggregate list.
_ALL_SEARCH_PLATFORMS = ["x", "xhamster", "xvideos", "xfree", "pornhub", "xnxx", "tnaflix", "redtube",
                          "youporn", "eporner", "youjizz", "nuvid", "anyporn", "anysex", "hclips"]


def _call_search_view(body):
    """
    Invoke the existing `search()` view function as if a real POST /api/search
    request had arrived, without going through actual HTTP — reuses every
    branch of that function verbatim (xfree/xhamster/xvideos/pornhub/X, retry
    logic, session bookkeeping, all of it) instead of duplicating any of that
    logic for background execution. `test_request_context` synthesizes a real
    Flask request/app context so `request.json` etc. work normally inside;
    `app.make_response` normalizes whatever the view returned (a bare
    Response, or a (body, status) tuple) the same way Flask's own dispatcher
    would for a real request.
    """
    with app.test_request_context("/api/search", method="POST", json=body):
        rv = search()
        resp = app.make_response(rv)
        return resp.status_code, resp.get_json()


def _run_single_search_task(task_id, body):
    _search_tasks[task_id] = {"status": "running", "kind": "single", "started": time.time()}
    try:
        status_code, resp = _call_search_view(body)
        is_error = status_code >= 400 or bool(resp.get("error"))
        _search_tasks[task_id] = {
            "status": "error" if is_error else "complete",
            "kind": "single", "body": resp, "finished": time.time(),
        }
    except Exception as e:
        _search_tasks[task_id] = {"status": "error", "kind": "single",
                                   "body": {"error": f"Erro no navegador: {e}"}, "finished": time.time()}


# "Buscar em tudo" category selector (Tudo | Hétero | Trans | Lésbica).
# For each platform, which of trans/sapphic exist as a real category that also
# combines with a keyword search (checked against each scraper's own notes):
# those get the category itself. Everywhere else — no such category, or the
# site's search ignores it (Pornhub Trans, TNAFlix, RedTube, XNXX Sapphic,
# Eporner, AnySex Sapphic, ...) — the category word is added to the query
# instead, since a category that silently drops the keyword would return
# unrelated videos. Hétero never adds a word: it is the default everywhere.
_ALL_CAT_NATIVE = {
    "xhamster": {"trans"}, "xvideos": {"trans"}, "xfree": {"trans"}, "xnxx": {"trans"},
    "pornhub": {"sapphic"}, "anyporn": {"trans", "sapphic"}, "anysex": {"trans"},
    "hclips": {"trans"},
}
_ALL_CAT_WORD = {"trans": "trans", "sapphic": "lesbian"}


def _body_for_all_platform(platform, d):
    body = _body_for_all_platform_base(platform, d)
    cat = d.get("allCategory", "any")
    if cat not in ("straight", "trans", "sapphic"):
        return body   # "any": each platform keeps its own selected category, as before
    if cat == "straight" or cat in _ALL_CAT_NATIVE.get(platform, ()):
        if "category" in body:
            body["category"] = cat
    else:
        if "category" in body:
            body["category"] = "straight"
        body["query"] = f"{body['query']} {_ALL_CAT_WORD[cat]}".strip()
    return body


def _body_for_all_platform_base(platform, d):
    q = d.get("query", "")
    count = d.get("count", 20)
    if platform == "x":
        return {"query": q, "type": "keyword", "platform": "x", "duration": "any", "count": count}
    if platform == "xfree":
        return {"query": q, "platform": "xfree", "type": "search", "category": d.get("xfCategory", "straight"), "count": count}
    if platform == "pornhub":
        return {"query": q, "platform": "pornhub", "type": "search", "category": d.get("phCategory", "straight"), "count": count}
    if platform == "xnxx":
        return {"query": q, "platform": "xnxx", "type": "search", "category": d.get("xnCategory", "straight"), "count": count}
    if platform == "tnaflix":
        return {"query": q, "platform": "tnaflix", "type": "search", "category": d.get("tfCategory", "straight"), "count": count}
    if platform == "redtube":
        return {"query": q, "platform": "redtube", "type": "search", "category": d.get("rtCategory", "straight"), "count": count}
    if platform == "youporn":
        return {"query": q, "platform": "youporn", "type": "search", "category": d.get("ypCategory", "straight"), "count": count}
    if platform == "tube8":
        return {"query": q, "platform": "tube8", "type": "search", "category": d.get("t8Category", "straight"), "count": count}
    if platform == "thumbzilla":
        return {"query": q, "platform": "thumbzilla", "type": "search", "category": d.get("tzCategory", "straight"), "count": count}
    if platform == "eporner":
        return {"query": q, "platform": "eporner", "type": "search", "category": d.get("epCategory", "straight"), "count": count}
    if platform == "youjizz":
        return {"query": q, "platform": "youjizz", "type": "search", "count": count}
    if platform == "nuvid":
        return {"query": q, "platform": "nuvid", "type": "search", "count": count}
    if platform == "hellporno":
        return {"query": q, "platform": "hellporno", "type": "search", "count": count}
    if platform == "anyporn":
        return {"query": q, "platform": "anyporn", "type": "search", "category": d.get("apCategory", "straight"), "count": count}
    if platform == "hclips":
        return {"query": q, "platform": "hclips", "type": "search", "category": d.get("hcCategory", "straight"), "count": count}
    if platform == "anysex":
        return {"query": q, "platform": "anysex", "type": "search", "category": d.get("asCategory", "straight"), "count": count}
    return {"query": q, "platform": platform, "type": "search", "sort": "relevance", "duration": "any",
            "category": d.get("siteCategory", "straight"), "count": count}


def _run_aggregate_search_task(task_id, d):
    task = {
        "status": "running", "kind": "aggregate", "started": time.time(),
        "results": [], "done": 0, "total": len(_ALL_SEARCH_PLATFORMS), "current": None,
        "search_ids": {}, "has_more": {},
    }
    _search_tasks[task_id] = task
    any_results = False
    for i, p in enumerate(_ALL_SEARCH_PLATFORMS):
        task["current"] = p
        task["done"] = i
        try:
            status_code, resp = _call_search_view(_body_for_all_platform(p, d))
            if status_code < 400 and not resp.get("error") and resp.get("results"):
                any_results = True
                tagged = [{**r, "_platform": p} for r in resp["results"]]
                task["results"] = task["results"] + tagged
                task["search_ids"][p] = resp.get("search_id")
                task["has_more"][p] = bool(resp.get("has_more"))
        except Exception:
            pass  # skip this platform, keep going with the rest — same as before
    task["current"] = None
    task["done"] = task["total"]
    task["status"] = "complete"
    task["finished"] = time.time()
    if not any_results:
        task["error"] = "Nenhum vídeo encontrado em nenhuma plataforma."


@app.route("/api/search/start", methods=["POST"])
def search_task_start():
    d = request.json or {}
    task_id = str(uuid.uuid4())
    threading.Thread(target=_run_single_search_task, args=(task_id, d), daemon=True).start()
    return jsonify({"task_id": task_id})


@app.route("/api/search/start_all", methods=["POST"])
def search_task_start_all():
    d = request.json or {}
    task_id = str(uuid.uuid4())
    threading.Thread(target=_run_aggregate_search_task, args=(task_id, d), daemon=True).start()
    return jsonify({"task_id": task_id})


@app.route("/api/search/task/<tid>")
def search_task_status(tid):
    return jsonify(_search_tasks.get(tid, {"status": "not_found"}))


@app.route("/api/search/more", methods=["POST"])
def search_more():
    import time
    d = request.json or {}
    sid       = d.get("search_id", "")
    page_size = max(5, min(int(d.get("count", 20)), 40))

    # ── xFree search session (Selenium) ──────────────────────────────────────
    if _XF_SS["id"] == sid:
        if time.time() - _XF_SS.get("last_used", 0) > _XF_SS_TIMEOUT:
            _xf_close()
            return jsonify({"error": "Sessão expirada — faça uma nova busca.",
                            "results": [], "has_more": False}), 400
        if _XF_SS["finished"]:
            return jsonify({"results": [], "has_more": False, "search_id": sid})
        try:
            results, has_more = _xf_fetch_page(page_size)
            return jsonify({
                "results": _mark_downloaded(results), "count": len(results),
                "has_more": has_more, "search_id": sid,
            })
        except Exception as e:
            if not _is_transient_browser_error(e):
                _xf_close()
                return jsonify({"error": f"Erro ao carregar mais: {e}",
                                "results": [], "has_more": False}), 500
            # chromedriver/Chrome died mid-scroll — reopen on the same category
            # (+ redo the search box if there was a query) and keep going from
            # where we left off; seen_ids/scroll_count carry over so already-
            # shown items get filtered rather than repeated.
            print(f"  xfree: sessão do navegador travou ({e}) — tentando retomar 'carregar mais'...")
            saved = dict(_XF_SS)
            _xf_close()
            time.sleep(3)  # let a momentary memory/CPU spike pass before reopening
            try:
                driver = _xf_open_session(saved.get("category", "straight"), saved.get("query", ""))
                _XF_SS.update({
                    "id": sid, "driver": driver, "seen_ids": saved["seen_ids"],
                    "duration": saved["duration"], "finished": False,
                    "scroll_count": saved["scroll_count"], "no_new_streak": 0,
                    "last_used": time.time(),
                    "category": saved.get("category", "straight"), "query": saved.get("query", ""),
                })
                results, has_more = _xf_fetch_page(page_size)
                return jsonify({
                    "results": _mark_downloaded(results), "count": len(results),
                    "has_more": has_more, "search_id": sid,
                })
            except Exception as e2:
                _xf_close()
                if _is_transient_browser_error(e2):
                    _self_heal_restart(f"xfree falhou ao retomar 'carregar mais': {e2}")
                return jsonify({"error": f"Erro ao carregar mais: {e2}",
                                "results": [], "has_more": False}), 500

    # ── Site session (XHamster / XVideos / Pornhub) ──────────────────────────
    # Each site has its own slot now (see _SITE_SS definition) — look up which
    # one (if any) this search_id belongs to rather than assuming a single slot.
    site_match = next((site for site, ss in _SITE_SS.items() if ss["id"] == sid), None)
    if site_match:
        ss = _SITE_SS[site_match]
        if time.time() - ss.get("last_used", 0) > _SITE_SS_TIMEOUT:
            ss.update({"id": None, "finished": True})
            return jsonify({"error": "Sessão expirada — faça uma nova busca.",
                            "results": [], "has_more": False}), 400
        if ss["finished"]:
            return jsonify({"results": [], "has_more": False, "search_id": sid})
        cur_page = ss["page"]
        results, raw_count, err = search_site_page(
            ss["site"], ss["query"],
            page=cur_page,
            sort=ss.get("sort", "relevance"),
            duration=ss.get("duration", "any"),
            category=ss.get("category", "straight"),
        )
        ss["page"]      = cur_page + 1
        ss["last_used"] = time.time()
        has_more = raw_count >= 10   # if site returned content, assume more pages exist
        if raw_count == 0:
            ss["finished"] = True
            has_more = False
        # Dedup — some sites (e.g. Pornhub category browsing) repeat a handful of
        # promoted items across consecutive pages.
        results = [r for r in results if r["id"] not in ss["seen_ids"] and not ss["seen_ids"].add(r["id"])]
        # A page that scraped fine (raw_count >= 10) but came back 100% already-seen
        # after dedup is unusual — deep manual paging through RedTube's own site
        # confirmed genuinely fresh content past page 25 for a query that triggered
        # this, so a single all-duplicate page is more likely a transient hiccup
        # (e.g. a stale/cached response under bursty request timing) than the site
        # actually running out of results. But trusting raw page size alone for
        # `has_more` forever is also wrong: combined with the infinite-scroll effect
        # re-firing the instant it's reattached whenever the grid is still "near the
        # bottom" (trivially true when 0 new cards just got added), one transient
        # hiccup turned into a silent, rapid loop burning through page numbers with
        # the user seeing nothing load. Splitting the difference: only give up after
        # a few *consecutive* all-duplicate pages, not the first one.
        if raw_count > 0 and not results:
            ss["empty_streak"] += 1
        else:
            ss["empty_streak"] = 0
        if ss["empty_streak"] >= 3:
            ss["finished"] = True
            has_more = False
        return jsonify({
            "results": _mark_downloaded(results), "count": len(results),
            "has_more": has_more, "search_id": sid,
        })

    # ── X session (Selenium) ──────────────────────────────────────────────────
    if (not _SS["driver"]
            or _SS["id"] != sid
            or time.time() - _SS.get("last_used", 0) > _SS_TIMEOUT):
        _ss_close()
        return jsonify({"error": "Sessão expirada — faça uma nova busca.",
                        "results": [], "has_more": False}), 400

    if _SS["finished"]:
        return jsonify({"results": [], "has_more": False, "search_id": sid})

    try:
        results, has_more = _ss_fetch_page(page_size)
        return jsonify({
            "results": _mark_downloaded(results), "count": len(results),
            "has_more": has_more, "search_id": sid,
        })
    except Exception as e:
        if not _is_transient_browser_error(e):
            _ss_close()
            return jsonify({"error": f"Erro ao carregar mais: {e}",
                            "results": [], "has_more": False}), 500
        # chromedriver/Chrome died mid-scroll — reopen the same search and keep
        # going from where we left off; seen_ids/scroll_count carry over so
        # already-shown tweets get filtered rather than repeated.
        print(f"  X: sessão do navegador travou ({e}) — tentando retomar 'carregar mais'...")
        saved = dict(_SS)
        _ss_close()
        time.sleep(3)  # let a momentary memory/CPU spike pass before reopening
        try:
            driver = _x_open_session(saved.get("type"), saved.get("url"), saved["need_video_check"])
            _SS.update({
                "id": sid, "driver": driver, "seen_ids": saved["seen_ids"],
                "need_video_check": saved["need_video_check"], "duration_filter": saved["duration_filter"],
                "finished": False, "scroll_count": saved["scroll_count"], "no_new_streak": 0,
                "last_used": time.time(), "url": saved.get("url"), "type": saved.get("type"),
            })
            results, has_more = _ss_fetch_page(page_size)
            return jsonify({
                "results": _mark_downloaded(results), "count": len(results),
                "has_more": has_more, "search_id": sid,
            })
        except Exception as e2:
            _ss_close()
            if _is_transient_browser_error(e2):
                _self_heal_restart(f"X falhou ao retomar 'carregar mais': {e2}")
            return jsonify({"error": f"Erro ao carregar mais: {e2}",
                            "results": [], "has_more": False}), 500


def _check_public_url(url):
    """Return None if `url` is an http(s) URL whose host resolves only to public
    addresses, else a short pt-BR error message. Guards the routes that hand a
    user-supplied URL to yt-dlp (SSRF — audit SEG-02): without it the server
    could be pointed at localhost / the LAN (router admin, this app's own API,
    cloud metadata). Redirects followed later by yt-dlp are not re-checked."""
    import ipaddress, socket
    from urllib.parse import urlparse
    try:
        u = urlparse(url)
        host = u.hostname
    except Exception:
        return "URL inválida."
    if u.scheme not in ("http", "https") or not host:
        return "Só são aceitas URLs http(s)."
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return "Não foi possível resolver o domínio da URL."
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not ip.is_global:
            return "Endereço não permitido (rede local/interna)."
    return None


@app.route("/api/preview", methods=["POST"])
def preview_video():
    url = (request.json or {}).get("url", "").strip()
    if not url:
        return jsonify({"error": "URL obrigatória"}), 400
    bad = _check_public_url(url)
    if bad:
        return jsonify({"error": bad}), 400
    xh = _xh_prepare(url)
    opts = build_ydl_opts({"skip_download": True, **({"http_headers": xh["http_headers"]} if xh else {})}, url=url)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(xh["url"] if xh else url, download=False)
            if info and xh:
                info.update({"thumbnail": xh["thumbnail"], "duration": xh["duration"]})
            if not info:
                return jsonify({"error": "Vídeo não encontrado"}), 404
            # Best combined (video+audio in one stream) — browser plays without merging.
            # "none" (the literal string) is yt-dlp's explicit "this track doesn't
            # exist" marker for a video-only/audio-only format — exclude those. A
            # missing/unset vcodec/acodec (Python None) just means the extractor
            # didn't report it, not that the stream lacks that track: XVideos'
            # extractor, for example, returns every format with both as None even
            # though they're all normal combined mp4/HLS streams — treating that
            # the same as explicit "none" wrongly filtered out every XVideos
            # format, breaking the in-browser preview ("Play" doing nothing) for
            # that site while download (a separate, unfiltered yt-dlp call) still
            # worked fine.
            combined = [
                f for f in info.get("formats", [])
                if f.get("vcodec") != "none"
                and f.get("acodec") != "none"
                and f.get("url")
                and not _is_broken_youporn_direct(info, f)
            ]
            # Sort descending by height then bitrate → best quality first. AV1 only
            # as a last resort (see _is_av1) — it's the variant most likely to
            # stutter or not play at all on phones/older hardware.
            combined = [f for f in combined if not _is_av1(f)] or combined
            combined.sort(key=lambda f: (f.get("height") or 0, f.get("tbr") or 0), reverse=True)

            if not combined:
                # No combined format — pick best video-only (browser may still play it)
                combined = sorted(
                    [f for f in info.get("formats", [])
                     if f.get("vcodec") != "none" and f.get("url")
                     and not _is_broken_youporn_direct(info, f)],
                    key=lambda f: (f.get("height") or 0, f.get("tbr") or 0),
                    reverse=True,
                )
            if not combined and info.get("url"):
                # Some extractors (notably yt-dlp's "generic" one, used for xFree
                # since it has no dedicated extractor) report a single direct
                # video URL at the top level of `info` instead of populating
                # `formats` at all — `combined` being empty doesn't mean there's
                # nothing playable, just that this particular video wasn't
                # reported as a formats list. Confirmed against a real xFree URL:
                # formats == [] but info["url"] was a valid, directly playable
                # CDN mp4 link.
                combined = [info]
            if not combined:
                return jsonify({"error": "Nenhum formato disponível"}), 404

            pf = combined[0]
            return jsonify({
                "url":       pf.get("url"),
                "ext":       pf.get("ext", "mp4"),
                "width":     pf.get("width"),
                "height":    pf.get("height"),
                "thumbnail": info.get("thumbnail", ""),
                "duration":  info.get("duration"),
                "tags":      [tag for tag in (info.get("tags") or [])[:40] if isinstance(tag, str)]
                             if isinstance(info.get("tags"), list) else [],
            })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/formats", methods=["POST"])
def formats():
    url = (request.json or {}).get("url", "").strip()
    if not url:
        return jsonify({"error": "URL obrigatória"}), 400
    bad = _check_public_url(url)
    if bad:
        return jsonify({"error": bad}), 400
    info = get_video_formats(url)
    return jsonify(info) if info else (jsonify({"error": "Não foi possível obter formatos"}), 400)


@app.route("/api/download/start", methods=["POST"])
def start_dl():
    d = request.json or {}
    url = (d.get("url") or "").strip()
    bad = _check_public_url(url)
    if bad:
        return jsonify({"error": bad}), 400
    if not d.get("force"):
        prev = _lookup_download_history(url)
        if prev:
            return jsonify({"already_downloaded": True, "info": prev})
    task_id = str(uuid.uuid4())
    t = threading.Thread(target=download_task, args=(task_id, url, d.get("format_id", "best"), DOWNLOAD_DIR))
    t.daemon = True
    t.start()
    return jsonify({"task_id": task_id})


@app.route("/api/download/progress/<tid>")
def dl_progress(tid):
    return jsonify(download_progress.get(tid, {"status": "not_found"}))


@app.route("/api/download/pause/<tid>", methods=["POST"])
def pause_dl(tid):
    ctrl = _download_control.get(tid)
    if not ctrl:
        return jsonify({"error": "Download não encontrado ou já finalizado."}), 404
    ctrl["action"] = "pause"
    ctrl["stop"].set()
    return jsonify({"ok": True})


@app.route("/api/download/cancel/<tid>", methods=["POST"])
def cancel_dl(tid):
    # Still running: signal the hook to abort on its next call.
    ctrl = _download_control.get(tid)
    if ctrl:
        ctrl["action"] = "cancel"
        ctrl["stop"].set()
        return jsonify({"ok": True})
    # Already paused (no thread left to signal): clean up the partial file directly.
    p = download_progress.get(tid)
    if p and p.get("status") == "paused":
        _remove_partial_files(p.get("filename"))
        download_progress[tid] = {"status": "cancelled"}
        return jsonify({"ok": True})
    return jsonify({"error": "Download não encontrado ou já finalizado."}), 404


@app.route("/api/download/file/<tid>")
def dl_file(tid):
    p = download_progress.get(tid, {})
    if p.get("status") != "complete":
        return jsonify({"error": "Arquivo não pronto"}), 400
    fp = p.get("filepath", "")
    if not os.path.exists(fp):
        fp = fp.rsplit(".", 1)[0] + ".mp4"
    if os.path.exists(fp):
        return send_file(fp, as_attachment=True)
    return jsonify({"error": "Arquivo não encontrado"}), 404


# ── Library (downloaded videos) ───────────────────────────────────────────────

_VIDEO_EXTS = {".mp4", ".webm", ".mkv", ".mov", ".m4v", ".avi"}


def _library_path(name):
    """Resolve `name` to an absolute path inside DOWNLOAD_DIR, or None if unsafe/missing."""
    safe = os.path.basename(name or "")
    if not safe:
        return None
    fp = os.path.abspath(os.path.join(DOWNLOAD_DIR, safe))
    if os.path.commonpath([fp, DOWNLOAD_DIR]) != os.path.abspath(DOWNLOAD_DIR):
        return None
    return fp


@app.route("/api/library")
def library_list():
    items = []
    for name in os.listdir(DOWNLOAD_DIR):
        ext = os.path.splitext(name)[1].lower()
        if ext not in _VIDEO_EXTS:
            continue
        fp = os.path.join(DOWNLOAD_DIR, name)
        if not os.path.isfile(fp):
            continue
        st = os.stat(fp)
        items.append({
            "name": name,
            "size_mb": round(st.st_size / 1048576, 2),
            "mtime": st.st_mtime,
        })
    items.sort(key=lambda x: x["mtime"], reverse=True)
    # Free space on the filesystem that actually holds the downloads — not the
    # server's root filesystem, in case DOWNLOAD_DIR is a separate mount
    # (an external drive, a bind-mounted volume, etc.).
    du = shutil.disk_usage(DOWNLOAD_DIR)
    disk = {
        "total_gb": round(du.total / 1_073_741_824, 2),
        "used_gb":  round(du.used / 1_073_741_824, 2),
        "free_gb":  round(du.free / 1_073_741_824, 2),
        "free_pct": round(du.free / du.total * 100, 1) if du.total else 0,
    }
    return jsonify({"items": items, "disk": disk})


@app.route("/api/library/video/<path:name>")
def library_video(name):
    fp = _library_path(name)
    if not fp or not os.path.isfile(fp):
        return jsonify({"error": "Arquivo não encontrado"}), 404
    return send_file(fp, conditional=True)


@app.route("/api/library/delete", methods=["POST"])
def library_delete():
    name = (request.json or {}).get("name", "")
    fp = _library_path(name)
    if not fp or not os.path.isfile(fp):
        return jsonify({"error": "Arquivo não encontrado"}), 404
    try:
        os.remove(fp)
    except Exception as ex:
        return jsonify({"error": str(ex)}), 500
    return jsonify({"success": True})


# ── Upload de vídeo (chunked) + publicação de tweet ──────────────────────────

_UPLOAD_URL = "https://upload.twitter.com/1.1/media/upload.json"
_TWEET_URL  = "https://api.twitter.com/1.1/statuses/update.json"


def _x_api_error(step, status_code, body):
    """
    Build an error message for a failed X API call. On 401 (expired session —
    e.g. "OAuth access token has expired") also resets session_state so the
    frontend shows the re-auth screen on the next check, instead of the user
    hitting this same raw English API error on every subsequent action.
    """
    if status_code == 401:
        session_state["logged_in"] = False
        return "Sessão do X expirada. Reimporte os cookies e tente de novo."
    return f"{step} falhou ({status_code}): {body[:300]}"


@app.route("/api/upload/init", methods=["POST"])
def upload_init():
    d           = request.json or {}
    total_bytes = int(d.get("total_bytes", 0))
    media_type  = d.get("media_type", "video/mp4")
    if total_bytes <= 0:
        return jsonify({"error": "total_bytes inválido"}), 400
    cookies = load_cookies_dict()
    if not cookies.get("auth_token"):
        return jsonify({"error": "Não autenticado. Reimporte os cookies."}), 401
    session = _build_x_session(cookies)
    r = session.post(_UPLOAD_URL, data={
        "command":        "INIT",
        "total_bytes":    total_bytes,
        "media_type":     media_type,
        "media_category": "tweet_video",
    })
    if r.status_code != 202:
        return jsonify({"error": _x_api_error("Upload INIT", r.status_code, r.text)}), 500
    return jsonify({"media_id": r.json()["media_id_string"]})


@app.route("/api/upload/chunk", methods=["POST"])
def upload_chunk():
    media_id  = request.form.get("media_id", "")
    seg_index = request.form.get("segment_index", 0)
    chunk_f   = request.files.get("chunk")
    if not media_id or chunk_f is None:
        return jsonify({"error": "Parâmetros inválidos"}), 400
    cookies = load_cookies_dict()
    if not cookies.get("auth_token"):
        return jsonify({"error": "Não autenticado."}), 401
    session = _build_x_session(cookies)
    r = session.post(_UPLOAD_URL, data={
        "command":       "APPEND",
        "media_id":      media_id,
        "segment_index": seg_index,
    }, files={"media": chunk_f.read()})
    if r.status_code not in (200, 204):
        return jsonify({"error": _x_api_error("APPEND", r.status_code, r.text)}), 500
    return jsonify({"ok": True})


@app.route("/api/upload/finalize", methods=["POST"])
def upload_finalize():
    media_id = (request.json or {}).get("media_id", "")
    if not media_id:
        return jsonify({"error": "media_id obrigatório"}), 400
    cookies = load_cookies_dict()
    if not cookies.get("auth_token"):
        return jsonify({"error": "Não autenticado."}), 401
    session = _build_x_session(cookies)
    r = session.post(_UPLOAD_URL, data={"command": "FINALIZE", "media_id": media_id})
    if r.status_code not in (200, 201):
        return jsonify({"error": _x_api_error("FINALIZE", r.status_code, r.text)}), 500
    proc = r.json().get("processing_info")
    if proc:
        import time as _t
        while proc.get("state") not in ("succeeded", "failed"):
            _t.sleep(min(proc.get("check_after_secs", 3), 8))
            r2   = session.get(_UPLOAD_URL, params={"command": "STATUS", "media_id": media_id})
            proc = r2.json().get("processing_info", {})
        if proc.get("state") == "failed":
            msg = proc.get("error", {}).get("message", "Processamento de vídeo falhou.")
            return jsonify({"error": msg}), 500
    return jsonify({"media_id": media_id})


@app.route("/api/tweet/create", methods=["POST"])
def tweet_create():
    d        = request.json or {}
    text     = (d.get("text") or "").strip()
    media_id = (d.get("media_id") or "").strip()
    if not text and not media_id:
        return jsonify({"error": "Texto ou vídeo obrigatório."}), 400
    cookies = load_cookies_dict()
    if not cookies.get("auth_token"):
        return jsonify({"error": "Não autenticado. Reimporte os cookies."}), 401
    session = _build_x_session(cookies)

    # Tenta v1.1 (retorna objeto completo com user.screen_name)
    params = {"status": text or " "}
    if media_id:
        params["media_ids"] = media_id
    r = session.post(_TWEET_URL, data=params)
    if r.status_code in (200, 201):
        data  = r.json()
        tid   = data.get("id_str", "")
        uname = data.get("user", {}).get("screen_name") or session_state.get("username") or "i"
        url   = f"https://x.com/{uname}/status/{tid}" if tid else "https://x.com"
        return jsonify({"success": True, "tweet_id": tid, "url": url})

    # Fallback v2
    payload = {"text": text or " "}
    if media_id:
        payload["media"] = {"media_ids": [media_id]}
    r2 = session.post(
        "https://api.twitter.com/2/tweets",
        json=payload,
        headers={"Content-Type": "application/json"},
    )
    if r2.status_code in (200, 201):
        data  = r2.json().get("data", {})
        tid   = data.get("id", "")
        uname = session_state.get("username") or "i"
        url   = f"https://x.com/{uname}/status/{tid}" if tid else "https://x.com"
        return jsonify({"success": True, "tweet_id": tid, "url": url})

    if r.status_code == 401 and r2.status_code == 401:
        return jsonify({"error": _x_api_error("Publicar tweet", 401, "")}), 500
    return jsonify({"error": f"v1.1 ({r.status_code}): {r.text[:200]} | v2 ({r2.status_code}): {r2.text[:200]}"}), 500


# Restore the X login state from cookies already on disk — runs on every process
# start (both `python app.py` and gunicorn importing this module), so restarting
# the server doesn't force the user back through the X auth screen.
if os.path.exists(COOKIES_FILE):
    try:
        ok, _ = validate_cookies()
        session_state["logged_in"] = ok
    except Exception as ex:
        print(f"Startup cookie validation failed: {ex}")


# ── Self-heal: worker restart after browser-crash retries are fully exhausted ─
# Retry+backoff (_BROWSER_RETRY_ATTEMPTS) already recovers from a single crashed
# Chrome tab. If ALL attempts fail, that's a stronger signal — e.g. sustained
# CPU/memory contention on the host — so this does one more thing beyond just
# surfacing the error: cleans up any tracked session and asks gunicorn's own
# arbiter to respawn this worker (SIGTERM is exactly what --max-requests worker
# recycling uses internally, so this is standard gunicorn behavior, not a hack).
# Skipped entirely if a download is running — download_task() runs as a
# background thread inside this same worker process and would be killed with
# it. This does NOT fix external contention (e.g. another Chrome tab hogging
# CPU) — it only guarantees scrapperx's own state gets a clean slate faster
# than the watchdog sweep (up to 120s later) would.
def _self_heal_restart(reason):
    def _do():
        time.sleep(3)  # let the just-returned HTTP response finish flushing
        if any(t.get("status") == "downloading" for t in download_progress.values()):
            print(f"  Self-heal: pulado (download em andamento) — motivo: {reason}")
            return
        print(f"  Self-heal: reiniciando o worker — motivo: {reason}")
        for cleanup in (_ss_close, _xf_close, _watchdog_sweep):
            try:
                cleanup()
            except Exception as e:
                print(f"  Self-heal: erro em {cleanup.__name__}: {e}")
        os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=_do, daemon=True, name="scrapperx-self-heal").start()


# ── Watchdog: catches what the reactive cleanup paths (_ss_close()/_xf_close()
# on error, or the timeout check in /api/search/more) can't ──────────────────
# Neither of those runs unless a *new* request happens to touch the stale
# session — if a user just closes the tab after starting a search and never
# calls "load more" again, that Chrome session would otherwise idle forever.
# Same for a session orphaned by the server itself being killed (`kill -9`,
# OOM): the next process's _SS/_XF_SS start out empty, so it has no idea the
# old chromedriver/Chrome tree even exists — the exact ~15h/~1.5GB leak found
# in production before _hard_kill_driver existed. A periodic sweep closes idle
# tracked sessions and separately kills any chromedriver process older than
# _WATCHDOG_ORPHAN_AGE that isn't backing a currently tracked session, so a
# leak survives at most one sweep interval instead of indefinitely.
_WATCHDOG_INTERVAL    = 120   # seconds between sweeps
_WATCHDOG_ORPHAN_AGE  = 900   # seconds — well past any real navigation/search,
                              # so nothing legitimate is still "untracked" this long


def _watchdog_sweep():
    now = time.time()
    try:
        stale = [tid for tid, t in _search_tasks.items()
                 if t.get("status") in ("complete", "error") and now - t.get("finished", 0) > _SEARCH_TASK_MAX_AGE]
        for tid in stale:
            _search_tasks.pop(tid, None)
    except Exception as e:
        print(f"  Watchdog: erro limpando search tasks antigas: {e}")

    try:
        if _SS.get("driver") and now - _SS.get("last_used", 0) > _SS_TIMEOUT:
            print("  Watchdog: sessão do X ociosa — encerrando.")
            _ss_close()
    except Exception as e:
        print(f"  Watchdog: erro encerrando sessão do X: {e}")

    try:
        if _XF_SS.get("driver") and now - _XF_SS.get("last_used", 0) > _XF_SS_TIMEOUT:
            print("  Watchdog: sessão do xfree ociosa — encerrando.")
            _xf_close()
    except Exception as e:
        print(f"  Watchdog: erro encerrando sessão do xfree: {e}")

    tracked_pids = set()
    for ss in (_SS, _XF_SS):
        drv = ss.get("driver")
        if drv:
            try:
                tracked_pids.add(drv.service.process.pid)
            except Exception:
                pass

    try:
        for proc in psutil.process_iter(["pid", "name", "create_time"]):
            try:
                name = (proc.info["name"] or "").lower()
                if "chromedriver" not in name:
                    continue
                if proc.info["pid"] in tracked_pids:
                    continue
                age = now - proc.info["create_time"]
                if age <= _WATCHDOG_ORPHAN_AGE:
                    continue
                print(f"  Watchdog: matando chromedriver órfão pid={proc.info['pid']} (idade {int(age)}s).")
                user_data_dirs = set()
                for child in proc.children(recursive=True):
                    try:
                        for arg in child.cmdline():
                            if arg.startswith("--user-data-dir="):
                                user_data_dirs.add(arg.split("=", 1)[1])
                        child.kill()
                    except psutil.NoSuchProcess:
                        pass
                proc.kill()
                if user_data_dirs:
                    time.sleep(0.3)  # let just-killed processes release their file handles
                    for d in user_data_dirs:
                        shutil.rmtree(d, ignore_errors=True)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
    except Exception as e:
        print(f"  Watchdog: erro varrendo processos órfãos: {e}")


def _watchdog_loop():
    while True:
        time.sleep(_WATCHDOG_INTERVAL)
        _watchdog_sweep()


threading.Thread(target=_watchdog_loop, daemon=True, name="scrapperx-watchdog").start()


# ── Periodic X cookie revalidation ────────────────────────────────────────────
# Until now, session_state["logged_in"] was only (re)checked at server boot and
# when the user manually clicked "Validar" — if the X session expired while the
# server just kept running (the common case, since restarts are infrequent),
# the app kept believing it was logged in until an actual search/upload hit a
# raw X API error (see the earlier "OAuth access token has expired" incident).
# Re-running the same validate_cookies() used at boot/"Validar" periodically
# closes that gap: the UI flips to the re-auth screen within one interval of
# the session actually expiring, instead of only on the next restart.
_COOKIE_REVALIDATE_INTERVAL = 1800   # 30 min — cookies don't expire that fast;
                                      # no reason to hit X's API more often than this


def _cookie_revalidate_check():
    if not os.path.exists(COOKIES_FILE):
        return
    try:
        ok, msg = validate_cookies()
        was_logged_in = session_state.get("logged_in")
        session_state["logged_in"] = ok
        if was_logged_in and not ok:
            print(f"  Revalidação periódica: sessão do X expirou ({msg}).")
        elif not was_logged_in and ok:
            print("  Revalidação periódica: sessão do X voltou a ficar válida.")
    except Exception as e:
        print(f"  Revalidação periódica: erro ao validar cookies do X: {e}")


def _cookie_revalidate_loop():
    while True:
        time.sleep(_COOKIE_REVALIDATE_INTERVAL)
        _cookie_revalidate_check()


threading.Thread(target=_cookie_revalidate_loop, daemon=True, name="scrapperx-cookie-revalidate").start()


if __name__ == "__main__":
    print(f"📁 Download dir: {DOWNLOAD_DIR}")
    print(f"🍪 Cookies file: {COOKIES_FILE}")
    app.run(debug=True, port=5000)



# ── PWA (installable app + Android "Compartilhar" target) ────────────────────
# Explicit allowlist of files (never a catch-all static route — that would
# expose app.py, .env.local, the databases...). Android only offers the app in
# the share sheet once it's installed as a PWA, which Chrome only allows on a
# secure context (https, localhost, or an origin flagged in
# chrome://flags/#unsafe-treat-insecure-origin-as-secure — see README).
_PWA_FILES = {
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
    "/sw.js":                ("sw.js", "text/javascript"),
    "/icon-192.png":         ("icon-192.png", "image/png"),
    "/icon-512.png":         ("icon-512.png", "image/png"),
}


def _serve_pwa_file(route):
    name, mime = _PWA_FILES[route]
    here = os.path.abspath(os.path.dirname(os.path.realpath(__file__)))
    resp = send_file(os.path.join(here, "pwa", name), mimetype=mime)
    resp.headers["Cache-Control"] = "no-cache"
    return resp


for _route in _PWA_FILES:
    app.add_url_rule(_route, endpoint="pwa_" + _route.strip("/").replace(".", "_").replace("-", "_"),
                     view_func=(lambda r=_route: _serve_pwa_file(r)))


# ── Serve frontend ────────────────────────────────────────────────────────────
from flask import Response as FlaskResponse

@app.route("/")
def serve_index():
    # Resolve absolute path — works with gunicorn from any working dir
    here = os.path.abspath(os.path.dirname(os.path.realpath(__file__)))
    index_path = os.path.join(here, "index.html")
    if not os.path.exists(index_path):
        # Fallback: check current working directory
        index_path = os.path.join(os.getcwd(), "index.html")
    if os.path.exists(index_path):
        with open(index_path, "r", encoding="utf-8") as f:
            html = f.read()
        return FlaskResponse(html, mimetype="text/html")
    return "<h2>index.html não encontrado. Coloque-o na mesma pasta que o app.py</h2>", 404
