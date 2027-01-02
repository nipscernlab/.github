"""Run the Verilog steps of code-style.yml on small repositories.

This repository has no Verilog, so its own CI never ran that job, and the job
failed in every repository with more than one Verilog file (issue 40). The
commands come from the workflow file, so what is tested is what the other
repositories run.

Usage: check_verilog_style.py [--installed]

--installed uses the Verible on the PATH instead of running the install step,
which works on Linux only.
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "templates" / "code-style"
FORMATTED = """\
module {name} (
    input  wire a,
    output wire b
);
    assign b = a;
endmodule
"""
UNFORMATTED = FORMATTED.replace("    assign", "  assign")


def run_step(step, cwd, env):
    """Run one step of the workflow as GitHub does, and return its result."""
    env = env | {key: str(value) for key, value in step.get("env", {}).items()}
    return subprocess.run(
        ["bash", "-e", "-c", step["run"]],
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf-8",
    )


def install(step, folder, env):
    """Run the install step and return the environment the next steps get."""
    path_file = folder / "github_path"
    path_file.touch()
    result = run_step(
        step, folder, env | {"RUNNER_TEMP": str(folder), "GITHUB_PATH": str(path_file)}
    )
    if result.returncode != 0:
        sys.exit(f"the install step failed:\n{result.stdout}")
    added = path_file.read_text(encoding="utf-8").split()
    return env | {"PATH": os.pathsep.join([*added, env["PATH"]])}


def make_repository(folder, files):
    """Create a repository with these Verilog files and the template configuration."""
    folder.mkdir()
    for name in ("verible-format.flags", ".rules.verible_lint"):
        (folder / name).write_bytes((CONFIG / name).read_bytes())
    for name, text in files.items():
        (folder / name).write_bytes(text.format(name=Path(name).stem).encode())
    subprocess.run(["git", "init", "--quiet"], cwd=folder, check=True)
    subprocess.run(["git", "-c", "core.autocrlf=false", "add", "."], cwd=folder, check=True)


def main():
    """Check each case and return the exit code."""
    workflow = yaml.safe_load((ROOT / ".github/workflows/code-style.yml").read_text("utf-8"))
    steps = {step.get("name"): step for step in workflow["jobs"]["verilog"]["steps"]}
    format_step = steps["verible-verilog-format"]
    lint_step = steps["verible-verilog-lint"]

    # Each case: its name, the files, the step, whether it passes, and what it prints.
    good = {"first.v": FORMATTED, "second.sv": FORMATTED}
    bad = {"first.v": FORMATTED, "second.sv": UNFORMATTED}
    cases = [
        ("format, no file", {}, format_step, True, ""),
        ("format, one file", {"first.v": FORMATTED}, format_step, True, ""),
        ("format, two files", good, format_step, True, ""),
        ("format, one of two unformatted", bad, format_step, False, "second.sv: Needs formatting"),
        ("lint, two files", good, lint_step, True, ""),
    ]

    failed = 0
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        env = dict(os.environ)
        if "--installed" not in sys.argv[1:]:
            env = install(steps["Install Verible"], folder, env)
        for number, (name, files, step, passes, prints) in enumerate(cases):
            repository = folder / f"case{number}"
            make_repository(repository, files)
            result = run_step(step, repository, env)
            unchanged = subprocess.run(["git", "diff", "--quiet"], cwd=repository).returncode == 0
            ok = (result.returncode == 0) == passes and prints in result.stdout and unchanged
            print(f"{'ok' if ok else 'FAILED'}: {name}")
            if not ok:
                print(f"  exit code {result.returncode}, files unchanged: {unchanged}")
                print(f"  {result.stdout.strip()}")
                failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
