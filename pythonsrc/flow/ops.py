import os
from helpers import flow_exists, create_md

def flow_init(_args) -> None:
  if flow_exists():
    print("flow already exists!")
    return None

  flow_path = os.getcwd() + "/.flow"
  print(f"Initializing Flow ... ({flow_path})")

  # create .flow dir
  os.makedirs(flow_path, exist_ok=True)

# get args from cli  
def flow_add(args) -> None:
  if flow_exists():
    create_md(args.issue)
  return None

def flow_list():
  pass



if __name__ == "__main__":
  flow_init()
