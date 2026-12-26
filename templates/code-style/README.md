# Code style templates

Reference configuration of the formatters and linters that [GUIDELINES.md](../../GUIDELINES.md) section 6 fixes for every repository. Copy the files for the languages a repository uses to its root. A repository may tighten a setting; loosening one is an exception, recorded as section 10 of the guidelines says.

| File | Tool |
|---|---|
| `.editorconfig` | editors, and shfmt for shell scripts |
| `.clang-format` | clang-format |
| `.clang-tidy` | clang-tidy |
| `verible-format.flags` | verible-verilog-format, passed as `--flagfile=verible-format.flags` |
| `.rules.verible_lint` | verible-verilog-lint |
| `.prettierrc.json` | Prettier |
| `eslint.config.mjs` | ESLint |
| `ruff.toml` | ruff format and ruff check |
| `rustfmt.toml` | rustfmt |
| `.shellcheckrc` | ShellCheck |
| `PSScriptAnalyzerSettings.psd1` | PSScriptAnalyzer |
| `.markdownlint-cli2.jsonc` | markdownlint |

CI runs the tools through the reusable workflow [code-style.yml](../../.github/workflows/code-style.yml), which checks and never rewrites. A repository calls it from its own CI, pinned to a commit of this repository, and turns on the languages it uses:

```yaml
jobs:
  code-style:
    uses: nipscernlab/.github/.github/workflows/code-style.yml@<commit SHA>
    with:
      python: true
      shell: true
```

The inputs are `c`, `verilog`, `web`, `python`, `rust`, `shell`, `powershell` and `markdown`, all off by default. A Rust crate whose `Cargo.toml` is not at the root names it in `rust-manifest-path`. clang-tidy and clippy need the project built and are not in the workflow yet.
