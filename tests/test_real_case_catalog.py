import hashlib
import json
from pathlib import Path
import subprocess
import sys


ROOT=Path(__file__).resolve().parents[1]


def test_real_case_catalog_is_reproducible_complete_and_parallel_specific():
    subprocess.run([sys.executable,str(ROOT/"scripts/build_real_case_catalog.py")],check=True)
    catalog=json.loads((ROOT/"tests/real_cases/cases.json").read_text())
    source=(ROOT/"tests/real_cases/source-plus-cases.json").read_bytes()
    assert catalog["source_snapshot"]["sha256"]==hashlib.sha256(source).hexdigest()
    assert catalog["source_snapshot"]["source_case_count"]==129
    assert catalog["business_case_count"]==78
    assert catalog["parallel_case_count"]==48
    assert catalog["cross_database_case_count"]==7
    assert catalog["evolution_case_count"]==23
    assert catalog["supplemental_case_count"]==57
    assert catalog["runnable_case_count"]==264
    assert len(catalog["cases"])==catalog["runnable_case_count"]
    assert len({row["id"] for row in catalog["cases"]})==len(catalog["cases"])
    assert catalog["superseded_cases"]==[]
    assert catalog["inherited_protocol_case_count"]==51
    assert {row["id"] for row in catalog["cases"] if row.get("executor")=="inherited_protocol"}=={
        f"D{value:02d}" for value in range(1,52)}
    assert {row["id"] for row in catalog["cases"] if row["id"].startswith("P")
        and not row["id"].startswith(("PF","PV","PI"))}=={
        *(f"P{value:02d}" for value in range(1,21)),
        *(f"P{value:02d}" for value in range(22,33))}
    assert [row["id"] for row in catalog["cases"] if row["id"].startswith("XDB")]==[
        f"XDB{value:02d}" for value in range(1,8)]
    assert [row["id"] for row in catalog["cases"] if row["id"].startswith("EVO")]==[
        f"EVO{value:02d}" for value in range(1,24)]
    assert [row["id"] for row in catalog["cases"] if row["executor"]=="supplemental"]==[
            "ER01","USK01","USK02","USK03","USK04","AT01","PF01","PF02","PF03","PF04","PF05","PF06","PF07","PF08","PF09",
        "PV01","PV02","PV03","PI01","PI02","PI03","QW01","MC02","MC03",
        "GPU01","GPU02","GPU03","GPU04","GPU05","GPU06",
        *(f"AFS{value:02d}" for value in range(1,13)),
        *(f"RF{value:02d}" for value in range(1,16))]
    preview=next(row for row in catalog["cases"] if row["id"]=="PV01")
    assert preview["expect"]=={"external_preview_http":200,"user_wait":True,
        "background_status":"stopped","turn_terminal":"COMPLETED","cleanup":True}
    misclassified=next(row for row in catalog["cases"] if row["id"]=="PV02")
    assert misclassified["expect"]["error_code"]=="background_service_misclassified"
    replacement=next(row for row in catalog["cases"] if row["id"]=="PV03")
    assert replacement["expect"]["internal_url_exposed"] is False
    k15=next(row for row in catalog["cases"] if row["id"]=="K15")
    assert k15["expect"]["provider_submissions_for_invalid"]==0
    assert k15["expect"]["max_total_pixels"]==4_624_220
    assert k15["coverage"]["providers"][0]["adapter"]=="ark_image"
    k16=next(row for row in catalog["cases"] if row["id"]=="K16")
    assert {row["adapter"] for row in k16["coverage"]["providers"]}=={"happywan_video"}
    assert {mode for row in k16["coverage"]["providers"] for mode in row["modes"]}=={
        "text_to_video","first_frame","last_frame","first_last_frame","multimodal_reference",
        "edit_video","extend_video"}
    k17=next(row for row in catalog["cases"] if row["id"]=="K17")
    assert k17["expect"]["artifact_roles"]==["compiler_report","rendered_media"]
    compact=next(row for row in catalog["cases"] if row["id"]=="P22")
    assert compact["executor"]=="parallel_protocol"
    assert compact["expect"]=={"compiled_jobs":2,"metadata_required":False,
        "child_harnesses":2,"continuation_count":1,"max_job_claim_seconds":2}
    autonomous=next(row for row in catalog["cases"] if row["id"]=="P23")
    assert autonomous['expect']['primary_delegated'] and autonomous['expect']['attempts_overlapped']
    complex_cases={row['id']:row for row in catalog['cases'] if row['id'] in {'P25','P26','P27'}}
    assert set(complex_cases)=={'P25','P26','P27'}
    assert all({'operation','provider','complex_skill'}<=set(row['required_features'])
        for row in complex_cases.values())
    assert complex_cases['P25']['expect']['skill']=='codex-ppt'
    assert complex_cases['P26']['expect']['skill']=='docx'
    assert complex_cases['P27']['expect']['worker_restarted'] is True
    c04=next(row for row in catalog["cases"] if row["id"]=="C04")
    assert c04["allowed_external_operations"]==["image.segment"]
    review_cases=[row for row in catalog['cases'] if row.get('review_candidate_authorized')]
    assert {row['id'] for row in review_cases}=={f'R{value:02d}' for value in range(1,17)}
    assert all('durable Child Harness' in row['prompt'] for row in review_cases)


def test_every_case_asset_is_manifested_and_available():
    catalog=json.loads((ROOT/"tests/real_cases/cases.json").read_text())
    manifest=json.loads((ROOT/"tests/real_cases/assets/manifest.json").read_text())
    entries=manifest.get("files",manifest.get("assets",manifest))
    names=set(entries if isinstance(entries,dict) else (row["name"] for row in entries))
    referenced={name for case in catalog["cases"] for name in case.get("assets",[])}
    assert referenced<=names
    assert all((ROOT/"tests/real_cases/assets"/name).is_file() for name in referenced)


def test_artifact_staging_recovery_is_a_serial_supplemental_real_gate():
    source=(ROOT/'tests/run_real_parallel_protocol.py').read_text()
    assert "'AS01':case_as01" in source
    assert "SERIAL_CASES={'P13','P19','P21','P27','P28','P29','P31','K08','AS01'}" in source
    assert "settings.data_root/'tmp'/'child-job-artifacts'" in source
    assert "settings.data_root/'tmp'/'controlled-job-artifacts'" in source
    assert "row.outcome=='COLLECTION_RETRY'" in source
    assert "staging recovery did not produce one terminal continuation" in source
