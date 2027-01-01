#!/usr/bin/env python3
"""eCookBook server: recipe Markdown files on disk, a small JSON API and the web app.

Standard library only, so it runs on a bare python image.

    python serve.py --dir ./recipes --port 8082
"""

import argparse
import hashlib
import itertools
import json
import os
import re
import secrets
import tempfile
import threading
import time
import unicodedata
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MAX_BODY_BYTES = 64 * 1024
MAX_AUDIO_BYTES = 6 * 16000 * 2  # 6 s of 16 kHz 16-bit mono: the reader records at most 5 s
NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
WEB_DIR = Path(__file__).resolve().parent / "web"
# The Android app's newest APK and its versionCode, put in web/app/ by android/publish.sh. The app
# compares the version with its own and offers to install the update.
APP_FILES = {"/app/version.txt": "text/plain; charset=utf-8",
             "/app/eCookBook.apk": "application/vnd.android.package-archive"}

INGREDIENTS = "Składniki"
STEPS = "Przygotowanie"
_POLISH = str.maketrans("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ", "acelnoszzACELNOSZZ")
_STEP_NUMBER = re.compile(r"^\d+[.)]\s*")


class BadRequest(ValueError):
    """Client sent something the server refuses; the message is shown to the user."""


# --- Recipe format ------------------------------------------------------------------------


def slugify(title):
    s = unicodedata.normalize("NFKD", title.translate(_POLISH)).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return s[:60].strip("-") or "przepis"


def _unquote(s):
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        return s[1:-1]
    return s


def parse(markdown):
    """Reads our recipe format back into form fields.

    Lines under a heading starting with "Składnik" become ingredients; everything else
    (the "Przygotowanie" section, other sections, text before any heading) becomes steps,
    one per paragraph or bullet.
    """
    title, tags, ingredients, steps = "", [], [], []
    lines = markdown.splitlines()
    i = 0
    if lines and lines[0].strip() == "---":
        i = 1
        while i < len(lines) and lines[i].strip() != "---":
            line = lines[i].strip()
            if line.startswith("title:"):
                title = _unquote(line[6:].strip())
            elif line.startswith("tags:"):
                raw = line[5:].strip().strip("[]")
                tags = [_unquote(t.strip()) for t in raw.split(",") if t.strip()]
            i += 1
        i += 1

    in_ingredients = False
    paragraph = []

    def flush():
        if paragraph:
            steps.append(_STEP_NUMBER.sub("", " ".join(paragraph)))
            paragraph.clear()

    for raw in lines[i:]:
        line = raw.strip()
        if line.startswith("#"):
            flush()
            in_ingredients = line.lstrip("#").strip().lower().startswith("składnik")
        elif not line:
            flush()
        elif in_ingredients:
            ingredients.append(line[2:].strip() if line[:2] in ("- ", "* ") else line)
        elif line[:2] in ("- ", "* "):
            flush()
            steps.append(line[2:].strip())
        else:
            paragraph.append(line)
    flush()
    return {"title": title, "tags": tags, "ingredients": ingredients, "steps": steps}


def render(recipe):
    tags = ", ".join(recipe["tags"])
    out = ["---", f"title: {recipe['title']}", f"tags: [{tags}]", "---", "", f"## {INGREDIENTS}", ""]
    out += [f"- {item}" for item in recipe["ingredients"]]
    out += ["", f"## {STEPS}", ""]
    for n, step in enumerate(recipe["steps"], 1):
        out += [f"{n}. {step}", ""]
    return "\n".join(out).rstrip() + "\n"


def _clean_line(value, field, max_len):
    if not isinstance(value, str):
        raise BadRequest(f"Pole „{field}” musi być tekstem.")
    value = " ".join(value.split())  # one line: newlines would break the file format
    if len(value) > max_len:
        raise BadRequest(f"Pole „{field}” jest za długie.")
    return value


def _clean_list(values, field, max_items, max_len):
    if not isinstance(values, list):
        raise BadRequest(f"Pole „{field}” musi być listą.")
    if len(values) > max_items:
        raise BadRequest(f"Pole „{field}” ma za dużo pozycji.")
    return [v for v in (_clean_line(v, field, max_len) for v in values) if v]


def validate(data):
    """Turns untrusted JSON from the web form into a recipe dict, or raises BadRequest."""
    if not isinstance(data, dict):
        raise BadRequest("Nieprawidłowe dane przepisu.")
    title = _clean_line(data.get("title", ""), "tytuł", 200)
    if not title:
        raise BadRequest("Podaj tytuł przepisu.")
    tags = _clean_list(data.get("tags", []), "tagi", 20, 40)
    # Commas and brackets would split or end the inline `tags: [...]` list.
    tags = list(dict.fromkeys(t for t in (re.sub(r"[,\[\]]", "", t).strip() for t in tags) if t))
    return {
        "title": title,
        "tags": tags,
        "ingredients": _clean_list(data.get("ingredients", []), "składniki", 200, 300),
        "steps": _clean_list(data.get("steps", []), "przygotowanie", 100, 5000),
    }


# --- Search -------------------------------------------------------------------------------

_STOP_WORDS = {"cos", "coś", "co", "z", "ze", "i", "w", "na", "do", "o", "a", "od", "po", "dla", "jakis", "jakies"}


def _normalize(text):
    s = unicodedata.normalize("NFKD", text.lower().translate(_POLISH)).encode("ascii", "ignore").decode()
    return re.findall(r"[a-z0-9]+", s)


def _matches(query_word, word):
    """Does recipe `word` look like `query_word`?

    - Same start once the last two letters (usually a Polish ending) are dropped:
      "cukinia" ~ "cukinie" ~ "cukinii", "zupa" ~ "zupy".
    - For long words, almost the whole word with one wrong letter, which absorbs
      speech-recognition slips ("cukimią" ~ "cukinii") but not unrelated words
      ("cukier" differs from "cukimi" in two letters).
    """
    stem = query_word[:max(3, len(query_word) - 2)]
    if word.startswith(stem):
        return True
    if len(query_word) < 7:
        return False
    head = query_word[:-1]
    return len(word) >= len(head) and sum(a != b for a, b in zip(head, word)) == 1


def search(recipes, query):
    """Recipe names matching `query`: all query words if possible, else any. Title hits first.

    Each recipe is a dict with "name", "title", "tags", "ingredients" (as Store.list returns).
    """
    # Words under 3 letters are mostly misheard fragments ("zupa to mi dorowa") and would match
    # half the cookbook by their first letters.
    stems = [w for w in _normalize(query) if w not in _STOP_WORDS and len(w) > 2]
    if not stems:
        return []
    scored = []
    for r in recipes:
        title = _normalize(r["title"])
        words = title + _normalize(" ".join(r["tags"] + r["ingredients"]))
        hits = [any(_matches(st, w) for w in words) for st in stems]
        title_hits = sum(any(_matches(st, w) for w in title) for st in stems)
        scored.append((all(hits), sum(hits), title_hits, r))
    pool = [x for x in scored if x[0]]
    if not pool:  # no recipe has every word: keep only those with the most words matched
        best = max(x[1] for x in scored)
        pool = [x for x in scored if best and x[1] == best]
    pool.sort(key=lambda x: (-x[2], -x[1], x[3]["title"].lower()))
    return [x[3]["name"] for x in pool]


# --- Storage ------------------------------------------------------------------------------


class Store:
    def __init__(self, directory):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)

    def _path(self, name):
        if not NAME_RE.match(name or ""):
            raise FileNotFoundError(name)
        return self.dir / f"{name}.md"

    def list(self):
        out = []
        for path in sorted(self.dir.glob("*.md")):
            recipe = parse(path.read_text(encoding="utf-8", errors="replace"))
            out.append({"name": path.stem, **recipe})
        return out

    def get(self, name):
        text = self._path(name).read_text(encoding="utf-8", errors="replace")
        return {"name": name, **parse(text)}

    def raw(self, name):
        return self._path(name).read_bytes()

    def index(self):
        """`sha256sum` format, one line per recipe: what the E1001 compares against its card."""
        lines = []
        for path in sorted(self.dir.glob("*.md")):
            if NAME_RE.match(path.stem):
                lines.append(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n")
        return "".join(lines)

    def _write_tmp(self, recipe):
        # Written next to the target and then moved in, so a reader (the E1001 sync) never
        # sees half a file.
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(render(recipe))
                f.flush()
                os.fsync(f.fileno())
        except BaseException:
            os.unlink(tmp)
            raise
        return tmp

    def _write(self, path, recipe):
        tmp = self._write_tmp(recipe)
        try:
            os.replace(tmp, path)
        except BaseException:
            os.unlink(tmp)
            raise

    def create(self, recipe):
        base = slugify(recipe["title"])
        tmp = self._write_tmp(recipe)
        try:
            for n in itertools.count(1):
                name = base if n == 1 else f"{base}-{n}"
                try:
                    # link() fails if the name is taken, so two requests with the same title at
                    # the same moment get two files instead of one overwriting the other.
                    os.link(tmp, self.dir / f"{name}.md")
                    return name
                except FileExistsError:
                    continue
        finally:
            os.unlink(tmp)

    def update(self, name, recipe):
        path = self._path(name)
        if not path.exists():
            raise FileNotFoundError(name)
        self._write(path, recipe)

    def delete(self, name):
        path = self._path(name)
        if not path.exists():
            raise FileNotFoundError(name)
        trash = self.dir / ".trash"
        trash.mkdir(exist_ok=True)
        os.replace(path, trash / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}.md")


# --- Shopping list ------------------------------------------------------------------------

MAX_SHOPPING_ITEMS = 500


class ShoppingList:
    """One shopping list shared by every phone and browser: [{id, text, recipe, title, have}].

    Clients send small operations (tick, add, move...) rather than the whole list, so two people
    ticking items at the same moment in a shop never undo each other's changes. Kept in
    .shopping.json next to the recipes; the dot keeps it out of the reader's sync.
    """

    def __init__(self, directory):
        self.path = Path(directory) / ".shopping.json"
        self.lock = threading.Lock()  # the server handles requests in parallel threads

    def items(self):
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []

    def _save(self, items):
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(items, f, ensure_ascii=False)
            os.replace(tmp, self.path)
        except BaseException:
            os.unlink(tmp)
            raise

    def apply(self, op):
        """Applies one operation and returns the new list. An id that is gone (someone else
        removed it a moment ago) is ignored rather than an error."""
        if not isinstance(op, dict):
            raise BadRequest("Nieprawidłowa operacja.")
        with self.lock:
            items = self.items()
            find = lambda: next((i for i in items if i["id"] == op.get("id")), None)
            kind = op.get("op")
            if kind == "add":
                new = op.get("items")
                if not isinstance(new, list) or len(items) + len(new) > MAX_SHOPPING_ITEMS:
                    raise BadRequest("Za dużo pozycji na liście zakupów.")
                for n in new:
                    if not isinstance(n, dict):
                        raise BadRequest("Nieprawidłowa pozycja.")
                    text = _clean_line(n.get("text", ""), "produkt", 300)
                    if text:
                        items.append({"id": secrets.token_hex(6), "text": text,
                                      "recipe": _clean_line(n.get("recipe", ""), "przepis", 100),
                                      "title": _clean_line(n.get("title", ""), "tytuł", 200),
                                      "have": n.get("have") is True})
            elif kind == "have":
                item = find()
                if item:
                    item["have"] = op.get("have") is True
            elif kind == "edit":
                item = find()
                text = _clean_line(op.get("text", ""), "produkt", 300)
                if item and text:
                    item["text"] = text
            elif kind == "remove":
                items = [i for i in items if i["id"] != op.get("id")]
            elif kind == "removeRecipe":
                items = [i for i in items if i["recipe"] != op.get("recipe")]
            elif kind == "move":
                item = find()
                if item:
                    items.remove(item)
                    at = next((n for n, i in enumerate(items) if i["id"] == op.get("before")), len(items))
                    items.insert(at, item)
            elif kind == "clear":
                items = []
            else:
                raise BadRequest("Nieznana operacja.")
            self._save(items)
            return items


# --- HTTP ---------------------------------------------------------------------------------


class Handler(BaseHTTPRequestHandler):
    store = None  # set by make_server
    shopping = None
    stt_url = None  # speech-to-text service for voice search; None disables it
    server_version = "eCookBook"

    def _send(self, status, body=b"", content_type="application/json; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        # no-cache, not no-store: always checked with the server, but kept, so the Android app
        # can still show the last loaded recipes and shopping list without a connection.
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status, value):
        self._send(status, json.dumps(value, ensure_ascii=False).encode("utf-8"))

    def _error(self, status, message):
        self._json(status, {"error": message})

    def _read_body(self, limit, too_big):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise BadRequest("Nieprawidłowy Content-Length.")
        # A negative length would make rfile.read() wait for the client to close the connection.
        if not 0 <= length <= limit:
            raise BadRequest(too_big if length > 0 else "Nieprawidłowy Content-Length.")
        return self.rfile.read(length)

    def _read_json(self):
        # Requiring a JSON content type also blocks cross-site form posts: a browser must send
        # a CORS preflight for it, and this server never approves one.
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            raise BadRequest("Wymagany Content-Type: application/json.")
        body = self._read_body(MAX_BODY_BYTES, "Przepis jest za duży.")
        try:
            return json.loads(body or b"null")
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise BadRequest("Nieprawidłowy JSON.")

    def _route(self):
        parts = [p for p in self.path.split("?")[0].split("/") if p]
        if parts[:2] == ["api", "recipes"] and len(parts) <= 3:
            return parts[2] if len(parts) == 3 else None
        raise FileNotFoundError(self.path)

    def _handle(self, method):
        try:
            path = self.path.split("?")[0]
            if method == "GET" and path in ("/", "/index.html"):
                self._send(HTTPStatus.OK, (WEB_DIR / "index.html").read_bytes(), "text/html; charset=utf-8")
                return
            # Device sync: the index, then each changed recipe file as-is.
            if method == "GET" and path == "/index.txt":
                self._send(HTTPStatus.OK, self.store.index().encode("utf-8"), "text/plain; charset=utf-8")
                return
            if method == "GET" and path.startswith("/recipes/") and path.endswith(".md"):
                name = path[len("/recipes/"):-len(".md")]
                self._send(HTTPStatus.OK, self.store.raw(name), "text/markdown; charset=utf-8")
                return
            if method == "GET" and path in APP_FILES:
                self._send(HTTPStatus.OK, (WEB_DIR / path.lstrip("/")).read_bytes(), APP_FILES[path])
                return
            if method == "POST" and path == "/api/voice-search":
                self._voice_search()
                return
            if path == "/api/shopping" and method == "GET":
                self._json(HTTPStatus.OK, {"items": self.shopping.items()})
                return
            if path == "/api/shopping" and method == "POST":
                self._json(HTTPStatus.OK, {"items": self.shopping.apply(self._read_json())})
                return
            name = self._route()
            if method == "GET" and name is None:
                self._json(HTTPStatus.OK, self.store.list())
            elif method == "GET":
                self._json(HTTPStatus.OK, self.store.get(name))
            elif method == "POST" and name is None:
                created = self.store.create(validate(self._read_json()))
                self._json(HTTPStatus.CREATED, self.store.get(created))
            elif method == "PUT" and name is not None:
                self.store.update(name, validate(self._read_json()))
                self._json(HTTPStatus.OK, self.store.get(name))
            elif method == "DELETE" and name is not None:
                self.store.delete(name)
                self._send(HTTPStatus.NO_CONTENT)
            else:
                self._error(HTTPStatus.METHOD_NOT_ALLOWED, "Niedozwolona operacja.")
        except BadRequest as e:
            self._error(HTTPStatus.BAD_REQUEST, str(e))
        except FileNotFoundError:
            self._error(HTTPStatus.NOT_FOUND, "Nie ma takiego przepisu.")

    def _voice_search(self):
        """Reader's voice search: 16 kHz 16-bit mono PCM in; plain text out, easy to parse on
        the device: "q: <what was heard>", then one recipe file name per line."""
        if not self.stt_url:
            self._error(HTTPStatus.SERVICE_UNAVAILABLE, "Rozpoznawanie mowy nie jest skonfigurowane.")
            return
        audio = self._read_body(MAX_AUDIO_BYTES, "Nagranie jest za długie.")
        request = urllib.request.Request(self.stt_url, data=audio, method="POST",
                                         headers={"Content-Type": "application/octet-stream"})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                text = json.loads(response.read())["text"].strip()
        except (OSError, ValueError, KeyError) as e:
            print(f"voice search: speech service failed: {e}", flush=True)
            self._error(HTTPStatus.BAD_GATEWAY, "Rozpoznawanie mowy nie odpowiada.")
            return
        names = search(self.store.list(), text)
        print(f"voice search: {text!r} -> {len(names)} recipes", flush=True)
        body = "".join([f"q: {' '.join(text.split())}\n"] + [f"{n}.md\n" for n in names[:50]])
        self._send(HTTPStatus.OK, body.encode("utf-8"), "text/plain; charset=utf-8")

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PUT(self):
        self._handle("PUT")

    def do_DELETE(self):
        self._handle("DELETE")


def make_server(directory, host, port, stt_url=None):
    handler = type("BoundHandler", (Handler,), {"store": Store(directory), "shopping": ShoppingList(directory),
                                                "stt_url": stt_url})
    return ThreadingHTTPServer((host, port), handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dir", default="recipes", help="folder with recipe .md files")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8082)
    parser.add_argument("--stt", help="speech-to-text URL for voice search, e.g. http://stt:8083/transcribe")
    args = parser.parse_args()
    server = make_server(args.dir, args.host, args.port, args.stt)
    print(f"eCookBook: serving {Path(args.dir).resolve()} on http://{args.host}:{args.port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
