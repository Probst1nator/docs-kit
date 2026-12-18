import gzip
import io
import json
import subprocess
import sys
import tarfile
import urllib.error
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import docs_core as core  # noqa: E402

FRONT = "intro\n\n---\ntitle: Caching\nurl: https://x/c\n---\n\n## TTL\nfive minutes\n\n---\ntitle: Tools\nurl: https://x/t\n---\nuse tools\n"
SOURCED = "# Hooks\nSource: https://x/h\n\n```bash\n# a comment\n```\n# Skills\nSource: https://x/s\nbody\n"
PLAIN = "# One\ntext\n```py\n# not a page\n```\n# Two\nmore\n"


def test_three_layouts():
    assert [p[:2] for p in core.split_pages(FRONT)] == [("Caching", "https://x/c"), ("Tools", "https://x/t")]
    assert [p[0] for p in core.split_pages(SOURCED)] == ["Hooks", "Skills"]
    assert [p[0] for p in core.split_pages(PLAIN)] == ["One", "Two"]


def test_index_search_show(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCS_KIT_HOME", str(tmp_path))
    db = core.connect()
    core.index(db, "claude-api", core.split_pages(FRONT), "e1")
    core.index(db, "claude-api", core.split_pages(FRONT), "e2")  # reindexing replaces, not appends
    hits = core.search(db, "minute")
    assert len(hits) == 1 and hits[0]["heading"] == "TTL"
    assert "five minutes" in core.show(db, hits[0]["id"])
    assert core.search(db, 'ttl "unbalanced') and not core.search(db, "!!!")


def test_split_sections():
    body = "intro\n## A\n```\n## not a heading\n```\n## B\n" + "x" * 50 + "\n" + "y" * 50
    pieces = core.split_sections(body, limit=40)
    assert [h for h, _ in pieces] == ["", "A", "B", "B"]
    assert "## not a heading" in pieces[1][1]


def test_read_capped():
    packed = gzip.compress(b"a" * 1000)
    assert core.read_capped(io.BytesIO(packed), True, 1000) == b"a" * 1000
    for data in (packed[:-5], b"not gzip"):
        with pytest.raises(ValueError):
            core.read_capped(io.BytesIO(data), True, 1000)
    with pytest.raises(ValueError):
        core.read_capped(io.BytesIO(packed), True, 999)


def test_advertise():
    out = subprocess.run([sys.executable, str(ROOT / "main.py"), "--advertise"],
                         capture_output=True, text=True, check=True).stdout
    assert json.loads(out)[0]["alias"] == "docs-kit"


def test_sync_follows_an_index_of_markdown_pages(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCS_KIT_HOME", str(tmp_path))
    base = "https://dev.meta.ai"
    files = {base + "/llms.txt": f"- [Caching]({base}/docs/caching.md): x\n- [Other](https://evil.example/a.md)\n"
                                 f"- [Site]({base}/docs)\n",
             base + "/docs/caching.md": "# Caching\n\nPrefixes are cached."}
    monkeypatch.setattr(core, "fetch", lambda url, etag: (files[url], None))  # any other URL fails
    db = core.connect()
    assert core.sync(db, "meta") == "1 pages indexed"
    assert core.search(db, "prefixes")[0]["url"] == base + "/docs/caching.md"


def test_fetch_pages_limits(monkeypatch):
    links = [(f"t{i}", f"https://h/{i}.md") for i in range(20)]

    def fake(codes):
        def fetch(url, etag):
            n = int(url.rsplit("/", 1)[1][:-3])
            if n in codes:
                raise urllib.error.HTTPError(url, codes[n], "x", None, None)
            return "body", None
        return fetch

    monkeypatch.setattr(core, "fetch", fake({0: 404, 1: 404}))
    assert len(core.fetch_pages(links)) == 18
    for codes, error in (({0: 404, 1: 404, 2: 404}, ValueError), ({5: 500}, urllib.error.HTTPError)):
        monkeypatch.setattr(core, "fetch", fake(codes))
        with pytest.raises(error):
            core.fetch_pages(links)
    monkeypatch.setattr(core, "fetch", fake({}))
    monkeypatch.setattr(core, "MAX_BYTES", 50)
    with pytest.raises(ValueError):
        core.fetch_pages(links)


def test_sync_splits_a_document_into_chapters(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCS_KIT_HOME", str(tmp_path))
    monkeypatch.setattr(core, "fetch", lambda url, etag: ("# Values\nBe honest.\n\n# Safety\nStay correctable.\n", "e1"))
    db = core.connect()
    assert core.sync(db, "claude-constitution") == "2 pages indexed"
    hit = core.search(db, "correctable")[0]
    assert (hit["title"], hit["heading"], hit["url"]) == (
        "Claude's Constitution: Safety", "Safety", "https://www.anthropic.com/constitution")


def tarball(files: dict) -> bytes:
    """A GitHub-style tar.gz; a value of None makes a symlink."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, text in files.items():
            info = tarfile.TarInfo(f"repo-main/{name}")
            data = (text or "").encode()
            if text is None:
                info.type, info.linkname = tarfile.SYMTYPE, "../../secret.md"
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def test_sync_reads_the_markdown_files_of_a_repository(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCS_KIT_HOME", str(tmp_path))
    policy = "Privacy Policy\n===\nWe keep chats.\n\nRetention\n---------\nThirty days.\n\n* a list item\n---\n"
    data = tarball({"README.md": "About the archive", "Claude.ai/Privacy Policy.md": policy,
                    "Claude.ai/Link.md": None, "Claude.ai/notes.txt": "not Markdown"})
    asked = []

    def download(url, etag):
        asked.append(url)
        return data, "e1"

    monkeypatch.setattr(core, "download", download)
    db = core.connect()
    assert core.sync(db, "ai-terms") == "1 pages indexed"
    repo = "OpenTermsArchive/genai-contrib-versions"
    assert asked == [f"https://codeload.github.com/{repo}/tar.gz/refs/heads/main"]
    hit = core.search(db, "chats")[0]
    assert (hit["title"], hit["heading"], hit["url"]) == (
        "Claude.ai: Privacy Policy", "Privacy Policy",
        f"https://github.com/{repo}/blob/main/Claude.ai/Privacy%20Policy.md")
    assert core.search(db, "thirty")[0]["heading"] == "Retention"
    assert "* a list item\n---" in core.show(db, hit["id"])


def test_repo_pages_front_matter_and_damage():
    data = tarball({"Policies/terms/tos.md": "---\ntitle: GitHub Terms\nredirect_from:\n  - /tos\n---\n\n# Terms\nBe nice.\n",
                    "Policies/terms/index.md": "---\ntitle: Terms\n---\n", "README.md": "x"})
    repo = "https://github.com/github/site-policy"
    assert core.repo_pages(data, repo, "main", "Policies/*/*.md") == [
        ("GitHub Terms", f"{repo}/blob/main/Policies/terms/tos.md", "# Terms\nBe nice.")]
    for damaged in (data[:-5], gzip.compress(b"not a tar file")):
        with pytest.raises(ValueError):
            core.repo_pages(damaged, repo, "main", "*.md")
