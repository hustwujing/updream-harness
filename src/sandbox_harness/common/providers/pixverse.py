from __future__ import annotations


MODES = ("text_to_video", "first_frame", "multimodal_reference")
QUALITIES = ("480p", "720p", "1080p", "2k")
RATIOS = ("16:9", "9:16", "4:3", "3:4", "1:1", "2:3", "3:2", "21:9")


class PixVerseV7Contract:
    adapter = "pixverse_v7_video"
    kind = "video"

    def validate_spec(self, spec):
        if spec.model != "pixverse-v7" or tuple(spec.supported_generation_modes) != MODES:
            raise ValueError("PixVerse V7 model or modes are invalid")

    def public(self, spec):
        return ({"roles": ["first_frame", "reference_image", "reference_video", "reference_audio"],
                 "usages": ["subject", "style", "composition", "action", "camera", "audio"],
                 "recommended_usage": {"first_frame": "composition", "reference_image": "subject",
                     "reference_video": "action", "reference_audio": "audio"}},
                {"required": [], "optional": {"prompt": "0..20000 characters; required except single-image mode",
                     "duration": "integer 3..60", "resolution": list(QUALITIES),
                     "aspect_ratio": [*RATIOS, "auto (one reference video only)"],
                     "generate_audio": "boolean", "watermark": "boolean",
                     "seed": "integer 0..2147483647"},
                 "defaults": {"duration": 5, "resolution": "720p", "aspect_ratio": "16:9",
                     "generate_audio": False, "watermark": False},
                 "generation_modes": {"text_to_video": {"references": 0},
                     "first_frame": {"roles": ["first_frame"], "references": 1},
                     "multimodal_reference": {"roles": ["reference_image", "reference_video", "reference_audio"],
                         "max_images": 30, "max_videos": 5, "max_audio": 5}},
                 "limits": {"max_image_bytes": 20 * 1024 * 1024,
                     "max_reference_image_bytes": 10 * 1024 * 1024,
                     "max_video_bytes": 50 * 1024 * 1024,
                     "max_audio_bytes": 15 * 1024 * 1024,
                     "video_duration_seconds": "3..30 per clip, total <=30",
                     "audio_duration_seconds": "3..30 per clip, total <=30"}})

    def public_metadata(self, spec):
        return {"reference_inputs_available": True}

    def availability(self, spec):
        return True, ""

    def validate_shape(self, spec, parameters, mode):
        if mode not in MODES:
            raise ValueError("PixVerse V7 does not support generation mode: " + mode)
        allowed = {"prompt", "duration", "resolution", "aspect_ratio", "generate_audio", "watermark", "seed"}
        if set(parameters) - allowed:
            raise ValueError("PixVerse V7 unsupported parameters")
        prompt = parameters.get("prompt", "")
        if not isinstance(prompt, str) or len(prompt) > 20000:
            raise ValueError("PixVerse V7 prompt must be at most 20000 characters")
        if mode != "first_frame" and not prompt.strip():
            raise ValueError("PixVerse V7 requires a prompt for this mode")
        duration = parameters.get("duration", 5)
        if type(duration) is not int or not 3 <= duration <= 60:
            raise ValueError("PixVerse V7 duration must be an integer from 3 to 60")
        if parameters.get("resolution", "720p") not in QUALITIES:
            raise ValueError("PixVerse V7 resolution is invalid")
        ratio = parameters.get("aspect_ratio", "16:9")
        if mode == "first_frame" and "aspect_ratio" in parameters:
            raise ValueError("PixVerse V7 image-to-video follows the input aspect ratio")
        if ratio not in RATIOS and not (mode == "multimodal_reference" and ratio == "auto"):
            raise ValueError("PixVerse V7 aspect ratio is invalid")
        if type(parameters.get("generate_audio", False)) is not bool:
            raise ValueError("PixVerse V7 generate_audio must be boolean")
        if type(parameters.get("watermark", False)) is not bool:
            raise ValueError("PixVerse V7 watermark must be boolean")
        seed = parameters.get("seed", 0)
        if type(seed) is not int or not 0 <= seed <= 2**31 - 1:
            raise ValueError("PixVerse V7 seed must be a nonnegative integer")

    def validate(self, spec, parameters, mode, references):
        self.validate_shape(spec, parameters, mode)
        roles = [item.get("role") for item in references]
        expected_kind = {"first_frame": "image", "reference_image": "image",
                         "reference_video": "video", "reference_audio": "audio"}
        if any(expected_kind.get(item.get("role")) != item.get("kind") for item in references):
            raise ValueError("PixVerse V7 reference role and kind do not match")
        if mode == "text_to_video" and roles:
            raise ValueError("PixVerse V7 text-to-video takes no references")
        if mode == "first_frame" and roles != ["first_frame"]:
            raise ValueError("PixVerse V7 image-to-video needs one first_frame")
        if mode != "multimodal_reference":
            items = references
        else:
            if not references or any(role not in {"reference_image", "reference_video", "reference_audio"} for role in roles):
                raise ValueError("PixVerse V7 reference mode needs supported references")
            items = references
        groups = {kind: [item for item in items if item.get("kind") == kind] for kind in ("image", "video", "audio")}
        if len(groups["image"]) > 30 or len(groups["video"]) > 5 or len(groups["audio"]) > 5:
            raise ValueError("PixVerse V7 reference count exceeded")
        if (mode == "multimodal_reference" and parameters.get("aspect_ratio") == "auto"
                and (len(references) != 1 or len(groups["video"]) != 1)):
            raise ValueError("PixVerse V7 auto aspect ratio requires exactly one video reference")
        for item in groups["image"]:
            if (item.get("mime") not in {"image/jpeg", "image/png", "image/webp"}
                    or type(item.get("size")) is not int or not 0 < item["size"] <=
                    (10 if mode == "multimodal_reference" else 20) * 1024 * 1024
                    or not all(type(item.get(axis)) is int and 0 < item[axis] <= 10000 for axis in ("width", "height"))):
                raise ValueError("PixVerse V7 image reference is outside upload limits")
        for kind, mimes in (("video", {"video/mp4", "video/quicktime"}),
                            ("audio", {"audio/mpeg", "audio/mp3", "audio/wav", "audio/x-wav", "audio/mp4", "audio/x-m4a"})):
            for item in groups[kind]:
                duration = item.get("duration_seconds")
                if (item.get("mime") not in mimes or not isinstance(duration, (int, float))
                        or not 3 <= duration <= 30 or type(item.get("size")) is not int
                        or not 0 < item["size"] <= (50 if kind == "video" else 15) * 1024 * 1024
                        or kind == "video" and not all(type(item.get(axis)) is int
                            and 0 < item[axis] <= 1920 for axis in ("width", "height"))):
                    raise ValueError("PixVerse V7 media reference is outside duration or format limits")
            if sum(item["duration_seconds"] for item in groups[kind]) > 30:
                raise ValueError("PixVerse V7 aggregate reference duration exceeds 30 seconds")

    def provider_parameters(self, spec, parameters, mode):
        self.validate_shape(spec, parameters, mode)
        result = {"duration": parameters.get("duration", 5),
                  "resolution": parameters.get("resolution", "720p").upper()}
        if mode != "first_frame":
            result["aspect_ratio"] = parameters.get("aspect_ratio", "16:9")
        if "generate_audio" in parameters:
            result["audio"] = parameters["generate_audio"]
        if "watermark" in parameters:
            result["watermark"] = parameters["watermark"]
        if "seed" in parameters:
            result["seed"] = parameters["seed"]
        return result
