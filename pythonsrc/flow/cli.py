#!/usr/bin/env python3

import argparse
from ops import flow_init, flow_add, flow_list

parser = argparse.ArgumentParser(
          prog="flow",
          description="cli for flow state"
        )

parser.add_argument(
  "--version",
  action="version",
  version="0.0.1"
)

# subparser
args_parser = parser.add_subparsers(
  dest="command",
  required=True
)

# =========== flow int =================

init_parser = args_parser.add_parser(
  "init",
  help="flow initialization"
)
init_parser.set_defaults(func=flow_init)



# ============ flow add ================


# flow add <ISSUE>
add_parser = args_parser.add_parser(
  "add",
  help="add an issue"
)
add_parser.add_argument("issue", nargs=1, help="issue title")
add_parser.set_defaults(func=flow_add)


# ============= flow list ==============

# flow list
list_parser = args_parser.add_parser(
  "list",
  help="list all issue"
)
list_parser.set_defaults(func=flow_list)



# parser.print_help()

if __name__ == "__main__":
  args = parser.parse_args()
  if args.command == "init":
    args.func()
  elif args.command == "add":
    args.func(args.issue[0])
  elif args.command == "list":
    args.func()
