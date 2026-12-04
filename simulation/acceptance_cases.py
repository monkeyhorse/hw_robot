"""Explicit engineering acceptance cases for the six supplied background scenarios."""
from copy import deepcopy

BASE={'window':'closed','lamp':'off','occlusion':'none','extended':{'door':'closed','appliance':'off','gas':'normal','smoke':'clear','obstacle':'clear','visitor':'authorized','elder':'lying','child':'safe'}}
POINTS=('living_window','risk_elder','risk_child','hall_lamp','risk_door','risk_visitor','risk_obstacle','risk_appliance','risk_gas','risk_smoke')

def cases():
    normal=deepcopy(BASE)
    abnormal={'window':'open','lamp':'on','occlusion':'primary','extended':{'door':'open','appliance':'on','gas':'leak','smoke':'smoke','obstacle':'object','visitor':'unknown','elder':'fallen','child':'danger'}}
    uncertain=deepcopy(BASE);uncertain['extended'].update(gas='offline',smoke='steam',visitor='none',elder='upright')
    allowed=deepcopy(BASE);allowed.update(window='open',lamp='on');allowed['extended'].update(smoke='offline')
    standard={'window':'closed','lamp':'off'}
    result=[
        dict(id='normal',preset=normal,policy=standard,stop_on_risk=False,terminal='COMPLETED',expected=dict.fromkeys(POINTS,'NORMAL')),
        dict(id='combined_anomalies_review',preset=abnormal,policy=standard,stop_on_risk=False,terminal='COMPLETED',expected=dict.fromkeys(POINTS,'ABNORMAL'),review=True),
        dict(id='offline_steam_no_visitor',preset=uncertain,policy=standard,stop_on_risk=False,terminal='COMPLETED',expected={**dict.fromkeys(POINTS,'NORMAL'),'risk_gas':'UNCERTAIN','risk_smoke':'UNCERTAIN'}),
        dict(id='allowed_on_smoke_offline',preset=allowed,policy={'window':'open','lamp':'on'},stop_on_risk=False,terminal='COMPLETED',expected={**dict.fromkeys(POINTS,'NORMAL'),'risk_smoke':'UNCERTAIN'}),
    ]
    for name,key,value,state in [('stop_gas_alarm','gas','leak','ABNORMAL'),('stop_gas_offline','gas','offline','UNCERTAIN'),('stop_smoke_alarm','smoke','smoke','ABNORMAL'),('stop_steam_unknown','smoke','steam','UNCERTAIN')]:
        preset=deepcopy(BASE);preset['extended'][key]=value
        expected={'risk_gas':state} if key=='gas' else {'risk_gas':'NORMAL','risk_smoke':state}
        result.append(dict(id=name,preset=preset,policy=standard,stop_on_risk=True,terminal='HALTED',expected=expected))
    return result
