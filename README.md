# nipscernlab/.github

This repository holds the rules, defaults and shared automation of the [nipscernlab](https://github.com/nipscernlab) organization, the GitHub home of the NIPS-CERN laboratory. The page GitHub shows for the organization is [profile/README.md](profile/README.md).

## What is here

The table lists each part and who reads it.

| Path | What it is |
|---|---|
| [GUIDELINES.md](GUIDELINES.md) | The rules every repository of the organization follows |
| [STYLE.md](STYLE.md) | How the laboratory writes documentation, comments, commits and issues |
| [API.md](API.md) and [api](api) | The laboratory standard for an API (application programming interface), an example program and its conformance cases |
| [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md), [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) | Defaults that GitHub shows in every repository without its own version |
| [.github/ISSUE_TEMPLATE](.github/ISSUE_TEMPLATE) and [.github/pull_request_template.md](.github/pull_request_template.md) | The default issue form and pull request template |
| [templates](templates) | Files that each repository copies: the `AGENTS.md` template and the formatter and linter configuration |
| [.github/workflows](.github/workflows) | The CI (continuous integration) of this repository, the reusable workflows that check code style ([code-style.yml](.github/workflows/code-style.yml)) and commit messages ([commit-messages.yml](.github/workflows/commit-messages.yml)), and the weekly audit |

## How to use it from another repository

Copy [templates/AGENTS.template.md](templates/AGENTS.template.md) to the root as `AGENTS.md` and fill in its placeholders. Copy the configuration of the languages the repository uses, and call the code style workflow from its CI, as [templates/code-style/README.md](templates/code-style/README.md) explains.

The `LICENSE`, `CODEOWNERS` and agent files of this repository apply to this repository only. Section 3 of the [guidelines](GUIDELINES.md) lists the files each repository needs of its own.

## How to change it

A change arrives by pull request and is approved by an organization owner other than its author. [AGENTS.md](AGENTS.md) lists the checks to run first, and [CONTRIBUTING.md](CONTRIBUTING.md) describes the path of a pull request. To suggest something without writing it, open an [issue](https://github.com/nipscernlab/.github/issues).

## Licence

The contents are under the NIPS-CERN licence, in [LICENSE](LICENSE).
