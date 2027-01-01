#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from tui.contracts import FlowBackendError

from .ops import (
    flow_config_edit,
    flow_config_get,
    flow_config_path,
    flow_config_set,
    flow_config_show,
    flow_config_unset,
    flow_create,
    flow_init,
    flow_list,
    flow_open_tui,
    flow_pull,
    flow_push,
)
from .sync import DEFAULT_REMOTE

VERSION = "0.1.0"
SUBCOMMANDS = frozenset({"init", "create", "list", "config", "push", "pull"})


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="flow",
        usage="flow <path> | flow {init,create,list,config,push,pull} ...",
        description="CLI for Flow State. Pass '.' or a directory path with .flow to launch the TUI.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=VERSION,
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser(
        "init",
        help="initialize .flow in the current or given directory",
    )
    init_parser.add_argument(
        "path",
        nargs="?",
        default=".",
        help="target directory (default: current directory)",
    )

    create_parser = subparsers.add_parser(
        "create",
        help='create an issue: flow create "#<id> <title>"',
    )
    create_parser.add_argument(
        "spec",
        nargs="+",
        help='issue ID (prefixed with #) and title, e.g. "#42 Fix bug"',
    )

    list_parser = subparsers.add_parser(
        "list",
        help="list all issues",
    )
    list_parser.add_argument(
        "path",
        nargs="?",
        default=".",
        help="project directory (default: current directory)",
    )

    config_parser = subparsers.add_parser(
        "config",
        help="view or update .flow/config",
    )
    config_sub = config_parser.add_subparsers(dest="config_command")

    cfg_show = config_sub.add_parser("show", help="show resolved config")
    cfg_show.add_argument("path", nargs="?", default=".")

    cfg_get = config_sub.add_parser("get", help="print a config value")
    cfg_get.add_argument("key")
    cfg_get.add_argument("path", nargs="?", default=".")

    cfg_set = config_sub.add_parser("set", help="set a config value")
    cfg_set.add_argument("key")
    cfg_set.add_argument("value")
    cfg_set.add_argument("path", nargs="?", default=".")

    cfg_unset = config_sub.add_parser("unset", help="reset a config value to default")
    cfg_unset.add_argument("key")
    cfg_unset.add_argument("path", nargs="?", default=".")

    cfg_path = config_sub.add_parser("path", help="print .flow/config path")
    cfg_path.add_argument("path", nargs="?", default=".")

    cfg_edit = config_sub.add_parser("edit", help="edit .flow/config and validate it")
    cfg_edit.add_argument("path", nargs="?", default=".")

    push_parser = subparsers.add_parser(
        "push",
        help="push a single .flow snapshot to hidden git ref refs/flow/state",
    )
    push_parser.add_argument("path", nargs="?", default=".")
    push_parser.add_argument("--remote", default=DEFAULT_REMOTE)

    pull_parser = subparsers.add_parser(
        "pull",
        help="pull .flow snapshot from hidden git ref refs/flow/state",
    )
    pull_parser.add_argument("path", nargs="?", default=".")
    pull_parser.add_argument("--remote", default=DEFAULT_REMOTE)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()

    if not args_list:
        parser.print_help(sys.stderr)
        return 2

    first = args_list[0]
    try:
        if first in SUBCOMMANDS or first in ("-h", "--help", "--version"):
            args = parser.parse_args(args_list)
            if args.command == "init":
                flow_init(args.path)
            elif args.command == "create":
                flow_create(args.spec)
            elif args.command == "list":
                flow_list(args.path)
            elif args.command == "config":
                sub = args.config_command or "show"
                target = getattr(args, "path", ".")
                if sub == "show":
                    flow_config_show(target)
                elif sub == "get":
                    flow_config_get(args.key, target)
                elif sub == "set":
                    flow_config_set(args.key, args.value, target)
                elif sub == "unset":
                    flow_config_unset(args.key, target)
                elif sub == "path":
                    flow_config_path(target)
                elif sub == "edit":
                    flow_config_edit(target)
            elif args.command == "push":
                flow_push(args.path, remote=args.remote)
            elif args.command == "pull":
                flow_pull(args.path, remote=args.remote)
            return 0

        if first.startswith("-"):
            parser.parse_args(args_list)
            return 0

        if len(args_list) > 1:
            raise FlowBackendError(f"Unexpected arguments: {' '.join(args_list[1:])}")
        flow_open_tui(first)
        return 0
    except FlowBackendError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
