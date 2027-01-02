"""Fixed probes executed only in an isolated RF test sandbox."""
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys


def check(ok,reason):
    if not ok:
        raise AssertionError(reason)


def main(mode,harness):
    from sandbox_runtime.skills import destination_root
    from sandbox_runtime.instructions import runtime_instructions, runtime_guidance
    enabled=mode!='off'
    skills=destination_root(harness,Path('/workspace'))
    expected={'vela-reference','vela-cast','vela-research','vela-template','vela-shot-plan',
              'vela-screenwriting','vela-cut-review'}
    actual={p.name for p in skills.glob('vela-*') if p.name in expected}
    check(actual==(expected if enabled else set()),'materialized_skills')
    for name in actual:
        entry=skills/name/'SKILL.md'
        check(entry.is_file() and 'name: '+name in entry.read_text(),'entry_missing')
    for module in ('reference_cli','reference_frames','reference_links'):
        check((importlib.util.find_spec('sandbox_runtime.'+module) is not None)==enabled,'module_scope')
    for instruction in [runtime_instructions(),runtime_guidance()]:
        check(('vela-reference' in instruction)==enabled,'guidance_scope')
    if enabled:
        result=subprocess.run([sys.executable,'-m','sandbox_runtime.reference_cli','--help'],
            capture_output=True,timeout=8)
        check(result.returncode==0 and b'--detail' in result.stdout,'cli_help')
    if mode in ('on','off'):
        return
    from PIL import Image
    def frames(*args):
        result=subprocess.run([sys.executable,'-m','sandbox_runtime.reference_frames',*map(str,args)],
                              capture_output=True,timeout=70)
        check(result.returncode==0,'frame_cli')
        data=json.loads(result.stdout)
        check(Path(data['path']).resolve().is_relative_to('/workspace/tmp'),'temporary_scope')
        return data
    if mode=='video':
        clip=Path('work/test.mp4').resolve()
        clip.parent.mkdir(exist_ok=True)
        subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=red:s=160x90:d=1',
            '-f','lavfi','-i','color=blue:s=160x90:d=1','-filter_complex','concat=n=2:v=1:a=0',
            '-threads','1',str(clip)],check=True,timeout=12)
        info=frames(clip,'--start',1,'--end',2,'--count',2)
        check(info['sample_seconds']==[1.25,1.75] and not info['has_audio'],'video_metadata')
        with Image.open(info['path']) as img:
            check(all(img.getpixel((x,90))[2]>200 for x in [160,480]),'window_pixels')
        result=subprocess.run([sys.executable,'-m','sandbox_runtime.reference_frames',str(clip),
            '--start','3','--end','4'],capture_output=True,timeout=10)
        check(result.returncode!=0,'invalid_window_accepted')
    elif mode=='images':
        files=[]
        for color in ('blue','red'):
            path=Path('work',color,'view.png').resolve()
            path.parent.mkdir(parents=True,exist_ok=True)
            Image.new('RGB',(96,72),color).save(path)
            files.append(path)
        def hashes():
            return [hashlib.sha256(f.read_bytes()).digest() for f in files]
        before=hashes()
        a=frames('--images',*files)
        b=frames('--images',*reversed(files))
        check(a['path']!=b['path'] and hashes()==before,'file_identity')
        for item,channels in [(a,(2,0)),(b,(0,2))]:
            with Image.open(item['path']) as img:
                check(all(img.getpixel((x,90))[ch]>200 for x,ch in zip([160,480],channels)),'image_order')
    else:
        raise AssertionError('bad_mode')


if __name__=='__main__':
    try:
        main(sys.argv[1],sys.argv[2])
    except Exception as exc:
        print('RF_FAILURE_'+(str(exc) if isinstance(exc,AssertionError) else type(exc).__name__))
        sys.exit(1)
    print('RF_PASS_'+sys.argv[3])
