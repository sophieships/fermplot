"""Synthetic checks for collect_results.py. Run: python3 -B test_results.py"""
import contextlib
import io
import json
import os
import re
import tempfile
import unittest
from pathlib import Path

import collect_results as cr

OTHER = "a" * 40


class CollectTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "returned"
        self.root.mkdir()

    def put(self, number, where="", **changes):
        folder = self.root / where / cr.ASSIGNMENTS[number]
        folder.mkdir(parents=True)
        (folder / "check.py").write_text("raise SystemExit('must never run')\n")
        record = {"id": number, "base": cr.PINNED, "status": "verified", "claim": "rule",
                  "entrypoint": "f", "commands": ["touch PWNED"], "tested": 3, "matched": 3,
                  "mismatched": 0, "controls": {"run": 2, "caught": 2},
                  "artifacts": ["check.py"], "assumptions": [], "limitations": [],
                  "review": "approved"} | changes
        (folder / "result.json").write_text(json.dumps(record))
        return folder

    def run_main(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cr.main([str(self.root), *args])
        return code, out.getvalue()

    def report(self):
        code, out = self.run_main("--json")
        self.assertEqual(code, 0)
        return json.loads(out)

    def errors(self, number="33"):
        return " | ".join(e for r in self.report()["records"] if r["id"] == number
                          for e in r["errors"])

    def test_outcomes(self):
        none = {"tested": 0, "matched": 0}
        cases = {
            "02": ("ACCEPTED", {}),
            "03": ("REVIEW", {"review": "pending"}),
            "04": ("REVIEW", {"review": "Rejected: could not reproduce"}),
            "05": ("OTHER-BASE", {"base": OTHER}),
            "06": ("NO-CONTROL", {"controls": {"run": 0, "caught": 0}}),
            "07": ("FAILED", {"controls": {"run": 2, "caught": 1}}),
            "08": ("DISCREPANCY", {"status": "discrepancy", "matched": 1, "mismatched": 2}),
            "09": ("BLOCKED", {"status": "blocked", "artifacts": [], **none}),
            "10": ("UNEXECUTED", none),
            "11": ("INCONCLUSIVE", {"status": "inconclusive"}),
            "12": ("INVALID", {"matched": 2}),
        }
        for number, (_, changes) in cases.items():
            self.put(number, "spikes/cloud-verification", **changes)
        report = self.report()
        self.assertEqual(report["outcomes"], {n: want for n, (want, _) in cases.items()})
        self.assertEqual(len(report["missing"]), 64 - len(cases))
        self.assertEqual(report["unexecuted"], ["09", "10"])
        self.assertEqual(report["failed"], ["07", "08"])
        self.assertEqual(report["review_pending"], ["03"])
        self.assertEqual(report["review_to_read"], ["04"])
        self.assertEqual(report["bases"][OTHER], ["05"])

    def test_contract_errors(self):
        cases = [
            ({"id": "34"}, "folder is '33'"), ({"id": 33}, "folder is '33'"),
            ({"base": "2837f1d"}, "full Git SHA"), ({"base": "<full Git SHA>"}, "full Git SHA"),
            ({"status": "passed"}, "status is not allowed"), ({"status": []}, "not allowed"),
            ({"tested": True}, "whole number"), ({"tested": -1}, "whole number"),
            ({"matched": 2, "mismatched": 1}, "verified with 1 mismatched"),
            ({"controls": {"run": 1, "caught": 2}}, "more than run"),
            ({"controls": []}, "controls needs"), ({"commands": []}, "lists no command"),
            ({"claim": "<precise rule>"}, "placeholder"), ({"artifacts": []}, "no artifact"),
            ({"review": None}, "review must be"),
        ]
        for index, (changes, message) in enumerate(cases):
            with self.subTest(changes=changes):
                folder = self.put("33", **changes)
                self.assertIn(message, self.errors())
                folder.rename(self.root.parent / f"done{index}")

    def test_artifact_paths(self):
        outside = self.root.parent / "secret.txt"
        outside.write_text("x")
        bad = ["../secret.txt", str(outside), "~/x", "a\\b", "link.txt", "linkdir/secret.txt",
               "absent.py", "spikes/cloud-verification/34-box-correction/x", "bad\0name"]
        good = ["check.py", "./check.py", "spikes/cloud-verification/33-point-correction/check.py"]
        folder = self.put("33", artifacts=bad + good)
        (folder / "link.txt").symlink_to(outside)
        (folder / "linkdir").symlink_to(self.root.parent)
        found = self.report()["records"][0]["errors"]
        self.assertEqual(len(found), len(bad), found)

    def test_unreadable_files(self):
        text = {"33": "{", "34": '{"id":"34","id":"34"}', "35": '{"tested":NaN}', "36": "[]",
                "37": "[" * 200000, "38": " " * (cr.MAX_BYTES + 1), "39": "9" * 5000}
        for number, body in text.items():
            (self.put(number) / "result.json").write_text(body)
        linked = self.put("40") / "result.json"
        linked.rename(self.root.parent / "real.json")
        linked.symlink_to(self.root.parent / "real.json")
        pipe = self.put("41") / "result.json"
        pipe.unlink()
        os.mkfifo(pipe)
        outcomes = self.report()["outcomes"]
        self.assertEqual(outcomes, dict.fromkeys([*text, "40", "41"], "INVALID"))
        self.assertIn("symlink", self.errors("40"))

    def test_duplicates_and_bases(self):
        for where in ("a", "b"):
            self.put("33", where)
            self.put("34", where, base=cr.PINNED if where == "a" else OTHER)
        report = self.report()
        self.assertEqual(report["duplicates"], {"33": "identical", "34": "conflicting"})
        self.assertEqual(report["outcomes"], {"33": "ACCEPTED", "34": "CONFLICT"})
        self.assertEqual(report["base_conflicts"], ["34"])
        self.assertIn("Bases: CONFLICTING", self.run_main()[1])

    def test_scan_boundaries(self):
        self.put("57")
        self.put("33", "57-schema/fixtures")
        self.put("35", "36-independent-support/fixtures")
        real = self.put("34")
        real.rename(self.root.parent / "34-real")
        real.symlink_to(self.root.parent / "34-real")
        (self.root / "loose").mkdir()
        (self.root / "loose/result.json").write_text("{}")
        (self.root / "38-repair-cost.zip").write_bytes(b"")
        report = self.report()
        self.assertEqual(list(report["outcomes"]), ["57"])
        self.assertEqual(report["folder_without_result"], ["36"])
        notes = "\n".join(report["scan_notes"])
        for text in ("inside assignment 36", "symlink not followed", "loose/result.json", "zip"):
            self.assertIn(text, notes)

    def test_folder_names(self):
        for name in ("33", "33-point-correction", "33-point-correction 2", "33-point-correction (1)"):
            self.assertEqual(cr.folder_id(name), "33", name)
        for name in ("33-other", "65-x", "00", "12-24-2026", "33-point-correction-old"):
            self.assertIsNone(cr.folder_id(name), name)

    def test_read_only_and_safe_text(self):
        self.put("33", review="\x1b[31mred\u202e", commands=["check /home/<user>/file"])

        def snapshot():
            return {str(p): (p.lstat().st_mtime_ns, p.lstat().st_size)
                    for p in self.root.parent.rglob("*")}

        before = snapshot()
        code, out = self.run_main()
        self.assertEqual((code, snapshot()), (0, before))
        self.assertNotRegex(out, "[\x1b\u202e]")
        self.assertIn("machine path", out)

    def test_bad_root(self):
        link = self.root.parent / "link"
        link.symlink_to(self.root)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cr.main([str(link)]), 2)
            self.assertEqual(cr.main([str(self.root / "absent")]), 2)
        self.assertEqual(len(self.report()["missing"]), 64)

    def test_matches_cloud_md(self):
        brief = Path(__file__).with_name("CLOUD.md")
        text = brief.read_text(encoding="utf-8")
        files = re.findall(r"\]\((checks-[0-9-]+\.md)\)", text)
        cases = "\n".join(brief.with_name(file).read_text(encoding="utf-8") for file in files)
        self.assertEqual(re.findall(r"^### (\d\d-[a-z0-9-]+) ", cases, re.M),
                         list(cr.ASSIGNMENTS.values()))
        self.assertIn(f"Use revision `{cr.PINNED}`", text)
        shape = json.loads(re.search(r"```json\n(.*?)\n```", text, re.S).group(1))
        self.assertEqual(set(shape), cr.FIELDS)


if __name__ == "__main__":
    unittest.main()
