# forge-skills

The skills marketplace of [forge](https://github.com/Giamme/forge): an index of agent skills that
live in their own upstream repositories, each pinned to one commit and kept at its latest version
by a daily workflow. forge searches it, installs a skill into the agent CLIs you choose, and tells
you when an installed skill has a newer version.

```bash
forge skills search design            # what the index has
forge skills install impeccable        # into every harness on this machine that the entry names
forge skills install pdf --harness claude --harness codex
forge skills update                    # bring installed skills to the index's versions
forge skills remove impeccable
```

This repository hosts no skill. `index.json` points at each skill's folder in its upstream repository,
at a pinned commit, and lists every file in that folder with its git blob id. forge downloads exactly
those files from that commit and checks each one against its id; it never runs anything a skill ships.

## The index

`index.json` follows [schema/index.schema.json](schema/index.schema.json). One entry:

| Field | Written by | Meaning |
|---|---|---|
| `name` | contributor | the skill's name: the folder it installs as, and the `name` in its `SKILL.md` |
| `repo`, `path` | contributor | the upstream GitHub repository (`owner/name`) and the skill's folder in it (`.` for the root) |
| `ref` | contributor, optional | a branch to follow; without it the index follows the latest release, or the default branch when there is none |
| `license` | contributor | the skill's license, as an SPDX expression |
| `harnesses` | contributor | the agent CLIs it is meant for: `claude`, `openclaude`, `codex`, `opencode`, `antigravity`, `grok` |
| `tags` | contributor | up to 8 lowercase words for search |
| `homepage` | contributor, optional | an `https://` page about the skill |
| `description` | the workflow | from the `SKILL.md` frontmatter at the pinned commit |
| `version` | the workflow | the frontmatter's `version` (or `metadata.version`), else the release tag, else none |
| `commit`, `updated` | the workflow | the pinned commit and its date |
| `files` | the workflow | every file in the folder at that commit: `path`, `size`, `sha1` (git's blob id), `exec` when executable |

## How entries stay current

[The bump workflow](.github/workflows/bump.yml) runs every day, when `index.json` changes on `main`,
and by hand. For each entry, [tools/bump.py](tools/bump.py) asks GitHub for the newest commit (the
latest release's, the followed branch's, or the default branch's), lists the skill's folder there and
parses its `SKILL.md`. The entry moves only when that check passes and the folder's files changed;
commits elsewhere in the upstream repository leave it alone. A missing folder or `SKILL.md`,
frontmatter a strict YAML parser rejects, a name that differs from the entry's, a symlink or a
submodule, or more than 500 files or 20 MB leave the entry where it was, and the run's report says why.
Everything that moved goes to `main` in one commit.

## Adding a skill

See [CONTRIBUTING.md](CONTRIBUTING.md). In short: add an entry with the contributor fields, run
`python3 tools/validate.py`, and open a pull request; its check resolves the new entry upstream, and
the workflow pins it once it is merged.

## License

The index format, tools and documentation here are MIT licensed ([LICENSE](LICENSE)). Each skill keeps
its own license, named in its entry.
