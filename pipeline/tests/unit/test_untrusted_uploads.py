import shutil
import zipfile
from pathlib import Path

import pytest

from a11y_pipeline.adapters.docx.preflight import _blocking_problem as docx_problem
from a11y_pipeline.adapters.pptx.preflight import _blocking_problem as deck_problem
from a11y_pipeline.adapters.tex_beamer.compile import _tex_environment, compile_project
from a11y_pipeline.bundle import unzip


def _office_file(path: Path, main_part: str, xml: bytes) -> Path:
    # A minimal zip with the part each preflight looks for
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(main_part, xml)
    return path


def test_a_document_that_expands_too_far_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A few kilobytes of upload must not become gigabytes of XML in memory
    monkeypatch.setattr(unzip, "MAX_PACKAGE_XML_SIZE", 1000)
    small = _office_file(tmp_path / "small.docx", "word/document.xml", b"<w/>")
    bomb = _office_file(tmp_path / "bomb.docx", "word/document.xml", b"<w>" + b" " * 5000 + b"</w>")
    assert docx_problem(small) is None
    problem = docx_problem(bomb)
    assert problem is not None and problem[0] == "document_too_large"


def test_a_deck_that_expands_too_far_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(unzip, "MAX_PACKAGE_SIZE", 1000)
    bomb = _office_file(tmp_path / "bomb.pptx", "ppt/presentation.xml", b" " * 5000)
    problem = deck_problem(bomb)
    assert problem is not None and problem[0] == "deck_too_large"


@pytest.mark.skipif(shutil.which("latexmk") is None, reason="TeX is not installed")
def test_an_uploaded_project_cannot_run_programs_or_read_other_files(tmp_path: Path) -> None:
    # The upload's own latexmkrc, \write18 and absolute paths are all ignored
    project = tmp_path / "project"
    project.mkdir()
    (project / "latexmkrc").write_text('system("touch rc-ran");\n', encoding="utf-8")
    secret = tmp_path / "secret.tex"
    secret.write_text("SECRET", encoding="utf-8")
    (project / "main.tex").write_text(
        "\\documentclass{article}\n"
        "\\begin{document}\n"
        f"\\IfFileExists{{{secret}}}{{\\typeout{{RESULT:READ}}}}{{\\typeout{{RESULT:BLOCKED}}}}\n"
        "\\immediate\\write18{touch shell-ran}\n"
        "Hello\n"
        "\\end{document}\n",
        encoding="utf-8",
    )
    result = compile_project(project, "main.tex", timeout_seconds=120, strict=False)
    log = (project / "main.log").read_text(encoding="utf-8", errors="replace")
    assert result.pdf_path.is_file()
    assert "RESULT:BLOCKED" in log
    assert not (project / "rc-ran").exists()
    assert not (project / "shell-ran").exists()


def test_tex_is_handed_no_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "secret")
    monkeypatch.setenv("DATABASE_URL", "postgres://user:pw@db/x")
    environment = _tex_environment()
    assert not {"ANTHROPIC_API_KEY", "AWS_SECRET_ACCESS_KEY", "DATABASE_URL"} & set(environment)
    assert environment["openin_any"] == "p"
    assert "PATH" in environment
