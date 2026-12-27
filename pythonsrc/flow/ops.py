import os
from helpers import flow_exists

def flow_init() -> None:
  if flow_exists():
    print("flow already exists!")
    return None

  flow_path = os.getcwd() + "/.flow"
  print(f"Initializing Flow ... ({flow_path})")

  # create .flow dir
  os.makedirs(flow_path, exist_ok=True)
  
  

  
def flow_add() -> None:
  cwd = os.getcwd()


def flow_list():
  pass



if __name__ == "__main__":
  flow_init()
