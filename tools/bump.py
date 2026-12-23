#!/usr/bin/env python3
"""Keep every index entry at its upstream's latest version.

  python3 tools/bump.py [--write] [--only NAME]... [--only-new] [--strict]
                        [--report FILE] [--message FILE] [--errors FILE] [--index FILE]

For each entry it finds the upstream's newest commit: the latest release's, else the head of the
entry's `ref`, else the head of the default branch. It lists the skill's folder at that commit and
parses its SKILL.md. The entry moves to that commit only when the check passes and the folder's
files changed. A missing folder or SKILL.md, frontmatter a strict YAML parser rejects, a name that
differs from the entry's, a symlink or submodule, or more than 500 files or 20 MB leave the entry
where it was, and the report says why. A new entry (no commit yet) is pinned the same way.

It reads GitHub's API only (GH_TOKEN or GITHUB_TOKEN raises the rate limit), downloads nothing but
each SKILL.md, and executes nothing from upstream.

--write saves index.json; --report writes a Markdown report, --message a commit message and --errors
the entries GitHub could not be asked about. Exit 0; 2 for bad arguments or an index that does not
validate; with --strict, 1 when an entry is broken or could not be checked.
"""
from __future__ import annotations

import argparse
import base64
import datetime
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parent))
import skillmeta  # noqa: E402

API = 'https://api.github.com'


class NotFound(Exception):
    """GitHub answered 404."""


class ApiError(Exception):
    """GitHub could not be asked (network, rate limit, a 5xx): the entry was not checked."""


class Broken(Exception):
    """The upstream is there but the skill fails a check: the entry stays where it was."""


class GitHub:
    def __init__(self, token: str | None = None, base: str = API, timeout: float = 30):
        self.token, self.base, self.timeout = token, base.rstrip('/'), timeout

    def get(self, path: str, params: dict | None = None):
        url = self.base + path + ('?' + urllib.parse.urlencode(params) if params else '')
        request = urllib.request.Request(url, headers={
            'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28',
            'User-Agent': 'forge-skills-bump'})
        if self.token:
            request.add_header('Authorization', f'Bearer {self.token}')
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode('utf-8'))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise NotFound(path) from None
            raise ApiError(f'HTTP {exc.code} for {path}') from None
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise ApiError(f'{path}: {exc}') from None


def _ref(ref: str) -> str:
    return urllib.parse.quote(ref, safe='/')


def _commit(gh, repo: str, ref: str) -> tuple:
    found = gh.get(f'/repos/{repo}/commits/{_ref(ref)}')
    date = ((found.get('commit') or {}).get('committer') or {}).get('date') or ''
    return found['sha'], date[:10] or None


def target(gh, entry: dict) -> dict:
    """{commit, date, tag}: what the entry should be pinned to now."""
    repo = entry['repo']
    if entry.get('ref'):
        commit, date = _commit(gh, repo, entry['ref'])
        return {'commit': commit, 'date': date, 'tag': None}
    try:
        release = gh.get(f'/repos/{repo}/releases/latest')
    except NotFound:
        release = None
    if release and release.get('tag_name'):
        commit, date = _commit(gh, repo, release['tag_name'])
        return {'commit': commit, 'date': date, 'tag': release['tag_name']}
    branch = gh.get(f'/repos/{repo}')['default_branch']
    commit, date = _commit(gh, repo, branch)
    return {'commit': commit, 'date': date, 'tag': None}


def tree_of(gh, repo: str, commit: str, path: str) -> str:
    """The git id of the folder `path` at `commit`: another one as soon as anything in the folder differs."""
    tree = gh.get(f'/repos/{repo}/git/commits/{commit}')['tree']['sha']
    if path != '.':
        for part in path.split('/'):
            listing = gh.get(f'/repos/{repo}/git/trees/{tree}')
            hit = next((t for t in listing.get('tree') or [] if t.get('path') == part), None)
            if hit is None:
                raise Broken(f'{path} is not in the repository at {commit[:12]}')
            if hit.get('type') != 'tree':
                raise Broken(f'{path} is not a folder at {commit[:12]}')
            tree = hit['sha']
    return tree


def files_of(gh, repo: str, tree: str) -> list:
    """What the folder with that git id holds, recursively, as GitHub's tree API lists it."""
    listing = gh.get(f'/repos/{repo}/git/trees/{tree}', {'recursive': '1'})
    if listing.get('truncated'):
        raise Broken('the folder has too many files for GitHub to list')
    return listing.get('tree') or []


def check(gh, entry: dict, commit: str) -> dict:
    """{files, description, version} of the skill at `commit`; raises Broken when it fails a check."""
    files, total = [], 0
    for item in files_of(gh, entry['repo'], tree_of(gh, entry['repo'], commit, entry['path'])):
        kind, mode, rel = item.get('type'), item.get('mode'), item.get('path') or ''
        if kind == 'tree':
            continue
        if kind == 'commit':
            raise Broken(f'{rel} is a submodule')
        if mode == '120000':
            raise Broken(f'{rel} is a symlink')
        if kind != 'blob':
            continue
        if not skillmeta.safe_path(rel):
            raise Broken(f'{rel!r} is not a plain relative path')
        record = {'path': rel, 'size': int(item.get('size') or 0), 'sha1': item['sha']}
        if mode == '100755':
            record['exec'] = True
        files.append(record)
        total += record['size']
    files.sort(key=lambda f: f['path'])
    skill_md = next((f for f in files if f['path'] == 'SKILL.md'), None)
    if skill_md is None:
        raise Broken('there is no SKILL.md in the folder')
    if len(files) > skillmeta.MAX_FILES:
        raise Broken(f'{len(files)} files, over the limit of {skillmeta.MAX_FILES}')
    if total > skillmeta.MAX_BYTES:
        raise Broken(f'{total >> 20} MB, over the limit of {skillmeta.MAX_BYTES >> 20} MB')
    blob = gh.get(f'/repos/{entry["repo"]}/git/blobs/{skill_md["sha1"]}')
    try:
        data = base64.b64decode(blob.get('content') or '')
        text = data.decode('utf-8')
    except (ValueError, UnicodeDecodeError):
        raise Broken('SKILL.md is not UTF-8 text') from None
    if skillmeta.blob_sha1(data) != skill_md['sha1']:
        raise Broken('SKILL.md does not match its listed blob')
    name, description, version, problems = skillmeta.skill_meta(text)
    if problems:
        raise Broken('SKILL.md: ' + '; '.join(problems[:3]))
    if name != entry['name']:
        raise Broken(f'SKILL.md names the skill {name}, the entry {entry["name"]}')
    description = ' '.join(description.split())
    if len(description) > skillmeta.DESCRIPTION_MAX:
        description = description[:skillmeta.DESCRIPTION_MAX - 1].rstrip() + '…'
    return {'files': files, 'description': description, 'version': version}


def _short(commit) -> str:
    return (commit or '')[:12] or 'unpinned'


def _label(entry: dict) -> str:
    return entry.get('version') or _short(entry.get('commit'))


def bump(gh, entry: dict) -> tuple:
    """(status, entry, note). status: pinned, bumped, unchanged, broken (left as it was) or error."""
    try:
        found = target(gh, entry)
        if found['commit'] == entry.get('commit'):
            return 'unchanged', entry, ''
        checked = check(gh, entry, found['commit'])
    except Broken as exc:
        return 'broken', entry, str(exc)
    except NotFound as exc:
        return 'broken', entry, f'GitHub has no {exc}'
    except ApiError as exc:
        return 'error', entry, str(exc)
    except (KeyError, TypeError) as exc:
        return 'error', entry, f'an answer GitHub gave was not understood ({exc})'
    if entry.get('commit') and checked['files'] == entry.get('files'):
        return 'unchanged', entry, f'newer commit {_short(found["commit"])}, same files'
    new = dict(entry, description=checked['description'], version=checked['version'] or found['tag'],
               commit=found['commit'], updated=found['date'], files=checked['files'])
    status = 'bumped' if entry.get('commit') else 'pinned'
    note = f'{_label(new)} ({_short(new["commit"])})' if status == 'pinned' else f'{_label(entry)} -> {_label(new)}'
    return status, new, note


def report_text(results: list, today: str) -> str:
    lines = [f'## Index bump, {today}', '', '| Skill | Result | Detail |', '|---|---|---|']
    for name, status, note, entry in results:
        detail = note
        if status == 'broken':
            detail = f'{note} (left at {_short(entry.get("commit"))})'
        lines.append(f'| {name} | {status} | {detail.replace("|", "/")} |')
    counts = {}
    for _name, status, _note, _entry in results:
        counts[status] = counts.get(status, 0) + 1
    order = ('pinned', 'bumped', 'unchanged', 'broken', 'error')
    lines += ['', f'{len(results)} checked: ' + ', '.join(f'{counts[s]} {s}' for s in order if counts.get(s)) + '.']
    return '\n'.join(lines) + '\n'


def message_text(results: list) -> str:
    moved = [(n, s, note) for n, s, note, _e in results if s in ('pinned', 'bumped')]
    if not moved:
        return ''
    verbs = sorted({s for _n, s, _note in moved}, key=('pinned', 'bumped').index)
    names = [n for n, _s, _note in moved]
    what = ', '.join(names) if len(names) <= 3 else f'{len(names)} skills'
    title = f'chore(index): {" and ".join(verbs)} {what}'
    body = [f'- {n}: {s} {note}' for n, s, note in moved]
    return title + '\n\n' + '\n'.join(body) + '\n'


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--index', type=Path, default=skillmeta.INDEX)
    parser.add_argument('--write', action='store_true', help='save the bumped index')
    parser.add_argument('--only', action='append', metavar='NAME', help='only this entry (repeatable)')
    parser.add_argument('--only-new', action='store_true', help='only entries without a commit yet')
    parser.add_argument('--strict', action='store_true', help='exit 1 when an entry is broken or was not checked')
    parser.add_argument('--report', type=Path)
    parser.add_argument('--message', type=Path)
    parser.add_argument('--errors', type=Path)
    args = parser.parse_args(argv)
    try:
        index = skillmeta.load_index(args.index)
    except (OSError, ValueError) as exc:
        print(f'bump: cannot read {args.index}: {exc}', file=sys.stderr)
        return 2
    problems = skillmeta.index_problems(index)
    if problems:
        print('bump: the index does not validate:\n  ' + '\n  '.join(problems), file=sys.stderr)
        return 2
    known = {e['name'] for e in index['skills']}
    unknown = sorted(set(args.only or []) - known)
    if unknown:
        print(f'bump: no entry named {", ".join(unknown)}', file=sys.stderr)
        return 2
    gh = GitHub(token=os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN'))
    results = []
    for i, entry in enumerate(index['skills']):
        if args.only and entry['name'] not in args.only:
            continue
        if args.only_new and entry.get('commit'):
            continue
        status, new, note = bump(gh, entry)
        index['skills'][i] = new
        results.append((entry['name'], status, note, entry))
        print(f'{entry["name"]}: {status}' + (f': {note}' if note else ''))
    today = datetime.date.today().isoformat()
    if args.report:
        args.report.write_text(report_text(results, today), encoding='utf-8')
    if args.message:
        args.message.write_text(message_text(results), encoding='utf-8')
    if args.errors:
        args.errors.write_text(''.join(f'{n}: {note}\n' for n, s, note, _e in results if s == 'error'), encoding='utf-8')
    if args.write and any(s in ('pinned', 'bumped') for _n, s, _note, _e in results):
        problems = skillmeta.index_problems(index)
        if problems:
            print('bump: the bumped index does not validate, nothing written:\n  ' + '\n  '.join(problems),
                  file=sys.stderr)
            return 1
        args.index.write_text(skillmeta.dump_index(index), encoding='utf-8')
    if args.strict and any(s in ('broken', 'error') for _n, s, _note, _e in results):
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
