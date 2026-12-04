"""Prepare simulation-specific Nav2 parameters without altering vendor files."""
from copy import deepcopy


def with_spawn_pose(parameters):
    configured=deepcopy(parameters)
    amcl=configured.setdefault('amcl',{}).setdefault('ros__parameters',{})
    amcl['set_initial_pose']=True
    amcl['initial_pose']={'x':-3.0,'y':-2.0,'z':0.0,'yaw':0.0}
    return configured


def main():
    from pathlib import Path
    from ament_index_python.packages import get_package_share_directory
    import yaml
    source=Path(get_package_share_directory('nav2_bringup'))/'params/nav2_params.yaml'
    destination=Path(__file__).resolve().parents[1]/'simulation/home/nav2_params.yaml'
    destination.write_text(yaml.safe_dump(with_spawn_pose(yaml.safe_load(source.read_text(encoding='utf-8')))),encoding='utf-8')
    print(destination)

if __name__=='__main__':main()
