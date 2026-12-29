import os

from datetime import date


def flow_exists() -> bool:
  flow_path = os.getcwd() + "/.flow"
  return os.path.isdir(flow_path)

  print("fatal: .flow dir not found!. run flow init")
  return False

# create markdown file (template) for issue
def create_md(issue_title: str):
  date = get_date()
  # no indentation for content on purpose - no indenation in md
  content = f"""---
title: {issue_title}
date: {date}
state: open
priority: p1
tags: []
---
"""
  try:
    # "x" exclusive creation mode, automatic raise condition
    # open() create the file on cwd by default
    with open(f"{issue_title}.md", "x", encoding="utf-8") as file:
      file.write(content)
      print(f"New issue created. ({issue_title})")
  except FileExistsError:
    print("Issue already exists. Title already taken.")


# get date %YYMMDD
def get_date():
  return date.today() # format: YYMMDD


if __name__ == "__main__":
  create_md("test")
  
