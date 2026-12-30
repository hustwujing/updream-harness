#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from zipfile import ZipFile

from PIL import Image, ImageFont
from openpyxl import Workbook
from reportlab.pdfgen import canvas


REQUIRED_FILES = {
    "academy-guide": ["LICENSE.txt"],
    "algorithmic-art": ["templates/generator_template.js", "templates/viewer.html"],
    "anatomy": ["kit/audit.mjs", "examples/dial-indicator/build.mjs"],
    "brainstorming": ["LICENSE", "scripts/server.cjs", "scripts/start-server.sh", "scripts/stop-server.sh"],
    "brand-guidelines": ["LICENSE.txt"],
    "canvas-design": ["canvas-fonts/InstrumentSans-Regular.ttf"],
    "claude-api": ["shared/models.md", "curl/examples.md"],
    "cn-shopping": ["scripts/search.py", "LICENSE.txt"],
    "codex-ppt": ["scripts/assemble_ppt.py", "docs/workflow-gates-and-progress.md"],
    "diagram-design": ["assets/example-flowchart.html", "scripts/self_check.py"],
    "discernment-nudge": ["LICENSE.txt"],
    "doc-and-modernize": ["references/copilot-instructions.template.md", "references/migration-hazards.md"],
    "doc-coauthoring": [],
    "docx": ["scripts/office/validate.py", "scripts/merge_runs.py"],
    "drawio-skill": ["scripts/diagramctl.py", "data/diagram-ir.schema.json"],
    "data-quality-audit": ["LICENSE", "scripts/null_counter.py", "scripts/duplicate_finder.py"],
    "frontend-design": ["LICENSE.txt"],
    "image-to-editable-ppt": ["cli/pyproject.toml", "prompts/page-worker.md"],
    "internal-comms": ["examples/3p-updates.md", "examples/faq-answers.md"],
    "mcp-builder": ["scripts/connections.py", "reference/python_mcp_server.md"],
    "manim-video": ["README.md", "references/scene-planning.md", "scripts/setup.sh", "LICENSE"],
    "media-processing": ["LICENSE.txt"],
    "pdf": ["forms.md", "scripts/convert_pdf_to_images.py"],
    "pptx": ["scripts/office/validate.py", "scripts/office/soffice.py", "scripts/thumbnail.py"],
    "programmatic-eda": ["LICENSE", "scripts/data_overview.py", "scripts/null_profiler.py"],
    "query-validation": ["LICENSE", "scripts/sql_lint.py", "references/sql_anti_patterns.md"],
    "skill-creator": ["scripts/quick_validate.py", "references/schemas.md"],
    "slack-gif-creator": ["core/gif_builder.py", "core/validators.py"],
    "systematic-debugging": ["LICENSE", "find-polluter.sh", "root-cause-tracing.md"],
    "theme-factory": ["theme-showcase.pdf", "themes/modern-minimalist.md"],
    "verification-before-completion": ["LICENSE"],
    "web-artifacts-builder": ["scripts/init-artifact.sh", "scripts/shadcn-components.tar.gz"],
    "webapp-testing": ["scripts/with_server.py", "examples/static_html_automation.py"],
    "writing-plans": ["LICENSE"],
    "xlsx": ["scripts/recalc.py", "scripts/office/validate.py"],
}



def run(*command: str, cwd: Path | None = None) -> str:
    return subprocess.run(command, cwd=cwd, check=True, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=180).stdout


@contextmanager
def probe(row):
    try:
        yield
    except Exception as exc:
        row["passed"] = False
        row.setdefault("error", type(exc).__name__)
        if isinstance(exc, subprocess.CalledProcessError):
            row["exit_code"] = exc.returncode
            code = ("offline_dependency_unavailable"
                    if "offline dependency unavailable:" in str(exc.stdout or "")
                    else "skill_command_failed")
        elif isinstance(exc, subprocess.TimeoutExpired):
            code = "skill_command_timeout"
        elif isinstance(exc, FileNotFoundError):
            code = "skill_resource_missing"
        elif isinstance(exc, ImportError):
            code = "skill_import_failed"
        elif isinstance(exc, AssertionError):
            code = "skill_check_failed"
        else:
            code = "skill_probe_failed"
        row.setdefault("error_code", code)
    else:
        row.setdefault("passed", True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mounted", choices=("codex", "claude", "deepseek"))
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    # The image test runs as 10001. A mounted Ali workspace can use the
    # separate 10002 account under the image-owned scratch directory.
    uid = os.getuid()
    if not __debug__ or not (uid == 10001 or (args.mounted and uid == 10002)):
        raise SystemExit("skill_smoke_requires_runtime_uid_and_assertions")
    results = {"harnesses": {}, "artifacts": {}, "skills": {}}
    scratch = Path("/workspace/tmp")
    if not args.mounted:
        scratch.mkdir(exist_ok=True)
    if (scratch.is_symlink() or not scratch.is_dir() or scratch.stat().st_uid not in {10001, uid}
            or not os.access(scratch, os.W_OK | os.X_OK)):
        raise SystemExit("invalid_scratch_root")
    with tempfile.TemporaryDirectory(dir=scratch, prefix="skill-smoke-") as tmp:
        if Path(tmp).stat().st_uid != uid or Path(tmp).is_symlink():
            raise SystemExit("invalid_scratch_owner")
        if args.mounted:
            # Inspect the current grant only. Never install into the live workspace.
            folder = "dsh" if args.mounted == "deepseek" else args.mounted
            root = Path("/workspace/state") / folder / "skills"
            results["harnesses"][args.mounted] = sum(
                (root / key / "SKILL.md").is_file() for key in REQUIRED_FILES)
        else:
            from sandbox_runtime.skills import bundle_root, materialize_skills
            root = bundle_root()
            manifest = json.loads((root / "manifest.json").read_text())
            assert {row["id"] for row in manifest["skills"]} == set(REQUIRED_FILES)
            for harness in ("codex", "claude", "deepseek"):
                selected = {r["id"]: r["content_sha256"] for r in manifest["skills"]
                            if harness in r["supported_harnesses"]}
                installed = materialize_skills(harness, Path(tmp), sorted(selected), selected)
                assert installed["skill_count"] == len(selected)
                results["harnesses"][harness] = installed["skill_count"]
        audit(root, Path(tmp), results)
    results["passed"] = all(row["passed"] for row in results["skills"].values())
    text = json.dumps(results, sort_keys=True)
    if args.report:
        with args.report.open("x") as file:
            file.write(text)
    else:
        print(text)
    if not results["passed"]:
        raise SystemExit(1)


def audit(ROOT, WORK, results):
    for skill_id, resources in REQUIRED_FILES.items():
        row = results["skills"][skill_id] = {"evidence": []}
        with probe(row):
            skill_root = ROOT / skill_id
            entry = (skill_root / "SKILL.md").read_text()
            name = re.search(r"^name:\s*['\"]?([a-z0-9][a-z0-9-]*)", entry, re.MULTILINE)
            assert name and name.group(1) == skill_id and len(entry) >= 200
            for relative in resources:
                path = skill_root / relative
                assert path.is_file() and path.stat().st_size > 0
            row["evidence"].extend(["entry_contract", *resources])

    def evidence(skill_id, *values):
        results["skills"][skill_id]["evidence"].extend(values)

    def check(skill_id):
        return probe(results["skills"][skill_id])

    with check("cn-shopping"):
        import runpy
        select = runpy.run_path(str(ROOT / "cn-shopping/scripts/search.py"))["select_items"]
        item = dict(platform="jd", price_final=840, title="保温杯",
                    detail_url="https://yuantoutao.com/p/jd/example")
        rows = select([dict(item, demo=True), item, item], "jd", 3)
        assert len(rows) == 1 and rows[0]["货架参考价（元）"] == "8.40"
        evidence("cn-shopping", "validated_shelf_price")

    with check("algorithmic-art"):
        run("node", "--check", str(ROOT / "algorithmic-art/templates/generator_template.js"))
        assert "canvas" in (ROOT / "algorithmic-art/templates/viewer.html").read_text().lower()
        evidence("algorithmic-art", "node_syntax", "viewer_canvas")

    with check("canvas-design"):
        fonts = sorted((ROOT / "canvas-design/canvas-fonts").glob("*.ttf"))
        assert len(fonts) >= 20
        for font in fonts:
            ImageFont.truetype(str(font), 18)
        evidence("canvas-design", f"fonts_loaded:{len(fonts)}")

    with check("claude-api"):
        run("python3", "-c", "import anthropic")
        evidence("claude-api", "anthropic_import")

    with check("mcp-builder"):
        run("python3", "-c", "import mcp; import connections", cwd=ROOT / "mcp-builder/scripts")
        evidence("mcp-builder", "mcp_connection_import")

    with check("drawio-skill"):
        graph = WORK / "graph.json"
        graph.write_text(json.dumps({"direction":"LR","nodes":[{"id":"api","label":"API"},
            {"id":"worker","label":"Worker"}],"edges":[{"source":"api","target":"worker","label":"job"}]}))
        drawio = WORK / "architecture.drawio";drawio_png = WORK / "architecture.png"
        run("python3",str(ROOT/"drawio-skill/scripts/autolayout.py"),str(graph),"-o",str(drawio))
        run("python3",str(ROOT/"drawio-skill/scripts/validate.py"),str(drawio),"--score")
        run("drawio","-x","-f","png","--width","800","-o",str(drawio_png),str(drawio))
        with Image.open(drawio_png) as image:assert image.width>100 and image.height>50
        results["artifacts"]["drawio_png"] = drawio_png.stat().st_size
        evidence("drawio-skill", "validated_drawio", "exported_png")

    with check("diagram-design"):
        diagram_html = ROOT / "diagram-design/assets/example-flowchart.html"
        diagram_png = WORK / "diagram-design.png"
        run("python3",str(ROOT/"diagram-design/scripts/self_check.py"),str(diagram_html))
        run("python3",str(ROOT/"diagram-design/scripts/export_png.py"),str(diagram_html),str(diagram_png),"1")
        with Image.open(diagram_png) as image:assert image.width>=900 and image.height>=600
        results["artifacts"]["diagram_design_png"] = diagram_png.stat().st_size
        evidence("diagram-design", "self_check", "exported_png")

    with check("anatomy"):
        anatomy = WORK / "anatomy";shutil.copytree(ROOT/"anatomy",anatomy)
        run("chmod", "-R", "u+w", str(anatomy))
        run("node","examples/dial-indicator/build.mjs",cwd=anatomy)
        anatomy_html = anatomy / "examples/dial-indicator/dial-indicator.html"
        anatomy_png = WORK / "anatomy.png"
        run("node",str(anatomy/"scripts/capture.mjs"),str(anatomy_html),"--out",str(anatomy_png),"--width","390",cwd=anatomy)
        with Image.open(anatomy_png) as image:assert image.width>=390 and image.height>300
        results["artifacts"]["anatomy_png"] = anatomy_png.stat().st_size
        run("node", "--test", "scripts/lines.test.mjs", cwd=anatomy)
        evidence("anatomy", "example_build", "browser_capture", "node_test")

    with check("manim-video"):
        manim_dir = WORK / "manim"
        manim_dir.mkdir()
        manim_script = manim_dir / "smoke.py"
        manim_script.write_text("""from manim import MathTex, Scene, Write

class SmokeScene(Scene):
    def construct(self):
        formula = MathTex(r"e^{i\\pi}+1=0")
        self.play(Write(formula), run_time=0.2)
        self.wait(0.1)
""")
        run("manim", "-ql", "--disable_caching", "--media_dir", str(manim_dir / "media"),
            str(manim_script), "SmokeScene")
        videos = sorted((manim_dir / "media").glob("videos/smoke/480p15/SmokeScene.mp4"))
        assert len(videos) == 1 and videos[0].stat().st_size > 0
        video_probe = json.loads(run("ffprobe", "-v", "error", "-show_entries",
            "format=duration:stream=codec_name,width,height", "-of", "json", str(videos[0])))
        duration = float(video_probe["format"]["duration"])
        assert duration > 0 and any(stream.get("codec_name") == "h264" for stream in video_probe["streams"])
        results["artifacts"]["manim_mp4"] = videos[0].stat().st_size
        evidence("manim-video", "latex_scene_render", "ffprobe_mp4")

    with check("docx"):
        docx = WORK / "document.docx"
        node_docx = WORK / "document.cjs"
        node_docx.write_text("""const fs=require('fs');const {Document,Packer,Paragraph}=require('docx');
const d=new Document({sections:[{children:[new Paragraph('updream-harness skill smoke')]}]});
Packer.toBuffer(d).then(b=>fs.writeFileSync(process.argv[2],b));\n""")
        run("node",str(node_docx),str(docx))
        run("python3",str(ROOT/"docx/scripts/office/soffice.py"),"--headless","--convert-to","pdf","--outdir",str(WORK),str(docx))
        assert (WORK/"document.pdf").is_file()
        results["artifacts"]["docx"] = docx.stat().st_size
        evidence("docx", "created_docx", "libreoffice_pdf")

    with check("codex-ppt"):
        deck_dir=WORK/"deck"/"SmokeDeck"/"origin_image";deck_dir.mkdir(parents=True)
        Image.new("RGB",(1280,720),(35,91,78)).save(deck_dir/"slide_01.png")
        run("python3",str(ROOT/"codex-ppt/scripts/assemble_ppt.py"),str(WORK/"deck"),"SmokeDeck.pptx")
        pptx=WORK/"deck"/"SmokeDeck"/"SmokeDeck.pptx"
        with ZipFile(pptx) as archive:assert "ppt/slides/slide1.xml" in archive.namelist()
        run("libreoffice","--headless","--convert-to","pdf","--outdir",str(WORK),str(pptx))
        assert (WORK/"SmokeDeck.pdf").is_file()
        results["artifacts"]["codex_ppt"] = pptx.stat().st_size
        evidence("codex-ppt", "assembled_pptx", "libreoffice_pdf")

    with check("pptx"):
        editable_script=WORK/'editable-pptx.cjs';editable_pptx=WORK/'EditableSmoke.pptx'
        editable_script.write_text("""const pptxgen=require('pptxgenjs');
const pptx=new pptxgen();pptx.layout='LAYOUT_WIDE';
const slide=pptx.addSlide();slide.addText('可编辑演示文稿',{x:0.8,y:0.7,w:5.2,h:0.6,fontFace:'Arial',fontSize:28,bold:true,margin:0});
slide.addShape(pptx.ShapeType.roundRect,{x:0.8,y:1.7,w:3.2,h:1.2,rectRadius:0.08,fill:{color:'DDEBF7'},line:{color:'4472C4'}});
slide.addText('原生文字与形状',{x:1.1,y:2.05,w:2.6,h:0.35,fontFace:'Arial',fontSize:18,align:'center',margin:0});
pptx.writeFile({fileName:process.argv[2]});
""")
        run('node',str(editable_script),str(editable_pptx))
        run('python3',str(ROOT/'pptx/scripts/office/validate.py'),str(editable_pptx))
        run('python3',str(ROOT/'pptx/scripts/office/soffice.py'),'--headless','--convert-to','pdf',
            '--outdir',str(WORK),str(editable_pptx))
        with ZipFile(editable_pptx) as archive:
            slide_xml=archive.read('ppt/slides/slide1.xml').decode()
            assert '可编辑演示文稿' in slide_xml and '原生文字与形状' in slide_xml
        results['artifacts']['editable_pptx']=editable_pptx.stat().st_size
        evidence('pptx','native_text_and_shape','ooxml_validated','libreoffice_pdf')

    with check("xlsx"):
        workbook=Workbook();sheet=workbook.active;sheet["A1"]=2;sheet["A2"]=3;sheet["A3"]="=SUM(A1:A2)"
        xlsx=WORK/"formula.xlsx";workbook.save(xlsx)
        recalc=json.loads(run("python3",str(ROOT/"xlsx/scripts/recalc.py"),str(xlsx)))
        assert recalc["status"]=="success" and recalc["total_errors"]==0
        results["artifacts"]["xlsx"] = xlsx.stat().st_size
        evidence("xlsx", "formula_recalculation")

    with check("pdf"):
        pdf=WORK/"report.pdf";writer=canvas.Canvas(str(pdf));writer.drawString(72,720,"updream-harness skill smoke");writer.save()
        run("qpdf","--check",str(pdf));run("pdftoppm","-png","-singlefile",str(pdf),str(WORK/"report"))
        assert (WORK/"report.png").is_file()
        results["artifacts"]["pdf"] = pdf.stat().st_size
        evidence("pdf", "qpdf_check", "poppler_render")

    with check("image-to-editable-ppt"):
        source=WORK/"source.png";Image.new("RGB",(640,360),(245,245,240)).save(source)
        doctor=json.loads(run("editppt","doctor","--json"))
        assert all(doctor["dependencies"].values())
        edit_run=WORK/"editppt-run"
        run("editppt","prepare",str(source),"--job-dir",str(edit_run),"--no-text-hints")
        assert (edit_run/"deck_manifest.json").is_file() and (edit_run/"pages/page_001/source.png").is_file()
        results["artifacts"]["editppt_manifest"] = (edit_run/"deck_manifest.json").stat().st_size
        evidence("image-to-editable-ppt", "doctor", "prepared_manifest")

    with check("slack-gif-creator"):
        gif_script = WORK / "gif-smoke.py"
        gif_script.write_text("""import sys
sys.path.insert(0, sys.argv[2])
from core.frame_composer import create_blank_frame, draw_circle
from core.gif_builder import GIFBuilder
b=GIFBuilder(64,64,5)
for x in (16,32,48):
 f=create_blank_frame(64,64,(255,255,255));draw_circle(f,(x,32),8,(34,120,210));b.add_frame(f)
print(b.save(sys.argv[1]))
""")
        gif_dir = ROOT / "slack-gif-creator"
        gif = WORK / "skill.gif"
        run("python3", str(gif_script), str(gif), str(gif_dir), cwd=gif_dir)
        assert gif.is_file() and gif.stat().st_size > 0
        evidence("slack-gif-creator", "animated_gif")

    with check("theme-factory"):
        themes = sorted((ROOT / "theme-factory/themes").glob("*.md"))
        assert len(themes) == 10 and all(path.stat().st_size > 400 for path in themes)
        evidence("theme-factory", "ten_theme_contracts")

    with check("skill-creator"):
        sample_skill = WORK / "sample-skill";sample_skill.mkdir()
        (sample_skill / "SKILL.md").write_text("""---
name: sample-skill
description: Use this skill to validate a complete sample skill in the Runtime image.
---
# Sample skill
Follow the requested sample workflow and return the resulting artifact.
""")
        run("python3", str(ROOT / "skill-creator/scripts/quick_validate.py"), str(sample_skill))
        evidence("skill-creator", "quick_validate")

    with check("web-artifacts-builder"):
        run("bash", "-n", str(ROOT / "web-artifacts-builder/scripts/init-artifact.sh"))
        run("bash", "-n", str(ROOT / "web-artifacts-builder/scripts/bundle-artifact.sh"))
        run("tar", "-tzf", str(ROOT / "web-artifacts-builder/scripts/shadcn-components.tar.gz"))
        evidence("web-artifacts-builder", "shell_syntax", "component_archive")
        scripts = ROOT / "web-artifacts-builder/scripts"
        run("bash", str(scripts / "init-artifact.sh"), "demo", cwd=WORK)
        run("bash", str(scripts / "bundle-artifact.sh"), cwd=WORK / "demo")
        html = WORK / "demo/bundle.html"
        assert html.stat().st_size > 1000 and "<script" in html.read_text()
        evidence("web-artifacts-builder", "offline_build")

    with check("webapp-testing"):
        run("python3", str(ROOT / "webapp-testing/scripts/with_server.py"), "--help")
        evidence("webapp-testing", "server_runner_cli")
        from playwright.sync_api import sync_playwright
        with sync_playwright() as engine:
            browser = engine.chromium.launch(headless=True, args=["--no-sandbox"])
            page = browser.new_page()
            page.set_content("<button onclick='this.innerText=42'>Test</button>")
            page.locator("button").click(timeout=5000)
            assert page.locator("button").inner_text() == "42"
            browser.close()
        evidence("webapp-testing", "browser_click")

    with check("media-processing"):
        video = WORK / "fixture.mp4"
        run("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:d=0.4",
            "-f", "lavfi", "-i", "anullsrc", "-shortest", "-c:v", "libx264", "-c:a", "aac", str(video))
        data = json.loads(run("ffprobe", "-v", "error", "-show_streams", "-of", "json", str(video)))
        assert {s["codec_type"] for s in data["streams"]} == {"audio", "video"}
        evidence("media-processing", "audio_video_fixture")

    with check("systematic-debugging"):
        run("bash", "-n", str(ROOT / "systematic-debugging/find-polluter.sh"))
        evidence("systematic-debugging", "polluter_script_syntax", "debugging_references")

    with check("brainstorming"):
        run("bash", "-n", str(ROOT / "brainstorming/scripts/start-server.sh"))
        run("bash", "-n", str(ROOT / "brainstorming/scripts/stop-server.sh"))
        run("node", "--check", str(ROOT / "brainstorming/scripts/server.cjs"))
        evidence("brainstorming", "visual_companion_shell_syntax", "visual_companion_node_syntax")

    with check("verification-before-completion"):
        assert "NO COMPLETION CLAIMS WITHOUT FRESH VERIFICATION EVIDENCE" in (
            ROOT / "verification-before-completion/SKILL.md").read_text()
        evidence("verification-before-completion", "evidence_gate_contract")
    with check("writing-plans"):
        assert "Every plan MUST start with this header" in (ROOT / "writing-plans/SKILL.md").read_text()
        evidence("writing-plans", "plan_structure_contract")

    analytics = WORK / "analytics.csv"
    analytics.write_text("id,value,category\n1,10,a\n2,,a\n2,30,b\n")
    with check("programmatic-eda"):
        overview = run("python3", str(ROOT / "programmatic-eda/scripts/data_overview.py"),
            "--input", str(analytics))
        assert "Shape:" in overview
        evidence("programmatic-eda", "deterministic_csv_overview")

    with check("data-quality-audit"):
        nulls = run("python3", str(ROOT / "data-quality-audit/scripts/null_counter.py"),
            "--input", str(analytics))
        duplicates = run("python3", str(ROOT / "data-quality-audit/scripts/duplicate_finder.py"),
            "--input", str(analytics), "--key", "id")
        assert "value" in nulls and "Full-row duplicates" in duplicates
        evidence("data-quality-audit", "null_and_duplicate_audit")

    with check("query-validation"):
        lint = run("python3", str(ROOT / "query-validation/scripts/sql_lint.py"),
            "--sql", "SELECT * FROM events", "--dialect", "postgres")
        assert "SELECT *" in lint and "full table scan" in lint
        evidence("query-validation", "sqlglot_postgres_lint")

    for skill_id in ("academy-guide", "brand-guidelines", "discernment-nudge",
            "doc-and-modernize", "doc-coauthoring", "frontend-design", "internal-comms"):
        evidence(skill_id, "instruction_resource_contract")

    assert len(results["skills"]) == len(REQUIRED_FILES)

if __name__ == "__main__":
    main()
