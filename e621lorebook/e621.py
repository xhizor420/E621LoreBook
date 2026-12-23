"""e621 API client. Endpoint behaviour follows the site's source, https://github.com/e621ng/e621ng."""

import json
import threading
import time
import urllib.error
import urllib.request
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urlencode

from . import __version__, dtext
from .refs import normalize_title

BASE = "https://e621.net"
CATEGORIES = {0: "general", 1: "artist", 2: "contributor", 3: "copyright", 4: "character",
              5: "species", 6: "invalid", 7: "meta", 8: "lore"}
MAX_INCLUDES = 5   # e621 expands at most five [include=...] per page, one level deep
MAX_REDIRECTS = 3
RETRY_STATUS = {429, 500, 502, 503, 504, 520, 521, 522, 523, 524}


class E621Error(Exception):
    """Something the user has to know about; the message is shown as is."""


class Stopped(Exception):
    """The user pressed Stop."""


def page_url(title_or_id) -> str:
    return f"{BASE}/wiki_pages/{quote(str(title_or_id), safe='()_-.~!')}"


def _open(request, timeout):
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def _chunks(names, size=40, max_chars=1500):
    """Split names so that a comma-joined list stays a sensible URL length."""
    chunk, chars = [], 0
    for name in names:
        cost = len(quote(name, safe="")) + 3
        if chunk and (len(chunk) >= size or chars + cost > max_chars):
            yield chunk
            chunk, chars = [], 0
        chunk.append(name)
        chars += cost
    if chunk:
        yield chunk


class Throttle:
    """Shared by every client, so a pull and a search together still stay within the limit."""

    def __init__(self):
        self.lock = threading.Lock()
        self.next = 0.0


class E621:
    """Requests are strictly one at a time and at least `interval` seconds apart."""

    def __init__(self, username, interval=1.0, throttle=None, opener=_open, clock=time.monotonic,
                 sleep=time.sleep, stop=None, retries=4):
        username = (username or "").strip()
        if not username:
            raise E621Error("Add your e621 username in Settings first. e621 requires tools to say who is using them.")
        self.user_agent = f"E621LoreBook/{__version__} (by {username} on e621)"
        self.interval = max(1.0, float(interval))
        self.requests = 0
        self._open, self._clock, self._sleep = opener, clock, sleep
        self._stop = stop or threading.Event()
        self._retries = retries
        self._throttle = throttle or Throttle()

    # -- transport -----------------------------------------------------------------------------

    def _wait(self, seconds):
        deadline = self._clock() + seconds
        while (left := deadline - self._clock()) > 0:
            if self._stop.is_set():
                raise Stopped
            self._sleep(min(left, 0.25))
        if self._stop.is_set():
            raise Stopped

    def _send(self, request):
        with self._throttle.lock:
            self._wait(self._throttle.next - self._clock())
            self.requests += 1
            try:
                return self._open(request, 30)
            finally:
                self._throttle.next = self._clock() + self.interval

    def get(self, path, params=None):
        """Parsed JSON, or None if e621 says 404."""
        url = f"{BASE}/{path}" + (f"?{urlencode(params)}" if params else "")
        headers = {"User-Agent": self.user_agent, "Accept": "application/json"}
        problem = ""
        for attempt in range(self._retries + 1):
            delay = 2 ** (attempt + 1)
            try:
                return json.loads(self._send(urllib.request.Request(url, headers=headers)))
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    return None
                if e.code == 403:
                    raise E621Error(
                        "e621 refused the request (403). Check that your e621 username in Settings is right. "
                        "If it is, e621 or its firewall may be blocking this network.") from e
                if e.code not in RETRY_STATUS:
                    raise E621Error(f"e621 answered with error {e.code} for {url}") from e
                problem = f"error {e.code}"
                delay = max(delay, _retry_after(e.headers))
            except ValueError as e:
                raise E621Error("e621 sent a web page instead of data. It may be down, or its firewall may be "
                                "asking for a browser check on this network.") from e
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                problem = str(getattr(e, "reason", e))
            if attempt < self._retries:
                self._wait(delay)
        raise E621Error(f"Could not reach e621 after {self._retries + 1} tries ({problem}).")

    def get_list(self, path, key, params):
        """Some e621 lists come wrapped as {"tags": []} when empty, so accept both shapes."""
        data = self.get(path, params)
        if isinstance(data, dict):
            data = data.get(key, [])
        return [row for row in data or [] if isinstance(row, dict)]

    # -- lookups -------------------------------------------------------------------------------

    def by_title(self, title):
        title = normalize_title(title)
        if title.isdigit() or "/" in title:
            # The page address would read these as an ID or a path, so search for the exact title.
            escaped = title.replace("\\", "\\\\").replace("*", "\\*")
            rows = self.get_list("wiki_pages.json", "wiki_pages", {"search[title]": escaped, "limit": 1})
            return rows[0] if rows else None
        return self.get(f"wiki_pages/{quote(title, safe='')}.json")

    def by_ids(self, ids):
        found = {}
        for chunk in _chunks([str(i) for i in ids], size=100):
            for row in self.get_list("wiki_pages.json", "wiki_pages",
                                     {"search[id]": ",".join(chunk), "limit": 320}):
                found[row.get("id")] = row
        return found

    def tags(self, names):
        found = {}
        for chunk in _chunks(names):
            for row in self.get_list("tags.json", "tags", {
                    "search[name]": ",".join(chunk), "search[hide_empty]": "no", "limit": 320}):
                found[row.get("name")] = row
        return found

    def aliases_of(self, names):
        """{tag: [names that e621 aliases to it]}"""
        found = {name: [] for name in names}
        for chunk in _chunks(names):
            for page in range(1, 6):
                rows = self._aliases({"search[consequent_name]": ",".join(chunk), "page": page})
                for row in rows:
                    if row.get("consequent_name") in found:
                        found[row["consequent_name"]].append(row.get("antecedent_name") or "")
                if len(rows) < 320:
                    break
        return found

    def alias_targets(self, names):
        """{name: tag that e621 aliases it to}"""
        found = {}
        for chunk in _chunks(names):
            for row in self._aliases({"search[antecedent_name]": ",".join(chunk)}):
                found[row.get("antecedent_name")] = row.get("consequent_name")
        return found

    def _aliases(self, params):
        return self.get_list("tag_aliases.json", "tag_aliases",
                             {**params, "search[status]": "approved", "limit": 320})

    def find(self, query="", category="", page=1, limit=50):
        """Tags that have a wiki page, most used first."""
        params = {"search[has_wiki]": "yes", "search[order]": "count", "limit": limit, "page": page}
        query = normalize_title(query)
        if query:
            params["search[name_matches]"] = query if "*" in query else f"*{query}*"
        if category != "":
            params["search[category]"] = category
        return [{"title": t.get("name") or "", "post_count": t.get("post_count") or 0,
                 "category": CATEGORIES.get(t.get("category"), "general")}
                for t in self.get_list("tags.json", "tags", params) if t.get("name")]

    # -- whole pages ---------------------------------------------------------------------------

    def complete(self, page):
        """Follow redirects and pull in embedded pages. Returns (page, names that redirected here)."""
        came_from = []
        for _ in range(MAX_REDIRECTS):
            parent = page.get("parent")
            if not parent or normalize_title(parent) == page.get("title"):
                break
            target = self.by_title(parent)
            if not target:
                break
            came_from.append(page.get("title") or "")
            page = target
        page = dict(page)
        embedded = []
        for title in dtext.includes(page.get("body") or "")[:MAX_INCLUDES]:
            if title == page.get("title"):
                continue
            other = self.by_title(title)
            if other and other.get("body") and not other.get("is_deleted") and not other.get("parent"):
                embedded.append(dtext.INCLUDE.sub("", other["body"]))
        if embedded:
            page["body"] = "\n\n".join([page.get("body") or "", *embedded])
        return page, came_from


def _retry_after(headers):
    value = (headers.get("Retry-After") if headers else None) or ""
    if value.isdigit():
        return min(int(value), 300)
    try:
        return max(0, min(parsedate_to_datetime(value).timestamp() - time.time(), 300))
    except (TypeError, ValueError):
        return 0
