import React, {useEffect, useState} from 'react';
import {ObservationEvidence} from './ObservationEvidence';
import {PresetPanel,type PresetState,type SavedPreset} from './PresetPanel';

type Scenario = {id:string;label:string;description:string;detector:string};
type Task = {id:string;scenario:string;status:string;started:number;ended:number|null;error:string|null};
type Event = {id:string;task_id:string;acknowledged_at:number|null;payload:{point_id:string;status:string;note:string;image_source:string;event_id:string;observations:Array<{view:string;detection:null|{method:string;confidence:number}}>}};
type Record = {path:number[][];goal:number[]};
type Telemetry = {state?:string;pose?:{x:number;y:number;yaw:number}|null;path?:number[][];navigation?:Record[];preview?:string;updated_at?:number;image_age_seconds?:number|null;history?:Array<{state:string;at:number}>;targets?:Array<{id:string;x:number;y:number}>;error?:string;report?:string;stop_confirmed?:boolean;stop_error?:string;cleanup_error?:string;risk_response?:null|{reason:string;point_id:string;pending_points:string[];stop_confirmed:boolean}};
export type Snapshot = {world:{state:string};tasks:Task[];current:Task|null;telemetry:Telemetry;events:Event[];scenarios:{executable:Scenario[];coverage:Array<{id:string;label:string;status:string;detail:string}>};server_time:number;preset?:PresetState;saved_presets?:SavedPreset[];vision_report?:boolean;yolo_report?:boolean;simulation_report?:boolean};
type Layout = {boxes:Array<{name:string;x:number;y:number;width:number;depth:number}>};
const labels:{[key:string]:string}={STOPPED:'未启动',STARTING:'启动中',READY:'已就绪',REPOSITIONING:'移动到巡检起点',CHECKING:'检查定位',NAVIGATING:'导航中',OBSERVING:'观察中',REVIEWING:'主动复核',RECORDING:'记录事件',REPORTING:'生成报告',HALTED:'因风险停止',COMPLETED:'已完成',FAILED:'失败',CANCELLING:'正在停止',CANCELLED:'已取消',NORMAL:'正常',ABNORMAL:'异常',UNCERTAIN:'待复核',COLLECTED:'已采集'};
const terminal = new Set(['COMPLETED','FAILED','CANCELLED','HALTED']);
const text = (value:string) => labels[value] || value;
const clock = (value:number) => new Date(value*1000).toLocaleTimeString('zh-CN',{hour12:false});
const file = (task:string,path:string) => `/artifacts/${encodeURIComponent(task)}/${path}`;

export function App({initialSnapshot=null}:{initialSnapshot?:Snapshot|null}={}){
  const [data,setData]=useState<Snapshot|null>(initialSnapshot),[layout,setLayout]=useState<Layout|null>(null);
  const [connected,setConnected]=useState(false),[scenario,setScenario]=useState('window_open');
  const [message,setMessage]=useState(''),[busy,setBusy]=useState(false),[tab,setTab]=useState('live');
  useEffect(()=>{
    fetch('/api/layout').then(r=>r.json()).then(setLayout).catch(()=>{});
    let stopped=false,timer:ReturnType<typeof setTimeout>,socket:WebSocket;
    const connect=()=>{
      socket=new WebSocket(`${location.protocol==='https:'?'wss':'ws'}://${location.host}/ws`);
      socket.onopen=()=>setConnected(true);
      socket.onmessage=e=>{try{setData(JSON.parse(e.data))}catch{setMessage('Invalid status data; waiting for next update.')}};
      socket.onclose=()=>{setConnected(false);if(!stopped)timer=setTimeout(connect,2000)};
      socket.onerror=()=>socket.close();
    };connect();return()=>{stopped=true;clearTimeout(timer);socket.close()};
  },[]);
  const command=async(url:string,body?:object)=>{
    setBusy(true);setMessage('');
    try{const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined});const v=await r.json();if(!r.ok)throw new Error(v.detail||'操作失败');setMessage('操作已提交，等待服务反馈。');return true}
    catch(e){setMessage(String(e));return false}finally{setBusy(false)}
  };
  const current=data?.current, telemetry=data?.telemetry||{}, status=current?.status||'IDLE';
  const running=!!current&&!current.ended&&!terminal.has(status), world=data?.world.state||'STOPPED';
  const events=(data?.events||[]).filter(e=>e.task_id===current?.id);
  const alerts=events.filter(e=>e.payload.status==='ABNORMAL'||e.payload.status==='UNCERTAIN');
  const frameAge=typeof telemetry.image_age_seconds==='number'&&Number.isFinite(telemetry.image_age_seconds)?telemetry.image_age_seconds:null;
  const stale=!connected||!current||!!current.ended||frameAge===null||frameAge>3;
  const selected=data?.scenarios.executable.find(s=>s.id===scenario);
  const paths=[...(telemetry.navigation||[]).map(n=>n.path),telemetry.path||[]];
  const point=(x:number,y:number)=>`${(x+5.5)*100},${(4.5-y)*100}`;
  const pose=telemetry.pose&&[telemetry.pose.x,telemetry.pose.y,telemetry.pose.yaw].every(v=>typeof v==='number'&&Number.isFinite(v))?telemetry.pose:null;
  return <div className="shell">
    <aside><a className="brand" href="/">H<span>G</span><small>HOMEGUARD</small></a><div className="side-label">家庭安全巡检</div>
      <nav>{[['live','◉','实时控制'],['preset','◈','场景预设'],['vision','◎','视觉实验'],['coverage','▦','场景与进度'],['history','◷','任务记录']].map(([id,icon,name])=><button className={tab===id?'active':''} onClick={()=>setTab(id)} key={id}><span>{icon}</span>{name}</button>)}</nav>
      <div className="side-bottom"><i className={connected?'dot':'dot off'}/>{connected?'控制服务已连接':'连接中断，正在重连'}<small>ROS 2 Humble · Gazebo<br/>合成场景验证环境</small></div>
    </aside>
    <main><header><div><div className="eyebrow">ROBOTICS / SAFETY LAB</div><h1>{tab==='live'?'家庭巡检控制台':tab==='preset'?'场景预设与全局巡检':tab==='vision'?'真实图像模型实验':tab==='coverage'?'场景覆盖与验证进度':'任务与证据记录'}</h1><p>观察、判断、反馈，让每一次巡检有据可查。</p></div><span className={'connection '+(connected?'':'bad')}>{connected?'● 实时连接':'● 离线'}</span></header>
      {message&&<div className="notice" role="status">{message}<button onClick={()=>setMessage('')}>×</button></div>}
      {tab==='live'&&<>
        <section className="controls panel"><div className="world"><span className="eyebrow">SIMULATION</span><strong>家庭世界 <em className={world==='READY'?'green':''}>{text(world)}</em></strong><small>启动后等待机器人和导航服务就绪</small></div>
          <button disabled={busy||running||world==='STARTING'||world==='READY'||!connected} onClick={()=>command('/api/world/start')}>启动仿真</button>
          <button disabled={busy||running||world==='STOPPED'||!connected} onClick={()=>command('/api/world/stop')}>停止仿真</button>
          <div className="divider"/><label>巡检场景<select value={scenario} disabled={running||busy} onChange={e=>setScenario(e.target.value)}>{data?.scenarios.executable.filter(s=>s.id!=='global_patrol').map(s=><option value={s.id} key={s.id}>{s.label}</option>)}</select></label>
          <button className="primary" disabled={busy||running||world!=='READY'||!connected} onClick={()=>command('/api/tasks',{scenario})}>▶ 开始巡检</button>
          <button className="danger" disabled={busy||!running||status==='CANCELLING'||!connected} onClick={()=>command(`/api/tasks/${current!.id}/cancel`)}>■ 取消并停止</button>
        </section>
        <div className="preset-link"><button onClick={()=>setTab('preset')}>场景预设与全局巡检 →</button><span>需要组合窗户与灯具状态？先预设，再巡检。</span></div>
        <div className="metric-row"><div><small>当前任务</small><strong>{text(status==='IDLE'?'等待任务':status)}</strong><span>{current?clock(current.started):'请选择场景并启动'}</span></div><div><small>本次观察</small><strong>{events.length.toString().padStart(2,'0')} <b>条</b></strong><span>{data?.scenarios.executable.find(s=>s.id===current?.scenario)?.detector||selected?.detector||'相机与传感器证据'}</span></div><div><small>风险事件</small><strong className={alerts.length?'red':''}>{alerts.length.toString().padStart(2,'0')} <b>条</b></strong><span>异常与无法确认分别保留</span></div><div><small>机器人位置 / m</small><strong>{pose?`${pose.x.toFixed(2)}, ${pose.y.toFixed(2)}`:'—, —'}</strong><span>{telemetry.stop_confirmed?'已完成停止调用':'地图坐标系 TF 测量'}</span></div></div>
        <div className="visual-grid"><section className="panel map-panel"><div className="panel-title"><h2>家庭地图与实测轨迹</h2><span>10 × 8 m</span></div><div className="map-wrap"><svg viewBox="0 0 1100 900" aria-label="家庭导航地图"><rect width="1100" height="900" fill="#f6f7f7"/>{layout?.boxes.map(b=><rect key={b.name} x={(b.x+5.5-b.width/2)*100} y={(4.5-b.y-b.depth/2)*100} width={b.width*100} height={b.depth*100} rx={b.name.includes('wall')?0:5} fill={/wall|partition|centre/.test(b.name)?'#40545c':'#c5c8bb'}/>)}<text x="150" y="790">客厅</text><text x="260" y="130">卧室</text><text x="730" y="145">厨房</text><text x="720" y="520">通道 / 餐区</text>{paths.map((p,i)=><polyline key={i} points={p.map(([x,y])=>point(x,y)).join(' ')} fill="none" stroke={['#098d7e','#d99840','#6576ad'][i%3]} strokeWidth="7" strokeLinecap="round" strokeLinejoin="round"/>)}{telemetry.targets?.map((p,i)=><g key={p.id}><circle cx={(p.x+5.5)*100} cy={(4.5-p.y)*100} r="15" fill="white" stroke="#0d8075" strokeWidth="4"/><text x={(p.x+5.5)*100+23} y={(4.5-p.y)*100+7}>{i+1}</text></g>)}{pose&&<g transform={`translate(${point(pose.x,pose.y)}) rotate(${-pose.yaw*180/Math.PI})`}><circle r="23" fill="#075b58" stroke="white" strokeWidth="5"/><path d="M14,-7 L32,0 L14,7" fill="#f5b258"/></g>}</svg></div><div className="caption"><span><i className="line"/> TF 采样轨迹</span><span>地图由模型生成，非 SLAM 实测</span></div></section>
        <section className="panel camera-panel"><div className="panel-title"><h2>机器人相机</h2><span className={stale?'tag muted':'tag'}>{stale?'快照 / 暂无新帧':'LIVE'}</span></div><div className="camera">{current&&telemetry.preview?<img alt="机器人最新相机图像" src={file(current.id,telemetry.preview)+`?t=${telemetry.updated_at||0}`}/>:<div className="camera-empty"><span>◎</span><p>启动巡检后显示实时图像</p><small>实际来自 Gazebo 机器人相机话题</small></div>}</div><div className="camera-info"><span>RGB CAMERA</span><small>{frameAge!==null?`${current?.ended?'结束时帧龄':'帧龄'} ${frameAge.toFixed(1)} s`:'等待相机数据'}</small></div><div className="stage"><h3>任务进度</h3><div className="stage-list">{(telemetry.history||[]).slice(-5).map((h,i)=><div key={i}><i/>{text(h.state)}<time>{clock(h.at)}</time></div>)}{!telemetry.history?.length&&<p>启动 → 定位检查 → 导航 → 观察 → 反馈</p>}</div></div></section></div>
        {(current?.error||telemetry.stop_error||telemetry.cleanup_error)&&<div className="failure">任务反馈：{telemetry.stop_error||telemetry.cleanup_error||current?.error}</div>}
        <section className="panel events"><div className="panel-title"><h2>观察与风险反馈 <span className="count">{events.length}</span></h2>{current&&telemetry.report&&<a href={file(current.id,telemetry.report)} target="_blank" rel="noreferrer">打开完整报告 ↗</a>}</div>{!events.length?<div className="empty">等待观察事件。尚未检查的目标不会显示为正常。</div>:events.map(e=><article key={e.id}><div className={'event-icon '+e.payload.status.toLowerCase()}>{e.payload.status==='ABNORMAL'?'!':e.payload.status==='NORMAL'?'✓':'◉'}</div><div className="event-body"><strong>{e.payload.point_id}<em>{text(e.payload.status)}</em></strong><p>{e.payload.note}</p><small>{e.payload.observations.at(-1)?.detection?.method||'相机采集'} · {e.payload.image_source}</small><ObservationEvidence taskId={e.task_id} observations={e.payload.observations}/></div>{['ABNORMAL','UNCERTAIN'].includes(e.payload.status)&&<button disabled={!!e.acknowledged_at||busy} onClick={()=>command(`/api/events/${encodeURIComponent(e.id)}/ack`)}>{e.acknowledged_at?'已确认':'确认已查看'}</button>}</article>)}</section>
      </>}
      {telemetry.risk_response&&<section className="panel preset-library"><h2>风险处置记录</h2><p>{telemetry.risk_response.reason}</p><p>触发点：{telemetry.risk_response.point_id} · 停止调用：{telemetry.risk_response.stop_confirmed?'已确认':'未确认'}</p><p>未检查 {telemetry.risk_response.pending_points.length} 项：{telemetry.risk_response.pending_points.join('、')||'无'}。未检查项不能视为正常。</p></section>}
      {tab==='vision'&&<section className="panel preset-library"><h2>电脑端真实视觉验证</h2><p>Gazebo 场景流程与真实视觉分阶段验收。此服务不加载真实视觉模型。</p><p>仿真验收通过后，使用电脑端真实图片测试，再接入电脑摄像头录制检测、告警和报告。n／s 两套方案保留，最终按硬件实测选择部署。</p><p>历史公开样例属于模型运行实验，不代表家庭准确率。</p>{data?.yolo_report&&<p><a href="/artifacts/yolo-vision/report.html" target="_blank" rel="noreferrer">历史 YOLO 公开样例报告 ↗</a></p>}{data?.vision_report&&<p><a href="/artifacts/public-vision/report.html" target="_blank" rel="noreferrer">历史 MediaPipe 报告 ↗</a></p>}</section>}
      {tab==='preset'&&<PresetPanel savedPresets={data?.saved_presets} preset={data?.preset} disabled={busy||running||!connected} ready={world==='READY'} onCommand={command} onRun={async(policy,revision,stopOnRisk,humanObservation)=>{if(await command('/api/tasks',{scenario:'global_patrol',policy,preset_revision:revision,stop_on_risk:stopOnRisk,human_observation:humanObservation}))setTab('live')}}/>}
      {tab==='coverage'&&<>{data?.simulation_report&&<section className="panel"><h2>Gazebo 六类场景流程验收</h2><p>正常、异常、干扰及停止案例；仿真反馈不代表视觉准确率。</p><a href="/artifacts/simulation-acceptance/report.html" target="_blank" rel="noreferrer">打开逐项验收与原始证据 ↗</a></section>}<><div className="scope-note">六类需求按计划逐项验证。这里显示实际进度；“待实现”项目尚不能从界面运行。</div><div className="coverage-grid">{data?.scenarios.coverage.map((c,i)=><section className="panel" key={c.id}><div className="eyebrow">SCENARIO / 0{i+1}</div><h2>{c.label}</h2><span className={'tag '+(c.status==='待实现'?'muted':'')}>{c.status}</span><p>{c.detail}</p></section>)}</div></></>}
      {tab==='history'&&<section className="panel"><div className="panel-title"><h2>最近任务</h2><span>最多显示 30 次</span></div><div className="table-wrap"><table><thead><tr><th>开始时间</th><th>任务标识</th><th>场景</th><th>状态</th><th>证据</th></tr></thead><tbody>{data?.tasks.map(t=><tr key={t.id}><td>{clock(t.started)}</td><td><code>{t.id}</code></td><td>{data.scenarios.executable.find(s=>s.id===t.scenario)?.label||t.scenario}</td><td>{text(t.status)}</td><td>{(t.status==='COMPLETED'||t.status==='HALTED')?<a target="_blank" rel="noreferrer" href={file(t.id,t.scenario==='global_patrol'?'summary.html':'mission/report.html')}>报告 ↗</a>:<a target="_blank" rel="noreferrer" href={file(t.id,'worker.log')}>运行日志 ↗</a>}</td></tr>)}</tbody></table>{!data?.tasks.length&&<div className="empty">暂无任务记录</div>}</div></section>}
      <footer><span>HOMEGUARD / 移动感知 · 主动查证 · 证据反馈</span><span>仿真结果不代表真实家庭识别准确率</span></footer>
    </main></div>
}

