"""Bounded local video evidence, only in the optional signed package."""
import argparse
import hashlib
import os
import statistics
from io import BytesIO
import json
import math
from pathlib import Path
import subprocess
import sys
import uuid
import time

from sandbox_runtime.tool_io import reference_failure
from PIL import Image, ImageDraw, ImageOps, ImageChops, ImageStat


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


MAX_SCAN_FRAMES=1800
MAX_ROWS=8


def _change(first,second):
    return sum(ImageStat.Stat(ImageChops.difference(first,second)).mean)/3


def _changes(frames):
    """Measure sustained jumps relative to nearby motion on both sides."""
    steps=[0.0]+[_change(a,b) for a,b in zip(frames,frames[1:])]
    for i in range(2,len(frames)-1):
        delta=steps[i]
        if delta<3.5:
            continue
        local=statistics.median(steps[max(1,i-3):i]+steps[i+1:i+4])
        if delta<2.5*local:
            continue
        # Isolated flashes return to approximately the previous image.
        if min(_change(frames[i-2],frames[i]),_change(frames[i-1],frames[i+1]))<delta*.6:
            continue
        diff=ImageChops.difference(frames[i],frames[i-1])
        strips=diff.resize((1,6),resample=Image.Resampling.BOX)
        spread=sum(sum(strips.getpixel((0,y)))/3>=delta*.25 for y in range(6))
        if spread>=3:
            yield i,dict(mean_difference=round(delta,3),local_median=round(local,3),bands=spread)


def _decoded(container,video,start,end,deadline):
    origin=video.start_time or 0
    container.seek(origin+int(start/video.time_base),stream=video,backward=True)
    last=None
    for frame in container.decode(video):
        if time.monotonic()>deadline:
            raise ValueError('reference_scan_timeout')
        if frame.pts is None or not 0<frame.width*frame.height<=4096*4096:
            raise ValueError('reference_video_unreadable')
        stamp=round(float((frame.pts-origin)*video.time_base),6)
        if stamp>=end:
            break
        if stamp>=start:
            if last is not None and stamp<=last:
                raise ValueError('reference_video_unreadable')
            last=stamp
            yield stamp,frame


def _sheet(container,video,rows,deadline):
    sheet=Image.new('RGB',(960,204*len(rows)),'#142233')
    draw=ImageDraw.Draw(sheet)
    wanted={t:(i,j) for i,row in enumerate(rows) for j,t in enumerate(row['samples'])}
    for t,frame in _decoded(container,video,rows[0]['start'],rows[-1]['end'],deadline):
        if t not in wanted:
            continue
        i,j=wanted.pop(t)
        rotation=frame.rotation
        width,height=(frame.height,frame.width) if rotation%180 else (frame.width,frame.height)
        scale=min(320/width,180/height)
        image=frame.reformat(width=max(1,round(frame.width*scale)),height=max(1,round(frame.height*scale)),
                             format='rgb24').to_image()
        if rotation:
            image=image.rotate(rotation,expand=True)
        x,y=j*320,i*204
        sheet.paste(image,(x+(320-image.width)//2,y+(180-image.height)//2))
        draw.text((x+8,y+183),f'{i+1}.{j+1}   {t:.3f}s',fill='white')
        if not wanted:
            break
    if wanted:
        raise ValueError('reference_video_unreadable')
    return sheet


def scan(source,*,start=0,end=None,sha256=None,workspace,allocate):
    """One page of visual measurements in original video seconds, without editorial decisions."""
    import av
    source=local_source(source,workspace)
    deadline=time.monotonic()+60
    with source.open('rb') as raw:
        before=os.fstat(raw.fileno())
        digest=hashlib.sha256()
        while block:=raw.read(1024*1024):
            if time.monotonic()>deadline:
                raise ValueError('reference_scan_timeout')
            digest.update(block)
        fingerprint=digest.hexdigest()
        if sha256 is not None and fingerprint!=sha256:
            raise ValueError('reference_source_changed')
        raw.seek(0)
        try:
            options={'protocol_whitelist':'file','format_whitelist':'mov,matroska,webm,avi,mpegts',
                     'enable_drefs':'0'}
            with av.open(raw,options=options) as container:
                video=next(v for v in container.streams.video if not v.disposition.attached_pic & v.disposition)
                video.thread_count=1
                duration=round(float(video.duration*video.time_base if video.duration else
                                     container.duration/av.time_base),6)
                stop=end if end is not None else duration
                if not (math.isfinite(duration) and 0<=start<stop<=duration and
                        0<video.width*video.height<=4096*4096):
                    raise ValueError('reference_window_invalid')
                times=[]
                frames=[]
                boundary=None
                for t,frame in _decoded(container,video,start,stop,deadline):
                    # A few frames inside the requested range give both sides of a page seam.
                    if boundary is None and (len(times)>=MAX_SCAN_FRAMES or t>=start+60):
                        boundary=len(times)
                    if boundary is not None and len(times)>=boundary+5:
                        break
                    times.append(t)
                    frames.append(frame.reformat(width=80,height=46,format='rgb24').to_image())
                if not times:
                    raise ValueError('reference_window_invalid')
                changes=list(_changes(frames))
                limit=boundary if boundary is not None else len(times)
                if any(index==limit+1 for index,_ in changes):
                    # The next scan needs two prior frames to reject a flash.
                    limit=max(1,limit-1)
                if len(changes)>=MAX_ROWS:
                    limit=min(limit,changes[MAX_ROWS-1][0])
                until=times[limit] if limit<len(times) else stop
                cuts=[dict(at=times[i],at_page_end=i==limit,**metrics)
                      for i,metrics in changes if i<=limit]
                points=[0]+[i for i,_ in changes if i<limit]+[limit]
                rows=[]
                for lo,hi in zip(points,points[1:]):
                    n=min(3,hi-lo)
                    samples=[times[lo+((2*j+1)*(hi-lo))//(2*n)] for j in range(n)]
                    rows.append(dict(start=times[lo] if lo else start,
                                end=times[hi] if hi<points[-1] else until,samples=samples))
                sheet=_sheet(container,video,rows,deadline)
                result=dict(sha256=fingerprint,duration_seconds=duration,covered=[start,until],
                            next_start=until if until<stop else None,has_audio=bool(container.streams.audio),
                            cuts=cuts,intervals=rows)
        except (av.error.FFmpegError,StopIteration,TypeError,OverflowError,ZeroDivisionError):
            raise ValueError('reference_video_unreadable') from None
        after=source.stat()
        if not os.path.samestat(before,after) or (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):
            raise ValueError('reference_source_changed')
    output=Path(allocate())
    with output.open('xb') as stream:
        sheet.save(stream,'JPEG',quality=90)
    return dict(**result,path=str(output))


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, json.dumps(reference_failure("reference-frames", "reference_input_invalid"),
                               ensure_ascii=False) + "\n")


def main():
    parser=Parser()
    parser.add_argument('file',type=Path,nargs='+')
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument('--images',action='store_true')
    modes.add_argument('--cuts',action='store_true',help='Measure visual jumps and sample their intervals')
    parser.add_argument('--sha256',help='Require this input digest when continuing a scan')
    parser.add_argument('--start',type=float,default=0)
    parser.add_argument('--end',type=float)
    parser.add_argument('--count',type=int)
    args=parser.parse_args()
    if (args.sha256 is not None and not args.cuts) or (args.cuts and (len(args.file)!=1 or args.count is not None)):
        parser.error('Use --cuts with one video and no --count')
    def allocate():
        name=f'reference-frames-{uuid.uuid4().hex}.jpg'
        receipt=subprocess.run([sys.executable,'-m','sandbox_runtime.file_cli','allocate',
            '--role','temporary','--name',name],capture_output=True,check=True,timeout=10)
        return json.loads(receipt.stdout)['path']
    try:
        if args.cuts:
            result=scan(args.file[0],start=args.start,end=args.end,sha256=args.sha256,
                        workspace=Path('/workspace'),allocate=allocate)
        elif args.images:
            result=compare_images(args.file,workspace=Path('/workspace'),allocate=allocate)
        elif len(args.file)==1:
            result=analyze(args.file[0],args.start,args.end,args.count if args.count is not None else 6,workspace=Path('/workspace'),allocate=allocate)
        else:
            parser.error('Use --images for multiple files')
    except (ValueError, OSError, KeyError, Image.DecompressionBombError, subprocess.SubprocessError) as exc:
        code = exc.args[0] if isinstance(exc, ValueError) and exc.args else "reference_media_unavailable"
        if isinstance(exc, subprocess.TimeoutExpired):
            code = "reference_scan_timeout"
        parser.exit(1, json.dumps(reference_failure("reference-frames", code), ensure_ascii=False) + "\n")
    print(json.dumps(result))


if __name__=='__main__':
    main()
