import cases from './task-cases.json';

export const taskCases = cases;

export function caseFiles(taskCase){
 return taskCase.files.map(({name,type,content,fixture})=>{
  if(fixture!=='tone')return new File([content],name,{type});
  const rate=16000, samples=rate*2;
  const buffer=new ArrayBuffer(44+samples*2), wav=new DataView(buffer);
  const write=(offset,text)=>[...text].forEach((letter,index)=>wav.setUint8(offset+index,letter.charCodeAt(0)));
  write(0,'RIFF');wav.setUint32(4,36+samples*2,true);write(8,'WAVE');write(12,'fmt ');
  wav.setUint32(16,16,true);wav.setUint16(20,1,true);wav.setUint16(22,1,true);wav.setUint32(24,rate,true);
  wav.setUint32(28,rate*2,true);wav.setUint16(32,2,true);wav.setUint16(34,16,true);write(36,'data');
  wav.setUint32(40,samples*2,true);
  for(let index=0;index<samples;index++){
   wav.setInt16(44+index*2,Math.round(6000*Math.sin(2*Math.PI*330*index/rate)),true);
  }
  return new File([buffer],name,{type});
 });
}
