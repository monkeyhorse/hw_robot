"""Topics shared by the embedded RViz tools and console navigation."""

RVIZ_PLAN_TOPIC = "/homeguard/rviz_plan"
PREVIEW_NS = "/homeguard_preview"
RVIZ_NS = "/homeguard_rviz"


def parked_rviz_remaps():
    topics = [f"/{side}_costmap/{suffix}" for side in ("global", "local")
              for suffix in ("costmap", "costmap_updates", "published_footprint")]
    return [arg for topic in topics for arg in ("-r", f"{topic}:={PREVIEW_NS}{topic}")]
