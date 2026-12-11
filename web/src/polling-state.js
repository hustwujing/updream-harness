export function preserveEqualRows(current,next){
 if(current===next)return current;
 if(current.length!==next.length)return next;
 for(let index=0;index<current.length;index++){
  if(JSON.stringify(current[index])!==JSON.stringify(next[index]))return next;
 }
 return current;
}
