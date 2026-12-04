import React from 'react';
export const riskOptions:{[key:string]:{label:string;states:[string,string][]}}={
 door:{label:'入户门',states:[['closed','关闭'],['open','打开']]},
 appliance:{label:'厨房电器',states:[['off','关闭'],['on','开启']]},
 gas:{label:'燃气虚拟传感器',states:[['normal','正常'],['leak','泄漏模拟'],['offline','失联']]},
 smoke:{label:'烟雾虚拟传感器',states:[['clear','正常'],['smoke','烟雾报警模拟'],['steam','蒸汽干扰'],['offline','失联']]},
 obstacle:{label:'地面障碍',states:[['clear','通道畅通'],['object','放置障碍物']]},
 visitor:{label:'来访人员',states:[['none','无人'],['authorized','模拟已授权'],['unknown','身份未知']]},
 elder:{label:'老人模型',states:[['upright','站立'],['lying','床上休息'],['fallen','地面躺卧（疑似跌倒）']]},
 child:{label:'儿童模型',states:[['safe','安全区域'],['danger','进入厨房危险区']]}
};
export const normalRisks=Object.fromEntries(Object.entries(riskOptions).map(([key,v])=>[key,v.states[0][0]]));
export const abnormalRisks={door:'open',appliance:'on',gas:'leak',smoke:'smoke',obstacle:'object',visitor:'unknown',elder:'fallen',child:'danger'};
export function RiskControls({values,onChange,disabled}:{values:{[key:string]:string};onChange:(v:{[key:string]:string})=>void;disabled:boolean}){
 return <div className="preset-library"><h3>六类家庭风险场景</h3><p>下列状态通过 Gazebo 实体与虚拟传感器反馈验证流程，不是视觉模型识别。人员授权为模拟标记；老人状态仅使用短时持续模型姿态；燃气及烟雾不是真实测量。</p>
 <button disabled={disabled} onClick={()=>onChange({...normalRisks})}>其余场景全部正常</button><button disabled={disabled} onClick={()=>onChange({...abnormalRisks})}>其余场景组合异常</button>
 {Object.entries(riskOptions).map(([key,option])=><label key={key}>{option.label}<select aria-label={option.label} value={values[key]} disabled={disabled} onChange={e=>onChange({...values,[key]:e.target.value})}>{option.states.map(([value,text])=><option key={value} value={value}>{text}</option>)}</select></label>)}</div>
}
