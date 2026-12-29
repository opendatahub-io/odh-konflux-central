"""Tests for pipeline/select_images.py - the image input mapping used by
Build Integration Test Images to decide which Dockerfile.* to rebuild.

Run with: python3 -m unittest pipeline.tests.test_select_images -v
"""

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))

import select_images  # noqa: E402


CANDIDATES = "\n".join(
    [
        "integration-tests/rhoai-e2e/Dockerfile.rhoai-e2e",
        "integration-tests/feast/Dockerfile.go-its",
        "integration-tests/models-as-a-service/Dockerfile.maas",
    ]
)


class AffectedDockerfilesTest(unittest.TestCase):
    def test_lockfile_only_change_selects_rhoai_e2e(self):
        affected = select_images.affected_dockerfiles(
            ["integration-tests/rhoai-e2e/requirements.image.txt"],
            CANDIDATES.splitlines(),
        )
        self.assertEqual(affected, ["integration-tests/rhoai-e2e/Dockerfile.rhoai-e2e"])

    def test_explicit_extra_inputs_declared(self):
        self.assertEqual(
            select_images.EXTRA_INPUTS.get("integration-tests/rhoai-e2e/requirements.image.txt"),
            ["integration-tests/rhoai-e2e/Dockerfile.rhoai-e2e"],
        )

    def test_tekton_change_selects_nothing(self):
        affected = select_images.affected_dockerfiles(
            ["integration-tests/rhoai-e2e/tekton/tasks/task-bvt-health-checks.yaml"],
            CANDIDATES.splitlines(),
        )
        self.assertEqual(affected, [])

    def test_readme_change_selects_nothing(self):
        affected = select_images.affected_dockerfiles(
            ["integration-tests/rhoai-e2e/README.md"],
            CANDIDATES.splitlines(),
        )
        self.assertEqual(affected, [])

    def test_workflow_only_change_selects_nothing(self):
        affected = select_images.affected_dockerfiles(
            [".github/workflows/build-integration-images.yml"],
            CANDIDATES.splitlines(),
        )
        self.assertEqual(affected, [])

    def test_dockerfile_change_selects_itself(self):
        affected = select_images.affected_dockerfiles(
            ["integration-tests/rhoai-e2e/Dockerfile.rhoai-e2e"],
            CANDIDATES.splitlines(),
        )
        self.assertEqual(affected, ["integration-tests/rhoai-e2e/Dockerfile.rhoai-e2e"])

    def test_maas_dockerfile_change_selects_only_maas(self):
        affected = select_images.affected_dockerfiles(
            ["integration-tests/models-as-a-service/Dockerfile.maas"],
            CANDIDATES.splitlines(),
        )
        self.assertEqual(affected, ["integration-tests/models-as-a-service/Dockerfile.maas"])

    def test_maas_context_change_selects_nothing(self):
        # Dockerfile.maas declares no extra inputs; a scripts-only change selects nothing.
        affected = select_images.affected_dockerfiles(
            ["integration-tests/models-as-a-service/scripts/setup.sh"],
            CANDIDATES.splitlines(),
        )
        self.assertEqual(affected, [])

    def test_other_image_lockfile_does_not_match(self):
        affected = select_images.affected_dockerfiles(
            ["integration-tests/feast/requirements.txt"],
            CANDIDATES.splitlines(),
        )
        self.assertEqual(affected, [])


class GitDiffFailureTest(unittest.TestCase):
    def test_git_diff_failure_raises_nonzero(self):
        with self.assertRaises(subprocess.CalledProcessError):
            select_images.git_changed_files("deadbeefdeadbeefdeadbeefdeadbeefdeadbeef", "HEAD")


class ExtraInputsGuardTest(unittest.TestCase):
    def _local_copy_sources(self, dockerfile):
        """Local COPY/ADD sources (repo files), excluding --from stages, URLs, absolute paths."""
        import os
        import re

        sources = []
        path = ROOT / dockerfile
        if not path.exists():
            return sources
        for line in path.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^\s*(?:COPY|ADD)\s+(.*)$", line)
            if not m:
                continue
            args = [a for a in m.group(1).split() if not a.startswith("--")]
            if len(args) < 2:
                continue
            for src in args[:-1]:
                if src.startswith(("http://", "https://", "/")):
                    continue
                sources.append(os.path.normpath(os.path.join(os.path.dirname(dockerfile), src)))
        return sources

    def test_every_local_copy_source_is_declared(self):
        dockerfiles = sorted(
            str(p.relative_to(ROOT))
            for p in (ROOT / "integration-tests").rglob("Dockerfile.*")
        )
        undeclared = []
        for df in dockerfiles:
            for src in self._local_copy_sources(df):
                if select_images.EXTRA_INPUTS.get(src) != [df]:
                    undeclared.append(f"{df} copies {src} but EXTRA_INPUTS does not declare it")
        self.assertEqual(undeclared, [], "Declare local COPY/ADD sources in EXTRA_INPUTS or remove them")


if __name__ == "__main__":
    unittest.main()
