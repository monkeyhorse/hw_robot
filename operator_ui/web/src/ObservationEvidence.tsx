import React from 'react';
type Observation={view:string;image_path?:string;detection?:null|{state?:string;confidence:number;method?:string}};
export function ObservationEvidence({taskId,observations}:{taskId:string;observations:Observation[]}){
  return <div className="observation-grid">{observations.map((observation,index)=>{
    const name=observation.image_path?.split(/[\\/]/).pop();
    if(!name)return null;
    return <figure key={index}><a href={`/artifacts/${encodeURIComponent(taskId)}/camera/${encodeURIComponent(name)}`} target="_blank" rel="noreferrer"><img alt={observation.view==='review'?'备用观察位复核图像':'首次观察图像'} src={`/artifacts/${encodeURIComponent(taskId)}/camera/${encodeURIComponent(name)}`}/></a><figcaption>{observation.view==='review'?'备用观察位复核':'首次观察'} · {observation.detection?.state||'已采集'}{observation.detection?.method==='gazebo_virtual_sensor_rules'&&<span> · 虚拟观测（非视觉识别） <a href={`/artifacts/${encodeURIComponent(taskId)}/camera/${encodeURIComponent(name)}.sensor.json`} target="_blank" rel="noreferrer">查看原始传感器记录</a></span>}{['opencv_zoo_mediapipe_onnx_cpu','yolov8_onnx_cpu'].includes(observation.detection?.method||'')&&<span> · 真实图像模型（身份／跌倒未确认） <a href={`/artifacts/${encodeURIComponent(taskId)}/camera/${encodeURIComponent(name)}.vision.json`} target="_blank" rel="noreferrer">原始关键点</a> · <a href={`/artifacts/${encodeURIComponent(taskId)}/camera/${encodeURIComponent(name)}.vision.jpg`} target="_blank" rel="noreferrer">可视化</a></span>}</figcaption></figure>
  })}</div>
}
