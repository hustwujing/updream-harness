import {describe,expect,it} from 'vitest';

import {defaultCollapsedGroups,executionGraphView,GRAPH_NODE_HEIGHT,GRAPH_NODE_WIDTH} from './execution-graph-layout';

const node=(id,type,turn_id,started_at='2026-11-18T00:00:00Z')=>({id,type,turn_id,started_at,state:'SUCCEEDED'});
const edge=(from,to,kind='contains')=>({from,to,kind});

describe('execution graph layout',()=>{
 it('uses compact stable node dimensions',()=>{
  expect([GRAPH_NODE_WIDTH,GRAPH_NODE_HEIGHT]).toEqual([170,82]);
 });
 it('lays out a factual branch and join from left to right',()=>{
  const graph={nodes:[node('input','user_turn','turn'),node('primary','primary_harness','turn'),node('group','job_group','turn'),node('a','job','turn'),node('b','job','turn'),node('review','job','turn')],edges:[edge('input','primary','submitted_by'),edge('primary','group','submitted_by'),edge('group','a'),edge('group','b'),edge('a','review','reviewed_by'),edge('b','review','reviewed_by')]};
  const view=executionGraphView(graph,{turnId:'turn'}),byId=new Map(view.nodes.map(value=>[value.id,value]));
  expect(view.edges).toHaveLength(6);
  expect(byId.get('input').x).toBeLessThan(byId.get('primary').x);
  expect(byId.get('group').x).toBeLessThan(byId.get('a').x);
  expect(byId.get('group').x).toBeLessThan(byId.get('b').x);
  expect(byId.get('a').x).toBeLessThan(byId.get('review').x);
  expect(byId.get('a').y).not.toBe(byId.get('b').y);
 });

 it('filters dangling edges and scopes the view to one turn component',()=>{
  const graph={nodes:[node('p1','primary_harness','turn-1','2026-11-18T00:00:00Z'),node('p2','primary_harness','turn-2','2026-11-18T00:01:00Z'),node('j2','job','turn-2')],edges:[edge('p2','j2'),edge('missing','j2')]};
  const view=executionGraphView(graph,{turnId:'turn-2'});
  expect(view.nodes.map(value=>value.id).sort()).toEqual(['j2','p2']);
  expect(view.edges).toEqual([expect.objectContaining({from:'p2',to:'j2'})]);
  expect(view.turns.map(value=>value.id)).toEqual(['turn-1','turn-2']);
 });

 it('keeps connected predecessor work visible from a continuation turn',()=>{
  const graph={nodes:[node('p1','primary_harness','turn-1'),node('group','job_group','turn-1'),node('input2','continuation','turn-2'),node('p2','primary_harness','turn-2')],edges:[edge('p1','group','submitted_by'),edge('group','input2','continued_by'),edge('input2','p2','submitted_by')]};
  const view=executionGraphView(graph,{turnId:'turn-2'});
  expect(view.nodes.map(value=>value.id).sort()).toEqual(['group','input2','p1','p2']);
  expect(view.edges).toHaveLength(3);
  const collapsed=executionGraphView(graph,{turnId:'turn-2',collapsedGroups:new Set(['group'])});
  expect(collapsed.nodes.map(value=>value.id)).toEqual(expect.arrayContaining(['input2','p2']));
 });

 it('collapses direct group members without changing the source graph',()=>{
  const graph={nodes:[node('primary','primary_harness','turn'),node('group','job_group','turn'),...Array.from({length:7},(_,index)=>node(`job-${index}`,'job','turn')),node('wait','wait_barrier','turn')],edges:[edge('primary','group'),...Array.from({length:7},(_,index)=>edge('group',`job-${index}`)),edge('group','wait','waits_on'),...Array.from({length:7},(_,index)=>edge(`job-${index}`,'wait','reported_to'))]};
  expect(defaultCollapsedGroups(graph,'turn')).toEqual(new Set(['group']));
  const view=executionGraphView(graph,{turnId:'turn',collapsedGroups:new Set(['group'])});
  expect(view.nodes.map(value=>value.id).sort()).toEqual(['group','primary','wait']);
  expect(view.nodes.find(value=>value.id==='group').collapsedCount).toBe(7);
  expect(graph.nodes).toHaveLength(10);
 });
 it('keeps a cyclic server projection bounded instead of crashing',()=>{
  const graph={nodes:[node('primary','primary_harness','turn'),node('a','job','turn'),node('b','job','turn')],edges:[edge('primary','a'),edge('a','b'),edge('b','a')]};
  const view=executionGraphView(graph,{turnId:'turn'});
  expect(view.nodes).toHaveLength(3);expect(view.edges).toHaveLength(3);
  expect(view.width).toBeGreaterThanOrEqual(640);expect(view.height).toBeGreaterThanOrEqual(360);
 });
 it('wraps ranks into alternating viewport-width bands',()=>{
  const nodes=Array.from({length:7},(_,index)=>node(`n${index}`,index===0?'primary_harness':'job','turn'));
  const graph={nodes,edges:nodes.slice(1).map((value,index)=>edge(`n${index}`,value.id))};
  const view=executionGraphView(graph,{turnId:'turn',maxWidth:700}),byId=new Map(view.nodes.map(value=>[value.id,value]));
  expect(view.width).toBeLessThanOrEqual(700);
  expect(byId.get('n0').band).toBe(0);expect(byId.get('n2').band).toBe(0);
  expect(byId.get('n3').band).toBe(1);expect(byId.get('n3').x).toBeGreaterThan(byId.get('n4').x);
  expect(Math.max(...view.nodes.map(value=>value.x+value.width))).toBeLessThanOrEqual(view.width);
 });
 it('fits four sequential ranks in a representative desktop canvas',()=>{
  const nodes=Array.from({length:5},(_,index)=>node(`desktop-${index}`,index===0?'primary_harness':'job','turn'));
  const graph={nodes,edges:nodes.slice(1).map((value,index)=>edge(`desktop-${index}`,value.id))};
  const view=executionGraphView(graph,{turnId:'turn',maxWidth:920});
  expect(view.nodes.filter(value=>value.band===0)).toHaveLength(4);
  expect(view.nodes.find(value=>value.id==='desktop-4').band).toBe(1);
 });
 it('keeps at most four ranks per row on an ultrawide canvas',()=>{
  const nodes=Array.from({length:9},(_,index)=>node(`wide-${index}`,index===0?'primary_harness':'job','turn'));
  const graph={nodes,edges:nodes.slice(1).map((value,index)=>edge(`wide-${index}`,value.id))};
  const view=executionGraphView(graph,{turnId:'turn',maxWidth:2400});
  expect(view.nodes.filter(value=>value.band===0)).toHaveLength(4);
  expect(view.nodes.find(value=>value.id==='wide-4').band).toBe(1);
  expect(view.nodes.find(value=>value.id==='wide-8').band).toBe(2);
  expect(view.height).toBeGreaterThan(360);
 });
 it('auto-collapses a large media batch but preserves its child count',()=>{
  const batch=node('media-batch','media_batch','turn'),drafts=Array.from({length:7},(_,index)=>
   node(`media-draft-${index}`,'media_draft','turn'));
  const graph={nodes:[node('primary','primary_harness','turn'),batch,...drafts],edges:[
   edge('primary','media-batch'),...drafts.map(value=>({...edge('media-batch',value.id),kind:'contains'}))]};
  const collapsed=defaultCollapsedGroups(graph,'turn');expect(collapsed.has('media-batch')).toBe(true);
  const view=executionGraphView(graph,{turnId:'turn',collapsedGroups:collapsed,maxWidth:900});
  expect(view.nodes).toHaveLength(2);
  expect(view.nodes.find(value=>value.id==='media-batch').collapsedCount).toBe(7);
 });
});

describe('large execution graphs',()=>{
 const nodes=[node('root','primary_harness','t')];
 const edges=[];
 for(let i=0;i<3;i++){
  const group='g'+i;
  nodes.push(node(group,'job_group','t'));
  edges.push(edge('root',group,'submitted_by'));
  for(let j=0;j<13;j++){
   const child=group+'-'+j;
   nodes.push(node(child,'job','t'));
   edges.push(edge(group,child));
  }
 }
 const graph={nodes,edges};
 it('keeps hidden descendants searchable in a folded 43-node graph',()=>{
  const view=executionGraphView(graph,{collapsedGroups:defaultCollapsedGroups(graph,'t')});
  expect(view.nodes).toHaveLength(4);
  expect(view.component.size).toBe(43);
  expect(view.component.has('g2-12')).toBe(true);
 });
 it('places dependencies below their parents without overlap on phones',()=>{
  const view=executionGraphView(graph,{vertical:true,maxWidth:320});
  const positions=new Map(view.nodes.map(n=>[n.id,n]));
  expect(view.nodes).toHaveLength(43);
  for(const {from,to} of edges){
   const a=positions.get(from),b=positions.get(to);
   expect(b.y).toBeGreaterThan(a.y+a.height);
  }
  for(const a of view.nodes)for(const b of view.nodes){
   if(a===b)continue;
   expect(Math.abs(a.x-b.x)>=a.width||Math.abs(a.y-b.y)>=a.height).toBe(true);
  }
 });
});

it('keeps native branches visible alongside platform jobs without collapsing the primary',()=>{
 const children=Array.from({length:8},(_,i)=>node('native'+i,'native_agent','turn'));
 const graph={nodes:[node('primary','primary_harness','turn'),...children,node('job','job','turn')],
  edges:[...children.map(n=>edge('primary',n.id,'submitted_by')),edge('primary','job','submitted_by')]};
 const collapsedGroups=defaultCollapsedGroups(graph,'turn');
 expect(collapsedGroups.has('primary')).toBe(false);
 const view=executionGraphView(graph,{turnId:'turn',collapsedGroups});
 expect(view.nodes.filter(n=>n.type==='native_agent')).toHaveLength(8);
 expect(view.edges).toHaveLength(9);
});
