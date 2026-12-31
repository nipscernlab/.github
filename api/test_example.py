#!/usr/bin/env python3
"""The tests of the example program that no conformance case can hold.

A case can only call the APIs every program has. The rules on work that ends badly,
diagnostics, files and paths (sections 6 and 11.1), the exit code 3 (section 17) and a call
refused at step 18 (section 13) need an API of the program itself.

    python api/test_example.py

Needs Python 3.11 or later and nothing else.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from typing import Any
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import example  # noqa: E402
import run_cases  # noqa: E402

BUILD_PARAMS = list(example.BUILD_PARAMS["properties"])


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for name in ("data", "src", "out"):
            (self.folder / name).mkdir()
        self.enterContext(
            mock.patch.dict(os.environ, {"EXAMPLE_DATA_DIR": str(self.folder / "data")})
        )

    def call(self, method: str, params: dict[str, Any]) -> tuple[dict[str, Any], int]:
        request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        raw = json.dumps(request).encode("utf-8")
        response, _, exit_code = example.handle(raw)
        return run_cases.check_response(response, "example"), exit_code

    def source(self, name: str, text: str) -> Path:
        path = self.folder / "src" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def params(self, file: str, **more: Any) -> dict[str, Any]:
        return {
            "source_dir": str(self.folder / "src"),
            "file": file,
            "output_dir": str(self.folder / "out"),
            **more,
        }

    def build(self, file: str, **more: Any) -> tuple[dict[str, Any], int]:
        """The result of a build that ran, checked by the rules of the runner."""
        message, exit_code = self.call("items.build", self.params(file, **more))
        self.assertIn("result", message)
        run_cases.check_outcome(message["result"]["data"], BUILD_PARAMS)
        return message["result"], exit_code

    def written(self) -> list[str]:
        return sorted(path.name for path in (self.folder / "out").iterdir())


class Outcome(Case):
    def test_success_lists_the_file_and_ends_with_0(self) -> None:
        self.source("list.txt", "bolt 5\nnut 7\n")
        result, exit_code = self.build("list.txt")
        self.assertEqual(exit_code, 0)
        self.assertTrue(result["data"]["succeeded"])
        self.assertEqual(
            result["data"]["files"],
            [{"path": "list.json", "base": "output_dir", "kind": "item_list"}],
        )
        built = json.loads((self.folder / "out" / "list.json").read_text(encoding="utf-8"))
        self.assertEqual(built, {"bolt": 5, "nut": 7})

    def test_an_error_in_the_source_is_a_result_and_ends_with_3(self) -> None:
        self.source("list.txt", "bolt 5\nnut x\n")
        result, exit_code = self.build("list.txt")
        self.assertEqual(exit_code, 3)
        self.assertFalse(result["data"]["succeeded"])
        self.assertEqual(result["data"]["files"], [])
        self.assertEqual(result["warnings"], [])
        self.assertEqual(self.written(), [])

    def test_the_command_line_gives_3_and_reads_standard_input(self) -> None:
        self.source("list.txt", "nut x\n")
        done = subprocess.run(
            [sys.executable, str(HERE / "example.py"), "call", "items.build", "-"],
            input=json.dumps(self.params("list.txt")).encode("utf-8"),
            capture_output=True,
            check=False,
        )
        self.assertEqual(done.returncode, 3)
        self.assertFalse(json.loads(done.stdout)["result"]["data"]["succeeded"])

    def test_a_replayed_negative_outcome_ends_with_3_too(self) -> None:
        self.source("list.txt", "nut x\n")
        params = self.params("list.txt", _meta={"idempotency_key": str(uuid.uuid4())})
        self.assertEqual(self.call("items.build", params)[1], 3)
        message, exit_code = self.call("items.build", params)
        self.assertTrue(message["result"]["meta"]["replayed"])
        self.assertEqual(exit_code, 3)


class Diagnostics(Case):
    def first(self, data: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        one = data["diagnostics"]["runs"][0]["results"][0]
        return one, one["locations"][0]["physicalLocation"]

    def test_line_and_column(self) -> None:
        self.source("list.txt", "bolt 5\nnut x\n")
        one, place = self.first(self.build("list.txt")[0]["data"])
        self.assertEqual((one["ruleId"], one["level"]), ("ITM002", "error"))
        self.assertEqual(place["region"], {"startLine": 2, "startColumn": 5})

    def test_an_unknown_column_is_left_out(self) -> None:
        self.source("list.txt", "one two three\n")
        data = self.build("list.txt")[0]["data"]
        self.assertEqual(self.first(data)[1]["region"], {"startLine": 1})
        self.assertNotIn("columnKind", data["diagnostics"]["runs"][0])

    def test_a_problem_of_the_whole_file_has_no_region(self) -> None:
        self.source("list.txt", "\n")
        self.assertNotIn("region", self.first(self.build("list.txt")[0]["data"])[1])

    def test_a_warning_does_not_make_the_build_fail(self) -> None:
        self.source("list.txt", "bolt 0\n")
        result, exit_code = self.build("list.txt")
        self.assertEqual(self.first(result["data"])[0]["level"], "warning")
        self.assertTrue(result["data"]["succeeded"])
        self.assertEqual(exit_code, 0)

    def test_the_language_changes_the_text_and_nothing_else(self) -> None:
        self.source("list.txt", "nut x\n")
        english = self.build("list.txt")[0]["data"]
        portuguese = self.build("list.txt", language="pt-BR")[0]["data"]
        self.assertEqual(portuguese["diagnostics"]["runs"][0]["language"], "pt-BR")
        self.assertIn("tamanho", self.first(portuguese)[0]["message"]["text"])
        for data in (english, portuguese):
            del data["diagnostics"]["runs"][0]["language"]
            del self.first(data)[0]["message"]
        self.assertEqual(english, portuguese)

    def test_a_language_that_is_not_offered_is_refused(self) -> None:
        message, _ = self.call("items.build", self.params("list.txt", language="fr"))
        self.assertEqual(message["error"]["data"]["reason"], "INVALID_VALUE")

    def test_the_bound_keeps_errors_and_says_how_many_were_left_out(self) -> None:
        self.source("list.txt", "bolt 0\n" * 150 + "nut x\n")
        result, _ = self.build("list.txt")
        results = result["data"]["diagnostics"]["runs"][0]["results"]
        self.assertEqual(len(results), 100)
        self.assertEqual(results[-1]["level"], "error")
        self.assertEqual([one["reason"] for one in result["warnings"]], ["DIAGNOSTICS_OMITTED"])
        self.assertTrue(result["warnings"][0]["message"].startswith("51 "))


class Paths(Case):
    def test_a_relative_path_starts_from_the_folder_of_the_request(self) -> None:
        self.source("sub/my list.txt", "nut x\n")
        elsewhere = self.folder / "out"
        before = Path.cwd()
        os.chdir(elsewhere)
        self.addCleanup(os.chdir, before)
        result, _ = self.build("sub/my list.txt")
        run = result["data"]["diagnostics"]["runs"][0]
        place = run["results"][0]["locations"][0]["physicalLocation"]["artifactLocation"]
        self.assertEqual(place, {"uri": "sub/my%20list.txt", "uriBaseId": "source_dir"})
        self.assertNotIn(str(self.folder), json.dumps(result, ensure_ascii=False))
        self.assertNotIn(self.folder.as_posix(), json.dumps(result))
        os.chdir(before)

    def test_an_absolute_path_comes_back_absolute(self) -> None:
        path = self.source("list.txt", "nut x\n")
        run = self.build(str(path))[0]["data"]["diagnostics"]["runs"][0]
        place = run["results"][0]["locations"][0]["physicalLocation"]["artifactLocation"]
        self.assertEqual(place, {"uri": path.as_uri()})
        self.assertNotIn("originalUriBaseIds", run)

    def test_a_relative_folder_is_refused(self) -> None:
        params = {**self.params("list.txt"), "source_dir": "src"}
        message, _ = self.call("items.build", params)
        self.assertEqual(message["error"]["data"]["reason"], "INVALID_VALUE")
        self.assertEqual(message["error"]["data"]["details"][0]["field"], "/source_dir")

    def test_an_error_has_the_path_sent_and_no_other(self) -> None:
        message, exit_code = self.call("items.build", self.params("missing.txt"))
        self.assertEqual(message["error"]["data"]["reason"], "PATH_NOT_FOUND")
        self.assertEqual(message["error"]["data"]["details"][0]["received"], "missing.txt")
        self.assertNotIn(self.folder.name, json.dumps(message))
        self.assertEqual(exit_code, 11)

    def test_a_failed_write_leaves_nothing(self) -> None:
        self.source("list.txt", "nut 7\n")
        with mock.patch.object(example.os, "replace", side_effect=PermissionError):
            with mock.patch.object(example.KEYS, "write"):
                message, _ = self.call("items.build", self.params("list.txt"))
        self.assertEqual(message["error"]["data"]["reason"], "PATH_NOT_USABLE")
        self.assertEqual(self.written(), [])


class RefusedAtStep18(Case):
    def test_nothing_is_recorded_under_the_key(self) -> None:
        params = {"name": "gamma", "size": 2, "_meta": {"idempotency_key": str(uuid.uuid4())}}
        bound = example.LIMITS["max_abandoned_workers"]
        with mock.patch.object(example, "ABANDONED", [bound]):
            message, exit_code = self.call("items.create", params)
        self.assertEqual(message["error"]["data"]["reason"], "TOO_MANY_ABANDONED_WORKERS")
        self.assertEqual(exit_code, 18)
        message, exit_code = self.call("items.create", params)
        self.assertEqual(message["result"]["data"], {"name": "gamma", "size": 2})
        self.assertFalse(message["result"]["meta"]["replayed"])


class Runner(unittest.TestCase):
    """The runner refuses an outcome that breaks section 6 or 11.1."""

    def data(self) -> dict[str, Any]:
        return json.loads(json.dumps(example.examples("items.build")[1]["result"]))

    def refuse(self, data: dict[str, Any], text: str) -> None:
        with self.assertRaisesRegex(run_cases.Failure, text):
            run_cases.check_outcome(data, BUILD_PARAMS)

    def test_the_example_of_the_manifest_passes(self) -> None:
        run_cases.check_outcome(self.data(), BUILD_PARAMS)

    def test_succeeded_must_agree_with_the_levels(self) -> None:
        self.refuse({**self.data(), "succeeded": True}, "only then")

    def test_a_relative_uri_needs_a_base(self) -> None:
        data = self.data()
        place = data["diagnostics"]["runs"][0]["results"][0]["locations"][0]
        del place["physicalLocation"]["artifactLocation"]["uriBaseId"]
        self.refuse(data, "file:")

    def test_a_base_does_not_show_its_folder(self) -> None:
        data = self.data()
        bases = data["diagnostics"]["runs"][0]["originalUriBaseIds"]
        bases["source_dir"]["uri"] = "file:///home/ana/parts/"
        self.refuse(data, "no `uri`")

    def test_a_file_with_a_base_is_relative(self) -> None:
        data = self.data()
        data["files"] = [{"path": "C:/x.json", "base": "output_dir", "kind": "item_list"}]
        self.refuse(data, "relative path")

    def test_a_column_needs_its_kind(self) -> None:
        data = self.data()
        del data["diagnostics"]["runs"][0]["columnKind"]
        self.refuse(data, "columnKind")

    def test_the_schema_must_require_the_members(self) -> None:
        schema = {**example.BUILD_RESULT, "required": ["succeeded", "files"]}
        with self.assertRaisesRegex(run_cases.Failure, "`diagnostics` must be required"):
            run_cases.check_outcome_schema(schema)


if __name__ == "__main__":
    unittest.main()
