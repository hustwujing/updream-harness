import json
from pathlib import Path

import pytest

from sandbox_harness.common.catalog.media_catalog import (MediaCatalog)
from sandbox_harness.common.providers.minimax import (estimate_audio_duration_seconds)
from sandbox_harness.common.catalog.media_references import (inspect_reference)


ROOT=Path(__file__).resolve().parents[1]


def test_default_catalog_contains_only_real_probe_models():
    catalog = MediaCatalog()
    assert {(item["kind"], item["model"]) for item in catalog.public()} == {
        ("image", "seedream-5.0"),
        ("video", "sed2"),
        ("video", "happywan"),
        ("audio", "speech-2.8-turbo"),
        ("model3d", "v3.1-20260211"),
    }
    by_identity = {(item["kind"], item["model"]): item for item in catalog.public()}
    schemas = {kind: next(item["parameter_schema"] for item in catalog.public() if item["kind"] == kind)
        for kind in {item["kind"] for item in catalog.public()}}
    video_schema = by_identity[("video", "sed2")]["parameter_schema"]
    assert "aspect_ratio" in video_schema["optional"] and "ratio" not in video_schema["optional"]
    assert video_schema["optional"]["duration"] == "integer 4..15 or -1"
    assert set(video_schema["generation_modes"]) == {"text_to_video", "first_frame",
        "first_last_frame", "multimodal_reference", "edit_video", "extend_video"}
    assert video_schema["generation_modes"]["edit_video"]["fixed_parameters"] == {
        "aspect_ratio": "adaptive", "duration": -1}
    assert video_schema["generation_modes"]["extend_video"]["fixed_parameters"] == {
        "aspect_ratio": "adaptive"}
    assert video_schema["generation_modes"]["extend_video"]["required_parameters"] == ["extend_direction"]
    assert schemas["image"]["generation_modes"]["reference_image"]["max_references"] == 14
    video=next(item for item in catalog.public("video") if item["model"]=="sed2")
    assert video["reference_schema"]["recommended_usage"]["first_frame"]=="composition"
    assert "first_frame" not in video["reference_schema"]["usages"]
    assert schemas["image"]["limits"]["min_total_pixels"] == 2560 * 1440
    assert "voice_id" in schemas["audio"]["optional"] and "voice_setting" not in schemas["audio"]["optional"]
    assert schemas["audio"]["generation_modes"]["text_to_audio"]["references"] == 0
    assert schemas["audio"]["generation_modes"]["reference_voice"]["references"] == 1
    assert "voice_id" not in schemas["audio"]["generation_modes"]["reference_voice"]["allowed_parameters"]
    assert next(item for item in catalog.public("audio"))["reference_schema"]["roles"] == ["reference_audio"]
    assert schemas["audio"]["limits"]["max_estimated_duration_seconds"] == 180
    assert set(schemas["model3d"]["generation_modes"]) == {"text_to_model", "image_to_model",
        "multiview_to_model", "texture_model", "decimate_model", "convert_model"}
    text_mode = schemas["model3d"]["generation_modes"]["text_to_model"]
    assert "image_seed" in text_mode["allowed_parameters"]
    assert "target_format" not in text_mode["allowed_parameters"]
    assert text_mode["effects"]["quad=true"] == "output is FBX"
    assert schemas["model3d"]["limits"]["face_limit"]["smart_low_poly_triangle"] == 20_000


def test_catalog_rejects_unregistered_provider_adapter_without_fallback():
    raw=json.dumps([{"kind":"image","model":"future-image","provider":"future",
        "adapter":"future_image","route":"/v1/image","execution":"sync",
        "cancellation":"unsupported","progress":"none",
        "credential_env":"FUTURE_IMAGE_KEY"}])
    with pytest.raises(ValueError,match="media_provider_contract_not_registered:future_image"):
        MediaCatalog(raw)


def test_shared_video_edit_fixture_satisfies_every_enabled_edit_provider():
    path=ROOT/'tests/real_cases/assets/video_edit_reference.mp4'
    reference=inspect_reference(path.read_bytes(),'reference_video',path.name)
    reference.update({'role':'reference_video','usage':'edit_source','size':path.stat().st_size})
    parameters={'prompt':'subtle color grade','duration':-1,'resolution':'720p',
        'aspect_ratio':'adaptive'}
    catalog=MediaCatalog()
    catalog.validate_parameters('video','happywan',parameters,
        generation_mode='edit_video',references=[reference])


def test_seedance_matrix_fixtures_satisfy_all_reference_modes():
    def inspected(name,role,usage):
        path=ROOT/'tests/real_cases/assets'/name
        value=inspect_reference(path.read_bytes(),role,path.name)
        return {**value,'role':role,'usage':usage,'size':path.stat().st_size}
    poster=inspected('poster.png','first_frame','composition')
    rocket=inspected('rocket.png','last_frame','composition')
    video=inspected('video_edit_reference.mp4','reference_video','action')
    audio=inspected('voice-0.wav','reference_audio','audio')
    catalog=MediaCatalog();generation={'prompt':'animate','duration':4,
        'resolution':'480p','aspect_ratio':'16:9'}
    catalog.validate_parameters('video','sed2',generation,generation_mode='first_frame',
        references=[poster])
    catalog.validate_parameters('video','sed2',generation,generation_mode='first_last_frame',
        references=[poster,{**rocket,'role':'last_frame'}])
    catalog.validate_parameters('video','sed2',generation,generation_mode='multimodal_reference',
        references=[{**poster,'role':'reference_image','usage':'subject'},video,audio])
    edit={'prompt':'edit','duration':-1,'resolution':'720p','aspect_ratio':'adaptive'}
    catalog.validate_parameters('video','sed2',edit,generation_mode='edit_video',
        references=[{**video,'usage':'edit_source'}])
    catalog.validate_parameters('video','sed2',{**edit,'extend_direction':'forward'},
        generation_mode='extend_video',references=[{**video,'usage':'extend_source'}])


def test_video_catalog_exposes_model_selection_guidance_and_real_mode_boundaries():
    catalog = MediaCatalog(ark_assets_configured=False)
    videos = {item["model"]: item for item in catalog.public("video")}
    assert set(videos) == {"sed2", "happywan"}
    assert videos["sed2"]["reference_inputs_available"] is False
    assert videos["happywan"]["reference_inputs_available"] is True
    happy = videos["happywan"]["parameter_schema"]
    assert set(happy["generation_modes"]) == {"text_to_video","first_frame","last_frame",
        "first_last_frame","multimodal_reference","edit_video","extend_video"}
    assert happy["optional"]["resolution"] == ["480p", "720p", "1080p"]
    assert happy["defaults"]["resolution"] == "1080p"
    assert happy["generation_modes"]["multimodal_reference"]["max_references"] == 70
    assert happy["limits"]["max_video_bytes"] == 200*1024*1024
    assert videos["happywan"]["reference_schema"]["roles"] == [
        "reference_image","reference_video","reference_audio","first_frame","last_frame"]
    assert all(item["guidance"]["strengths"] and item["guidance"]["limitations"]
        and item["guidance"]["selection_rules"] for item in videos.values())


def test_happywan_edit_does_not_require_ark_assets():
    catalog = MediaCatalog(ark_assets_configured=False)
    source = {"role": "reference_video", "usage": "edit_source", "size": 2_000_000,
        "mime": "video/mp4", "duration_seconds": 45, "width": 1280, "height": 720,
        "fps": 29, "codec": "h264", "audio_codec": "aac"}
    catalog.validate_parameters("video", "happywan",
        {"prompt":"sync lips","duration":-1,"resolution":"480p","aspect_ratio":"adaptive","generate_audio":True},
        generation_mode="edit_video", references=[source])
    catalog.validate_parameters("video","happywan",{"prompt":"new scene","duration":45,
        "resolution":"1080p","aspect_ratio":"21:9","generate_audio":False},
        generation_mode="text_to_video")


def test_seedance_public_reference_duration_limit_matches_validation():
    catalog=MediaCatalog()
    spec=next(item for item in catalog.public('video') if item['model']=='sed2')
    limit=spec['parameter_schema']['limits']['max_reference_video_duration_seconds']
    assert limit==15
    source={'role':'reference_video','usage':'edit_source','size':1_000_000,
        'mime':'video/mp4','duration_seconds':limit,'width':1280,'height':720,
        'fps':25,'codec':'h264','audio_codec':'aac'}
    parameters={'prompt':'edit fixture','duration':-1,'aspect_ratio':'adaptive'}
    catalog.validate_parameters('video','sed2',parameters,
        generation_mode='edit_video',references=[source])
    from sandbox_harness.common.providers.contracts import ReferenceVideoTooLong
    with pytest.raises(ReferenceVideoTooLong,match='reference video must') as error:
        catalog.validate_parameters('video','sed2',parameters,
            generation_mode='edit_video',references=[{**source,'duration_seconds':limit+.042}])
    assert error.value.detail == dict(code='media_reference_video_duration_exceeded',
        scope='single', actual_seconds=15.042, max_seconds=limit)
    with pytest.raises(ReferenceVideoTooLong) as error:
        catalog.validate_parameters('video','sed2',parameters, generation_mode='edit_video',
            references=[{**source,'duration_seconds':8},
                        {**source,'usage':'action','duration_seconds':7.042}])
    assert error.value.detail == dict(code='media_reference_video_duration_exceeded',
        scope='total', actual_seconds=15.042, max_seconds=limit)


@pytest.mark.parametrize(("parameters","message"),[
    ({"prompt":"x","duration":1},"duration"),({"prompt":"x","duration":46},"duration"),
    ({"prompt":"x","duration":2.5},"duration"),({"prompt":"x","resolution":"4k"},"resolution"),
    ({"prompt":"x","aspect_ratio":"2:1"},"aspect ratio"),
    ({"prompt":"x","generate_audio":"yes"},"generate_audio"),
    ({"prompt":"x","output_format":"avi"},"output_format"),
    ({"prompt":"x","watermark":"no"},"watermark")])
def test_happywan_rejects_parameter_boundaries(parameters,message):
    with pytest.raises(ValueError,match=message):MediaCatalog().validate_parameter_shape(
        "video","happywan",parameters,generation_mode="text_to_video")


def test_happywan_enforces_mode_and_reference_boundaries():
    catalog = MediaCatalog(ark_assets_configured=False)
    source = {"role": "reference_video", "usage": "edit_source", "size": 2_000_000,
        "mime": "video/mp4", "duration_seconds": 12, "width": 1280, "height": 720,
        "fps": 29, "codec": "h264", "audio_codec": "aac"}
    parameters = {"prompt": "edit", "duration": -1, "resolution": "1080p",
        "aspect_ratio": "adaptive"}
    catalog.validate_parameters("video", "happywan", parameters,
        generation_mode="edit_video", references=[source])
    with pytest.raises(ValueError,match="requires duration=-1"):
        catalog.validate_parameters("video","happywan",{**parameters,"duration":10},
            generation_mode="edit_video",references=[source])
    with pytest.raises(ValueError,match="extend_direction"):
        catalog.validate_parameters("video","happywan",parameters,generation_mode="extend_video",
            references=[{**source,"usage":"extend_source"}])
    with pytest.raises(ValueError,match="exactly one extend_source"):
        catalog.validate_parameters("video","happywan",{**parameters,"extend_direction":"forward"},generation_mode="extend_video",
            references=[source])


def test_happywan_enforces_reference_counts_formats_and_aggregate_durations():
    catalog = MediaCatalog()
    source = {"role": "reference_video", "usage": "edit_source", "size": 2_000_000,
        "mime": "video/quicktime", "duration_seconds": 10, "width": 720, "height": 1280,
        "fps": 30, "codec": "h264", "audio_codec": "aac"}
    image = {"role": "reference_image", "usage": "style", "size": 1_000_000,
        "mime": "image/png", "width": 512, "height": 512}
    parameters = {"prompt": "edit", "duration": -1, "aspect_ratio": "adaptive"}
    catalog.validate_parameters("video","happywan",parameters,generation_mode="edit_video",
        references=[source,*[dict(image) for _ in range(50)]])
    with pytest.raises(ValueError,match="count limit"):
        catalog.validate_parameters("video","happywan",parameters,generation_mode="edit_video",
            references=[source,*[dict(image) for _ in range(51)]])
    with pytest.raises(ValueError,match="aggregate video"):
        catalog.validate_parameters("video","happywan",{"prompt":"ref"},generation_mode="multimodal_reference",
            references=[{**source,"usage":"action","duration_seconds":23},{**source,"usage":"camera","duration_seconds":23}])
    with pytest.raises(ValueError,match="mutually exclusive"):
        catalog.validate_parameters("video","happywan",{"prompt":"bad"},generation_mode="multimodal_reference",
            references=[image,{**image,"role":"first_frame"}])
    with pytest.raises(ValueError,match="outside Provider limits"):
        catalog.validate_parameters("video","happywan",parameters,generation_mode="edit_video",
            references=[{**source,"codec":"vp9"}])
    with pytest.raises(ValueError,match="outside Provider limits"):
        catalog.validate_parameters("video","happywan",parameters,generation_mode="edit_video",
            references=[{**source,"audio_codec":"opus"}])


def test_happywan_accepts_documented_reference_boundaries():
    image={"role":"reference_image","usage":"subject","size":30*1024*1024,
        "mime":"image/heic","width":240,"height":1920}
    video={"role":"reference_video","usage":"action","size":200*1024*1024,
        "mime":"video/quicktime","duration_seconds":45,"width":240,"height":1920,
        "fps":60,"codec":"hevc","audio_codec":"pcm_s24le"}
    audio={"role":"reference_audio","usage":"audio","size":15*1024*1024,
        "mime":"audio/mp3","duration_seconds":45,"codec":"mp3"}
    MediaCatalog().validate_parameters("video","happywan",{"prompt":"图1、视频1、音频1",
        "duration":2,"resolution":"480p","aspect_ratio":"21:9","generate_audio":True,
        "output_format":"mov","watermark":True},generation_mode="multimodal_reference",
        references=[image,video,audio])


@pytest.mark.parametrize("reference",[
    {"role":"reference_image","usage":"subject","size":1,"mime":"image/png","width":239,"height":240},
    {"role":"reference_image","usage":"subject","size":30*1024*1024+1,"mime":"image/png","width":240,"height":240},
    {"role":"reference_video","usage":"action","size":1,"mime":"video/mp4","duration_seconds":2,
        "width":240,"height":240,"fps":23.99,"codec":"h264","audio_codec":"aac"},
    {"role":"reference_video","usage":"action","size":1,"mime":"video/mp4","duration_seconds":45.01,
        "width":240,"height":240,"fps":24,"codec":"h264","audio_codec":"aac"},
    {"role":"reference_video","usage":"action","size":1,"mime":"video/mp4","duration_seconds":2,
        "width":240,"height":240,"fps":24,"codec":"h264","audio_codec":"pcm_s16le"},
    {"role":"reference_audio","usage":"audio","size":15*1024*1024+1,"mime":"audio/wav",
        "duration_seconds":2,"codec":"pcm_s16le"},
    {"role":"reference_audio","usage":"audio","size":1,"mime":"audio/mp4",
        "duration_seconds":2,"codec":"aac"},
])
def test_happywan_rejects_references_just_outside_documented_boundaries(reference):
    with pytest.raises(ValueError,match="outside Provider limits"):
        MediaCatalog().validate_parameters("video","happywan",{"prompt":"reference"},
            generation_mode="multimodal_reference",references=[reference])


def test_tripo_contract_rejects_invalid_reference_and_topology_combinations():
    catalog = MediaCatalog()
    catalog.validate_parameters("model3d", "v3.1-20260211", {"prompt": "a small cube",
        "face_limit": 20_000, "smart_low_poly": True}, generation_mode="text_to_model")
    image = {"role": "reference_image", "usage": "subject", "size": 1024,
        "mime": "image/png", "width": 512, "height": 512}
    catalog.validate_parameters("model3d", "v3.1-20260211", {},
        generation_mode="image_to_model", references=[image])
    with pytest.raises(ValueError, match="topology limit"):
        catalog.validate_parameters("model3d", "v3.1-20260211", {"prompt": "cube",
            "face_limit": 20_001, "smart_low_poly": True}, generation_mode="text_to_model")
    with pytest.raises(ValueError, match="2..4 unique views"):
        catalog.validate_parameters("model3d", "v3.1-20260211", {},
            generation_mode="multiview_to_model", references=[image])
    with pytest.raises(ValueError, match="input_job_id"):
        catalog.validate_parameters("model3d", "v3.1-20260211", {},
            generation_mode="texture_model")
    with pytest.raises(ValueError, match="Unsupported parameter.*image_to_model"):
        catalog.validate_parameters("model3d", "v3.1-20260211", {"prompt": "must not drift"},
            generation_mode="image_to_model", references=[image])


def test_tripo_contract_enforces_provider_parameter_dependencies():
    catalog = MediaCatalog(); job_id = "a" * 32
    catalog.validate_parameters("model3d", "v3.1-20260211", {"prompt": "cube",
        "texture": False, "image_seed": 7, "export_uv": False, "export_orientation": "+x"},
        generation_mode="text_to_model")
    with pytest.raises(ValueError, match="pbr=true conflicts"):
        catalog.validate_parameters("model3d", "v3.1-20260211",
            {"prompt": "cube", "texture": False, "pbr": True}, generation_mode="text_to_model")
    with pytest.raises(ValueError, match="texture=false does not accept"):
        catalog.validate_parameters("model3d", "v3.1-20260211",
            {"prompt": "cube", "texture": False, "texture_quality": "detailed"},
            generation_mode="text_to_model")
    with pytest.raises(ValueError, match="smart_uv requires"):
        catalog.validate_parameters("model3d", "v3.1-20260211",
            {"input_job_id": job_id, "face_limit": 5000, "topology_model": "v2.0", "smart_uv": True},
            generation_mode="decimate_model")
    with pytest.raises(ValueError, match="bake is unsupported"):
        catalog.validate_parameters("model3d", "v3.1-20260211",
            {"input_job_id": job_id, "face_limit": 5000, "topology_model": "v1.0", "bake": True},
            generation_mode="decimate_model")


@pytest.mark.parametrize("mime", ["image/gif", "image/tiff", "image/heic"])
def test_tripo_references_reject_provider_unsupported_image_formats(mime):
    reference = {"role": "reference_image", "usage": "subject", "size": 1024,
        "mime": mime, "width": 512, "height": 512}
    with pytest.raises(ValueError, match="PNG, JPEG or WebP"):
        MediaCatalog().validate_parameters("model3d", "v3.1-20260211", {},
            generation_mode="image_to_model", references=[reference])


@pytest.mark.parametrize("parameters", [
    {"prompt": "cube", "export_orientation": "forward"},
    {"prompt": "cube", "export_uv": "false"},
    {"input_job_id": "a" * 32, "texture_alignment": "closest"},
])
def test_tripo_contract_rejects_invalid_enum_and_boolean_values(parameters):
    mode = "texture_model" if "input_job_id" in parameters else "text_to_model"
    with pytest.raises(ValueError):
        MediaCatalog().validate_parameters("model3d", "v3.1-20260211", parameters,
            generation_mode=mode)


def test_catalog_rejects_sync_cancellation():
    with pytest.raises(ValueError, match="cannot be cancellable"):
        MediaCatalog(json.dumps([{
            "kind": "image", "model": "x", "provider": "p", "adapter": "a",
            "route": "/v1/providers/image", "execution": "sync",
            "cancellation": "supported", "progress": "none",
            "credential_env": "MEDIA_KEY",
        }]))


def test_public_catalog_does_not_expose_credential_environment():
    value = MediaCatalog().public()
    assert all("credential_env" not in item for item in value)


def test_explicit_catalog_inherits_builtin_model_guidance_and_modes():
    catalog = MediaCatalog(json.dumps([{
        "kind": "video", "model": "happywan", "provider": "alibaba",
        "adapter": "happywan_video", "route": "/v1/providers/video",
        "execution": "async", "cancellation": "unsupported", "progress": "provider",
        "credential_env": "SANDBOX_HARNESS_UPSTREAM_VIDEO_KEY",
    }]))
    item = catalog.public("video")[0]
    assert "edit_video" in item["parameter_schema"]["generation_modes"]
    assert item["guidance"]["selection_rules"]


@pytest.mark.parametrize(("kind", "model", "parameters"), [
    ("image", "seedream-5.0", {"prompt": "test", "size": "2048x2048"}),
    ("image", "seedream-5.0", {"prompt": "test", "size": "2560x1440"}),
    ("image", "seedream-5.0", {"prompt": "test", "size": "2304x1728"}),
    ("video", "sed2", {"prompt": "test", "duration": 5, "resolution": "480p",
        "aspect_ratio": "16:9", "generate_audio": False}),
    ("video", "sed2", {"prompt": "test", "duration": 15}),
    ("audio", "speech-2.8-turbo", {"text": "test", "voice_id": "male-qn-qingse",
        "speed": 1, "audio_format": "mp3"}),
])
def test_media_parameters_accept_only_enabled_model_contract(kind, model, parameters):
    MediaCatalog().validate_parameters(kind, model, parameters)


def test_seedream_catalog_exposes_only_deployed_size_tiers():
    item=MediaCatalog().public('image')[0]
    assert item['parameter_schema']['optional']['size']==[
        '2048x2048','2560x1440','2304x1728','explicit WIDTHxHEIGHT']
    assert item['parameter_schema']['limits']['max_dimension']==3584
    assert item['parameter_schema']['limits']['max_total_pixels']==4_624_220


@pytest.mark.parametrize(("kind", "model", "parameters"), [
    ("image", "seedream-5.0", {"prompt": "", "size": "2048x2048"}),
    ("image", "seedream-5.0", {"prompt": "test", "provider_model": "bypass"}),
    ("image", "seedream-5.0", {"prompt": "test", "size": "1920x1080"}),
    ("image", "seedream-5.0", {"prompt": "test", "size": "1536x864"}),
    ("image", "seedream-5.0", {"prompt": "test", "size": "2K"}),
    ("image", "seedream-5.0", {"prompt": "test", "size": "3K"}),
    ("image", "seedream-5.0", {"prompt": "test", "size": "4K"}),
    ("image", "seedream-5.0", {"prompt": "test", "size": "2560x1920"}),
    ("image", "seedream-5.0", {"prompt": "test", "size": "3072x2048"}),
    ("image", "seedream-5.0", {"prompt": "test", "size": "3840x2160"}),
    ("video", "sed2", {"prompt": "test", "duration": 999}),
    ("video", "sed2", {"prompt": "test", "duration": 3}),
    ("audio", "speech-2.8-turbo", {"text": "test", "audio_format": "exe"}),
    ("audio", "speech-2.8-turbo", {"text": "test", "voice_id": "Chinese_Mandarin_Explainer"}),
    ("audio", "speech-2.8-turbo", {"text": "你" * 900}),
])
def test_media_parameters_reject_invalid_or_provider_controlled_values(kind, model, parameters):
    with pytest.raises(ValueError):
        MediaCatalog().validate_parameters(kind, model, parameters)


def test_audio_duration_estimate_includes_speed_words_and_explicit_pauses():
    normal = estimate_audio_duration_seconds("这是中文。 hello world! <#2.5#>", 1)
    faster = estimate_audio_duration_seconds("这是中文。 hello world! <#2.5#>", 2)
    assert normal > faster >= 2.5


def test_voice_clone_reference_contract_enforces_provider_boundaries():
    catalog=MediaCatalog()
    reference={"role":"reference_audio","usage":"audio","size":1024,
        "mime":"audio/mpeg","duration_seconds":10,"codec":"mp3"}
    catalog.validate_parameters("audio","speech-2.8-turbo",{"text":"hello"},
        generation_mode="reference_voice",references=[reference])
    for invalid in ({**reference,"duration_seconds":9.99},
            {**reference,"duration_seconds":301},
            {**reference,"size":20*1024*1024+1},
            {**reference,"mime":"audio/ogg"}):
        with pytest.raises(ValueError,match="10..300"):
            catalog.validate_parameters("audio","speech-2.8-turbo",{"text":"hello"},
                generation_mode="reference_voice",references=[invalid])
    with pytest.raises(ValueError,match="does not accept voice_id"):
        catalog.validate_parameters("audio","speech-2.8-turbo",
            {"text":"hello","voice_id":"male-qn-qingse"},
            generation_mode="reference_voice",references=[reference])
    with pytest.raises(ValueError,match="exactly one"):
        catalog.validate_parameters("audio","speech-2.8-turbo",{"text":"hello"},
            generation_mode="reference_voice",references=[reference,reference])
    with pytest.raises(ValueError,match="use reference_voice"):
        catalog.validate_parameters("audio","speech-2.8-turbo",{"text":"hello"},
            generation_mode="text_to_audio",references=[reference])


def test_seedance_reference_modes_are_gated_by_ark_asset_configuration():
    catalog=MediaCatalog(ark_assets_configured=False)
    video=next(item for item in catalog.public("video") if item["model"]=="sed2")
    assert video["reference_inputs_available"] is False
    reference={"role":"reference_image","usage":"subject","width":640,"height":480,
        "size":1000,"mime":"image/png","duration_seconds":None,"fps":None}
    with pytest.raises(ValueError,match="Ark Asset"):
        catalog.validate_parameters("video","sed2",{"prompt":"move","duration":5},
            generation_mode="multimodal_reference",references=[reference])


def test_domain_enums_and_public_media_catalog_cannot_drift():
    from sandbox_harness.common.contracts.domain import (MediaDraftCreate, MediaReferenceInput)
    reference=MediaReferenceInput.model_json_schema()["properties"]
    roles=set(reference["role"]["enum"]);usages=set(reference["usage"]["enum"])
    draft=MediaDraftCreate.model_json_schema()["properties"]["generation_mode"]
    modes=set(next(value["enum"] for value in draft["anyOf"] if "enum" in value))
    public=MediaCatalog().public()
    catalog_roles=set().union(*(set(item["reference_schema"]["roles"]) for item in public))
    catalog_usages=set().union(*(set(item["reference_schema"]["usages"]) for item in public))
    catalog_modes=set().union(*(set(item["parameter_schema"]["generation_modes"]) for item in public))
    assert catalog_roles==roles and catalog_usages==usages and catalog_modes==modes
    for item in public:
        assert set(item["reference_schema"]["recommended_usage"].values()) <= usages


def test_parameter_shape_error_names_unknown_and_allowed_fields():
    with pytest.raises(ValueError,match=r"ratio.*allowed:.*aspect_ratio"):
        MediaCatalog().validate_parameter_shape("video","sed2",{"prompt":"test","ratio":"16:9"})
    with pytest.raises(ValueError,match=r"language_boost, voice_setting.*allowed:.*voice_id"):
        MediaCatalog().validate_parameter_shape("audio","speech-2.8-turbo",{"text":"test",
            "voice_setting":{},"language_boost":"Chinese"})


def test_known_downstream_chain_rejects_incompatible_references():
    from sandbox_harness.common.catalog.provider_preflight import validate_downstream, ProviderPreflightError
    first = dict(kind='video',model='sed2',generation_mode='first_frame',
                 role='first_frame',parameters={'prompt':'demo','duration':5})
    second = dict(first,generation_mode='multimodal_reference',role='reference_video')
    catalog = MediaCatalog()
    validate_downstream(catalog,'image',[first,second],{'size':'2048x2048'})
    wide = {'size':'3200x1200','prompt':'test'}
    catalog.validate_parameters('image','seedream-5.0',wide)
    with pytest.raises(ProviderPreflightError,match='reference_incompatible'):
        validate_downstream(catalog,'image',[first],wide)
    for steps,code in [
        ([first,first],'kind_mismatch'), ([dict(first,role='reference_image')],'role_mismatch'),
        ([dict(first,parameters={'prompt':'demo','duration':999})],'parameters_invalid'),
        ([dict(first,model='missing')],'model_unavailable'), ([first]*9,'plan_invalid'),
        ([dict(first,extra=True)],'step_invalid')]:
        with pytest.raises(ProviderPreflightError,match=code):
            validate_downstream(catalog,'image',steps,{})
    with pytest.raises(ProviderPreflightError,match='references_unavailable'):
        validate_downstream(MediaCatalog(ark_assets_configured=False),'image',[first],{})
    with pytest.raises(ProviderPreflightError,match='duration_exceeded'):
        validate_downstream(catalog,'video',[second],{'duration':600})


def test_media_cli_downstream_is_preflight_only(monkeypatch,tmp_path,capsys):
    from sandbox_runtime import media_cli
    from types import SimpleNamespace
    token = tmp_path/'cap'
    token.write_text('test')
    monkeypatch.setattr(media_cli,'capability_token_file',lambda:token)
    monkeypatch.setenv('HARNESS_GATEWAY_URL','http://gateway')
    received = []
    def post(url, **kwargs):
        received.append(kwargs['json'])
        return SimpleNamespace(is_success=True,text='{"requires_confirmation":true,"id":"draft"}')
    monkeypatch.setattr(media_cli.httpx,'post',post)
    args = ['prepare','image','--model','seedream-5.0','--parameters','{"prompt":"test"}']
    assert media_cli.main(args) == 0
    step = dict(kind='video',model='sed2',generation_mode='first_frame',
                role='first_frame',parameters={'prompt':'demo'})
    assert media_cli.main(args+['--downstream',json.dumps(step)]) == 0
    assert received[1].pop('downstream') == [step]
    assert received[0] == received[1]


def test_seedance_reference_dimensions_report_the_selected_video_and_catalog_limits():
    from sandbox_harness.common.providers.contracts import ReferenceVideoDimensions
    catalog = MediaCatalog()
    spec = next(s for s in catalog.public('video') if s['model'] == 'sed2')
    limits = spec['parameter_schema']['limits']['reference_video_dimensions']
    assert limits['min_pixels'] == 407696 and limits['max_pixels'] == 8295044
    image = dict(role='reference_image', usage='subject', width=1200, height=1200, size=145614)
    video = dict(role='reference_video', usage='action', width=832, height=468, fps=24,
                 codec='h264', size=2787561, duration_seconds=7, path='private.mp4')
    valid = dict(video, width=864, height=486)
    params = dict(prompt='private prompt', duration=7)
    with pytest.raises(ReferenceVideoDimensions) as rejected:
        catalog.validate_parameters('video', 'sed2', params, generation_mode='multimodal_reference',
                                    references=[image, valid, image, video])
    assert rejected.value.detail == dict(code='media_reference_video_dimensions_invalid',
        video_index=2, width=832, height=468, **limits)
    catalog.validate_parameters('video','sed2',params,generation_mode='multimodal_reference',
                                references=[image, valid])
