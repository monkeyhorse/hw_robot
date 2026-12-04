"""Check the operator port before importing the service or changing its database."""
import json
import socket
import urllib.request


def main() -> int:
    with socket.socket() as probe:
        probe.settimeout(1)
        if probe.connect_ex(('127.0.0.1', 8000)) != 0:
            return 0
    try:
        with urllib.request.urlopen('http://127.0.0.1:8000/openapi.json', timeout=3) as response:
            specification = json.load(response)
        if specification.get('info', {}).get('title') == '家庭巡检控制中心':
            print('控制台已在运行，无需重复启动。')
            print('Ubuntu 本机打开：http://127.0.0.1:8000')
            print('Windows 请使用 Ubuntu 当前 IP，访问 http://<Ubuntu-IP>:8000')
            return 10
    except Exception:
        pass
    print('8000 端口已被其他服务占用或服务暂时无响应，请检查；未终止任何进程。')
    return 11


if __name__ == '__main__':
    raise SystemExit(main())
