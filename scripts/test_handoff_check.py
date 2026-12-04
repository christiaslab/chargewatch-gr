"""Tests for scripts/handoff_check.py, the Close card's hand-off checker.

A filled hand-off passes; each check fails on its own case with its closed
reason code; a missing file, a directory and a link fail with file codes; the
shipped template fails only for want of a quoted result; no output echoes
hand-off content. Standard library only.
"""
from __future__ import annotations

import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from scripts import handoff_check

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "adapters" / "kit-templates" / "HANDOFF.md.template"
MARKER = "secret-free-marker-text"

FILLED = f"""# Hand-off

## Outcome

Increment finished, branch pushed, review open. {MARKER}

## Verification

```text
"result": "PASS"
```

## Open items

None.

## Next

Merge after review.
"""


def codes(text: str) -> list[str]:
    return [code for code, _ in handoff_check.check_text(text)]


class HandoffCheckTextTest(unittest.TestCase):
    def test_filled_hand_off_passes(self) -> None:
        self.assertEqual(handoff_check.check_text(FILLED), [])

    def test_code_span_counts_as_quoted_result(self) -> None:
        text = FILLED.replace('```text\n"result": "PASS"\n```', 'Ran it: `"result": "PASS"`')
        self.assertEqual(codes(text), [])

    def test_extra_headings_between_are_allowed(self) -> None:
        self.assertEqual(codes(FILLED.replace("## Next", "## Learned\n\nM3 one line.\n\n## Next")), [])

    def test_each_missing_heading_fails(self) -> None:
        for heading in handoff_check.HEADINGS:
            with self.subTest(heading=heading):
                failures = handoff_check.check_text(FILLED.replace(heading + "\n", "Plain line\n"))
                self.assertIn(("missing-heading", heading), failures)

    def test_wrong_order_fails(self) -> None:
        swapped = FILLED.replace("## Open items", "## TMP").replace("## Next", "## Open items").replace("## TMP", "## Next")
        self.assertEqual(codes(swapped), ["heading-order"])

    def test_duplicate_heading_fails(self) -> None:
        self.assertEqual(codes(FILLED + "\n## Next\n\nAgain.\n"), ["duplicate-heading"])

    def test_heading_inside_code_block_is_not_a_heading(self) -> None:
        text = FILLED.replace("## Next\n\nMerge after review.\n", "```\n## Next\n```\n")
        self.assertIn("missing-heading", codes(text))

    def test_sixty_lines_pass_and_sixty_one_fail(self) -> None:
        base = FILLED.splitlines()
        sixty = "\n".join(base + ["pad"] * (60 - len(base))) + "\n"
        self.assertEqual(codes(sixty), [])
        failures = handoff_check.check_text(sixty + "pad\n")
        self.assertEqual(failures, [("line-limit", "61 lines, limit 60")])

    def test_no_quoted_result_fails(self) -> None:
        text = FILLED.replace('```text\n"result": "PASS"\n```', '"result": "PASS"')
        self.assertEqual(codes(text), ["no-quoted-result"])

    def test_empty_code_block_and_unclosed_fence_fail(self) -> None:
        self.assertEqual(codes(FILLED.replace('"result": "PASS"\n', "\n")), ["no-quoted-result"])
        unclosed = FILLED.replace('"result": "PASS"\n```\n', '"result": "PASS"\n')
        self.assertIn("no-quoted-result", codes(unclosed))

    def test_result_quoted_outside_verification_fails(self) -> None:
        moved = FILLED.replace('```text\n"result": "PASS"\n```', "Ran it.")
        moved = moved.replace("None.", '`"result": "PASS"`\n\n```\n"result": "PASS"\n```')
        self.assertEqual(codes(moved), ["no-quoted-result"])


class HandoffCheckPathTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def run_main(self, path: Path) -> tuple[int, str]:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            status = handoff_check.main([str(path)])
        return status, buffer.getvalue()

    def test_passing_file_exits_zero(self) -> None:
        path = self.root / "HANDOFF.md"
        path.write_text(FILLED, encoding="utf-8")
        status, output = self.run_main(path)
        self.assertEqual(status, 0)
        self.assertEqual(output, "handoff-check: PASS\n")

    def test_failing_file_exits_one_without_content(self) -> None:
        path = self.root / "HANDOFF.md"
        path.write_text(FILLED.replace("## Outcome\n", "") + "x\n" * 60, encoding="utf-8")
        status, output = self.run_main(path)
        self.assertEqual(status, 1)
        self.assertIn("FAIL missing-heading: ## Outcome", output)
        self.assertIn("FAIL line-limit:", output)
        self.assertNotIn(MARKER, output)
        self.assertNotIn("PASS\"", output)

    def test_missing_file_fails(self) -> None:
        status, output = self.run_main(self.root / "absent.md")
        self.assertEqual(status, 2)
        self.assertIn("FAIL file-not-found:", output)

    def test_directory_and_link_are_not_regular_files(self) -> None:
        target = self.root / "real.md"
        target.write_text(FILLED, encoding="utf-8")
        link = self.root / "link.md"
        os.symlink(target, link)
        for path in (self.root, link):
            with self.subTest(path=path.name):
                status, output = self.run_main(path)
                self.assertEqual(status, 2)
                self.assertIn("FAIL not-a-regular-file:", output)

    def test_non_utf8_fails(self) -> None:
        path = self.root / "HANDOFF.md"
        path.write_bytes(b"\xff\xfe## Outcome\n")
        status, output = self.run_main(path)
        self.assertEqual(status, 2)
        self.assertIn("FAIL not-utf8:", output)

    def test_every_reported_code_is_closed(self) -> None:
        texts = [FILLED.replace("## Outcome", "## Outcome\n## Outcome"), "", FILLED * 3]
        for text in texts:
            for code in codes(text):
                self.assertIn(code, handoff_check.REASON_CODES)


class ShippedTemplateTest(unittest.TestCase):
    def test_unfilled_template_fails_only_for_the_quoted_result(self) -> None:
        failures = handoff_check.check_path(TEMPLATE)
        self.assertEqual([code for code, _ in failures], ["no-quoted-result"])

    def test_template_filled_with_a_quoted_result_passes(self) -> None:
        text = TEMPLATE.read_text(encoding="utf-8")
        filled = text.replace("## Open items", "```\n\"result\": \"PASS\"\n```\n\n## Open items")
        self.assertEqual(handoff_check.check_text(filled), [])


if __name__ == "__main__":
    unittest.main()
