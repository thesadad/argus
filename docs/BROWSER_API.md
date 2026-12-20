# Browser API: Argus' browsers for your code and other AI tools

Argus runs real browsers for its own chats and teammates. The Browser API lets your own scripts and other AI tools
(Claude Code, Cursor, ChatGPT, any MCP client) use those same browsers: open pages, read them as Markdown, click and
type, upload and download files, crawl a site, search the web, and hand a page to a person when it needs one.

Everything runs on your machine (or your server), on your own internet connection. Every request follows the same
rules as Argus itself.

## 1. Make a key

**Settings > Browser API > New key.** Each key has:

| | |
|---|---|
| **Click and type** | Off: the key can only open and read pages. |
| **Buy, send, post, submit** | What Argus would ask you about first. Off (the default): those actions are refused, and the answer carries a link a person can use to do it themselves. |
| **Links** | May make watch links, and links for a person to sign in or solve a CAPTCHA. |
| **DevTools (Playwright / CDP)** | May open sessions that Playwright or another CDP client drives directly (see 5). Off by default. |
| **An AI uses this key** | Typing after reading a page is treated like it is in Argus' own chats: Argus asks first. Turn it off only for your own scripts. |
| **Browsers at once / hours a day** | Limits. The defaults are 3 browsers and 4 browser-hours a day. |
| **Saved sign-ins** | Which of your saved sign-ins (Settings > Browser > Stay signed in) the key may start from. None by default. |

The key is shown once. Argus keeps only a fingerprint (SHA-256). Revoking it closes its browsers at once. Only the
owner can make and revoke keys, and every key action is in the audit log.

## 2. Connect an AI tool (MCP)

The MCP server is at `<your Argus address>/mcp`, for example `http://127.0.0.1:7860/mcp` (it uses the streamable HTTP
transport, with JSON responses).

```bash
claude mcp add --transport http argus-browser http://127.0.0.1:7860/mcp --header "Authorization: Bearer YOUR_KEY"
```

Or in a client's JSON config:

```json
{ "mcpServers": { "argus-browser": { "type": "http", "url": "http://127.0.0.1:7860/mcp",
    "headers": { "Authorization": "Bearer YOUR_KEY" } } } }
```

Tools: `browser_new_session`, `browser_sessions`, `browser_open`, `browser_snapshot`, `browser_read`, `browser_click`,
`browser_type`, `browser_select`, `browser_press`, `browser_scroll`, `browser_back`, `browser_wait`,
`browser_screenshot`, `browser_close`, `browser_link`, `web_extract`, `web_crawl` and `web_search`. Page text comes
back fenced as untrusted content.

## 3. REST API

Send `Authorization: Bearer YOUR_KEY` with every request.

| | |
|---|---|
| `GET /bip/v1/usage` | The key, its limits and today's use. |
| `GET /bip/v1/sessions`, `POST /bip/v1/sessions` | List, or open one: `{task, profile, headless, devtools, ttl_minutes}`. `ttl_minutes` closes it by itself after that long (up to 7 days). Send an `Idempotency-Key` header to make retries safe: the same key and value within 24 hours give back the same session. |
| `GET /bip/v1/sessions/{id}`, `DELETE /bip/v1/sessions/{id}` | Look at one, or close it. |
| `POST /bip/v1/sessions/{id}/act` | `{action, args}`. Actions: `open {url}`, `snapshot`, `read {max_chars, format: markdown\|text}`, `links`, `fields {fields}`, `click {ref}`, `type {ref, text, submit}`, `select {ref, option}`, `press {key}`, `scroll {direction}`, `back`, `wait {seconds, text}`, `tabs`, `screenshot`, `observe`, `upload {ref, file}`. `ref` is the element number in the latest snapshot. |
| `GET /bip/v1/sessions/{id}/screenshot` | A PNG of the current tab. |
| `POST /bip/v1/sessions/{id}/files` | Upload a file (multipart field `file`, up to 50 MB), then put it into a page with `act upload`. |
| `GET /bip/v1/sessions/{id}/downloads`, `GET .../downloads/{name}` | Files the session downloaded. |
| `POST /bip/v1/sessions/{id}/links` | `{mode: view\|control, minutes, purpose}`: a link to watch the session, or for a person to use it. |
| `POST /bip/v1/extract` | `{url, format, max_chars, fields}`: one page as Markdown, without managing a session. With `fields`, also structured data by CSS selector (see below). |
| `POST /bip/v1/scrape` | `{url}`: Markdown, title and the page's links. |
| `POST /bip/v1/crawl` | `{url, max_pages (1-50), same_site}`: the site's pages. Follows `robots.txt`. |
| `POST /bip/v1/search` | `{query, max_results}`: web search results. |
| `WS /bip/v1/sessions/{id}/devtools` | Chrome DevTools Protocol for a DevTools session (see 5). |

```bash
curl -s http://127.0.0.1:7860/bip/v1/extract \
  -H "Authorization: Bearer YOUR_KEY" -H "content-type: application/json" \
  -d '{"url": "https://example.com"}'
```

**Outcomes.** `open` and `back` answer with an `outcome`, so a block page is never mistaken for the content:

| outcome | meaning |
|---|---|
| `content_ok` | The page loaded. |
| `challenge` | A CAPTCHA or bot check is showing (see 4). |
| `blocked` | The site refused the visit (401, 403, 407, 451). |
| `rate_limited` | Too many requests (429, or 503 with a pause); Argus is backing off. |
| `not_found` | 404 or 410. |
| `server_error` | The site had an error (5xx). |
| `error` | The page didn't load at all (no connection, timeout). |

`extract`, `scrape` and `crawl` return `ok: false` with the outcome instead of an error page's text, and a crawl stops
at the first `blocked` or `rate_limited` page instead of knocking again. Results per site are on the Browser page.

**Structured data (`fields`).** Pull values by CSS selector, with no AI model involved:

```json
{"url": "https://shop.example/p/1",
 "fields": {"title": "h1", "price": ".price", "images": {"selector": "img.gallery", "attr": "src", "all": true}}}
```

gives `data: {"title": "...", "price": "...", "images": ["https://...", ...]}`. A selector that matches nothing gives
`null`. Up to 50 fields, 500 matches each.

Errors come back as `{"ok": false, "error": "..."}` with 401 (key), 403 (not allowed), 404 (not this key's session),
409 (the browser said no) or 429 (a limit).

## 4. CAPTCHAs and bot checks: a person solves them

Argus never solves, reads or works around CAPTCHAs or bot checks, and it never uses services that do. These checks are
a site's way of asking for a person, and getting around them breaks most sites' terms.

What happens instead:

1. After each page load or click, Argus looks for reCAPTCHA, hCaptcha, Cloudflare and Arkose challenges, "Just a
   moment…" and "verify you are human" pages. It gives Cloudflare's automatic check a few seconds to pass by itself.
2. If one stays, the session **pauses**, you get a notification, and the session shows **Needs you** on the
   Browser page.
3. The API's answer carries `human_check: {kind, host}` and, if the key may make links, a `solve_url`.
4. A person opens the link (or **Solve it** on the Browser page), presses **Take control**, solves it, and presses
   **Done, hand it back**. What they type isn't recorded, and the agent never sees it.
5. The session keeps the result (the site's cookies), so the agent carries on, and later sessions from the same saved
   sign-in usually don't see the check again.

Agents are refused while a session waits for a person. In Argus' own chats they're told to wait (`browser_wait`).

## 5. DevTools sessions (Playwright, Puppeteer, raw CDP)

A key with the **DevTools** scope can open a session that runs in a Chrome of its own and drive it directly:

```python
from playwright.async_api import async_playwright

KEY = "argus_bk_..."
async with async_playwright() as p:
    # 1. POST /bip/v1/sessions {"devtools": true} -> {"id": ...}
    browser = await p.chromium.connect_over_cdp(f"ws://127.0.0.1:7860/bip/v1/sessions/{sid}/devtools",
                                                headers={"Authorization": f"Bearer {KEY}"})
    page = browser.contexts[0].pages[-1]
```

DevTools traffic doesn't pass through Argus' page rules (approvals, blocked sites, never typing passwords). That's why
the scope is off by default and meant only for your own code. The session's Chrome still listens on 127.0.0.1 only,
can't see any other session, and closes with the session.

## 6. No proxies: being a good visitor on one connection

Argus uses your own internet connection. It doesn't rotate addresses or use residential proxies. To keep sites
happy on one address:

- **Pacing:** at most one page load per site every second by default (Settings > Browser > Pace per site, 0-30 s).
- **Backoff:** when a site answers 429 or 503, Argus stops loading pages from it for as long as its `Retry-After` asks
  (30 s otherwise, growing if it repeats). Short waits happen quietly; long ones come back as an error that says when
  to try again.
- **Kept sign-ins:** sessions start from saved sign-ins, so sites see a returning visitor instead of a new one each time.
- **robots.txt:** crawls skip what a site asks crawlers to skip.
- **Real Chrome:** with Google Chrome installed, Argus uses it (Settings > Browser > Which browser).
- **Stop when refused:** page loads answer with an outcome (see 3). Crawls stop at the first refusal or "too many
  requests" instead of retrying, and the Browser page shows how each site answered.
- **Sessions that end:** temporary sessions (extract, crawl) close themselves after 30 minutes even if the request
  dies; your own can set `ttl_minutes`.

What Argus doesn't do, on purpose: disguise the browser (fake hardware, fonts or network fingerprints), imitate human
mouse movement to pass bot detection, or rotate addresses. Those exist to get past a site's decision to slow down or
check automated visitors. If a site still says no after pacing and backoff, the answer is a person (see 4), the site's
own API, or asking the site.

## 7. Signed agent identity (Web Bot Auth)

Instead of disguising the browser, Argus can say who it is. With **Settings > Browser > Signed agent identity** on,
every request Argus' browsers make carries a signature ([Web Bot Auth](https://datatracker.ietf.org/doc/draft-meunier-web-bot-auth-architecture/),
built on RFC 9421 HTTP message signatures):

```
Signature-Agent: "https://argus.example.com"
Signature-Input: sig1=("@authority" "signature-agent");created=…;keyid="…";alg="ed25519";expires=…;nonce="…";tag="web-bot-auth"
Signature: sig1=:…:
```

Sites and their CDNs check the signature against the public key that Argus serves at
`https://argus.example.com/.well-known/http-message-signatures-directory`. A site can then allow Argus on purpose,
rather than guessing from how it looks. The private key never leaves Argus. Each signature covers one site and lasts
60 seconds, so it can't be replayed elsewhere.

To set it up:

1. Run Argus at a public https address (docs/REMOTE.md, or the Docker setup in 10 and `deploy/docker`). The key directory must be
   reachable there.
2. In Settings > Browser, enter that address, save, and switch the identity on.
3. **Check** sends a signed request to Cloudflare's test page. "Key not known yet" means the signature is well
   formed and Cloudflare hasn't registered your key. "Verified" means it's recognised.
4. Register with the sites or CDNs you use. For Cloudflare: dashboard > Manage Account > Configurations >
   Bot Submission Form > Verification method: Request Signature, with your key directory address. Registration is
   reviewed; it doesn't make every site let Argus in, and site owners still decide.

## 8. Low-memory reading mode

Sessions opened for a one-off read (extract, scrape, crawl) skip images, video, fonts and requests to other sites
(ads, trackers, embedded widgets). Following links still works. On news sites this cuts memory a lot: BBC News went
from about 386 MB to 89 MB per session in our measurement, with the same text read. If a read comes back almost
empty (the page needs what was skipped), Argus reads it once more in full. Send `"lite": false` to read in full from
the start. Your own sessions can ask for it with `POST /bip/v1/sessions {"lite": true}`.

Argus also keeps memory free for the computer: **Settings > Browser > Memory to keep free** (700 MB by default). When
free memory drops below it, Argus pauses the idlest browser before starting another, or answers that it's out of
memory instead of slowing the machine down.

## 9. More browsers: workers

One Argus runs up to 200 browsers at once (Settings > Browser > Sessions at the same time), as memory allows. Plan
roughly:

| | Low-memory reads | Typical mix | Heavy pages |
|---|---|---|---|
| Per browser | ~90 MB | 150-250 MB | ~360 MB |
| 100 browsers | ~12 GB | 20-25 GB | ~36 GB |
| 1000 browsers | ~110 GB | 200-250 GB | ~360 GB |

Add 25% headroom, and about one CPU core for every 3-5 browsers loading pages at the same moment.

For more than one machine holds, run other Argus servers as **workers**. The main Argus keeps keys, limits,
sign-ins and the audit log; workers only run browsers. New sessions open on the main Argus while it has room, then
on the worker with the most room. Calls for a session go to wherever it is, so your code doesn't notice. Sessions
with saved sign-ins or DevTools always stay on the main Argus. One-off reads (extract, scrape, crawl) also move to a
worker when the main one is full.

With Docker, `deploy/docker/compose.pool.yaml` starts a main Argus and two workers. Each worker runs with
`ARGUS_WORKER_KEY`, a long random key that only it and the main Argus know, and `ARGUS_API_HOSTS`, the name the main
Argus reaches it by. Workers answer the Browser API only; they have no sign-in page. Other ways to add one:

- `ARGUS_POOL_WORKERS=http://worker1:7860,http://worker2:7860` with `ARGUS_POOL_KEY` on the main Argus;
- or **Settings > Browser API > Workers > Add a worker** with its address and a Browser API key made on it.

Keep workers on a private network. Watch and person links for a session on a worker point at that worker's own
address, so for those to work from outside, give the worker a public https address too.

## 10. Using it from elsewhere

Locally the API is reachable from your own computer only. To use it from other machines, run Argus on a server with
`--public-url` behind HTTPS (docs/REMOTE.md), or with Docker:

```bash
echo "ARGUS_PUBLIC_URL=https://argus.example.com" > deploy/docker/.env
docker compose -f deploy/docker/compose.yaml up -d --build
```

The Caddy example in `deploy/Caddyfile` leaves `/bip/v1/`, `/mcp` and `/watch/` out of its basic-auth lock, because
those carry their own keys and tokens. **Settings > Browser > Keep a browser ready** starts a browser in the background,
so the first page opens at once.

## 11. Links

A **watch link** shows the session live, read-only. A **control link** lets a person click, scroll and type in the
page they were sent to (there's no address bar) until they press **Done**. Links:

- expire (30 minutes by default, 24 hours at most);
- are stored only as hashes;
- end when used ("Done");
- need no Argus account, so send them only to people you trust.
