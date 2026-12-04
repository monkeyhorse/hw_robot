"""Collection-only deployment contract; no ROS or simulation imports."""
from __future__ import annotations

import math
from pathlib import Path

from robotclaw.models import InspectionPoint, Pose2D, SceneConfig
from robotclaw.ros2_nav2_backend import Ros2Nav2Config


def parse_collection(raw: dict, root: Path):
    if raw.get('schema') != 1 or raw.get('mode') not in ('hardware', 'gazebo'):
        raise ValueError('schema=1 and mode=hardware|gazebo required')
    hardware = raw['mode'] == 'hardware'
    for key in ('scene_id', 'map_file'):
        if not isinstance(raw.get(key), str) or not raw[key].strip():
            raise ValueError(f'{key} must be filled')
    map_file = Path(raw['map_file'])
    if not map_file.is_absolute():
        map_file = root / map_file
    if not map_file.is_file():
        raise ValueError(f'Map file not found: {map_file}')
    ros = raw.get('ros_config', {})
    if ros.get('use_sim_time') is not (not hardware):
        raise ValueError('use_sim_time must explicitly match mode')
    for key in ('image_topic', 'action_name', 'cmd_vel_topic', 'map_frame', 'base_frame'):
        if not isinstance(ros.get(key), str) or not ros[key].strip():
            raise ValueError(f'ros_config.{key} must be filled')
    if hardware and ros.get('max_image_age_seconds') is None:
        raise ValueError('Hardware requires max_image_age_seconds')
    config = Ros2Nav2Config(**ros)
    points = []
    seen = set()

    def pose(value):
        if not isinstance(value, dict) or set(value) != {'x', 'y', 'yaw'}:
            raise ValueError('Each pose requires x/y/yaw in map metres/radians')
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
               for v in value.values()):
            raise ValueError('Pose coordinates must be finite numbers')
        return Pose2D(**value)

    for item in raw.get('points', []):
        if set(item) - {'point_id', 'room', 'target_type', 'pose', 'review_pose'}:
            raise ValueError('Collection points do not accept detectors, sample images or simulation fixtures')
        point_id = item.get('point_id')
        if not isinstance(point_id, str) or not point_id or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for c in point_id) or point_id in seen:
            raise ValueError('point_id must be unique and contain only ASCII letters/digits/_/-')
        seen.add(point_id)
        points.append(InspectionPoint(point_id, str(item.get('room', '')), str(item.get('target_type', 'collection')),
                                      pose(item.get('pose')), Path('unused-live-camera'),
                                      review_pose=pose(item['review_pose']) if item.get('review_pose') is not None else None))
    if not points:
        raise ValueError('At least one point required')
    if not isinstance(raw.get('collect_review', False), bool):
        raise ValueError('collect_review must be boolean')
    return SceneConfig(raw['scene_id'], tuple(points)), config, map_file


def execution_gate(raw: dict):
    if raw['mode'] == 'hardware':
        confirmations = raw.get('confirmed', {})
        missing = [k for k in ('physical_stop', 'vendor_navigation', 'localization', 'sensors', 'map_and_poses')
                   if confirmations.get(k) is not True]
        if missing:
            raise ValueError('现场确认未完成: ' + ', '.join(missing))


def pending_points(scene, events):
    completed = {e['point_id'] for e in events if e.get('status') == 'COLLECTED'}
    return [p.point_id for p in scene.points if p.point_id not in completed]
