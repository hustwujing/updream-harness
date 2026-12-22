export function preserveEqualRows(current,next){
 if(current===next)return current;
 if(current.length!==next.length)return next;
 for(let index=0;index<current.length;index++){
  if(JSON.stringify(current[index])!==JSON.stringify(next[index]))return next;
 }
 return current;
}


// Preserve unchanged rows even when a snapshot appends items or updates one of them.
export function reuseSnapshotRows(current,next){
 let changed=current.length!==next.length;
 const rows=next.map((row,index)=>{
  const previous=current[index];
  if(previous===row||(previous&&previous.id===row.id&&JSON.stringify(previous)===JSON.stringify(row)))return previous;
  changed=true;
  return row;
 });
 return changed?rows:current;
}
