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
