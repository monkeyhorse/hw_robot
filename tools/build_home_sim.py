"""Generate a matched Gazebo world, occupancy map and collection-only patrol scene."""
from pathlib import Path
import json
import math
import sys
import os
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def build(destination: Path = ROOT / 'simulation/home', window_state: str = 'closed'):
    if window_state not in ('closed', 'open'):
        raise ValueError('window_state must be closed or open')
    destination.mkdir(parents=True, exist_ok=True)
    # name, x, y, z, width, depth, height, RGB. All dimensions are metres.
    boxes = [
        ('west_wall_lower', -5, -3.475, 1.2, .15, 1.2, 2.4, '.83 .85 .88'),
        ('west_wall_upper', -5, 1.275, 1.2, .15, 5.45, 2.4, '.83 .85 .88'),
        ('window_sill_wall', -5, -2.2, .1, .15, 1.5, .2, '.83 .85 .88'),
        ('window_header_wall', -5, -2.2, 2, .15, 1.5, .8, '.83 .85 .88'),
        ('east_wall', 5, 0, 1.2, .15, 8.15, 2.4, '.83 .85 .88'),
        ('north_wall', 0, 4, 1.2, 10, .15, 2.4, '.83 .85 .88'),
        ('south_wall_w', -2.25, -4, 1.2, 5.5, .15, 2.4, '.83 .85 .88'),
        ('south_wall_e', 3.35, -4, 1.2, 3.3, .15, 2.4, '.83 .85 .88'),
        ('centre_north', 0, 2.5, 1.2, .15, 3, 2.4, '.83 .85 .88'),
        ('centre_south', 0, -2.5, 1.2, .15, 3, 2.4, '.83 .85 .88'),
        ('bedroom_partition_w', -4.45, 1, 1.2, 1.1, .15, 2.4, '.83 .85 .88'),
        ('bedroom_partition_e', -1.15, 1, 1.2, 2.3, .15, 2.4, '.83 .85 .88'),
        ('kitchen_partition_w', .6, 1, 1.2, 1.2, .15, 2.4, '.83 .85 .88'),
        ('kitchen_partition_e', 3.9, 1, 1.2, 2.2, .15, 2.4, '.83 .85 .88'),
        ('sofa', -4, -.3, .4, 1.4, .8, .8, '.12 .32 .48'),
        ('sofa_back', -4, .02, .75, 1.4, .18, .65, '.08 .23 .35'),
        ('bed', -4.1, 2.7, .3, 1.35, 1.8, .6, '.68 .78 .87'),
        ('pillow', -4.1, 3.25, .65, 1, .4, .15, '.96 .96 .94'),
        ('kitchen_counter', 4.25, 2.5, .45, 1.2, 2.3, .9, '.70 .66 .52'),
        ('stove_top', 4.25, 2.5, .93, 1.15, 1, .06, '.08 .09 .10'),
        ('dining_table', 2.8, -2.4, .4, 1.5, 1.1, .8, '.60 .36 .16'),
    ]
    decorations = [
        ('window_frame_left', -4.88, -2.95, .9, .08, .08, 1.48, '.72 .30 .05'),
        ('window_frame_right', -4.88, -1.45, .9, .08, .08, 1.48, '.72 .30 .05'),
        ('window_frame_bottom', -4.88, -2.2, .2, .08, 1.5, .08, '.72 .30 .05'),
        ('window_frame_top', -4.88, -2.2, 1.6, .08, 1.5, .08, '.72 .30 .05'),
        ('night_outside_window', -5.7, -2.2, .9, .03, 2, 1.6, '.025 .035 .045'),
        ('bedroom_window', -2.6, 3.9, 1.2, 1.5, .025, 1.1, '.15 .62 .85'),
        ('bedroom_window_bar', -2.6, 3.85, 1.2, .06, .04, 1.1, '.95 .95 .95'),
        ('lamp_frame_left',4.80,-.36,.65,.06,.07,.96,'.06 .42 .20'),
        ('lamp_frame_right',4.80,.36,.65,.06,.07,.96,'.06 .42 .20'),
        ('lamp_frame_top',4.80,0,1.1,.06,.72,.07,'.06 .42 .20'),
        ('lamp_frame_bottom',4.80,0,.2,.06,.72,.07,'.06 .42 .20'),
    ]
    def box(item, collision=True):
        name,x,y,z,w,d,h,color=item
        geometry=f'<geometry><box><size>{w} {d} {h}</size></box></geometry>'
        return (f'<model name="{escape(name)}"><static>true</static><pose>{x} {y} {z} 0 0 0</pose>'
                f'<link name="body">' + (f'<collision name="collision">{geometry}</collision>' if collision else '') +
                f'<visual name="visual">{geometry}<material><ambient>{color} 1</ambient>'
                f'<diffuse>{color} 1</diffuse></material></visual></link></model>')
    camera = '''<model name="home_overview"><static>true</static><pose>0 0 18 0 1.57079632679 0</pose>
      <link name="camera"><sensor name="overview" type="camera"><always_on>true</always_on><update_rate>1</update_rate>
      <camera><horizontal_fov>0.9</horizontal_fov><image><width>1000</width><height>800</height><format>R8G8B8</format></image><clip><near>0.1</near><far>40</far></clip></camera>
      <plugin name="overview_ros" filename="libgazebo_ros_camera.so"><ros><namespace>/home_overview</namespace></ros><camera_name>overview</camera_name><frame_name>home_overview</frame_name></plugin></sensor></link></model>'''
    angle=0 if window_state=='closed' else 1.4
    leaf=box(('living_window_leaf',-4.96-math.sin(angle)*.72,-2.92+math.cos(angle)*.72,.9,.035,1.44,1.34,'.15 .62 .85'),False)
    # A rigid leaf rotates about its left vertical hinge. Also changeable live via gz model.
    leaf=leaf.replace(' 0 0 0</pose>',f' 0 0 {angle}</pose>')
    occluder=box(('window_occluder',-3.8,-2.2,-10,.04,.65,1.5,'.48 .48 .48'))
    lamp_off=box(('lamp_off_panel',4.85,0,.65,.035,.66,.84,'.25 .25 .25'),False)
    lamp_on=box(('lamp_on_panel',4.85,0,-10,.035,.66,.84,'1 .82 .08'),False)
    lamp_on=lamp_on.replace('</material>','<emissive>1 .8 .05 1</emissive></material>')
    lamp_on=lamp_on.replace('</model>','<light name="lamp_light" type="point"><pose>-.2 0 0 0 0 0</pose><diffuse>1 .8 .2 1</diffuse><attenuation><range>2</range><constant>1</constant><linear>.3</linear><quadratic>.5</quadratic></attenuation></light></model>')
    from simulation.risk_fixtures import risk_models
    world = ('<?xml version="1.0"?><sdf version="1.6"><world name="home_patrol">'
             '<plugin name="home_entity_state" filename="libgazebo_ros_state.so"><ros><namespace>/gazebo</namespace></ros><update_rate>5.0</update_rate></plugin>'
             '<include><uri>model://sun</uri></include><include><uri>model://ground_plane</uri></include>'
             '<physics type="ode"><max_step_size>0.002</max_step_size><real_time_update_rate>500</real_time_update_rate></physics>'
             '<scene><ambient>0.65 0.65 0.65 1</ambient><background>0.80 0.85 0.90 1</background><shadows>false</shadows></scene>'
             '<gui><camera name="user_camera"><pose>9 -11 13 0 .72 2.25</pose></camera></gui>'
             + ''.join(box(b) for b in boxes) + ''.join(box(b, False) for b in decorations) + leaf + occluder + lamp_off + lamp_on + camera + risk_models() + '</world></sdf>')
    (destination/'home.world').write_text(world, encoding='utf-8')
    # Analytic map from physical collision boxes, not a SLAM result.
    resolution=.05
    origin=(-5.5,-4.5)
    width,height=220,180
    pixels=bytearray([254])*(width*height)
    for row in range(height):
        y=origin[1]+(height-row-.5)*resolution
        for col in range(width):
            x=origin[0]+(col+.5)*resolution
            if any(abs(x-b[1]) <= b[4]/2 and abs(y-b[2]) <= b[5]/2 for b in boxes):
                pixels[row*width+col]=0
    (destination/'home.pgm').write_bytes(f'P5\n{width} {height}\n255\n'.encode()+pixels)
    (destination/'home.yaml').write_text('image: home.pgm\nmode: trinary\nresolution: 0.05\norigin: [-5.5, -4.5, 0.0]\nnegate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.25\n',encoding='utf-8')
    points=[]
    for point,room,target,x,y,yaw in [
        ('living_window','living_room','window',-3.6,-2.2,math.pi),
        ('bedroom_window','bedroom','window',-2.6,2.7,math.pi/2),
        ('kitchen_stove','kitchen','stove',3,2.5,0),
    ]:
        points.append(dict(point_id=point,room=room,target_type=target,pose=dict(x=x,y=y,yaw=yaw),sample_image='unused_gazebo_camera'))
    (destination/'scene.json').write_text(json.dumps(dict(scene_id='gazebo_home_collection_v1',points=points),indent=2),encoding='utf-8')
    window_point=dict(points[0])
    window_point.update(pose=dict(x=-2.8,y=-2.2,yaw=math.pi),detector='gazebo_window_geometry',expected_state='closed',
                        detector_config=dict(review_below=.8))
    (destination/'window_scene.json').write_text(json.dumps(dict(scene_id='gazebo_window_inspection_v2',points=[window_point]),indent=2),encoding='utf-8')
    review_point=dict(window_point)
    review_point['review_pose']=dict(x=-3.0,y=-3.25,yaw=math.atan2(1.05,-1.88))
    (destination/'window_review_scene.json').write_text(json.dumps(dict(scene_id='gazebo_window_review_v3',points=[review_point]),indent=2),encoding='utf-8')
    lamp_point=dict(point_id='hall_lamp',room='hall',target_type='lamp',pose=dict(x=2.8,y=0.,yaw=0.),
                    sample_image='unused_gazebo_camera',detector='gazebo_lamp_geometry',expected_state='off')
    (destination/'lamp_scene.json').write_text(json.dumps(dict(scene_id='gazebo_lamp_inspection_v3',points=[lamp_point]),indent=2),encoding='utf-8')
    (destination/'layout.json').write_text(json.dumps(dict(scope='Synthetic Gazebo home; analytic occupancy map, not SLAM',
        spawn=dict(x=-3,y=-2,yaw=0),boxes=[dict(zip(('name','x','y','z','width','depth','height','color'),b)) for b in boxes],points=points),indent=2),encoding='utf-8')
    print(destination)


if __name__=='__main__':
    build(window_state=os.environ.get('WINDOW_STATE','closed'))
