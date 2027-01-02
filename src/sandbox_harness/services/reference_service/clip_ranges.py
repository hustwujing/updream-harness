"""Locate video packets in a sparse file. This isolated reader never receives a URL."""
import os
import sys

import av


class Reader:
    def __init__(self,source,size,block):
        self.source=source
        self.size=size
        self.block=block
        self.loaded={0}

    def tell(self):
        return self.source.tell()

    def seek(self,offset,whence=os.SEEK_SET):
        return self.source.seek(offset,whence)

    def read(self,count):
        pos=self.tell()
        count=min(count,self.size-pos)
        if count<=0:
            return b''
        for index in range(pos//self.block,(pos+count-1)//self.block+1):
            if index not in self.loaded:
                print(index,flush=True)
                if sys.stdin.buffer.read(1)!=b'Y':
                    raise OSError('range unavailable')
                self.loaded.add(index)
        return self.source.read(count)


def locate(size,block,start_ms,end_ms):
    with open('source','rb',buffering=0) as src:
        reader=Reader(src,size,block)
        with av.open(reader,format='mov',options={'protocol_whitelist':'pipe','enable_drefs':'0'}) as container:
            track=container.streams.video[0]
            origin=track.start_time or 0
            tick=track.time_base
            container.seek(origin+int(start_ms/1000/tick),stream=track,backward=True)
            for packet in container.demux(track):
                # Read beyond the chosen end to account for decoder reordering.
                if packet.dts is not None and (packet.dts-origin)*tick*1000>end_ms+500:
                    break


if __name__=='__main__':
    locate(*map(int,sys.argv[1:]))
