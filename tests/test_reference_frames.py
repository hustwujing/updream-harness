from pathlib import Path
import subprocess
import sys

from PIL import Image
import pytest
from runtime.reference.reference_frames import analyze


def test_video_excerpt_only_uses_requested_time_window(tmp_path):
    source=tmp_path/'project'/'clip.mp4'
    source.parent.mkdir()
    subprocess.run(['ffmpeg','-nostdin','-loglevel','error','-f','lavfi','-i','color=red:s=160x90:d=1',
        '-f','lavfi','-i','color=blue:s=160x90:d=1','-filter_complex','concat=n=2:v=1:a=0',
        '-threads','1',str(source)],check=True,timeout=10)
    target=tmp_path/'frames.jpg'
    result=analyze(source,1,2,2,workspace=tmp_path,allocate=lambda:target)
    assert result['has_audio'] is False and result['duration_seconds']==2
    assert result['sample_seconds']==[1.25,1.75]
    assert result['path']==str(target)
    with Image.open(target) as image:
        for x in (160,480):
            r,g,b=image.getpixel((x,90))
            assert b>200 and r<30 and g<30
    with pytest.raises(FileExistsError):
        analyze(source,1,2,2,workspace=tmp_path,allocate=lambda:target)


@pytest.mark.parametrize('name,start,end,count',[('https://example.org',0,1,2),('other',0,1,1),
    ('project/data',-1,1,2),('project/data',2,2,2),('project/data',0,1,15),('project/data',0,1,2)])
def test_reject_unusable_input(tmp_path,name,start,end,count):
    (tmp_path/'project').mkdir()
    (tmp_path/'project/data').write_text('bad')
    (tmp_path/'other').write_text('bad')
    with pytest.raises(ValueError):
        analyze(tmp_path/name,start,end,count,workspace=tmp_path,allocate=lambda:pytest.fail())


def test_local_image_comparison_preserves_order_and_rejects_external(tmp_path):
    from runtime.reference.reference_frames import compare_images
    images=[]
    for role,color in [('inbox','green'),('project','red')]:
        path=tmp_path/role/'same.png'
        path.parent.mkdir()
        Image.new('RGBA',(70,70),color).save(path)
        images.append(path)
    result=compare_images(images,workspace=tmp_path,allocate=lambda:tmp_path/'sheet.jpg')
    with Image.open(result['path']) as sheet:
        assert sheet.getpixel((160,90))[1]>100
        assert sheet.getpixel((480,90))[0]>200
    assert result['dimensions']==[[70,70],[70,70]]
    with pytest.raises(ValueError):
        compare_images(images*8,workspace=tmp_path,allocate=lambda:pytest.fail())
    with pytest.raises(ValueError):
        compare_images([tmp_path/'sheet.jpg'],workspace=tmp_path,allocate=lambda:pytest.fail())


def write_clip(path,colors,*,offset=0):
    import av
    path.parent.mkdir(exist_ok=True)
    with av.open(str(path),'w') as container:
        video=container.add_stream('libx264',rate=24)
        video.width=160
        video.height=90
        video.thread_count=1
        video.pix_fmt='yuv420p'
        for i,color in enumerate(colors):
            frame=av.VideoFrame.from_image(Image.new('RGB',(160,90),color))
            frame.pts=offset+i
            for packet in video.encode(frame):
                container.mux(packet)
        for packet in video.encode():
            container.mux(packet)
    return path


def evidence(tmp_path,source,**kwargs):
    from runtime.reference.reference_frames import scan
    return scan(source,workspace=tmp_path,
                allocate=lambda:tmp_path/f'evidence-{len(list(tmp_path.glob("*.jpg")))}.jpg',**kwargs)


def test_short_insert_is_visible_in_time_order_with_real_source_timestamps(tmp_path):
    import hashlib
    source=write_clip(tmp_path/'inbox'/'clip.mp4',['red']*15+['yellow']*3+['blue']*78,offset=48)
    result=evidence(tmp_path,source)
    assert [v['at'] for v in result['cuts']]==[.625,.75]
    assert result['sha256']==hashlib.sha256(source.read_bytes()).hexdigest()
    assert not result['has_audio'] and result['next_start'] is None
    assert result['covered']==[0,4]
    assert [(s['start'],s['end']) for s in result['intervals']]==[(0,.625),(.625,.75),(.75,4)]
    assert result['intervals'][1]['samples']==[.625,.666667,.708333]
    with Image.open(result['path']) as sheet:
        assert sheet.size==(960,612)
        r,g,b=sheet.getpixel((480,294))
        assert min(r,g)>200 and b<40
    limited=evidence(tmp_path,source,start=.625,end=1.25)
    assert [v['at'] for v in limited['cuts']]==[.75]
    assert all(.625<=t<1.25 for s in limited['intervals'] for t in s['samples'])


def test_reject_flash_and_detect_equal_luminance_color_cut(tmp_path):
    source=write_clip(tmp_path/'project'/'clip.mp4',['red']*12+['white']+['red']*11+[(0,130,0)]*24)
    result=evidence(tmp_path,source)
    assert [v['at'] for v in result['cuts']]==[1]


def test_scan_paging_and_replaced_input(tmp_path):
    source=write_clip(tmp_path/'project'/'loop.mp4',(['red']*12+['blue']*12)*6)
    a=evidence(tmp_path,source)
    assert len(a['intervals'])==8 and a['next_start']==4.0
    b=evidence(tmp_path,source,start=a['next_start'],sha256=a['sha256'])
    assert b['covered']==[4,6] and b['next_start'] is None
    assert len(b['intervals'])==4
    assert [r['at'] for r in a['cuts']+b['cuts']]==[n*.5 for n in range(1,12)]
    assert a['cuts'][-1]['at_page_end'] is True
    source.write_bytes(b'not the same video')
    with pytest.raises(ValueError,match='reference_source_changed'):
        evidence(tmp_path,source,sha256=a['sha256'])


def test_scan_coverage_cannot_silently_exceed_frame_budget(tmp_path,monkeypatch):
    from runtime.reference import reference_frames as rf
    monkeypatch.setattr(rf,'MAX_SCAN_FRAMES',24)
    source=write_clip(tmp_path/'inbox'/'clip.mp4',['red']*72)
    a=evidence(tmp_path,source)
    assert a['covered']==[0,1] and a['next_start']==1
    assert len(a['intervals'])==1 and not a['cuts']
    b=evidence(tmp_path,source,start=1,end=1.75)
    assert b['next_start'] is None and b['covered']==[1,1.75]
    assert all(1<=v<1.75 for v in b['intervals'][0]['samples'])


def test_scan_rejects_outside_unreadable_or_invalid_window_without_publication(tmp_path):
    outside=write_clip(tmp_path/'other.mp4',['red']*24)
    inside=write_clip(tmp_path/'inbox'/'test.mp4',['green']*24)
    for path,opts in [(outside,{}),(inside,{'end':2}),(inside,{'start':-1}),
                      (inside,{'start':.6,'end':.6}),(inside,{'end':float('nan')})]:
        with pytest.raises(ValueError):evidence(tmp_path,path,**opts)
    inside.write_bytes(b'bad')
    with pytest.raises(ValueError):evidence(tmp_path,inside)
    assert not list(tmp_path.glob('*.jpg'))


def test_a_jump_at_a_page_seam_is_retained_once(tmp_path,monkeypatch):
    from runtime.reference import reference_frames as rf
    monkeypatch.setattr(rf,'MAX_SCAN_FRAMES',24)
    for offset in (-1,0,1):
        when=24+offset
        file=write_clip(tmp_path/'project'/f'seam{offset}.mp4',['red']*when+['blue']*(48-when))
        cursor=0
        found=[]
        while cursor is not None:
            result=evidence(tmp_path,file,start=cursor)
            assert result['covered'][0]==cursor and result['covered'][1]>cursor
            found.extend(v['at'] for v in result['cuts'])
            cursor=result['next_start']
        assert found==pytest.approx([when/24],abs=1e-5)


def test_scan_uses_presentation_time_on_variable_rate_input(tmp_path):
    import av
    folder=tmp_path/'project'
    folder.mkdir()
    path=folder/'vfr.mp4'
    with av.open(str(path),'w') as container:
        stream=container.add_stream('libx264',rate=24)
        stream.width=160
        stream.height=90
        stream.thread_count=1
        for i,tick in enumerate([0,1,3,6,10,12,18,20,32,35]):
            frame=av.VideoFrame.from_image(Image.new('RGB',(160,90),'red' if i<6 else 'blue'))
            frame.pts=tick
            for packet in stream.encode(frame):container.mux(packet)
        for packet in stream.encode():container.mux(packet)
    row=evidence(tmp_path,path)
    assert [cut['at'] for cut in row['cuts']]==[.75]
    assert row['intervals'][0]['samples']==[.041667,.25,.5]


def test_scan_timeout_and_mid_read_replacement_leave_no_sheet(tmp_path,monkeypatch):
    from runtime.reference import reference_frames as rf
    from types import SimpleNamespace
    source=write_clip(tmp_path/'project'/'clip.mp4',['red']*24)
    with monkeypatch.context() as m:
        times=iter([100,161])
        m.setattr(rf,'time',SimpleNamespace(monotonic=lambda:next(times)))
        with pytest.raises(ValueError,match='reference_scan_timeout'):
            evidence(tmp_path,source)
    render=rf._sheet
    def swap(*args):
        sheet=render(*args)
        source.rename(source.with_suffix('.original'))
        source.write_bytes(b'new content')
        return sheet
    monkeypatch.setattr(rf,'_sheet',swap)
    with pytest.raises(ValueError,match='reference_source_changed'):
        evidence(tmp_path,source)
    assert not list(tmp_path.glob('*.jpg'))
