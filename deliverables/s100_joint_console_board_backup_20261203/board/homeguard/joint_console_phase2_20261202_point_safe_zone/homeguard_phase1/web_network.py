"""Select the S100's PCIe Wi-Fi or a configured USB Wi-Fi interface."""

import ipaddress
import json
import os
from pathlib import Path
import socket
import subprocess
import sys


RTL8188EE_PCI_ID = ("0x10ec", "0x8179")


def rtl8188ee_listener(preferred_address=None, *, net_sysfs=Path("/sys/class/net"), allow_unconfigured=False):
    interfaces = []
    for interface in net_sysfs.iterdir():
        device = interface / "device"
        if (device / "subsystem").resolve().name != "pci":
            continue
        try:
            pci_id = tuple((device / field).read_text().strip().lower() for field in ("vendor", "device"))
        except FileNotFoundError:
            continue
        if pci_id == RTL8188EE_PCI_ID:
            interfaces.append(interface.name)

    if len(interfaces) != 1:
        raise OSError(f"需要唯一的 RTL8188EE PCIe 网卡，检测到 {len(interfaces)} 个")
    return _listener_address(interfaces[0], preferred_address, allow_unconfigured=allow_unconfigured)


def browser_listener(preferred_address=None, *, net_sysfs=Path("/sys/class/net"), allow_unconfigured=False):
    interface = os.environ.get("HOMEGUARD_WEB_INTERFACE")
    if not interface:
        return rtl8188ee_listener(preferred_address, net_sysfs=net_sysfs, allow_unconfigured=allow_unconfigured)
    if Path(interface).name != interface or interface in (".", ".."):
        raise OSError("HOMEGUARD_WEB_INTERFACE 必须是网卡名称")
    path = net_sysfs / interface
    if ((path / "device/subsystem").resolve().name != "usb"
            or not ((path / "wireless").is_dir() or (path / "phy80211").is_dir())):
        raise OSError(f"指定的 {interface} 不是 USB 无线网卡")
    return _listener_address(interface, preferred_address, allow_unconfigured=allow_unconfigured)


def _listener_address(interface, preferred_address, *, allow_unconfigured=False):
    try:
        request = subprocess.run(["ip", "-j", "-4", "address", "show", "dev", interface, "scope", "global"],
                                 check=True, capture_output=True, text=True, timeout=2)
        links = json.loads(request.stdout)
    except (subprocess.SubprocessError, ValueError) as error:
        raise OSError(f"无法读取接口 {interface} 的 IPv4 地址") from error

    addresses = sorted({address["local"] for link in links for address in link["addr_info"]
                        if address["scope"] == "global" and not address.get("deprecated")})
    if preferred_address:
        try:
            preferred_address = str(ipaddress.IPv4Address(preferred_address))
        except ipaddress.AddressValueError as error:
            raise OSError("HOMEGUARD_WEB_HOST 必须是所选接口上的 IPv4 地址") from error
        if preferred_address not in addresses:
            raise OSError(f"HOMEGUARD_WEB_HOST={preferred_address} 不属于接口 {interface}")
        return interface, preferred_address
    if not addresses and allow_unconfigured:
        return interface, "wheeltec.local"
    if len(addresses) != 1:
        raise OSError(f"接口 {interface} 有 {len(addresses)} 个 IPv4 地址，"
                      "请连接无线网络，或用 HOMEGUARD_WEB_HOST 指定该接口的地址")
    return interface, addresses[0]


def bind_to_device(sock, interface):
    option = getattr(socket, "SO_BINDTODEVICE", None)
    if option is None:
        raise OSError("系统不支持按网卡绑定网页服务")
    name = interface.encode()
    try:
        sock.setsockopt(socket.SOL_SOCKET, option, name + b"\0")
        bound = sock.getsockopt(socket.SOL_SOCKET, option, 16).rstrip(b"\0")
    except OSError as error:
        raise OSError(f"无法将网页服务绑定到接口 {interface}: {error}") from error
    if bound != name:
        raise OSError(f"未能确认网页服务的网卡绑定 {interface}")


if __name__ == "__main__":
    if len(sys.argv) > 2:
        sys.exit("用法: web_network.py [IPv4]")
    try:
        interface, address = browser_listener(*sys.argv[1:])
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            bind_to_device(probe, interface)
    except OSError as error:
        sys.exit(str(error))
    print(interface, address)
