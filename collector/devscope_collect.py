#!/usr/bin/env python3
"""
ZenduIT DevScope collector.

Runs on a developer's own machine, reads local Claude session logs (JSONL) and
local Git metadata, and uploads them to the internal backend. It holds no
Anthropic API key: scoring happens server-side only.

    python devscope_collect.py --project Zenduone --repo ../zenduone --role feature

Nothing is sent until the payload has been shown and confirmed, unless --yes
is passed. Use --dry-run to write the payload to a file and send nothing.

Standard library only — no pip install on a developer machine.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Final

VERSION: Final = "0.1.0"
ROLES: Final = ("feature", "bugfix", "mixed")


# ------------------------------------------------------------------- arguments


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="devscope-collect",
        description=f"ZenduIT DevScope collector v{VERSION}",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    required = parser.add_argument_group("required")
    required.add_argument("--project", help="Project this work belongs to (e.g. Zenduone)")
    required.add_argument("--repo", help="Path to the git repo the work happened in")

    identity = parser.add_argument_group(
        "identity", "defaults to git config user.name / user.email"
    )
    identity.add_argument("--name", help="Your name")
    identity.add_argument(
        "--email", help="Your work email — the stable identity in the audit"
    )
    identity.add_argument(
        "--role", choices=ROLES, default="mixed", help="Work type (default: mixed)"
    )

    source = parser.add_argument_group("source and destination")
    source.add_argument("--logs", help="Claude session log directory (default: auto-detect)")
    source.add_argument("--session", help="Score one specific .jsonl session file")
    source.add_argument(
        "--since", type=int, default=14, help="Only sessions from the last N days (default: 14)"
    )
    source.add_argument(
        "--max-sessions",
        type=int,
        default=5,
        help="Cap how many sessions are bundled (default: 5)",
    )
    source.add_argument(
        "--server",
        help="Backend base URL (default: $DEVSCOPE_SERVER or http://localhost:4000)",
    )
    source.add_argument("--token", help="Collector token (default: $DEVSCOPE_TOKEN)")

    behaviour = parser.add_argument_group("behaviour")
    behaviour.add_argument(
        "--dry-run",
        action="store_true",
        help="Build the payload, write it to disk, send nothing",
    )
    behaviour.add_argument(
        "--out", help="Where --dry-run writes (default: ./devscope-payload.json)"
    )
    behaviour.add_argument(
        "-y", "--yes", action="store_true", help="Skip the confirmation prompt"
    )
    behaviour.add_argument(
        "--no-poll", action="store_true", help="Upload and exit without waiting for the score"
    )

    return parser.parse_args(argv)


class CollectorError(Exception):
    """A problem the developer running this can fix, reported without a traceback."""


# --------------------------------------------------------------- session logs


def candidate_log_dirs() -> list[Path]:
    """Claude writes JSONL session logs per project directory."""
    home = Path.home()
    candidates = [
        os.environ.get("CLAUDE_SESSION_DIR"),
        home / ".claude" / "projects",
        home / "Library" / "Application Support" / "Claude" / "projects",
        home / "AppData" / "Roaming" / "Claude" / "projects",
        home / ".config" / "claude" / "projects",
    ]
    return [Path(c) for c in candidates if c]


def find_log_dir(explicit: str | None) -> Path:
    if explicit:
        path = Path(explicit)
        if not path.exists():
            raise CollectorError(f"--logs directory does not exist: {explicit}")
        return path
    for directory in candidate_log_dirs():
        if directory.exists():
            return directory
    listed = "\n  ".join(str(d) for d in candidate_log_dirs())
    raise CollectorError(
        "No Claude session log directory found. Pass --logs <dir> explicitly.\n"
        f"Looked in:\n  {listed}"
    )


def collect_session_files(
    *, log_dir: Path, session: Path | None, since_days: int, max_sessions: int, repo: Path
) -> list[Path]:
    if session:
        return [session]

    cutoff = time.time() - since_days * 86_400
    # Claude encodes the project path in the directory name; match on the repo's
    # basename so an unrelated project's sessions are never picked up.
    repo_tag = repo.resolve().name.lower()

    found = [
        (f, f.stat().st_mtime)
        for f in log_dir.rglob("*.jsonl")
        if f.is_file() and f.stat().st_mtime >= cutoff and repo_tag in str(f).lower()
    ]
    found.sort(key=lambda pair: pair[1], reverse=True)
    files = [f for f, _ in found[:max_sessions]]

    if not files:
        raise CollectorError(
            f'No session logs for "{repo_tag}" in the last {since_days} days under {log_dir}.\n'
            "Widen with --since, or pass --session <file> to pick one explicitly."
        )
    return files


def truncate(value: Any, limit: int) -> str:
    text = value if isinstance(value, str) else str(value)
    if len(text) <= limit:
        return text
    omitted = len(text) - limit
    return f"{text[:limit]}\n[... {omitted} characters omitted by the collector ...]"


def render_content(content: Any) -> str:
    if isinstance(content, str):
        return truncate(content, 8000)
    if not isinstance(content, list):
        return truncate(json.dumps(content, ensure_ascii=False), 2000)

    parts: list[str] = []
    for block in content:
        if isinstance(block, str):
            parts.append(truncate(block, 8000))
            continue
        if not isinstance(block, dict):
            continue

        kind = block.get("type")
        if kind == "text":
            parts.append(truncate(block.get("text") or "", 8000))
        elif kind == "thinking":
            # Reasoning traces are not part of what the developer decided.
            continue
        elif kind == "tool_use":
            payload = json.dumps(block.get("input") or {}, ensure_ascii=False)
            parts.append(f"[tool: {block.get('name')}] {truncate(payload, 600)}")
        elif kind == "tool_result":
            raw = block.get("content")
            body = raw if isinstance(raw, str) else json.dumps(raw or "", ensure_ascii=False)
            flag = " ERROR" if block.get("is_error") else ""
            parts.append(f"[tool result{flag}] {truncate(body, 600)}")

    return "\n".join(p for p in parts if p)


class RenderedTranscript:
    __slots__ = ("text", "turns", "started_at", "ended_at")

    def __init__(self, text: str, turns: int, started_at: str | None, ended_at: str | None):
        self.text = text
        self.turns = turns
        self.started_at = started_at
        self.ended_at = ended_at


def render_transcript(file: Path) -> RenderedTranscript:
    """Render a JSONL session into readable transcript text.

    Tool payloads are summarised rather than dropped: the scoring stages need to
    see that a tool ran and what it touched, but not a megabyte of file contents.
    """
    parts: list[str] = []
    turns = 0
    first_ts: str | None = None
    last_ts: str | None = None

    with file.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if not isinstance(record, dict):
                continue

            timestamp = record.get("timestamp") or record.get("created_at")
            if timestamp:
                first_ts = first_ts or timestamp
                last_ts = timestamp

            message = record.get("message") if isinstance(record.get("message"), dict) else {}
            role = record.get("role") or record.get("type") or message.get("role")
            content = message.get("content", record.get("content"))
            if not role or content is None:
                continue

            rendered = render_content(content)
            if not rendered.strip():
                continue

            turns += 1
            parts.append(f"### {str(role).upper()}\n{rendered}")

    if not parts:
        raise CollectorError(f"No readable turns in {file}")

    return RenderedTranscript("\n\n".join(parts), turns, first_ts, last_ts)


# ---------------------------------------------------------------- git metadata


def git(repo: Path, args: list[str], fallback: str | None = "") -> str | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=True,
        )
    except (subprocess.CalledProcessError, OSError):
        return fallback
    return out.stdout.strip()


NUMSTAT: Final = re.compile(r"^(\d+|-)\t(\d+|-)\t(.+)$")


def git_metadata(*, repo: Path, email: str, since_days: int) -> dict[str, Any]:
    if not (repo / ".git").exists():
        raise CollectorError(f"{repo} is not a git repository (no .git directory).")

    since = f"{since_days} days ago"
    log = (
        git(
            repo,
            [
                "log",
                "--author",
                email,
                "--since",
                since,
                "--pretty=%h|%ad|%s",
                "--date=short",
            ],
        )
        or ""
    )

    commits = []
    for line in log.splitlines():
        if not line:
            continue
        pieces = line.split("|")
        commits.append(
            {
                "hash": pieces[0],
                "date": pieces[1] if len(pieces) > 1 else "",
                "subject": "|".join(pieces[2:]),
            }
        )

    stat = (
        git(
            repo,
            ["log", "--author", email, "--since", since, "--numstat", "--pretty=format:"],
        )
        or ""
    )
    added = 0
    removed = 0
    files: list[str] = []
    seen: set[str] = set()
    for line in stat.splitlines():
        match = NUMSTAT.match(line)
        if not match:
            continue
        if match.group(1) != "-":
            added += int(match.group(1))
        if match.group(2) != "-":
            removed += int(match.group(2))
        name = match.group(3)
        if name not in seen:
            seen.add(name)
            files.append(name)

    return {
        "repo": repo.resolve().name,
        "branch": git(repo, ["rev-parse", "--abbrev-ref", "HEAD"], "unknown"),
        "head": git(repo, ["rev-parse", "--short", "HEAD"], None),
        "commits": commits,
        "commit_count": len(commits),
        "files_touched": files[:200],
        "files_touched_count": len(files),
        "lines_added": added,
        "lines_removed": removed,
        "lines_changed": added + removed,
        "window_days": since_days,
    }


# -------------------------------------------------------------------- transport


def _request(url: str, token: str, *, body: dict[str, Any] | None = None) -> dict[str, Any]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"authorization": f"Bearer {token}"}
    if data is not None:
        headers["content-type"] = "application/json"

    request = urllib.request.Request(
        url, data=data, headers=headers, method="POST" if data else "GET"
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            text = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as err:
        text = err.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(text)
            detail = parsed.get("error") or text
        except ValueError:
            detail = text
        raise CollectorError(f"{err.code} {err.reason}: {detail}") from err
    except urllib.error.URLError as err:
        raise CollectorError(f"Could not reach {url}: {err.reason}") from err

    try:
        return json.loads(text)
    except ValueError:
        return {"raw": text}


def poll_status(server: str, token: str, upload_id: Any) -> dict[str, Any]:
    url = f"{server}/api/upload/{upload_id}"
    sys.stdout.write("Scoring")
    sys.stdout.flush()
    for _ in range(120):
        time.sleep(5)
        row = _request(url, token)
        if row.get("status") == "scored":
            sys.stdout.write("\n")
            return row
        if row.get("status") == "failed":
            sys.stdout.write("\n")
            raise CollectorError(f"Scoring failed server-side: {row.get('error')}")
        sys.stdout.write(".")
        sys.stdout.flush()
    sys.stdout.write("\n")
    raise CollectorError(
        "Timed out waiting for scoring. The run may still finish — check the dashboard."
    )


def confirm(question: str) -> bool:
    try:
        answer = input(question)
    except EOFError:
        return False
    return bool(re.fullmatch(r"y(es)?", answer.strip(), re.IGNORECASE))


# ------------------------------------------------------------------------ main


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv if argv is not None else sys.argv[1:])

    if not args.project:
        raise CollectorError("--project is required. See --help.")
    if not args.repo:
        raise CollectorError("--repo is required. See --help.")
    repo = Path(args.repo).resolve()

    email = (args.email or git(repo, ["config", "user.email"]) or "").strip().lower()
    name = (args.name or git(repo, ["config", "user.name"]) or email).strip()
    if not email:
        raise CollectorError("Could not determine your email. Pass --email.")

    server = (
        args.server or os.environ.get("DEVSCOPE_SERVER") or "http://localhost:4000"
    ).rstrip("/")
    token = args.token or os.environ.get("DEVSCOPE_TOKEN") or ""

    session_file = Path(args.session).resolve() if args.session else None
    log_dir = session_file.parent if session_file else find_log_dir(args.logs)
    files = collect_session_files(
        log_dir=log_dir,
        session=session_file,
        since_days=args.since,
        max_sessions=args.max_sessions,
        repo=repo,
    )

    git_meta = git_metadata(repo=repo, email=email, since_days=args.since)

    sessions = []
    for file in files:
        rendered = render_transcript(file)
        fallback_date = (
            datetime.fromtimestamp(file.stat().st_mtime, tz=timezone.utc)
            .isoformat()
            .replace("+00:00", "Z")
        )
        sessions.append(
            {
                "session_date": rendered.ended_at or fallback_date,
                "transcript": rendered.text,
                "git": {**git_meta, "session_file": file.name},
                "_turns": rendered.turns,
                "_chars": len(rendered.text),
                "_file": file,
            }
        )

    payload = {
        "collector_version": VERSION,
        "developer": {"name": name, "email": email, "role_type": args.role},
        "project": {"name": args.project},
        "session": {"git_commit_ref": git_meta["head"]},
        "metrics": {
            "transcript_turns": sum(s["_turns"] for s in sessions),
            "lines_changed": git_meta["lines_changed"],
        },
        "sessions": [
            {k: v for k, v in s.items() if not k.startswith("_")} for s in sessions
        ],
    }

    print("\nDevScope collector — what will be sent\n")
    print(f"  developer      {name} <{email}>  (role: {args.role})")
    print(f"  project        {args.project}")
    print(f"  repo           {git_meta['repo']} @ {git_meta['branch']} ({git_meta['head']})")
    print(
        f"  git window     last {args.since} days — {git_meta['commit_count']} commits, "
        f"{git_meta['lines_changed']} lines changed"
    )
    print(f"  sessions       {len(sessions)}")
    for s in sessions:
        print(f"    - {s['_file'].name}  {s['_turns']} turns, {s['_chars']:,} chars")
    destination = "(dry run — nothing is sent)" if args.dry_run else f"{server}/api/upload"
    print(f"  destination    {destination}")
    print("")

    if args.dry_run:
        out = Path(args.out or "devscope-payload.json").resolve()
        out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Wrote payload to {out}. Nothing was uploaded.")
        return 0

    if not token:
        raise CollectorError("No collector token. Pass --token or set DEVSCOPE_TOKEN.")
    if not args.yes and not confirm("Upload this to the internal DevScope server? [y/N] "):
        print("Cancelled. Nothing was sent.")
        return 0

    result = _request(f"{server}/api/upload", token, body=payload)
    if result.get("duplicate"):
        print(
            f"Already submitted (upload {result.get('upload_id')}, "
            f"status {result.get('status')}). Nothing re-scored."
        )
        return 0
    print(
        f"Uploaded. upload_id={result.get('upload_id')} "
        f"session_id={result.get('session_id')} tier={result.get('task_tier')}"
    )

    if args.no_poll:
        return 0
    done = poll_status(server, token, result.get("upload_id"))
    print(f"Scored. session_id={done.get('session_id')} — results are in the dashboard.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except CollectorError as err:
        print(f"\nCollector failed: {err}", file=sys.stderr)
        raise SystemExit(1) from None
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        raise SystemExit(130) from None
