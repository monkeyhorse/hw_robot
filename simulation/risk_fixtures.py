"""Declarative Gazebo-only risk fixtures; no inference from requested presets."""
from xml.sax.saxutils import escape

# Fixture states are deliberately observable model poses, not camera inference.
OPTIONS = {
 'door': ('closed','open'), 'appliance': ('off','on'),
 'gas': ('normal','leak','offline'), 'smoke': ('clear','smoke','steam','offline'),
 'obstacle': ('clear','object'), 'visitor': ('none','authorized','unknown'),
 'elder': ('upright','lying','fallen'), 'child': ('safe','danger'),
}
LABELS = {'door':'入户门','appliance':'厨房电器','gas':'燃气虚拟传感器','smoke':'烟雾虚拟传感器',
          'obstacle':'地面障碍','visitor':'来访人员','elder':'老人状态','child':'儿童区域'}
DEFAULTS = {key: states[0] for key,states in OPTIONS.items()}
# x,y,z,width,depth,height,color; placed away from fixed navigation goals.
ASSETS = {
 'door':(1.1,-3.9,1.,1.1,.06,2.,'.48 .24 .10'),
 'appliance':(4.20,2.55,1.12,.6,.6,.3,'.9 .3 .05'),
 'gas':(4.1,3.4,1.5,.22,.22,.22,'.2 .8 .3'),
 'smoke':(4.,2.7,1.7,.8,.8,.7,'.5 .5 .5'),
 'obstacle':(1.,0.,.18,.45,.5,.36,'.8 .35 .15'),
 'visitor':(3.9,-1.0,.9,.4,.35,1.5,'.65 .2 .7'),
 'elder':(-3.4,2.65,.9,.4,.3,1.5,'.1 .6 .4'),
 'child':(-1.45,2.5,.55,.28,.28,.9,'.9 .65 .1'),
}


def validate_extended(raw):
    if not isinstance(raw,dict) or set(raw)!=set(OPTIONS):
        raise ValueError('Extended scenario must contain exactly: '+', '.join(OPTIONS))
    if any(not isinstance(raw[k],str) or raw[k] not in states for k,states in OPTIONS.items()):
        raise ValueError('Unsupported extended scenario state')
    return dict(raw)


def fixture_pose(key,state):
    x,y,z,*_=ASSETS[key]
    yaw=0.;pitch=0.
    if key=='door' and state=='open':x,y,yaw=1.65,-3.35,1.57079632679
    if key in ('appliance','gas','smoke'):
        # Sensor proxies: measured height encodes an explicit synthetic channel.
        z=ASSETS[key][2]+OPTIONS[key].index(state)*.35
    if key=='smoke' and state in ('clear','offline'):z=-10. if state=='clear' else -11.
    if key=='elder' and state=='lying':x,y=-4.1,2.7
    if (key=='obstacle' and state=='clear') or (key=='visitor' and state=='none'):z=-10.
    if key=='visitor' and state=='authorized':yaw=1.57079632679
    if key=='elder' and state in ('lying','fallen'):
        pitch=1.57079632679;z=.95 if state=='lying' else .24
    if key=='child' and state=='danger':x,y=3.6,1.55
    return (x,y,z,0.,pitch,yaw)


def risk_models():
    result=[]
    for key,asset in ASSETS.items():
        x,y,z,w,d,h,color=asset
        pose=' '.join(map(str,fixture_pose(key,DEFAULTS[key])))
        if key in ('visitor','elder','child'):
            # Simple articulated mannequin: torso, head, two arms, two legs.
            parts=[('torso',(0,0,0),(w,d,h*.45)),('head',(0,0,h*.36),(w*.65,d*.7,h*.2)),
                   ('leg1',(-w*.25,0,-h*.35),(w*.32,d*.7,h*.3)),('leg2',(w*.25,0,-h*.35),(w*.32,d*.7,h*.3)),
                   ('arm1',(-w*.7,0,0),(w*.25,d*.6,h*.4)),('arm2',(w*.7,0,0),(w*.25,d*.6,h*.4))]
        elif key=='smoke':
            parts=[('cloud1',(0,0,0),(.65,.65,.65)),('cloud2',(.25,.12,.2),(.6,.6,.6)),('cloud3',(-.2,-.15,.15),(.55,.55,.55))]
        else:parts=[('body',(0,0,0),(w,d,h))]
        visuals=[]
        for name,offset,size in parts:
            geom='<geometry><box><size>'+ ' '.join(map(str,size))+'</size></box></geometry>'
            if key=='smoke' or name=='head':
                geom=f'<geometry><sphere><radius>{size[0]/2}</radius></sphere></geometry>'
            visuals.append(f'<visual name="{name}"><pose>'+ ' '.join(map(str,offset))+f' 0 0 0</pose>{geom}<material><ambient>{color} 1</ambient><diffuse>{color} 1</diffuse></material></visual>')
            if key in ('door','obstacle'):
                visuals.append(f'<collision name="{name}">{geom}</collision>')
        result.append(f'<model name="risk_{escape(key)}"><static>true</static><pose>{pose}</pose><link name="body">'+''.join(visuals)+'</link></model>')
    return ''.join(result)
