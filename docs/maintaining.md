# Maintaining

For maintainers: the issue workflow and how a release is made. Contributing is described in
[CONTRIBUTING.md](../CONTRIBUTING.md). Commands use `origin` for `TheBrainBro/brainbro`.

## Issue workflow

Every open issue has exactly one workflow label:

- `status: pending`: work has not started.
- `status: in-progress`: implementation or validation has started, but the issue is not
  ready to close.
- `status: blocked`: work started and cannot continue until a concrete dependency or
  decision is resolved. The blocker is recorded in an issue comment.
- `status: merged`: all of its required scope is on `develop`, waiting for a release. If
  only part of it is merged, it stays `status: in-progress`.

An assignment by itself does not mean work has started: the label changes to
`status: in-progress` when implementation, research or validation begins.

When choosing work, start from open issues with `status: pending`. Leave out issues labeled
`epic`, unless the work is to maintain the epic itself, and use the epic's unchecked child
issues instead.

- Next work: `is:issue is:open label:"status: pending" -label:epic`
- Active work: `is:issue is:open label:"status: in-progress"`
- Needs unblocking: `is:issue is:open label:"status: blocked"`
- Waiting for a release: `is:issue is:open label:"status: merged"`

Pull requests reference issues with `Refs`, never `Closes` or `Fixes`, so GitHub does not
close anything on merge. An issue is closed by hand once all of its required scope is in a
release. If only part of it shipped, it stays open with a comment or checklist saying what
remains.

## Releases

Versions follow `x.y.z`. A release promotes `develop` to `main`; a hotfix fixes `main`
directly.

1. Fetch `origin` and compare `develop` with `main`: every change that reached `develop`
   since the last release, the open pull requests targeting `develop`, and the latest CI
   results.
2. Choose the next version. Create `release/x.y.z` from the latest `develop` and merge the
   latest `main` into it. A hotfix branches as `hotfix/x.y.z` from `main`.
3. Set the version in `backend/pyproject.toml`, `frontend/package.json` and
   `frontend/package-lock.json`, and commit it as `chore: release x.y.z`.
4. Open a pull request to `main`. Its first line lists every issue included, on one line:
   `Ref #123 #456`. Add a `## Release notes` section ([below](#release-notes)): it is the only
   part of the description that gets published. Check the diff and the required checks.
5. Merging it runs [`.github/workflows/release.yml`](../.github/workflows/release.yml):
   [`scripts/release.sh`](../scripts/release.sh) tags `vx.y.z` at the merge commit and
   publishes the GitHub Release with those notes. Then it publishes `brainbro`,
   `brainbro-embedder`, `brainbro-extractor` and `brainbro-caddy` to `ghcr.io/thebrainbro/` for amd64 and arm64,
   tagged `x.y.z`, `x.y` and `latest`: the `build` job builds each image on a native runner per
   architecture (no emulation), and `merge` joins both into one multi-arch tag once both are built.
   Run the workflow by hand with a version to publish an existing tag again.
6. Close the issues whose whole scope shipped; comment on the partial ones with what remains.

A release deploys nothing. Each install upgrades on its own
([deployment.md](deployment.md#upgrading)).

### Release notes

They are for people who use BrainBro or run a server: what they can do now, what works again,
and what to do when upgrading. Leave out issue status, checks and version numbers. Start with
one sentence that sums up the release, and drop the headings you don't need:

```markdown
## Release notes

Richer notes from Telegram.

### New

- **Feature**: what it lets you do (#123).

### Improved

### Fixed

### Upgrading

Thanks to [someone](https://github.com/someone) for the fix in #456.
```

- End a point with the issue it comes from, `(#123)`, so readers can find the details. Only
  points people notice get one; issues about CI, the CLA or how releases are made go only on
  the `Ref` line.
- Thank the outside contributors of the release by their GitHub name, with the pull request
  each one made, in a last line.

Without this section, the release lists the titles of the issues on the `Ref` line.

### When something fails

- `scripts/release.sh <pr-number>` redoes the tag and the GitHub Release by hand. It is
  safe to rerun: an existing tag or release is left as it is. `DRY_RUN=1` prints the notes
  and changes nothing, `--not-latest` keeps an older line's release from being marked as
  latest, and `REMOTE` changes the remote (default `origin`).
- To publish the images of an existing tag again, run the **Release** workflow by hand
  (**Actions → Release → Run workflow**) with the version, without the `v`.
