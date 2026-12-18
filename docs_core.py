"""Download, split, index and search provider docs."""
from __future__ import annotations

import fnmatch
import io
import os
import re
import sqlite3
import tarfile
import time
import urllib.error
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath
from urllib.parse import quote, urlsplit

SOURCES = {
    "claude-api": "https://platform.claude.com/llms-full.txt",
    "claude-code": "https://code.claude.com/docs/llms-full.txt",
    "openai": "https://developers.openai.com/llms-full.txt",
    "gemini": "https://ai.google.dev/gemini-api/docs/llms-full.txt",
    "google-adk": "https://adk.dev/llms-full.txt",
    "meta": "https://dev.meta.ai/llms.txt",  # an index of Markdown pages, not the full text
    "mistral": "https://docs.mistral.ai/llms-full.txt",
    "xai": "https://docs.x.ai/llms-full.txt",
    "openrouter": "https://openrouter.ai/docs/llms-full.txt",
    "together": "https://docs.together.ai/llms-full.txt",
    "groq": "https://console.groq.com/llms-full.txt",
    "ollama": "https://docs.ollama.com/llms-full.txt",
    "mcp": "https://modelcontextprotocol.io/llms-full.txt",
    "claude-constitution": "https://raw.githubusercontent.com/anthropics/claude-constitution/main/20260120-constitution.md",
    "openai-model-spec": "https://raw.githubusercontent.com/openai/model_spec/main/model_spec.md",
    "ai-terms": "https://github.com/OpenTermsArchive/genai-contrib-versions",
    "github-policies": "https://github.com/github/site-policy",
}
# Sources that are one Markdown document: title and the page to read it on.
DOCUMENTS = {
    "claude-constitution": ("Claude's Constitution", "https://www.anthropic.com/constitution"),
    "openai-model-spec": ("OpenAI Model Spec", "https://model-spec.openai.com/"),
}
# Sources that are a GitHub repository of Markdown files: branch and the files to index.
REPOS = {
    "ai-terms": ("main", "*/*.md"),  # <service>/<document>.md
    "github-policies": ("main", "Policies/*/*.md"),
}
MAX_BYTES = 100 * 1024 * 1024
FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
# A heading underlined with === or ---; a list item or quote above --- is not one.
UNDERLINED = re.compile(r"^(?![#>|*+-] |\d+\. )(\S[^\n]*)\n(=+|-+)[ \t]*$", re.M)


def data_dir() -> Path:
    base = os.environ.get("DOCS_KIT_HOME")
    return Path(base) if base else Path.home() / ".local" / "share" / "docs-kit"


def connect() -> sqlite3.Connection:
    data_dir().mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(data_dir() / "index.db")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS source(name TEXT PRIMARY KEY, etag TEXT, synced TEXT);
        CREATE TABLE IF NOT EXISTS page(id INTEGER PRIMARY KEY, source TEXT, title TEXT, url TEXT, body TEXT);
        CREATE VIRTUAL TABLE IF NOT EXISTS section USING fts5(
            title, heading, body, page UNINDEXED, source UNINDEXED, tokenize='porter unicode61');
    """)
    return db


def _prose_lines(text: str):
    """Yield (line, inside_code_block)."""
    fence = ""
    for line in text.split("\n"):
        m = FENCE.match(line)
        if m and not fence:
            fence = m.group(1)
            yield line, True
        elif m and m.group(1).startswith(fence) and line.strip() == m.group(1):
            fence = ""
            yield line, True
        else:
            yield line, bool(fence)


def split_pages(text: str) -> list[tuple[str, str, str]]:
    """Return (title, url, body) per page. Knows the three layouts the sources use:
    front matter with `url:`, `# Title` followed by `Source: URL`, or plain `# Title`."""
    front = list(re.finditer(r"^---\ntitle: (.*)\nurl: (\S+)\n(?:.*\n)*?---\n", text, re.M))
    if front:
        ends = [m.start() for m in front[1:]] + [len(text)]
        return [(m.group(1).strip().strip("\"'"), m.group(2), text[m.end():end].strip())
                for m, end in zip(front, ends)]
    lines = text.split("\n")
    has_source = re.search(r"^# .*\nSource: http", text, re.M) is not None
    starts = []
    for i, (line, code) in enumerate(_prose_lines(text)):
        # A `Source:` line marks a real page even if an earlier fence was left open.
        sourced = i + 1 < len(lines) and lines[i + 1].startswith("Source: http")
        if line.startswith("# ") and (sourced if has_source else not code):
            starts.append(i)
    pages = []
    for i, end in zip(starts, starts[1:] + [len(lines)]):
        body = lines[i + 1:end]
        url = ""
        if body and body[0].startswith("Source: "):
            url, body = body[0][8:].strip(), body[1:]
        pages.append((lines[i][2:].strip(), url, "\n".join(body).strip()))
    return pages


def split_sections(body: str, limit: int = 4000) -> list[tuple[str, str]]:
    """Return (heading, text) pieces: cut at headings (# to ####), and again when too long."""
    out: list[tuple[str, str]] = []
    heading, buf, size = "", [], 0

    def flush():
        text = "\n".join(buf).strip()
        if text:
            out.append((heading, text))
        buf.clear()

    for line, code in _prose_lines(body):
        m = None if code else re.match(r"#{1,4} +(.*)", line.strip())
        if m or size > limit:
            flush()
            size = 0
            if m:
                heading = m.group(1).strip()
        buf.append(line)
        size += len(line) + 1
    flush()
    return out


def split_document(text: str, title: str, url: str) -> list[tuple[str, str, str]]:
    """One page per top-level `# ` heading, so that `show` prints a chapter, not the whole document."""
    parts: list[tuple[str, list[str]]] = [(title, [])]
    for line, code in _prose_lines(text):
        if line.startswith("# ") and not code:
            heading = re.sub(r"\s*\{#[^}]*\}$", "", line[2:]).strip()
            parts.append((f"{title}: {heading}", [line]))
        else:
            parts[-1][1].append(line)
    return [(name, url, body) for name, lines in parts if (body := "\n".join(lines).strip())]


def read_capped(stream, gzipped: bool, limit: int = MAX_BYTES) -> bytes:
    """Read a response, unpacking gzip on the way; the limit counts unpacked bytes."""
    unpack = zlib.decompressobj(16 + zlib.MAX_WBITS) if gzipped else None
    out = bytearray()
    while chunk := stream.read(64 * 1024):
        try:
            out += unpack.decompress(chunk, limit + 1 - len(out)) if unpack else chunk
        except zlib.error as e:
            raise ValueError(f"damaged gzip data: {e}") from e
        if len(out) > limit:
            raise ValueError(f"file is larger than {limit // (1024 * 1024)} MB")
    if unpack and not unpack.eof:
        raise ValueError("download is incomplete")
    return bytes(out)


def download(url: str, etag: str | None) -> tuple[bytes | None, str | None]:
    """Return (data, etag); data is None when the server says the file is unchanged."""
    headers = {"User-Agent": "docs-kit", "Accept-Encoding": "gzip"}
    if etag:
        headers["If-None-Match"] = etag
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=120) as r:
            return read_capped(r, r.headers.get("Content-Encoding") == "gzip"), r.headers.get("ETag")
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return None, etag
        raise


def fetch(url: str, etag: str | None) -> tuple[str | None, str | None]:
    """Return (text, etag); text is None when the server says the file is unchanged."""
    data, etag = download(url, etag)
    return None if data is None else data.decode("utf-8", errors="replace"), etag


def tarball_url(repo: str, branch: str) -> str:
    return repo.replace("https://github.com/", "https://codeload.github.com/", 1) + f"/tar.gz/refs/heads/{branch}"


def repo_pages(data: bytes, repo: str, branch: str, pattern: str) -> list[tuple[str, str, str]]:
    """(title, url, body) per file of a GitHub tarball whose path matches pattern.
    The tarball is read in memory, nothing is unpacked to disk."""
    try:
        archive = tarfile.open(fileobj=io.BytesIO(read_capped(io.BytesIO(data), True)), mode="r:")
        members = archive.getmembers()
    except tarfile.TarError as e:
        raise ValueError(f"damaged tar file: {e}") from e
    pages = []
    for member in members:
        path = member.name.partition("/")[2]  # without the top folder <repo>-<branch>/
        if not member.isreg() or not fnmatch.fnmatchcase(path, pattern):
            continue
        text = archive.extractfile(member).read().decode("utf-8", errors="replace").replace("\r\n", "\n")
        title = f"{PurePosixPath(path).parent.name}: {PurePosixPath(path).stem}"
        front = re.match(r"---\n(.*?\n)---\n", text, re.S)
        if front:
            text = text[front.end():]
            named = re.search(r"^title: *(.+)$", front.group(1), re.M)
            title = named.group(1).strip().strip("\"'") if named else title
        text = UNDERLINED.sub(lambda m: ("# " if m.group(2)[0] == "=" else "## ") + m.group(1), text)
        if text.strip():
            pages.append((title, f"{repo}/blob/{branch}/{quote(path)}", text.strip()))
    return pages


def index_links(text: str, url: str) -> list[tuple[str, str]]:
    """(title, url) of the Markdown pages an llms.txt index links on its own host."""
    host = urlsplit(url).netloc
    out: dict[str, str] = {}
    for title, link in re.findall(r"\[([^\]]+)\]\((https://[^)\s]+\.md)\)", text):
        if urlsplit(link).netloc == host:
            out.setdefault(link, title)
    return [(title, link) for link, title in out.items()]


def fetch_pages(links: list[tuple[str, str]]) -> list[tuple[str, str, str]]:
    """Download every linked page. A few pages may be gone (404); any other failure, too many
    missing pages or more than MAX_BYTES in all raises, so the old copy stays."""
    def one(link):
        title, url = link
        try:
            return title, url, fetch(url, None)[0].strip()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise

    pages, size = [], 0
    pool = ThreadPoolExecutor(max_workers=4)
    try:
        for page in pool.map(one, links):
            if page:
                size += len(page[2])
                if size > MAX_BYTES:
                    raise ValueError(f"the pages are larger than {MAX_BYTES // (1024 * 1024)} MB in all")
                pages.append(page)
    finally:
        pool.shutdown(cancel_futures=True)
    missing = len(links) - len(pages)
    if missing > len(links) // 10:
        raise ValueError(f"{missing} of {len(links)} linked pages are missing")
    return pages


def index(db: sqlite3.Connection, name: str, pages: list[tuple[str, str, str]], etag: str | None) -> int:
    if not pages:
        raise ValueError("no pages found, the file layout may have changed")
    with db:  # one transaction: a failed sync keeps the old copy
        db.execute("DELETE FROM section WHERE source=?", (name,))
        db.execute("DELETE FROM page WHERE source=?", (name,))
        for title, url, body in pages:
            pid = db.execute("INSERT INTO page(source,title,url,body) VALUES(?,?,?,?)",
                             (name, title, url, body)).lastrowid
            db.executemany("INSERT INTO section(title,heading,body,page,source) VALUES(?,?,?,?,?)",
                           [(title, h, t, pid, name) for h, t in split_sections(body)])
        _stamp(db, name, etag)
    return len(pages)


def _stamp(db: sqlite3.Connection, name: str, etag: str | None) -> None:
    db.execute("INSERT OR REPLACE INTO source VALUES(?,?,?)",
               (name, etag, time.strftime("%Y-%m-%d %H:%M")))


def sync(db: sqlite3.Connection, name: str, force: bool = False) -> str:
    row = db.execute("SELECT etag FROM source WHERE name=?", (name,)).fetchone()
    url = SOURCES[name]
    listing = url.endswith("/llms.txt")  # the index may stay the same while its pages change
    etag = None if force or listing or not row else row[0]
    if name in REPOS:
        branch, pattern = REPOS[name]
        data, etag = download(tarball_url(url, branch), etag)
        pages = None if data is None else repo_pages(data, url, branch, pattern)
    else:
        text, etag = fetch(url, etag)
        if text is None:
            pages = None
        elif name in DOCUMENTS:
            pages = split_document(text, *DOCUMENTS[name])
        elif listing:
            pages = fetch_pages(index_links(text, url))
        else:
            pages = split_pages(text)
    if pages is None:
        with db:
            _stamp(db, name, etag)
        return "unchanged"
    return f"{index(db, name, pages, etag)} pages indexed"


def search(db: sqlite3.Connection, query: str, source: str | None = None, n: int = 8) -> list[dict]:
    words = re.findall(r"\w+", query)
    if not words or n < 1:
        return []
    sql = ("SELECT section.rowid, section.source, section.title, section.heading, page.url,"
           " snippet(section, 2, '', '', ' … ', 32) FROM section JOIN page ON page.id = section.page"
           " WHERE section MATCH ?" + (" AND section.source = ?" if source else "") +
           " ORDER BY bm25(section, 8.0, 4.0, 1.0) LIMIT ?")
    rows: list = []
    for joiner in (" AND ", " OR "):  # all words first; any word if that finds nothing
        match = joiner.join(f'"{w}"' for w in words)
        rows = db.execute(sql, [match, *([source] if source else []), n]).fetchall()
        if rows:
            break
    return [{"id": r[0], "source": r[1], "title": r[2], "heading": r[3], "url": r[4],
             "snippet": " ".join(r[5].split())} for r in rows]


def show(db: sqlite3.Connection, section_id: int) -> str | None:
    row = db.execute("SELECT page.title, page.url, page.body FROM section JOIN page ON page.id = section.page"
                     " WHERE section.rowid=?", (section_id,)).fetchone()
    return None if row is None else f"# {row[0]}\n{row[1]}\n\n{row[2]}"


def status(db: sqlite3.Connection) -> list[dict]:
    out = []
    for name, url in SOURCES.items():
        row = db.execute("SELECT synced FROM source WHERE name=?", (name,)).fetchone()
        pages = db.execute("SELECT count(*) FROM page WHERE source=?", (name,)).fetchone()[0]
        out.append({"source": name, "url": url, "pages": pages, "synced": row[0] if row else "never"})
    return out
