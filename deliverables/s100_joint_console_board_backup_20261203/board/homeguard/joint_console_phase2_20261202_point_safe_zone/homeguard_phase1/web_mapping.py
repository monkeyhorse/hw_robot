"""Use the board's mapping velocity input while the operator holds a web button."""

from threading import Event, Lock, Thread
from time import monotonic

from .site_mapping import session


DIRECTIONS = {"forward": (0.12, 0.0), "reverse": (-0.12, 0.0),
              "left": (0.0, 0.5), "right": (0.0, -0.5), "stop": (0.0, 0.0)}


class MappingDrive:
    def __init__(self):
        self.lock = Lock()
        self.stop = Event()
        self.worker = None
        self.direction = "stop"
        self.deadline = 0.0

    def renew(self, direction):
        with self.lock:
            self.direction = direction
            self.deadline = monotonic() + 0.30
            if direction != "stop" and (self.worker is None or not self.worker.is_alive()):
                self.worker = Thread(target=self.run, name="homeguard-web-mapping-drive", daemon=True)
                self.worker.start()

    def close(self):
        self.stop.set()
        if self.worker is not None:
            self.worker.join(timeout=2)

    def run(self):
        import rclpy
        from geometry_msgs.msg import Twist
        from rclpy.context import Context
        from rclpy.signals import SignalHandlerOptions

        context = Context()
        node = publisher = None
        moving = False
        topic = "/cmd_vel"
        try:
            rclpy.init(args=[], context=context, signal_handler_options=SignalHandlerOptions.NO)
            node = rclpy.create_node("homeguard_web_mapping", context=context, enable_rosout=False,
                                     start_parameter_services=False)
            publisher = node.create_publisher(Twist, topic, 1)
            while not self.stop.wait(.08):
                with self.lock:
                    remaining = self.deadline - monotonic()
                    direction = self.direction if remaining > 0 else "stop"
                data = session()
                subscribers = node.get_subscriptions_info_by_topic(topic)
                publishers = node.get_publishers_info_by_topic(topic)
                exclusive = (any(item.node_name == "wheeltec_robot" for item in subscribers)
                             and all(item.node_name == node.get_name() for item in publishers))
                if not data or data.get("saved") or not data.get("mapping_ready") or not exclusive:
                    direction = "stop"
                if direction != "stop" or moving:
                    command = Twist()
                    command.linear.x, command.angular.z = DIRECTIONS[direction]
                    publisher.publish(command)
                    moving = direction != "stop"
                if remaining < -2:
                    break
        except Exception as exc:
            print(f"HOMEGUARD_WEB mapping drive: {exc}", flush=True)
        finally:
            if moving and publisher is not None:
                publisher.publish(Twist())
            if node is not None:
                node.destroy_node()
            if context.ok():
                context.try_shutdown()
