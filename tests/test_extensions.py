"""The extensions index (tools/extensions.py): its schema and rules, the committed format, and the bump
against a fake GitHub (a pin, a move, a repository that moved without the extension, what is recorded of
models and local programs, broken upstreams, an API that cannot be reached)."""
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


def model(**over):
    data = {'id': 'voices', 'title': 'Small voices', 'license': 'Apache-2.0', 'home': 'https://models.example/voices',
            'needs': ['gpu'], 'memory': 512, 'files': [
                {'path': 'voices.json'},
                {'path': 'a.onnx', 'url': 'https://models.example/a.onnx', 'sha256': 'a' * 64, 'size': 90_000_000},
                {'path': 'b.onnx', 'url': 'https://cdn.example/b.onnx', 'sha256': 'b' * 64, 'size': 10_000_000}]}
    data.update(over)
    return data


def fetched(**over):
    """The model with one file that is fetched, described as over says (a value of None leaves the key out)."""
    file = dict({'path': 'a.onnx', 'url': 'https://models.example/a.onnx', 'sha256': 'a' * 64, 'size': 9}, **over)
    return [model(files=[{key: value for key, value in file.items() if value is not None}])]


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
        self.assertEqual((new['capabilities'], new['tools'], new['models'], new['local']), ([], 0, [], []))
        self.assertEqual(extensions.problems({'version': 1, 'extensions': [new]}), [])
        self.assertEqual(extensions.bump(gh, new)[0], 'unchanged')

    def test_the_index_says_which_version_of_the_contract_an_extension_needs(self):
        first = {'ext/notes/forge-extension.json': manifest()}
        _, old, _ = extensions.bump(github(first), entry())
        self.assertNotIn('contract', old)  # every app takes version 1
        status, new, _ = extensions.bump(github(first, {'ext/notes/forge-extension.json': manifest(forge_dash_extension=3)}), old)
        self.assertEqual((status, new['contract']), ('bumped', 3))
        self.assertEqual(extensions.problems({'version': 1, 'extensions': [new]}), [])
        back = dict(new, commit=A2)
        status, again, _ = extensions.bump(github(first), back)
        self.assertEqual((status, 'contract' in again), ('bumped', False))

    def test_a_move_to_a_newer_commit(self):
        gh = github({'ext/notes/forge-extension.json': manifest()}, {'ext/notes/forge-extension.json': manifest(version='0.3.0')})
        status, new, _ = extensions.bump(gh, entry(commit=A1))
        self.assertEqual((status, new['commit'], new['version']), ('bumped', A2, '0.3.0'))

    def test_a_repository_that_moved_without_the_extension_leaves_it_alone(self):
        here = {'ext/notes/forge-extension.json': manifest(), 'ext/notes/index.html': b'<p>'}
        _, pinned, _ = extensions.bump(github(here), entry())
        status, same, note = extensions.bump(github(here, dict(here, **{'README.md': b'news'})), pinned)
        self.assertEqual((status, same['commit']), ('unchanged', A1))
        self.assertIn('same files', note)
        status, new, _ = extensions.bump(github(here, dict(here, **{'ext/notes/index.html': b'<b>'})), pinned)
        self.assertEqual((status, new['commit']), ('bumped', A2))
        # An entry that says less than the tool records now, as one pinned by an older version of it, is brought up to date.
        older = {key: value for key, value in pinned.items() if key not in ('tree', 'models', 'local', 'tools', 'capabilities')}
        status, new, _ = extensions.bump(github(here, dict(here, **{'README.md': b'news'})), older)
        self.assertEqual((status, new['tree'], new['models']), ('bumped', pinned['tree'], []))

    def test_models_and_local_programs_are_recorded_for_the_card_of_the_index(self):
        gh = github({'ext/notes/voices.json': b'{}', 'ext/notes/forge-extension.json': manifest(
            models=[model(), model(id='own', title='Its own', files=[{'path': 'voices.json'}])],
            local=[{'id': 'ollama', 'title': 'Ollama', 'port': 11434, 'probe': {}, 'calls': []},
                   {'id': 'comfyui', 'title': 'ComfyUI', 'about': 'Draws.', 'port': 8188, 'optional': True, 'probe': {}, 'calls': []}],
            tools={'say': {}, 'stop': {}}, capabilities=['sound'])})
        status, new, note = extensions.bump(gh, entry())
        self.assertEqual(status, 'pinned', note)
        self.assertEqual(new['models'][0], {
            'id': 'voices', 'title': 'Small voices', 'license': 'Apache-2.0', 'size': 100_000_000,
            'hosts': ['cdn.example', 'models.example'], 'home': 'https://models.example/voices', 'needs': ['gpu'], 'memory': 512})
        self.assertEqual((new['models'][1]['size'], new['models'][1]['hosts']), (0, []))
        self.assertEqual(new['local'], [{'id': 'ollama', 'title': 'Ollama', 'port': 11434, 'optional': False},
                                        {'id': 'comfyui', 'title': 'ComfyUI', 'about': 'Draws.', 'port': 8188, 'optional': True}])
        self.assertEqual((new['tools'], new['capabilities']), (2, ['sound']))
        self.assertEqual(extensions.problems({'version': 1, 'extensions': [new]}), [])

    def test_a_model_that_does_not_say_what_it_is_keeps_the_entry_where_it_was(self):
        for models, why in (
            ([model(license='')], 'Small voices names no license'),
            ([model(license=None)], 'names no license'),
            ([model(files=[])], 'lists no files'),
            ([model(files=[{'path': 'gone.json'}])], 'gone.json has no address and is not in the folder'),
            (fetched(url='http://models.example/a.onnx'), 'a.onnx has no https address'),
            (fetched(url='https://me@models.example/a.onnx'), 'no https address'),
            (fetched(url='https://models.example:8443/a.onnx'), 'no https address'),
            (fetched(url='https://models.example:nope/a.onnx'), 'no https address'),
            (fetched(url=''), 'no https address'),
            (fetched(size=None), 'does not say its size'),
            (fetched(size=True), 'does not say its size'),
            (fetched(sha256=None), 'no SHA-256'),
            (fetched(sha256='A' * 64), 'no SHA-256'),
            ({'voices': model()}, 'models is a list'),
        ):
            status, new, note = extensions.bump(github({'ext/notes/forge-extension.json': manifest(models=models)}), entry())
            self.assertEqual(status, 'broken', why)
            self.assertIn(why, note)
            self.assertIsNone(new.get('commit'))

    def test_a_broken_upstream_stays_where_it_was(self):
        for files, why in (
            ({'ext/notes/index.html': b'x'}, 'no forge-extension.json'),
            ({'ext/notes/forge-extension.json': b'{nope'}, 'not JSON'),
            ({'ext/notes/forge-extension.json': manifest('other')}, "'other'"),
            ({'ext/notes/forge-extension.json': manifest(forge_dash_extension=0)}, 'version of the contract'),
            ({'ext/notes/forge-extension.json': manifest(forge_dash_extension='2')}, 'version of the contract'),
            ({'ext/notes/forge-extension.json': manifest(tools=['say'])}, 'tools are objects'),
            ({'ext/notes/forge-extension.json': manifest(capabilities='sound')}, 'capabilities is a list'),
            ({'ext/notes/forge-extension.json': manifest(local=[{'id': 'ollama', 'title': 'Ollama'}])}, 'no port'),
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
