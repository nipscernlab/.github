## What this changes, and why

<!-- The why matters more than the what: the diff already says what. If a measurement prompted the change, give the number. If you rejected an alternative, say which. -->

Resolves #

## How it was tested

<!-- Not "it works". Which case, run how, with what result. A test that fails without the change and passes with it is the strongest thing you can write here. -->

## Audit

<!-- Guidelines, section 11. No private data, and no agent or model name. A security defect goes to the owners in private. -->

- Size (full, short or none), and why:
- Rounds, and the commit of the last one:
- Findings, and what happened to each:
- Not checked:
- Result (clean or not clean):

## Checklist

- [ ] CI is green, and I ran locally the command `AGENTS.md` lists before pushing.
- [ ] The change comes with the tests that show it works.
- [ ] Code and documentation moved together: every document this change makes untrue (README, manual, `AGENTS.md`, guides) is updated in this pull request. If none needed to change, I say why above. `CHANGELOG.md` is not edited by hand: it is generated from the commits at release.
- [ ] Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/), with the why in the body.
- [ ] No credential, and no data from the ATLAS collaboration outside its policy, is in the diff.
- [ ] If a coding agent wrote part of this, I read and answer for all of it.
