import os

def flow_exists() -> bool:
  flow_path = os.getcwd() + "/.flow"
  return os.path.isdir(flow_path)

  print("fatal: .flow dir not found!. run flow init")
  return False



if __name__ == "__main__":
  flow_exists()
  
  
