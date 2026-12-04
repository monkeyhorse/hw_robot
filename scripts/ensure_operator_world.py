"""Ensure the existing operator service has started its own Gazebo world."""
import json
import time
import urllib.error
import urllib.request

BASE = 'http://127.0.0.1:8000'


def main():
    try:
        def state():
            with urllib.request.urlopen(BASE+'/api/state', timeout=3) as response:
                return json.load(response)['world']['state']
        current = state()
        if current not in ('READY', 'STARTING'):
            request = urllib.request.Request(BASE+'/api/world/start', data=b'', method='POST')
            with urllib.request.urlopen(request, timeout=5) as response:
                json.load(response)
        deadline = time.monotonic()+60
        print('正在检查家庭仿真服务……', flush=True)
        while time.monotonic()<deadline:
            current = state()
            if current == 'READY':
                print('家庭仿真已就绪。', flush=True)
                return 0
            if current == 'FAILED':
                print('仿真启动失败，请查看控制台或 runs/operator/world.log。')
                return 2
            time.sleep(.5)
        print('仿真就绪等待超时，请查看控制台状态。')
    except (OSError, ValueError, KeyError) as exc:
        print('无法使用控制服务。请先在另一个终端执行：cd ~/hw_soft_robot && bash scripts/run_operator.sh')
        print(f'诊断信息：{exc}')
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
