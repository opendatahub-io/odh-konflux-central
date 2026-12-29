#!/usr/bin/env python3
"""Select integration-test images affected by a change set.

A Dockerfile is affected when it changed directly or when one of its
declared extra build inputs changed (files the image build consumes that
are not the Dockerfile itself). Extra inputs are declared explicitly per
image below - this is not a general Dockerfile parser.

Usage:
  python3 pipeline/select_images.py --diff-base <sha> --diff-sha <sha>

Prints affected Dockerfile paths, one per line. Exits non-zero when the
underlying git commands fail (a failed diff must not be read as
"nothing changed").
"""

import argparse
import subprocess
import sys

PATHSPEC = ("integration-tests", ".github/workflows/build-integration-images.yml")

# Build inputs consumed by an image besides its Dockerfile, declared
# explicitly: {changed input path: [affected Dockerfile paths]}.
EXTRA_INPUTS = {
    "integration-tests/rhoai-e2e/requirements.image.txt": [
        "integration-tests/rhoai-e2e/Dockerfile.rhoai-e2e",
    ],
}


def affected_dockerfiles(changed, candidates):
    affected = []
    for df in candidates:
        for f in changed:
            if f == df or df in EXTRA_INPUTS.get(f, []):
                affected.append(df)
                break
    return affected


def git_changed_files(base, sha, pathspec=PATHSPEC):
    out = subprocess.run(
        ["git", "diff", "--name-only", base, sha, "--", *pathspec],
        capture_output=True,
        text=True,
        check=True,
    )
    return [line for line in out.stdout.splitlines() if line.strip()]


def git_candidates():
    out = subprocess.run(
        ["git", "ls-files", "integration-tests/**/Dockerfile.*"],
        capture_output=True,
        text=True,
        check=True,
    )
    return [line for line in out.stdout.splitlines() if line.strip()]


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--diff-base", required=True)
    parser.add_argument("--diff-sha", required=True)
    parser.add_argument("--candidates", help="newline-separated candidate Dockerfiles (testing)")
    args = parser.parse_args(argv)

    try:
        changed = git_changed_files(args.diff_base, args.diff_sha)
    except subprocess.CalledProcessError as exc:
        print(f"error: git diff failed for {args.diff_base}..{args.diff_sha}: {exc.stderr.strip()}", file=sys.stderr)
        return 2

    if args.candidates is not None:
        candidates = [line for line in args.candidates.splitlines() if line.strip()]
    else:
        try:
            candidates = git_candidates()
        except subprocess.CalledProcessError as exc:
            print(f"error: git ls-files failed: {exc.stderr.strip()}", file=sys.stderr)
            return 2

    for df in affected_dockerfiles(changed, candidates):
        print(df)
    return 0


if __name__ == "__main__":
    sys.exit(main())
