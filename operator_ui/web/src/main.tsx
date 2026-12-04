import React from 'react';
import {createRoot} from 'react-dom/client';
import {App} from './App';
import './style.css';

class DisplayBoundary extends React.Component<React.PropsWithChildren,{failed:boolean;message:string}>{
  state={failed:false,message:''};
  static getDerivedStateFromError(){return {failed:true,message:''}}
  componentDidCatch(error:Error){
    console.error('Operator display failed',error);
    (window as unknown as {reportOperatorError?:(e:Error)=>void}).reportOperatorError?.(error);
  }
  async cancel(){
    try{
      const response=await fetch('/api/state');
      if(!response.ok)throw new Error('无法连接控制服务');
      const data=await response.json();
      if(!data.current||data.current.ended){this.setState({message:'当前没有运行中的任务。'});return}
      const result=await fetch(`/api/tasks/${encodeURIComponent(data.current.id)}/cancel`,{method:'POST'});
      if(!result.ok)throw new Error('取消未成功提交，请检查控制服务');
      this.setState({message:'取消请求已提交，请重新加载后查看停止结果。'});
    }catch(error){this.setState({message:String(error)})}
  }
  render(){
    if(this.state.failed)return <main style={{margin:'40px auto',width:'90%',maxWidth:800}} role="alert">
      <h1>界面显示出现异常</h1><p>后台任务可能仍在运行。可以重新加载界面，或提交取消请求。</p>
      <button onClick={()=>location.reload()}>重新加载界面</button>{' '}
      <button className="danger" onClick={()=>this.cancel()}>取消当前任务</button>
      <p role="status">{this.state.message}</p>
    </main>;
    return this.props.children;
  }
}
createRoot(document.getElementById('root')!).render(<DisplayBoundary><App/></DisplayBoundary>);
