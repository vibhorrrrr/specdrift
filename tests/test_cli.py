import json
import shutil
import sys
from pathlib import Path

from specdrift.cli import main

EX = Path(__file__).resolve().parents[1] / "examples" / "ledgerly"


def test_diff_exit_codes(capsys):
    assert main(["diff", str(EX / "spec-v1.yaml"), str(EX / "spec-v1.yaml")]) == 0
    assert main(["diff", str(EX / "spec-v1.yaml"), str(EX / "spec-v2.yaml")]) == 1
    assert "path_renamed" in capsys.readouterr().out
    main(["diff", str(EX / "spec-v1.yaml"), str(EX / "spec-v2.yaml"), "--json"])
    assert json.loads(capsys.readouterr().out)[0]["kind"] == "path_renamed"


def test_end_to_end_on_the_demo_client(tmp_path, monkeypatch):
    work = tmp_path / "client"
    shutil.copytree(EX / "client", work)
    for v in ("spec-v1.yaml", "spec-v2.yaml"):
        shutil.copy(EX / v, work / v)
    monkeypatch.chdir(work)
    monkeypatch.setenv("LEDGERLY_SPEC", str(work / "spec-v2.yaml"))
    assert main(["run", "--spec", "spec-v1.yaml"]) == 0
    assert Path(".specdrift/spec.json").exists()
    test_cmd = f'"{sys.executable}" -m pytest -q -p no:cacheprovider tests'
    main(["run", "--spec", "spec-v2.yaml", "--fix", "--exclude", "tests/*", "--test", test_cmd, "--report", "pr.md"])
    code = Path("ledgerly/client.py").read_text()
    assert '"/payments"' in code and '"page_size"' in code and '"receipt_email"' in code and "fee_cents" in code
    report = Path("pr.md").read_text(encoding="utf8")
    assert "fixed 5 automatically; 2 need you" in report
    assert "2 failed, 4 passed" in report
    assert json.loads(Path(".specdrift/spec.json").read_text())["info"]["version"] == "2.0.0"
    assert main(["run", "--spec", "spec-v2.yaml"]) == 0  # nothing new the second time


def test_report_only_prints_when_no_change_to_spec(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    shutil.copy(EX / "spec-v1.yaml", "s.yaml")
    main(["run", "--spec", "s.yaml"])
    main(["run", "--spec", "s.yaml"])
    assert "no client-visible changes" in capsys.readouterr().out


def test_printing_the_report_survives_a_legacy_console(tmp_path):
    import os
    import subprocess

    for v in ("spec-v1.yaml", "spec-v2.yaml"):
        shutil.copy(EX / v, tmp_path / v)
    env = {**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}

    def run(spec):
        return subprocess.run([sys.executable, "-m", "specdrift", "run", "--spec", spec], cwd=tmp_path, env=env, capture_output=True)

    assert run("spec-v1.yaml").returncode == 0
    r = run("spec-v2.yaml")
    assert r.returncode == 0, r.stderr.decode("cp1252", "replace")
