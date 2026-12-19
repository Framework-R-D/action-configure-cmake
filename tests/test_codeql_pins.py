"""Verify that coupled CodeQL actions stay on one immutable release."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

import yaml
from yaml.constructor import ConstructorError
from yaml.nodes import MappingNode


class UniqueKeyLoader(yaml.SafeLoader):
    """Reject duplicate explicit keys while retaining YAML merge semantics."""

    def __init__(self, stream: str) -> None:
        """Track mapping nodes for just this YAML document."""
        super().__init__(stream)
        self.validated_mappings: set[MappingNode] = set()
        self.active_mappings: set[MappingNode] = set()

    def flatten_mapping(self, node: MappingNode) -> None:
        """Validate explicit keys before PyYAML combines inherited mappings."""
        if node in self.validated_mappings:
            return
        if node in self.active_mappings:
            raise ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                "recursive merge source",
                node.start_mark,
            )
        self.active_mappings.add(node)
        try:
            keys: set[object] = set()
            for key_node, _ in node.value:
                if key_node.tag == "tag:yaml.org,2002:merge":
                    key = (key_node.tag, key_node.value)
                elif key_node.tag == "tag:yaml.org,2002:value":
                    key = key_node.value
                else:
                    key = self.construct_object(key_node)
                if key in keys:
                    raise ConstructorError(
                        "while constructing a mapping",
                        node.start_mark,
                        f"duplicate key {key_node.value!r}",
                        key_node.start_mark,
                    )
                keys.add(key)
            # The base implementation calls this override for every merge source.
            super().flatten_mapping(node)
            self.validated_mappings.add(node)
        finally:
            self.active_mappings.remove(node)


def codeql_references(content: str) -> list[str]:
    """Collect CodeQL action references from parsed workflow step mappings."""
    workflow = yaml.load(content, Loader=UniqueKeyLoader)
    jobs = workflow.get("jobs", {}) if isinstance(workflow, dict) else {}
    return [
        step["uses"]
        for job in jobs.values()
        if isinstance(job, dict)
        for step in job.get("steps", [])
        if isinstance(step, dict)
        and isinstance(step.get("uses"), str)
        and step["uses"].startswith("github/codeql-action/")
    ]


def has_one_immutable_release(references: list[str]) -> bool:
    """Require init, analyze, and every CodeQL reference to share one full SHA."""
    parsed = [
        reference.removeprefix("github/codeql-action/").partition("@") for reference in references
    ]
    return (
        {name for name, separator, _ in parsed if separator} >= {"init", "analyze"}
        and all(separator and re.fullmatch(r"[0-9a-f]{40}", sha) for _, separator, sha in parsed)
        and len({sha for _, _, sha in parsed}) == 1
    )


class CodeQLPinTests(unittest.TestCase):
    """Reject independent component updates and mutable CodeQL references."""

    def test_one_immutable_release(self) -> None:
        """Require init, analyze, and any other CodeQL actions to share a commit."""
        directory = Path(__file__).resolve().parents[1] / ".github/workflows"
        files = [*directory.glob("*.yaml"), *directory.glob("*.yml")]
        references = [
            reference for path in files for reference in codeql_references(path.read_text())
        ]
        self.assertTrue(has_one_immutable_release(references))

    def test_flow_mappings_are_checked_and_run_text_is_ignored(self) -> None:
        """Parse real step values regardless of YAML layout."""
        sha = "a" * 40
        content = f"""jobs:
  scan:
    steps:
      - {{uses: github/codeql-action/init@{sha}}}
      - "uses": github/codeql-action/analyze@{sha}
      - {{uses: github/codeql-action/upload-sarif@v4}}
      - run: |
          uses: github/codeql-action/ignored@v4
"""
        references = codeql_references(content)
        self.assertEqual(len(references), 3)
        self.assertFalse(has_one_immutable_release(references))

    def test_duplicate_mapping_keys_are_rejected(self) -> None:
        """Duplicate YAML keys cannot hide a mutable action reference."""
        with self.assertRaises(ConstructorError):
            codeql_references(
                "jobs:\n  scan:\n    steps:\n"
                "      - uses: github/codeql-action/init@v4\n"
                "        uses: github/codeql-action/init@" + "a" * 40 + "\n"
            )

    def test_duplicate_explicit_keys_in_merge_sources_are_rejected(self) -> None:
        """Validate inline merge sources and sources in merge sequences."""
        for source in (
            "{timeout-minutes: 1, timeout-minutes: 2}",
            "[{timeout-minutes: 1, timeout-minutes: 2}]",
        ):
            with self.subTest(source=source), self.assertRaises(ConstructorError):
                codeql_references(f"jobs: {{scan: {{steps: [{{<<: {source}}}]}}}}")

    def test_recursive_merge_sources_are_rejected(self) -> None:
        """Report an invalid merge cycle without unbounded recursion."""
        with self.assertRaisesRegex(ConstructorError, "recursive merge source"):
            codeql_references("jobs: {scan: &scan {<<: *scan}}")

    def test_overrides_and_reused_merge_sources_are_allowed(self) -> None:
        """Check each source once without treating inherited keys as explicit duplicates."""
        document = """defaults: &defaults {timeout-minutes: 1}
job_defaults: &job_defaults {<<: *defaults, timeout-minutes: 2}
jobs:
  scan: {<<: *job_defaults, timeout-minutes: 3, steps: []}
  check: {<<: *job_defaults, steps: []}
"""
        jobs = yaml.load(document, Loader=UniqueKeyLoader)["jobs"]
        self.assertEqual(jobs["scan"]["timeout-minutes"], 3)
        self.assertEqual(jobs["check"]["timeout-minutes"], 2)
