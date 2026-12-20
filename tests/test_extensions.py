"""The extensions index (tools/extensions.py): its schema and rules, the committed format, and the bump
against a fake GitHub (a pin, a move, broken upstreams, an API that cannot be reached)."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))
import extensions  # noqa: E402
from test_tools import FakeGitHub, A1, A2  # noqa: E402

REPO = 'acme/extensions'


def manifest(id_='notes', **over):
    data = {'forge_dash_extension': 1, 'id': id_, 'name': 'Notes', 'about': 'Lists   the notes.', 'version': '0.2.0',
            'permissions': {'folders': ['notes'], 'programs': ['git']},
            'actions': {'log': {'title': 'Log', 'run': ['git', 'log']}, 'tag': {'title': 'Tag', 'run': ['git', 'tag', 'x'], 'changes': True}}}
    data.update(over)
    return json.dumps(data).encode()


def entry(id_='notes', **fields):
    base = {'id': id_, 'repo': REPO, 'path': f'ext/{id_}', 'license': 'MIT', 'tags': ['notes']}
    base.update(fields)
    return base


def github(files_at_a1, files_at_a2=None, **kw):
    commits = {REPO: {A1: files_at_a1}}
    refs = {REPO: {'main': A1}}
    if files_at_a2 is not None:
        commits[REPO][A2] = files_at_a2
        refs[REPO]['main'] = A2
    return FakeGitHub(commits, refs, **kw)


class IndexTests(unittest.TestCase):
    def test_the_committed_index_is_valid(self):
        self.assertEqual(extensions.problems(extensions.load()), [])
        self.assertEqual(extensions.dump(extensions.load()), extensions.INDEX.read_text(encoding='utf-8'))

    def test_rules_the_schema_cannot_say(self):
        index = {'version': 1, 'extensions': [entry('zeta'), entry('alpha'), entry('alpha'), entry('dots', path='a/.hidden')]}
        found = ' | '.join(extensions.problems(index))
        self.assertIn('alpha is listed twice', found)
        self.assertIn('not sorted', found)
        self.assertIn('dot folder', found)
        for bad in ({'id': 'X'}, {'repo': 'no-owner'}, {'commit': 'abc'}, {'extra': 1}, {'tags': []}):
            self.assertTrue(extensions.problems({'version': 1, 'extensions': [entry(**bad)]}), bad)

    def test_validate_fix_sorts_and_rewrites(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'extensions.json'
            path.write_text(json.dumps({'version': 1, 'extensions': [entry('zeta'), entry('alpha')]}), encoding='utf-8')
            self.assertEqual(extensions.validate([str(path)]), 1)
            self.assertEqual(extensions.validate(['--fix', str(path)]), 0)
            self.assertEqual([e['id'] for e in json.loads(path.read_text())['extensions']], ['alpha', 'zeta'])


class BumpTests(unittest.TestCase):
    def test_a_new_entry_is_pinned_with_what_the_app_shows_first(self):
        gh = github({'ext/notes/forge-extension.json': manifest(), 'ext/notes/index.html': b'<p>', 'ext/notes/.env': b'x'})
        status, new, _ = extensions.bump(gh, entry())
        self.assertEqual(status, 'pinned')
        self.assertEqual(new['commit'], A1)
        self.assertEqual((new['name'], new['about'], new['version']), ('Notes', 'Lists the notes.', '0.2.0'))
        self.assertEqual(new['permissions'], {'folders': ['notes'], 'programs': ['git']})
        self.assertEqual(new['changes'], ['tag'])
        self.assertEqual(extensions.problems({'version': 1, 'extensions': [new]}), [])
        self.assertEqual(extensions.bump(gh, new)[0], 'unchanged')

    def test_a_move_to_a_newer_commit(self):
        gh = github({'ext/notes/forge-extension.json': manifest()}, {'ext/notes/forge-extension.json': manifest(version='0.3.0')})
        status, new, _ = extensions.bump(gh, entry(commit=A1))
        self.assertEqual((status, new['commit'], new['version']), ('bumped', A2, '0.3.0'))

    def test_a_broken_upstream_stays_where_it_was(self):
        for files, why in (
            ({'ext/notes/index.html': b'x'}, 'no forge-extension.json'),
            ({'ext/notes/forge-extension.json': b'{nope'}, 'not JSON'),
            ({'ext/notes/forge-extension.json': manifest('other')}, "'other'"),
            ({'ext/notes/forge-extension.json': manifest(forge_dash_extension=2)}, 'version 1'),
            ({'ext/notes/forge-extension.json': manifest(), 'ext/notes/up': ('link', '../..')}, 'symlink'),
            ({'ext/notes/forge-extension.json': manifest(), 'ext/notes/sub': ('submodule',)}, 'submodule'),
            ({'other/forge-extension.json': manifest()}, 'not in the repository'),
        ):
            status, new, note = extensions.bump(github(files), entry(commit=None))
            self.assertEqual(status, 'broken', why)
            self.assertIn(why, note)
            self.assertIsNone(new.get('commit'))

    def test_github_down_is_an_error_not_a_break(self):
        status, _, _ = extensions.bump(github({}, down=True), entry())
        self.assertEqual(status, 'error')

    def test_the_command_writes_only_what_moved_and_is_strict_when_asked(self):
        gh = github({'ext/notes/forge-extension.json': manifest()})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'extensions.json'
            path.write_text(extensions.dump({'version': 1, 'extensions': [entry(), entry('zzz', path='ext/missing')]}), encoding='utf-8')
            report = Path(tmp) / 'report.md'
            self.assertEqual(extensions.run_bump([str(path), '--write', '--strict', '--report', str(report)], gh=gh), 1)
            written = json.loads(path.read_text())['extensions']
            self.assertEqual(written[0]['commit'], A1)
            self.assertNotIn('commit', written[1])
            self.assertIn('| zzz | broken |', report.read_text())


if __name__ == '__main__':
    unittest.main()
