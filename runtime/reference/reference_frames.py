"""Bounded local video evidence, only in the optional signed package."""
import argparse
from io import BytesIO
import json
import math
from pathlib import Path
import subprocess
import sys
import uuid
import time

from PIL import Image, ImageDraw, ImageOps


def local_source(source,workspace):
    source=Path(source).resolve()
    if not (source.is_file() and any(source.is_relative_to(workspace/name) for name in ('inbox','project'))):
        raise ValueError('reference_input_invalid')
    return source


def compare_images(sources, *, workspace, allocate):
    if not 1<=len(sources)<=12:
        raise ValueError('reference_count_invalid')
    columns=min(3,len(sources))
    sheet=Image.new('RGB',(320*columns,204*math.ceil(len(sources)/columns)),'#142233')
    draw=ImageDraw.Draw(sheet)
    dimensions=[]
    for i,path in enumerate(sources):
        source=local_source(path,workspace)
        if source.stat().st_size>32*1024*1024:
            raise ValueError('reference_input_too_large')
        with Image.open(source,formats=['JPEG','PNG','WEBP']) as im:
            if im.width*im.height>16_777_216:
                raise ValueError('reference_input_too_large')
            frame=ImageOps.exif_transpose(im)
            dimensions.append(list(frame.size))
            frame.thumbnail((320,180))
            rgba=frame.convert('RGBA')
            x,y=i%columns*320,i//columns*204
            draw.rectangle((x,y,x+319,y+179),fill='#eee')
            sheet.paste(rgba,(x+(320-rgba.width)//2,y+(180-rgba.height)//2),rgba)
            draw.text((x+8,y+183),str(i+1),fill='white')
    output=Path(allocate())
    with output.open('xb') as stream:
        sheet.save(stream,'JPEG',quality=90)
    return dict(path=str(output),dimensions=dimensions)


def analyze(source, start, end, count, *, workspace, allocate):
    source=local_source(source,workspace)
    if not (1<=count<=12 and math.isfinite(start) and start>=0 and
            (end is None or math.isfinite(end) and end>start)):
        raise ValueError('reference_window_invalid')
    deadline=time.monotonic()+60
    options=['-v','error','-protocol_whitelist','file','-format_whitelist','mov,matroska,webm,avi,mpegts']
    def run(argv):
        return subprocess.run(argv,check=True,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                              timeout=max(.01,deadline-time.monotonic())).stdout
    try:
        info=json.loads(run(['ffprobe',*options,'-show_entries',
            'format=duration:stream=codec_type,width,height','-of','json',str(source)]))
        video=next(s for s in info['streams'] if s['codec_type']=='video')
        duration=float(info['format']['duration'])
        if not math.isfinite(duration) or not 0<video['width']*video['height']<=4096*4096:
            raise ValueError
        end=duration if end is None else end
        if not start<end<=duration:
            raise ValueError
        times=[start+(i+.5)*(end-start)/count for i in range(count)]
        columns=min(3,count)
        sheet=Image.new('RGB',(columns*320,math.ceil(count/columns)*204),'#142233')
        draw=ImageDraw.Draw(sheet)
        for i,t in enumerate(times):
            raw=run(['ffmpeg','-nostdin',*options,'-threads','1','-ss',str(t),'-i',str(source),
                     '-map','0:v:0','-frames:v','1','-an','-vf','scale=320:180:force_original_aspect_ratio=decrease',
                     '-threads','1','-f','image2pipe','-c:v','png','pipe:1'])
            with Image.open(BytesIO(raw)) as frame:
                x,y=i%columns*320,i//columns*204
                sheet.paste(frame,(x+(320-frame.width)//2,y+(180-frame.height)//2))
                draw.text((x+8,y+183),f'{i+1}   {t:.3f}s',fill='white')
    except (OSError,ValueError,StopIteration,KeyError,subprocess.SubprocessError):
        raise ValueError('reference_video_unreadable') from None
    output=Path(allocate())
    with output.open('xb') as stream:
        sheet.save(stream,'JPEG',quality=90)
    return dict(path=str(output),duration_seconds=duration,width=video['width'],height=video['height'],
                has_audio=any(s.get('codec_type')=='audio' for s in info['streams']),sample_seconds=times)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('file',type=Path,nargs='+')
    parser.add_argument('--images',action='store_true')
    parser.add_argument('--start',type=float,default=0)
    parser.add_argument('--end',type=float)
    parser.add_argument('--count',type=int,default=6)
    args=parser.parse_args()
    def allocate():
        name=f'reference-frames-{uuid.uuid4().hex}.jpg'
        receipt=subprocess.run([sys.executable,'-m','sandbox_runtime.file_cli','allocate',
            '--role','temporary','--name',name],capture_output=True,check=True,timeout=10)
        return json.loads(receipt.stdout)['path']
    try:
        if args.images:
            result=compare_images(args.file,workspace=Path('/workspace'),allocate=allocate)
        elif len(args.file)==1:
            result=analyze(args.file[0],args.start,args.end,args.count,workspace=Path('/workspace'),allocate=allocate)
        else:
            parser.error('Use --images for multiple files')
    except (OSError,ValueError,KeyError,Image.DecompressionBombError,subprocess.SubprocessError):
        parser.exit(1,'{"error_code":"reference_media_unavailable"}\n')
    print(json.dumps(result))


if __name__=='__main__':
    main()
