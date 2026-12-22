"""Run each stage explicitly. Generate, capture and judge require --live. Verify reads LangSmith."""

import argparse
import os
import re
import sys
from pathlib import Path

from app.config import PROCESSED

from .data import CASES, RUNS, Case, digest, keyed, load_cases, read


def run_dir(name):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", name):
        raise argparse.ArgumentTypeError("Use a short version name without slashes")
    if name == "generation":
        raise argparse.ArgumentTypeError("Reserved name for candidate generation")
    return RUNS / name


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("validate", help="Check reviewed cases against the local corpus")
    for command in ("generate", "capture", "judge", "score"):
        op = sub.add_parser(command)
        if command != "generate":
            op.add_argument("directory", type=run_dir, metavar="VERSION")
        if command in ("generate", "judge"):
            op.add_argument("--model", default="gpt-4.1-mini")
        if command != "score":
            op.add_argument(
                "--live",
                action="store_true",
                required=True,
                help="Allow paid provider calls",
            )
        else:
            from .score import CUSTOM

            op.add_argument("--custom", choices=CUSTOM)
            op.add_argument("--prices", type=Path)
    check = sub.add_parser(
        "verify", help="Recheck private LangSmith traces without replaying reviews"
    )
    check.add_argument("directory", type=run_dir, metavar="VERSION")
    cmp = sub.add_parser("compare")
    cmp.add_argument("versions", type=run_dir, nargs="+")
    return p


def main():
    args = parser().parse_args()
    if args.command in ("generate", "judge"):
        os.environ["DEEPEVAL_TELEMETRY_OPT_OUT"] = "YES"
        os.environ["LANGSMITH_TRACING"] = "false"
        if not os.getenv("OPENAI_API_KEY"):
            raise ValueError("Set OPENAI_API_KEY for the DeepEval model")
    if args.command == "verify":
        from .verify import verify

        if not verify(args.directory):
            raise ValueError("Some traces could not be verified.")
        return
    if args.command == "compare":
        from .score import compare

        if len(set(args.versions)) < 2:
            raise ValueError("Specify at least two distinct versions")
        compare(args.versions)
        return
    if args.command in ("generate", "validate", "capture"):
        corpus = read(PROCESSED / "sections.json")
        if args.command == "generate":
            from .generate import generate

            generate(corpus, args.model)
            return
        cases = load_cases(CASES, corpus)
        if args.command == "validate":
            print(f"{len(cases)} cases validated")
            return
        from .capture import capture, worksheet
        from .verify import verify

        capture(args.directory, cases, corpus)
        worksheet(args.directory, cases, keyed(args.directory / "captures.jsonl"))
        if not verify(args.directory):
            raise ValueError(
                "Local captures saved. Inspect trace_verification.json and rerun verify."
            )
        print("Review captures and complete review.json before judging the baseline.")
        return
    d = args.directory
    frozen = read(d / "cases.json")
    if digest(frozen) != read(d / "manifest.json")["dataset"]:
        raise ValueError("Frozen cases have changed")
    cases = [Case.model_validate(row) for row in frozen]
    records = keyed(d / "captures.jsonl")
    if set(records) != {c.id for c in cases}:
        raise ValueError("Incomplete capture. Resume capture before scoring.")
    if args.command == "judge":
        from .judge import judge

        judge(d, cases, records, args.model)
    elif args.command == "score":
        from .score import score

        score(d, cases, records, args.custom, args.prices)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, FileNotFoundError) as exc:
        sys.exit(str(exc))
