from __future__ import annotations


MODES=("text_to_video","first_frame","last_frame","first_last_frame",
    "multimodal_reference","edit_video","extend_video")
RATIOS={"adaptive","21:9","16:9","4:3","1:1","3:4","9:16"}
IMAGE_MIMES={"image/jpeg","image/png","image/bmp","image/webp","image/heic",
    "image/heif","image/tiff","image/gif"}


class HappyWanVideoContract:
    adapter="happywan_video";kind="video"
    def validate_spec(self,spec):
        if tuple(spec.supported_generation_modes)!=MODES:
            raise ValueError("HappyWan generation modes are incomplete")
    def public(self,spec):
        return ({"roles":["reference_image","reference_video","reference_audio","first_frame","last_frame"],
            "usages":["subject","style","composition","action","camera","audio","edit_source","extend_source"],
            "recommended_usage":{"reference_image":"subject","reference_video":"action",
                "reference_audio":"audio","first_frame":"composition","last_frame":"composition"}},
            {"required":[],"optional":{"prompt":"0..25000 characters","duration":"-1 or integer 2..45",
                "resolution":["480p","720p","1080p"],"aspect_ratio":sorted(RATIOS),
                "generate_audio":"boolean","output_format":["mp4","mov"],"watermark":"boolean",
                "extend_direction":["forward","backward","both"]},
             "defaults":{"resolution":"1080p","duration":-1,"aspect_ratio":"adaptive",
                 "generate_audio":True,"output_format":"mp4","watermark":False},
             "generation_modes":{
                "text_to_video":{"references":0},"first_frame":{"roles":["first_frame"],"references":1},
                "last_frame":{"roles":["last_frame"],"references":1},
                "first_last_frame":{"roles":["first_frame","last_frame"],"references":2},
                "multimodal_reference":{"roles":["reference_image","reference_video","reference_audio"],
                    "max_images":50,"max_videos":10,"max_audio":10,"max_references":70},
                "edit_video":{"roles":["reference_image","reference_video","reference_audio"],
                    "required_usage":"edit_source","fixed_parameters":{"aspect_ratio":"adaptive","duration":-1}},
                "extend_video":{"roles":["reference_video"],"required_usage":"extend_source",
                    "required_parameters":["extend_direction"],"fixed_parameters":{"aspect_ratio":"adaptive"}}},
             "limits":{"max_images":50,"max_videos":10,"max_audio":10,"max_references":70,
                "max_image_bytes":30*1024*1024,"max_video_bytes":200*1024*1024,
                "max_audio_bytes":15*1024*1024,"video_duration_seconds":"2..45, aggregate <=45",
                "audio_duration_seconds":"2..45, aggregate <=45","video_fps":"24..60",
                "video_codecs":["h264","h265","hevc"],"output_formats":["mp4","mov"]}})
    def public_metadata(self,spec):return {"reference_inputs_available":True}
    def availability(self,spec):return True,""
    def validate_shape(self,spec,p,mode):
        if mode not in MODES:raise ValueError("HappyWan does not support generation mode: "+mode)
        allowed={"prompt","duration","resolution","aspect_ratio","generate_audio",
            "output_format","watermark"}
        if mode=="extend_video":allowed.add("extend_direction")
        unknown=set(p)-allowed
        if unknown:raise ValueError("HappyWan does not accept: "+", ".join(sorted(unknown)))
        prompt=p.get("prompt","")
        if not isinstance(prompt,str) or len(prompt)>25000:raise ValueError("HappyWan prompt exceeds 25000 characters")
        duration=p.get("duration",-1)
        if type(duration) is not int or duration!=-1 and not 2<=duration<=45:
            raise ValueError("HappyWan duration must be -1 or integer 2..45")
        if p.get("resolution","1080p") not in {"480p","720p","1080p"}:
            raise ValueError("HappyWan resolution must be 480p, 720p or 1080p")
        if p.get("aspect_ratio","adaptive") not in RATIOS:raise ValueError("HappyWan aspect ratio is invalid")
        if type(p.get("generate_audio",True)) is not bool:raise ValueError("HappyWan generate_audio must be boolean")
        if p.get("output_format","mp4") not in {"mp4","mov"}:
            raise ValueError("HappyWan output_format must be mp4 or mov")
        if type(p.get("watermark",False)) is not bool:raise ValueError("HappyWan watermark must be boolean")
        if mode=="edit_video" and (duration!=-1 or p.get("aspect_ratio","adaptive")!="adaptive"):
            raise ValueError("HappyWan edit_video requires duration=-1 and aspect_ratio=adaptive")
        if mode=="extend_video" and p.get("aspect_ratio","adaptive")!="adaptive":
            raise ValueError("HappyWan extend_video requires aspect_ratio=adaptive")
        if mode=="extend_video" and p.get("extend_direction") not in {"forward","backward","both"}:
            raise ValueError("HappyWan extend_direction is invalid")
    @staticmethod
    def _image(value):
        w,h,size=value.get("width"),value.get("height"),value.get("size",0)
        if (value.get("mime") not in IMAGE_MIMES or not isinstance(w,int) or not isinstance(h,int)
                or not 240<=w<=8000 or not 240<=h<=8000 or max(w/h,h/w)>8
                or not 0<size<=30*1024*1024):raise ValueError("HappyWan image reference is outside Provider limits")
    @staticmethod
    def _video(value):
        w,h,size,duration,fps=value.get("width"),value.get("height"),value.get("size",0),value.get("duration_seconds"),value.get("fps")
        video_codec=str(value.get("codec") or "").lower();audio_codec=str(value.get("audio_codec") or "").lower()
        allowed_audio=audio_codec in {"","aac","mp3"} or (value.get("mime")=="video/quicktime"
            and audio_codec.startswith("pcm_"))
        if (value.get("mime") not in {"video/mp4","video/quicktime"} or not isinstance(w,int)
                or not isinstance(h,int) or not 240<=w<=4096 or not 240<=h<=4096
                or max(w/h,h/w)>8 or not 0<size<=200*1024*1024 or not duration or not 2<=duration<=45
                or fps is None or not 24<=fps<=60 or video_codec not in {"h264","hevc","h265"}
                or not allowed_audio):
            raise ValueError("HappyWan video reference is outside Provider limits")
    @staticmethod
    def _audio(value):
        duration,size=value.get("duration_seconds"),value.get("size",0)
        if (value.get("mime") not in {"audio/wav","audio/mpeg","audio/mp3"} or not duration or not 2<=duration<=45
                or not 0<size<=15*1024*1024):raise ValueError("HappyWan audio reference is outside Provider limits")
    def validate(self,spec,p,mode,references):
        self.validate_shape(spec,p,mode);roles=[x.get("role") for x in references]
        frames={"first_frame","last_frame"};general={"reference_image","reference_video","reference_audio"}
        if set(roles)&frames and set(roles)&general:raise ValueError("HappyWan key frames and general references are mutually exclusive")
        required={"text_to_video":[],"first_frame":["first_frame"],"last_frame":["last_frame"],
            "first_last_frame":["first_frame","last_frame"]}.get(mode)
        if required is not None and sorted(roles)!=sorted(required):raise ValueError("HappyWan reference roles do not match generation mode")
        if mode=="multimodal_reference" and (not references or any(role not in general for role in roles)):
            raise ValueError("HappyWan multimodal_reference requires general references")
        videos=[x for x in references if x.get("role")=="reference_video"]
        if mode=="edit_video" and not any(x.get("usage")=="edit_source" for x in videos):
            raise ValueError("HappyWan edit_video requires an edit_source video")
        if mode=="extend_video" and (len(references)!=1 or len(videos)!=1 or videos[0].get("usage")!="extend_source"):
            raise ValueError("HappyWan extend_video requires exactly one extend_source video")
        images=[x for x in references if x.get("role") in {"reference_image","first_frame","last_frame"}]
        audios=[x for x in references if x.get("role")=="reference_audio"]
        if len(images)>50 or len(videos)>10 or len(audios)>10 or len(references)>70:raise ValueError("HappyWan reference count limit exceeded")
        for x in images:self._image(x)
        for x in videos:self._video(x)
        for x in audios:self._audio(x)
        if sum(x["duration_seconds"] for x in videos)>45:raise ValueError("HappyWan aggregate video duration exceeds 45 seconds")
        if sum(x["duration_seconds"] for x in audios)>45:raise ValueError("HappyWan aggregate audio duration exceeds 45 seconds")
        if not p.get("prompt","").strip() and not references:raise ValueError("HappyWan requires prompt or media")
    def provider_parameters(self,spec,p,mode):self.validate_shape(spec,p,mode);return dict(p)
