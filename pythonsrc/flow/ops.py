import os
from helpers import flow_exists, create_md, list_mdfiles

def flow_init() -> None:
  if flow_exists():
    print("flow already exists!")
    return None

  flow_path = os.getcwd() + "/.flow"
  print(f"Initializing Flow ... (\033[32m{flow_path}\033[0m)\n")

  # create .flow dir
  os.makedirs(flow_path, exist_ok=True)

# get args from cli  
def flow_add(issue_title) -> None:
  if flow_exists():
    create_md(issue_title)
  return None

def flow_list() -> None:
  if flow_exists():
    for issue_file in list_mdfiles():
      issue_title = issue_file.stem # return without file extension
      print(issue_title)


if __name__ == "__main__":
  flow_list()
