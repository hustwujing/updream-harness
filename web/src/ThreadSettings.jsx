import {useRef} from 'react';
import {createPortal} from 'react-dom';
import {LockKeyhole,Settings,X} from 'lucide-react';
import './thread-settings.css';

export default function ThreadSettings({harness,running,children}){
 const panel=useRef(null);
 function open(event){
  const rect=event.currentTarget.getBoundingClientRect();
  panel.current.style.setProperty('--gear-right',Math.max(12,window.innerWidth-rect.right)+'px');
  panel.current.style.setProperty('--gear-bottom',rect.bottom+8+'px');
  panel.current.showModal();
 }
 return <>
  <button type="button" className="icon-button thread-settings-trigger" title="会话配置"
   aria-label="会话配置" aria-haspopup="dialog" onClick={open}><Settings size={16}/></button>
  {createPortal(<dialog className="thread-settings" aria-label="会话配置" ref={panel}
   onClick={event=>{if(event.target===event.currentTarget)panel.current.close()}}>
   <div className="thread-settings-body">
    <header><b>会话配置</b><button className="icon-button" type="button" aria-label="关闭会话配置"
     onClick={()=>panel.current.close()}><X size={17}/></button></header>
    <div className="thread-config">
     <span>Harness</span><strong>{harness}<LockKeyhole size={13} aria-label="当前会话固定"/></strong>
     {children}
    </div>
    <small>{running?'任务执行中，结束后可调整配置':'模型和推理强度的更改将在下一轮生效'}</small>
   </div>
  </dialog>,document.body)}
 </>;
}
