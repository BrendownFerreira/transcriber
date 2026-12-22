"""The documentation stays linked, indexed and short where every agent reads it."""

import re
from pathlib import Path

ROOT = Path(__file__).parent.parent
DOCS = ROOT / "docs"
PAGES = [*ROOT.glob("*.md"), *DOCS.rglob("*.md")]
LINK = re.compile(r'\]\(([^)\s]+)\)|(?:src|srcset|href)="([^"]+)"')


def targets(page):
    for match in LINK.finditer(page.read_text(encoding="utf-8")):
        link = (match[1] or match[2]).split("#")[0]
        if link and not re.match(r"[a-z]+:", link):
            yield link, (page.parent / link).resolve()


def test_links_between_files_work():
    links = [(page.name, link, path) for page in PAGES for link, path in targets(page)]
    assert links
    assert [(page, link) for page, link, path in links if not path.exists()] == []


def test_every_page_is_in_the_index():
    index = DOCS / "README.md"
    listed = {path for _, path in targets(index)}
    pages = {page.resolve() for page in DOCS.rglob("*.md")} - {index.resolve()}
    assert pages - listed == set()


def test_agents_file_stays_a_map():
    assert len((ROOT / "AGENTS.md").read_text(encoding="utf-8").splitlines()) <= 150
