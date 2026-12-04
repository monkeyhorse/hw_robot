import React from 'react';
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {renderToString} from 'react-dom/server';
import {App,type Snapshot} from './App';
import {ObservationEvidence} from './ObservationEvidence';
import {PresetPanel} from './PresetPanel';

function snapshot():Snapshot{return {
  world:{state:'READY'},tasks:[],current:{id:'starting',scenario:'window_open',status:'CHECKING',started:1,ended:null,error:null},
  telemetry:{state:'CHECKING',pose:null,image_age_seconds:null,navigation:[],path:[],history:[]},
  events:[],scenarios:{executable:[],coverage:[]},server_time:1
}}
test('starting task with explicit null camera age and null TF pose renders waiting state',()=>{
  const html=renderToString(<App initialSnapshot={snapshot()}/>);
  assert.ok(html.includes('等待相机数据'));
  assert.ok(html.includes('检查定位'));
  assert.ok(html.includes('—, —'));
});
test('missing sensor values and non-finite values do not crash the display',()=>{
  for(const telemetry of [{},{image_age_seconds:undefined},{image_age_seconds:NaN,pose:{x:NaN,y:0,yaw:0}}]){
    const state=snapshot();state.telemetry=telemetry;
    assert.ok(renderToString(<App initialSnapshot={state}/>).includes('等待相机数据'));
  }
});
test('zero camera age is a valid measurement and not treated as missing',()=>{
  const state=snapshot();state.telemetry={image_age_seconds:0,pose:{x:0,y:0,yaw:0}};
  const html=renderToString(<App initialSnapshot={state}/>);
  assert.ok(html.includes('帧龄 0.0 s'));
  assert.ok(html.includes('0.00, 0.00'));
});
test('review evidence shows separate real camera files for both views',()=>{
  const html=renderToString(<ObservationEvidence taskId="task" observations={[
    {view:'primary',image_path:'/camera/first.jpg',detection:{state:'UNCERTAIN',confidence:0}},
    {view:'review',image_path:'/camera/second.jpg',detection:{state:'ABNORMAL',confidence:.9}}
  ]}/>);
  assert.ok(html.includes('/artifacts/task/camera/first.jpg'));
  assert.ok(html.includes('/artifacts/task/camera/second.jpg'));
  assert.ok(html.includes('UNCERTAIN')&&html.includes('ABNORMAL'));
});
test('preset controls distinguish actual world settings from inspection policy',()=>{
  const html=renderToString(<PresetPanel ready={true} disabled={false}
    preset={{values:{window:'open',lamp:'on',occlusion:'primary'},revision:2,applied:true,status:'APPLIED',updated_at:1}}
    onCommand={async()=>true} onRun={async()=>{}}/>);
  assert.ok(html.includes('仿真中的实际状态'));
  assert.ok(html.includes('本次巡检判定标准'));
  assert.ok(html.includes('应用到 Gazebo'));
  assert.ok(html.includes('开始全局巡检'));
});

test('extended presets expose all risk controls and explain virtual evidence',()=>{
  const html=renderToString(<PresetPanel ready={true} disabled={false} onCommand={async()=>true} onRun={async()=>{}}/>);
  for(const label of ['入户门','厨房电器','燃气虚拟传感器','烟雾虚拟传感器','地面障碍','来访人员','老人模型','儿童模型']) assert.ok(html.includes(label));
  assert.ok(html.includes('不是视觉模型识别'));
  const evidence=renderToString(<ObservationEvidence taskId="task" observations={[{view:'primary',image_path:'/camera/virtual.jpg',detection:{state:'ABNORMAL',confidence:1,method:'gazebo_virtual_sensor_rules'}}]}/>);
  assert.ok(evidence.includes('virtual.jpg.sensor.json'));
  assert.ok(evidence.includes('非视觉识别'));
});

test('risk halt keeps report and explicitly lists uninspected points',()=>{
  const data=JSON.parse(JSON.stringify(snapshot())) as Snapshot;
  data.current={id:'halt-task',scenario:'global_patrol',status:'HALTED',started:1,ended:2,error:null};
  data.tasks=[data.current];
  data.telemetry={state:'HALTED',stop_confirmed:true,risk_response:{reason:'sensor offline',point_id:'risk_gas',pending_points:['risk_smoke'],stop_confirmed:true}};
  const html=renderToString(<App initialSnapshot={data}/>);
  assert.ok(html.includes('因风险停止'));
  assert.ok(html.replace(/<!--.*?-->/g,'').includes('未检查 1 项'));
  assert.ok(html.includes('未检查项不能视为正常'));
  const panel=renderToString(<PresetPanel ready={true} disabled={false} onCommand={async()=>true} onRun={async()=>{}}/>);
  assert.ok(panel.includes('环境风险停止模式'));
});


test('person image mode and virtual feedback stay visibly separate',()=>{
  const html=renderToString(<PresetPanel ready={true} disabled={false} onCommand={async()=>true} onRun={async()=>{}}/>);
  assert.ok(html.includes('人员观测来源'));
  assert.ok(html.includes('仿真状态反馈'));
  assert.ok(html.includes('电脑端')); 
  assert.ok(!html.includes('yolo_edge'));
  assert.ok(!html.includes('yolo_enhanced'));
  assert.ok(html.includes('不在简化人偶上评价识别效果'));
  const evidence=renderToString(<ObservationEvidence taskId="vision" observations={[{view:'primary',image_path:'/camera/person.jpg',detection:{state:'UNCERTAIN',confidence:.9,method:'opencv_zoo_mediapipe_onnx_cpu'}}]}/>);
  assert.ok(evidence.includes('person.jpg.vision.json'));
  assert.ok(evidence.includes('真实图像模型'));
});
