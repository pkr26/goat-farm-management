#!/usr/bin/env python3
"""Render the deployment guide's production env file for the config-guard checks.

docs/deployment.md tells operators to copy its ```dotenv block into the
production --env-file, then run the config-guard preflight on that file before
anything else starts. CI's docker job renders the block, runs the freshly built
backend image's guard on it (the exact command the production Compose service
runs) and resolves docker-compose.production.yml with it, and
backend/tests/test_deployment_artifacts.py runs the guard on it from source.
The guide's own template therefore cannot again be refused by the preflight it
documents (ops-02).

Each ``<placeholder>`` in a setting becomes a fixed dummy value of the right
shape: the registry owner, a 64-hex sha256 digest per image, and secret-shaped
strings. Any other placeholder is an error, so a guide change that adds one must
also give it a dummy value here. Comment lines are copied unchanged.
``--secure-dir`` moves the guide's ``/secure/...`` host paths under a scratch
directory so that Compose sees real paths. This script uses only the standard
library: CI runs it with the runner's own python3.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import re
import sys
from pathlib import Path

DOTENV_FENCE = re.compile(r"^```dotenv\n(.*?)^```$", re.MULTILINE | re.DOTALL)
PLACEHOLDER = re.compile(r"<([^<>\s]+)>")
SECURE_PREFIX = "/secure/"


def dotenv_block(document: str) -> str:
    """The guide's one ```dotenv fence: the production env-file template."""
    blocks = DOTENV_FENCE.findall(document)
    if len(blocks) != 1:
        raise ValueError(
            f"the deployment guide must have exactly one ```dotenv block, found {len(blocks)}"
        )
    block: str = blocks[0]
    return block


def dummy_value(placeholder: str) -> str:
    """A fixed stand-in for ``<placeholder>``, shaped like the real value."""
    seed = hashlib.sha256(placeholder.encode()).digest()
    if placeholder == "owner":
        return "example"
    if placeholder.endswith("-manifest-digest"):
        # The guide writes sha256:<...>; Compose needs a well-formed digest.
        return seed.hex()
    if placeholder.endswith("-base64url-secret"):
        return base64.urlsafe_b64encode(seed).decode().rstrip("=")
    if placeholder.endswith("-secret"):
        return f"rendered-{seed.hex()}"
    raise ValueError(
        f"unknown placeholder <{placeholder}> in the deployment guide's dotenv block; "
        f"give it a dummy value in {Path(__file__).name}"
    )


def render(document: str, secure_dir: Path | None = None) -> str:
    """Return the guide's dotenv block with every placeholder filled in."""
    lines: list[str] = []
    for line in dotenv_block(document).splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            lines.append(line)
            continue
        filled = PLACEHOLDER.sub(lambda match: dummy_value(match.group(1)), line)
        name, separator, value = filled.partition("=")
        if secure_dir is not None and separator and value.startswith(SECURE_PREFIX):
            filled = f"{name}={secure_dir / value.removeprefix(SECURE_PREFIX)}"
        lines.append(filled)
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Render docs/deployment.md's production env file with dummy values."
    )
    parser.add_argument("document", type=Path, help="path to docs/deployment.md")
    parser.add_argument("--output", type=Path, help="write the env file here (default: stdout)")
    parser.add_argument(
        "--secure-dir",
        type=Path,
        help="host directory that replaces the guide's /secure/ prefix",
    )
    args = parser.parse_args(argv)
    document: Path = args.document
    secure_dir: Path | None = args.secure_dir
    output: Path | None = args.output
    try:
        rendered = render(
            document.read_text(encoding="utf-8"),
            secure_dir.resolve() if secure_dir is not None else None,
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if output is None:
        sys.stdout.write(rendered)
    else:
        output.write_text(rendered, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
