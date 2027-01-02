import {expect,it} from 'vitest';
import {displayJobWaits} from './import-waits';

const draft=(id,turn='a')=>({confirmed_group_id:id,thread_id:'thread',origin_turn_id:turn,
 state:'CONFIRMED',public_title:'素材 '+id,jobs:[{adapter:'reference.import'}]});
const wait=(id,turn='a')=>({id:'wait:'+id,group_id:id,turn_id:turn,state:'COMPLETED',
 started_at:'2027-01-02T21:56:26.503Z',ended_at:'2027-01-02T21:56:33.249Z',
 progress:{total:1,terminal:1,succeeded:1}});
const show=(waits,drafts)=>displayJobWaits(waits,drafts,'thread');

it('collapses eleven imports using the outer time interval and retains each title',()=>{
 const ids=Array.from({length:11},(_,i)=>String(i+1));
 const waits=ids.map(id=>wait(id));
 waits[0].started_at='2027-01-02T21:56:30.000Z';
 waits[10].ended_at='2027-01-02T21:56:32.000Z';
 const rows=show(waits,ids.map(id=>draft(id)).reverse());
 expect(rows).toHaveLength(1);
 expect(rows[0].progress).toMatchObject({total:11,terminal:11,succeeded:11});
 expect(rows[0].duration_ms).toBe(6746);
 expect(rows[0].imports.map(i=>i.title)).toEqual(ids.map(id=>'素材 '+id));
 expect(waits[0].progress.total).toBe(1);
});

it('uses the matching thread, turn and confirmed import group, preserving unrelated rows',()=>{
 const ids=['1','2','3','4','5','6','7','8'];
 const drafts=ids.map(id=>draft(id));
 drafts[1].thread_id='other';
 drafts[2].origin_turn_id='other';
 drafts[3].state='DRAFT';
 drafts[4].jobs.push({adapter:'reference.discover'});
 drafts[5].jobs=[];
 drafts[6].origin_turn_id='b';
 const waits=ids.map(id=>wait(id));waits[6].turn_id='b';
 const rows=show(waits,drafts);
 expect(rows).toHaveLength(7);
 expect(rows[0].imports.map(i=>i.group_id)).toEqual(['1','8']);
 expect(rows.slice(1,6)).toEqual(waits.slice(1,6));
 expect(rows[6].turn_id).toBe('b');
 expect(rows[6].imports).toHaveLength(1);
});

it('counts jobs across groups and distinguishes failure, waiting and pause',()=>{
 const a=wait('1'),b=wait('2'),c=wait('3');
 const drafts=[draft('1'),draft('2'),draft('3')];
 drafts[0].jobs.push({adapter:'reference.import'});
 a.progress={total:2,terminal:2,failed:1,succeeded:1};
 b.state='PAUSED';b.progress={total:1,terminal:0,paused:1};
 c.state='RUNNING';c.progress={total:1,terminal:0,capacity_waiting:1};
 const [row]=show([a,b,c],drafts);
 expect(row.state).toBe('RUNNING');
 expect(row.duration_ms).toBeNull();
 expect(row.progress).toMatchObject({terminal:2,total:4,failed:1,paused:1,capacity_waiting:1});
 expect(show([a,b],drafts)[0].state).toBe('PAUSED');
 a.ended_at=null;
 expect(show([a],drafts)[0].duration_ms).toBeNull();
});
