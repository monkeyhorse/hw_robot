"""Install the reviewed integration into the user's current WHEELTEC launch tree."""
from pathlib import Path
import shutil

root = Path.home() / 'homeguard/joint_console_phase2_20261201_small_face'
package = root / 'homeguard_phase1'
staging = Path(__file__).parent
nav = Path.home() / 'hec_extension_20261123/src/map1128toolbox/wheeltec_multi_goal_demo.launch.py'


def edit(path, changes):
    old = text = path.read_text()
    for source, target in changes:
        if target in text:
            continue
        if text.count(source) != 1:
            raise ValueError(f'安装位置已变更 {path}')
        text = text.replace(source, target)
    if text != old:
        backup = path.with_name(path.name + '.before-family-console')
        if not backup.exists():
            shutil.copy2(path, backup)
        compile(text, str(path), 'exec') if path.suffix == '.py' else None
        temp = path.with_name(path.name + '.family-tmp')
        temp.write_text(text)
        temp.chmod(path.stat().st_mode)
        temp.replace(path)


shutil.copy2(staging / 'common.py', package / 'family_http.py')
shutil.copy2(staging / 'qt_link.py', package / 'family_link.py')
edit(package / 'velocity_selector.py', [
    ('from rclpy.qos import DurabilityPolicy, QoSProfile\n',
     'from rclpy.qos import DurabilityPolicy, QoSProfile\n\nfrom .family_http import FAMILY_KEYBOARD, FAMILY_SPEED_LIMIT\n'),
    ('        self.create_subscription(Twist, KEYBOARD, self.receive_keyboard, 1)\n',
     '        self.create_subscription(Twist, KEYBOARD, lambda msg: self.receive_keyboard(msg), 1)\n'
     '        self.create_subscription(Twist, FAMILY_KEYBOARD,\n'
     '                                 lambda msg: self.receive_keyboard(msg, FAMILY_SPEED_LIMIT), 1)\n'),
    ('lambda msg, name=action: self.receive_status(name, msg), history)',
     'lambda msg, *, name=action: self.receive_status(name, msg), history)'),
    ('    def receive_keyboard(self, message):', '    def receive_keyboard(self, message, linear_limit=0.08):'),
    ('            self.keyboard = (monotonic(), message)', '            self.keyboard = (monotonic(), message, linear_limit)'),
    ('                    command.linear.x = min(0.08, key.linear.x)',
     '                    command.linear.x = min(self.keyboard[2], key.linear.x)'),
])
edit(package / 'console.py', [('        self.joint_web = None\n        self.web_toggle.setVisible(True)',
    '        self.joint_web = None\n        if hasattr(self, "phase2"):\n'
    '            from .family_link import FamilyLink\n\n'
    '            try:\n'
    '                self.family_link = FamilyLink(self)\n'
    '            except OSError as error:\n'
    '                print(f"HOMEGUARD family link: {error}", flush=True)\n'
    '        self.web_toggle.setVisible(True)')])
edit(nav, [
    ('from pathlib import Path\n', 'import os\nfrom pathlib import Path\nimport sys\n'),
    ('from launch.actions import DeclareLaunchArgument, OpaqueFunction', 'from launch.actions import DeclareLaunchArgument, ExecuteProcess, OpaqueFunction'),
    ('    base_velocity = "/homeguard_drive/base_velocity"',
     '    family_drive = os.environ.get("HOMEGUARD_FAMILY_DRIVE") == "1"\n'
     '    base_velocity = "/map1124_parking/disabled/cmd_vel" if family_drive else "/homeguard_drive/base_velocity"'),
    ('    nodes.append(Node(\n        package="nav2_lifecycle_manager"',
     '    if family_drive:\n'
     '        nodes.append(ExecuteProcess(cmd=[sys.executable, "-B", "-m", "homeguard_phase1.velocity_selector"],\n'
     '                                    output="screen"))\n'
     '    nodes.append(Node(\n        package="nav2_lifecycle_manager"')])
launcher = root / 'start_live_inspection.sh'
opt_in = '        --setenv="HOMEGUARD_FAMILY_DRIVE=${HOMEGUARD_FAMILY_DRIVE:-0}" \\\n'
default = opt_in.replace(':-0', ':-1')
envs = '        --setenv=ROS_DOMAIN_ID=42 --setenv=ROS_LOCALHOST_ONLY=1 --setenv=PYTHONDONTWRITEBYTECODE=1'
edit(launcher, [(opt_in if opt_in in launcher.read_text() else envs,
                 default if opt_in in launcher.read_text() else default + envs)])
