"""Check the local navigation used to work from a rule back to its implementation."""
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
GUIDES = ROOT / 'docs/development'


def links(text):
    # The guides use inline Markdown links and fenced shell/JSON examples.
    prose = re.sub(r'^ *```.*?^ *``` *$', '', text, flags=re.M | re.S)
    return re.findall(r'\]\(([^)\s]+)\)', prose)


def headings(path):
    for title in re.findall(r'^#+ (.+)$', path.read_text(), flags=re.M):
        yield re.sub(r'[^\w -]', '', title.lower()).replace(' ', '-')


def broken_links(path, root=ROOT):
    for link in links(path.read_text()):
        url = urlsplit(link)
        if url.scheme or url.netloc:
            continue
        target = (path.parent / unquote(url.path)).resolve() if url.path else path
        if not target.is_relative_to(root) or not target.exists():
            yield link
        elif url.fragment and target.suffix == '.md' and unquote(url.fragment) not in headings(target):
            yield link


def test_development_routes_and_local_links():
    guides = set(GUIDES.glob('*.md'))
    missing = {str(p.relative_to(ROOT)): errors for p in guides | {ROOT / 'AGENTS.md'}
               if (errors := list(broken_links(p)))}
    assert not missing
    index = GUIDES / 'README.md'
    routed = {(GUIDES / urlsplit(link).path).resolve() for link in links(index.read_text())}
    assert not guides - routed - {index}


def test_rule_evidence_and_checklist_routes():
    # Moving a linked file or dropping a regression must break the same gate as a bad link.
    rules = (GUIDES / 'coding-standards.md').read_text()
    rows = re.findall(r"^\| (\d+) (.+)$", rules, flags=re.M)
    assert rows and [int(n) for n, _ in rows] == list(range(1, len(rows) + 1))
    routes = set()
    for number, row in rows:
        targets = links(row)
        assert any(t.startswith(('../../src/', '../../web/src/', '../../tools/', '../../deploy/',
                                 '../../modules/')) and (GUIDES / t).is_file() for t in targets), number
        assert any(t.startswith(('../../tests/test_', '../../tests/browser_'))
                   and (GUIDES / t).is_file() for t in targets), number
        checklists = {t for t in targets if t.startswith('review-checklists.md#')}
        assert checklists, number
        routes.update(checklists)
    checklist = GUIDES / 'review-checklists.md'
    expected = {f'{checklist.name}#{h}' for h in headings(checklist) if h[0].isdigit()}
    assert expected and expected == routes


def test_link_checker_ignores_examples_but_rejects_missing_paths_and_anchors(tmp_path):
    guide = tmp_path / 'guide.md'
    guide.write_text('## 1 复审\n[ok](#1-复审) [bad](#gone) [lost](lost.py)\n'
                     '```md\n[example](example.md)\n```\n')
    assert list(broken_links(guide, tmp_path)) == ['#gone', 'lost.py']
