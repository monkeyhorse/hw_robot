import {RiskControls,normalRisks} from './RiskControls';
import React,{useEffect,useState} from 'react';
export type PresetValues={window:'closed'|'open';lamp:'off'|'on';occlusion:'none'|'primary';extended?:{[key:string]:string}};
export type PresetState={values:PresetValues;revision:number;applied:boolean;status:string;updated_at:number|null};
type Policy={window:'closed'|'open';lamp:'off'|'on'};
export type SavedPreset={name:string;values:PresetValues;policy:Policy;updated_at:number};
type Props={preset?:PresetState;savedPresets?:SavedPreset[];disabled:boolean;ready:boolean;onCommand:(url:string,body:object)=>Promise<boolean>;onRun:(policy:Policy,revision:number,stopOnRisk:boolean,humanObservation:string)=>Promise<void>};
export function PresetPanel({preset,savedPresets=[],disabled,ready,onCommand,onRun}:Props){
 const humanObservation='virtual';
 const [stopOnRisk,setStopOnRisk]=useState(true);
 const [name,setName]=useState(''),[selected,setSelected]=useState('');
 const saved=savedPresets.find(p=>p.name===selected);
 const [values,setValues]=useState<PresetValues>({window:'closed',lamp:'off',occlusion:'none',extended:{...normalRisks}});
 const [policy,setPolicy]=useState<Policy>({window:'closed',lamp:'off'});
 useEffect(()=>{if(preset)setValues({...preset.values,extended:preset.values.extended||{...normalRisks}})},[preset?.revision]);
 const same=!!preset&&(['window','lamp','occlusion'] as const).every(key=>values[key]===preset.values[key])&&Object.keys(normalRisks).every(key=>values.extended?.[key]===preset.values.extended?.[key]);
 const applying=preset?.status==='APPLYING';
 const canRun=ready&&!disabled&&!applying&&same&&!!preset?.applied;
 return <section className="panel preset-panel">
  <div className="panel-title"><h2>场景预设 → 全局巡检</h2><span>先设置世界，再让机器人独立观察</span></div>
  <div className="preset-content"><p>可配置六类风险。窗户和灯具由相机规则判断；新增对象由独立虚拟观测记录反馈，报告保留来源。</p>
   <div className="preset-library"><h3>我的场景方案</h3><p>保存实际状态和巡检标准。加载只填写下方设置，随后仍需应用到 Gazebo。</p>
    <label>已保存方案<select aria-label="已保存方案" value={selected} disabled={disabled||applying} onChange={e=>setSelected(e.target.value)}><option value="">请选择方案</option>{savedPresets.map(p=><option key={p.name} value={p.name}>{p.name}</option>)}</select></label>
    <button disabled={disabled||applying||!saved} onClick={()=>{if(saved){setValues({...saved.values,extended:saved.values.extended||{...normalRisks}});setPolicy({...saved.policy});setName(saved.name)}}}>加载到设置</button>
    <button disabled={disabled||!saved} onClick={async()=>{if(saved&&await onCommand('/api/presets/delete',{name:saved.name}))setSelected('')}}>删除所选方案</button>
    <label>方案名称<input aria-label="方案名称" maxLength={60} value={name} disabled={disabled} onChange={e=>setName(e.target.value)}/></label>
    <button disabled={disabled||applying||!name.trim()} onClick={()=>onCommand('/api/presets/save',{name:name.trim(),values,policy})}>{savedPresets.some(p=>p.name===name.trim())?'覆盖同名方案':'保存当前方案'}</button>
   </div>
   <div className="preset-quick"><button disabled={disabled||applying} onClick={()=>setValues({...values,window:'closed',lamp:'off',occlusion:'none'})}>全部关闭</button><button disabled={disabled||applying} onClick={()=>setValues({...values,window:'open',lamp:'on',occlusion:'none'})}>开窗＋开灯</button><button disabled={disabled||applying} onClick={()=>setValues({...values,window:'open',lamp:'on',occlusion:'primary'})}>开窗＋开灯＋遮挡</button></div>
   <div className="preset-columns"><div><h3>1. 仿真中的实际状态</h3><label>客厅窗户<select aria-label="预设窗户状态" disabled={disabled||applying} value={values.window} onChange={e=>setValues({...values,window:e.target.value as PresetValues['window']})}><option value="closed">关闭</option><option value="open">打开</option></select></label><label>走廊灯具<select aria-label="预设灯具状态" disabled={disabled||applying} value={values.lamp} onChange={e=>setValues({...values,lamp:e.target.value as PresetValues['lamp']})}><option value="off">关闭</option><option value="on">开启</option></select></label><label>窗前遮挡<select aria-label="预设遮挡状态" disabled={disabled||applying} value={values.occlusion} onChange={e=>setValues({...values,occlusion:e.target.value as PresetValues['occlusion']})}><option value="none">无遮挡</option><option value="primary">遮挡主观察位，备用观察位可复核</option></select></label></div>
   <div><h3>2. 本次巡检判定标准</h3><label>窗户应当<select aria-label="窗户巡检标准" disabled={disabled} value={policy.window} onChange={e=>setPolicy({...policy,window:e.target.value as Policy['window']})}><option value="closed">保持关闭</option><option value="open">保持打开</option></select></label><label>灯具应当<select aria-label="灯具巡检标准" disabled={disabled} value={policy.lamp} onChange={e=>setPolicy({...policy,lamp:e.target.value as Policy['lamp']})}><option value="off">保持关闭</option><option value="on">保持开启</option></select></label><p className="preset-explain">预设用来改变三维模型；判定标准只定义什么算异常。窗户／灯具检测器读取相机，其他对象读取独立虚拟观测，不读取预设请求。</p></div></div>
   <RiskControls values={values.extended||normalRisks} disabled={disabled||applying} onChange={extended=>setValues({...values,extended})}/>
   <div className="preset-library"><label><input type="checkbox" aria-label="环境风险停止模式" checked={stopOnRisk} disabled={disabled} onChange={e=>setStopOnRisk(e.target.checked)}/>环境风险停止模式（推荐）</label><p>{stopOnRisk?'优先检查燃气和烟雾；报警、失联或无法确认时停止后续巡检，等待人工确认。':'继续巡检演示模式：记录风险后仍完成全局路线，仅用于受控仿真展示。'}</p><p>此功能在观察点取得观测后生效；不是全程环境监测，也不是自主撤离或硬件急停。</p></div>
   <div className="preset-library"><h3>人员观测来源：仿真状态反馈</h3><p>Gazebo 仅验证场景、移动巡检、虚拟状态、告警与报告流程。真实视觉模型在电脑端使用真实图片和摄像头独立验证，不在简化人偶上评价识别效果。</p></div>
   <div className="preset-actions"><button className="primary" disabled={disabled||!ready||applying} onClick={()=>onCommand('/api/preset',values)}>{applying?'正在应用预设…':'① 应用到 Gazebo'}</button><button className="primary" disabled={!canRun} onClick={()=>onRun(policy,preset!.revision,stopOnRisk,humanObservation)}>② 开始全局巡检</button><span>{!ready?'请先在实时控制中启动仿真':!same?'预设已修改，请先应用':preset?.applied?'已应用到当前世界，可先在 Ubuntu 查看':'尚未应用到当前世界'}</span></div>
   <p className="preset-route">巡检顺序：客厅窗户（检测／必要时复核） → 卧室（老人／儿童） → 走廊（灯、门、人员、障碍） → 厨房（电器、燃气／烟雾）。风险停止模式优先检查燃气／烟雾；未实现自主撤离。</p>
  </div>
 </section>
}
