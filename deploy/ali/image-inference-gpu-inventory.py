"""Read-only NVIDIA inventory for image-inference health presentation."""
from __future__ import annotations

import csv
from dataclasses import asdict,dataclass
import subprocess


@dataclass(frozen=True)
class GPUInfo:
    index:int
    name:str
    total_mb:int
    used_mb:int
    free_mb:int
    utilization:int

    def to_dict(self)->dict:return asdict(self)


def query_gpus()->list[GPUInfo]:
    try:
        output=subprocess.check_output(['/usr/bin/nvidia-smi',
            '--query-gpu=index,name,memory.total,memory.used,memory.free,utilization.gpu',
            '--format=csv,noheader,nounits'],text=True,stderr=subprocess.STDOUT,timeout=8)
    except (OSError,subprocess.SubprocessError):return []
    return [GPUInfo(int(index),name,int(total),int(used),int(free),int(utilization))
        for index,name,total,used,free,utilization in csv.reader(
            output.splitlines(),skipinitialspace=True)]
