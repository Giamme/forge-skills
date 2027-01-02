#!/usr/bin/env python3
"""The extensions index (extensions.json): dashboard extensions of forge's app that live in their own
repositories, each pinned to one commit. Two commands:

  python3 tools/extensions.py validate [--fix] [INDEX]
  python3 tools/extensions.py bump [--write] [--only ID] [--only-new] [--strict]
                                   [--report FILE] [--message FILE] [--errors FILE] [INDEX]

validate checks the schema (schema/extensions.schema.json), the rules a schema cannot say (unique and
sorted ids, a safe path) and the committed format; --fix sorts and rewrites it, changing no value.

bump moves an entry to the commit its ref (or the latest release, or the default branch) names now,
once the extension's folder is another one there: commits elsewhere in the repository leave it alone.
It checks the extension first: its forge-extension.json has the entry's id and says for which version
of the app's contract it is made, the folder
holds no link or submodule and fits the app's limits, and every model it brings names its license and,
for each file the app would fetch, an https address, a size and a SHA-256. It records what the app
shows before an install: the manifest's name, about, version, permissions and capabilities, the actions
that change something, how many tools it has for AIs, what its models weigh, and the programs of the
user's computer it talks to. An entry whose upstream fails a check stays where it was. Exit 1 when
--strict and an entry is broken, 2 when GitHub could not be asked about one.
"""
from __future__ import annotations

import argparse
import base64
import datetime
import json
import os
from pathlib import Path
import re
import sys
import urllib.parse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bump as skills_bump  # noqa: E402
import skillmeta  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
INDEX = ROOT / 'extensions.json'
SCHEMA = ROOT / 'schema' / 'extensions.schema.json'
MANIFEST = 'forge-extension.json'
MAX_FILES = 2000          # the app's own limits (dash/internal/extensions)
MAX_BYTES = 32 << 20
MANIFEST_MAX = 256 << 10
ABOUT_MAX = 500
ORDER = ('id', 'name', 'about', 'repo', 'path', 'ref', 'homepage', 'license', 'tags', 'version', 'commit',
         'tree', 'updated', 'contract', 'permissions', 'capabilities', 'changes', 'tools', 'models', 'local')
SHA256 = re.compile(r'^[0-9a-f]{64}$')

Broken, NotFound, ApiError = skills_bump.Broken, skills_bump.NotFound, skills_bump.ApiError


def load(path: Path = INDEX) -> dict:
    return json.loads(Path(path).read_text(encoding='utf-8'))


def dump(index: dict) -> str:
    """The index as it is committed: two-space indent, an entry's keys in ORDER, one key per line."""
    out = ['{', f'  "version": {json.dumps(index["version"])},', '  "extensions": [']
    entries = index['extensions']
    for i, entry in enumerate(entries):
        out.append('    {')
        keys = [k for k in ORDER if k in entry] + sorted(k for k in entry if k not in ORDER)
        for j, key in enumerate(keys):
            comma = ',' if j < len(keys) - 1 else ''
            out.append(f'      {json.dumps(key)}: {json.dumps(entry[key], ensure_ascii=False, sort_keys=True)}{comma}')
        out.append('    }' + (',' if i < len(entries) - 1 else ''))
    out += ['  ]', '}']
    return '\n'.join(out) + '\n'


def problems(index, schema: dict | None = None) -> list:
    schema = schema if schema is not None else json.loads(SCHEMA.read_text(encoding='utf-8'))
    found = skillmeta.validate(index, schema)
    if found or not isinstance(index, dict):
        return found
    ids = [e.get('id') for e in index['extensions']]
    for dup in sorted({i for i in ids if ids.count(i) > 1}):
        found.append(f'the id {dup} is listed twice')
    if ids != sorted(ids):
        found.append('the entries are not sorted by id: python3 tools/extensions.py validate --fix sorts them')
    for entry in index['extensions']:
        if entry['path'] != '.' and not skillmeta.safe_path(entry['path']):
            found.append(f'{entry["id"]}: the path {entry["path"]!r} is not a plain folder inside the repository')
        if entry['path'] != '.' and any(part.startswith('.') for part in entry['path'].split('/')):
            found.append(f'{entry["id"]}: the app never installs from a dot folder ({entry["path"]})')
    return found


def validate(argv) -> int:
    parser = argparse.ArgumentParser(prog='extensions.py validate')
    parser.add_argument('index', nargs='?', type=Path, default=INDEX)
    parser.add_argument('--fix', action='store_true')
    args = parser.parse_args(argv)
    try:
        text = args.index.read_text(encoding='utf-8')
        index = json.loads(text)
    except (OSError, ValueError) as exc:
        print(f'validate: cannot read {args.index}: {exc}')
        return 1
    if args.fix and isinstance(index, dict) and isinstance(index.get('extensions'), list):
        index['extensions'].sort(key=lambda e: str(e.get('id')) if isinstance(e, dict) else '')
    found = problems(index)
    if not found:
        canonical = dump(index)
        if args.fix and canonical != text:
            args.index.write_text(canonical, encoding='utf-8')
            text = canonical
        if canonical != text:
            found.append('not in the committed format: python3 tools/extensions.py validate --fix rewrites it')
    for problem in found:
        print(f'validate: {problem}')
    if not found:
        pinned = sum(1 for e in index['extensions'] if e.get('commit'))
        print(f'validate: {len(index["extensions"])} extensions, {pinned} pinned: ok')
    return 1 if found else 0


def _https_host(url) -> str:
    """The host an https address names, or '' for an address the app fetches nothing from."""
    try:
        parts = urllib.parse.urlsplit(url if isinstance(url, str) else '')
        plain = parts.scheme == 'https' and not parts.username and parts.port in (None, 443)
    except ValueError:
        return ''
    return (parts.hostname or '') if plain else ''


def _objects(manifest: dict, key: str) -> list:
    found = manifest.get(key) or []
    if not isinstance(found, list) or not all(isinstance(item, dict) for item in found):
        raise Broken(f'{MANIFEST}: {key} is a list of objects')
    return found


def models_of(manifest: dict, shipped: set) -> list:
    """What a person reads of the manifest's models before an install: what each weighs, its license and
    the hosts it comes from. Raises Broken for a model that does not say so, or whose files the app could
    not hold to it. A file without an address ships in the folder, among `shipped`, and is not fetched."""
    found = []
    for model in _objects(manifest, 'models'):
        title = model.get('title') or model.get('id')
        if not isinstance(title, str) or not isinstance(model.get('id'), str):
            raise Broken('a model has no id or no title')
        license_ = model.get('license')
        if not isinstance(license_, str) or not license_.strip():
            raise Broken(f'the model {title} names no license')
        size, hosts = 0, set()
        for item in _objects(model, 'files'):
            path = item.get('path')
            if 'url' not in item:
                if path not in shipped:
                    raise Broken(f'the model {title}: {path} has no address and is not in the folder')
                continue
            host = _https_host(item['url'])
            if not host:
                raise Broken(f'the model {title}: {path} has no https address')
            if not isinstance(item.get('size'), int) or isinstance(item['size'], bool) or item['size'] < 1:
                raise Broken(f'the model {title}: {path} does not say its size')
            if not isinstance(item.get('sha256'), str) or not SHA256.match(item['sha256']):
                raise Broken(f'the model {title}: {path} has no SHA-256')
            size += item['size']
            hosts.add(host)
        if not model.get('files'):
            raise Broken(f'the model {title} lists no files')
        kept = {key: model[key] for key in ('about', 'home', 'needs', 'memory') if model.get(key)}
        found.append(dict(kept, id=model['id'], title=title, license=license_.strip(), size=size, hosts=sorted(hosts)))
    return found


def programs_of(manifest: dict) -> list:
    """The programs of the user's computer the manifest talks to: the name of each, its port, and what for."""
    found = []
    for program in _objects(manifest, 'local'):
        id_, title, port = program.get('id'), program.get('title'), program.get('port')
        if not isinstance(id_, str) or not isinstance(title, str) or not isinstance(port, int):
            raise Broken('a program of local has no id, no title or no port')
        kept = {'about': program['about']} if program.get('about') else {}
        found.append(dict(kept, id=id_, title=title, port=port, optional=program.get('optional') is True))
    return found


def check(gh, entry: dict, commit: str) -> dict:
    """What the index records of the extension at `commit`; raises Broken when it fails a check."""
    tree = skills_bump.tree_of(gh, entry['repo'], commit, entry['path'])
    manifest_item, copied, total = None, set(), 0
    for item in skills_bump.files_of(gh, entry['repo'], tree):
        kind, mode, rel = item.get('type'), item.get('mode'), item.get('path') or ''
        if kind == 'commit':
            raise Broken(f'{rel} is a submodule')
        if mode == '120000':
            raise Broken(f'{rel} is a symlink')
        if kind != 'blob':
            continue
        if not skillmeta.safe_path(rel):
            raise Broken(f'{rel!r} is not a plain relative path')
        if any(part.startswith('.') for part in rel.split('/')):
            continue  # the app copies no dot file
        copied.add(rel)
        total += int(item.get('size') or 0)
        if rel == MANIFEST:
            manifest_item = item
    if manifest_item is None:
        raise Broken(f'there is no {MANIFEST} in the folder')
    if len(copied) > MAX_FILES:
        raise Broken(f'{len(copied)} files, over the app\'s limit of {MAX_FILES}')
    if total > MAX_BYTES:
        raise Broken(f'{total >> 20} MB, over the app\'s limit of {MAX_BYTES >> 20} MB')
    if int(manifest_item.get('size') or 0) > MANIFEST_MAX:
        raise Broken(f'{MANIFEST} is over {MANIFEST_MAX >> 10} KB')
    blob = gh.get(f'/repos/{entry["repo"]}/git/blobs/{manifest_item["sha"]}')
    try:
        data = base64.b64decode(blob.get('content') or '')
        manifest = json.loads(data.decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        raise Broken(f'{MANIFEST} is not JSON') from None
    if skillmeta.blob_sha1(data) != manifest_item['sha']:
        raise Broken(f'{MANIFEST} does not match its listed blob')
    contract = manifest.get('forge_dash_extension') if isinstance(manifest, dict) else None
    if type(contract) is not int or contract < 1:
        raise Broken(f'{MANIFEST} does not say for which version of the contract it is made (forge_dash_extension)')
    if manifest.get('id') != entry['id']:
        raise Broken(f'{MANIFEST} names the extension {manifest.get("id")!r}, the entry {entry["id"]!r}')
    name, about, version = manifest.get('name'), manifest.get('about'), manifest.get('version')
    if not isinstance(name, str) or not name.strip():
        raise Broken(f'{MANIFEST} has no name')
    permissions, actions, tools = (manifest.get(key) or {} for key in ('permissions', 'actions', 'tools'))
    if not all(isinstance(part, dict) for part in (permissions, actions, tools)):
        raise Broken(f'{MANIFEST}: permissions, actions and tools are objects')
    capabilities = manifest.get('capabilities') or []
    if not isinstance(capabilities, list) or not all(isinstance(name, str) for name in capabilities):
        raise Broken(f'{MANIFEST}: capabilities is a list of names')
    about = ' '.join(about.split()) if isinstance(about, str) else None
    if about and len(about) > ABOUT_MAX:
        about = about[:ABOUT_MAX - 1].rstrip() + '…'
    changes = sorted(k for k, a in actions.items() if isinstance(a, dict) and a.get('changes') is True)
    # Version 1 is what every app takes, and goes unsaid; of a later one an app that is older says that it needs a newer forge.
    return {'name': name.strip()[:80], 'about': about, 'contract': contract if contract > 1 else None, 'version': version if isinstance(version, str) else None,
            'tree': tree, 'permissions': permissions, 'capabilities': capabilities, 'changes': changes,
            'tools': len(tools), 'models': models_of(manifest, copied), 'local': programs_of(manifest)}


def bump(gh, entry: dict) -> tuple:
    """(status, entry, note): pinned, bumped, unchanged, broken (left as it was) or error."""
    try:
        found = skills_bump.target(gh, {'repo': entry['repo'], 'ref': entry.get('ref')})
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
    # The version is left out: the same folder has the same one, and a new release of it is no news.
    if entry.get('commit') and all(entry.get(key) == value for key, value in checked.items() if key != 'version'):
        return 'unchanged', entry, f'newer commit {found["commit"][:12]}, same files'
    new = dict(entry, **checked, commit=found['commit'], updated=found['date'])
    if new['contract'] is None:
        del new['contract']
    if not new.get('version') and found['tag']:
        new['version'] = found['tag']
    status = 'bumped' if entry.get('commit') else 'pinned'
    return status, new, f'{(entry.get("commit") or "")[:12] or "unpinned"} -> {found["commit"][:12]}'


def run_bump(argv, gh=None) -> int:
    parser = argparse.ArgumentParser(prog='extensions.py bump')
    parser.add_argument('index', nargs='?', type=Path, default=INDEX)
    parser.add_argument('--write', action='store_true')
    parser.add_argument('--only', action='append', default=[])
    parser.add_argument('--only-new', action='store_true')
    parser.add_argument('--strict', action='store_true')
    parser.add_argument('--report', type=Path)
    parser.add_argument('--message', type=Path)
    parser.add_argument('--errors', type=Path)
    args = parser.parse_args(argv)
    gh = gh or skills_bump.GitHub(os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN'))
    index = load(args.index)
    results = []
    for i, entry in enumerate(index['extensions']):
        if (args.only and entry['id'] not in args.only) or (args.only_new and entry.get('commit')):
            continue
        status, new, note = bump(gh, entry)
        index['extensions'][i] = new
        results.append((entry['id'], status, note))
        print(f'{entry["id"]}: {status}{": " + note if note else ""}')
    today = datetime.date.today().isoformat()
    if args.report:
        lines = [f'## Extensions bump, {today}', '', '| Extension | Result | Detail |', '|---|---|---|']
        lines += [f'| {i} | {s} | {n.replace("|", "/")} |' for i, s, n in results]
        args.report.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    moved = [r for r in results if r[1] in ('pinned', 'bumped')]
    if args.message and moved:
        args.message.write_text('chore: bump extensions (' + ', '.join(f'{i} {n}' for i, _s, n in moved) + ')\n',
                                encoding='utf-8')
    errors = [r for r in results if r[1] == 'error']
    if args.errors:
        args.errors.write_text(''.join(f'{i}: {n}\n' for i, _s, n in errors), encoding='utf-8')
    if args.write and moved:
        args.index.write_text(dump(index), encoding='utf-8')
    if errors and not args.errors:
        return 2
    if args.strict and any(r[1] == 'broken' for r in results):
        return 1
    return 0


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] not in ('validate', 'bump'):
        print(__doc__)
        return 2
    return validate(argv[1:]) if argv[0] == 'validate' else run_bump(argv[1:])


if __name__ == '__main__':
    sys.exit(main())
