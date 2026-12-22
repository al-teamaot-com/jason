"""Standalone frozen-verifier proof. Run before installing candidate code."""
import os
from pathlib import Path


def test_separately_reviewed_prior_source(tmp_path, monkeypatch):
    """Use a frozen harness and projection, not imports from the tested checkout."""
    import subprocess
    import sys
    from hashlib import sha256

    repo = Path(__file__).resolve().parents[2]
    # Fixed immutable review inputs. The harness commit is itself subject to
    # independent review; advancing either reference requires a new review.
    base = "44b4e954626283db4ae31b5ef6f29d62a09d292b"
    harness = "09201691ee5ad1aecb3ab945d6c9f82b9e3eb0c3"
    files = {
        "tools/owner_objective_prior_verifier.py": "e4461ef162c23d0727718f9f7a6e9e527e0e9d3523e33dbce592ec4faaf44490",
        "tools/tests/prior_verifier_cases.py": "5e6c0a696dcd5a3078d7ab70ffd062ee8d42385a8708c252e33753d6b68616f3",
        "tools/tests/administrator_history_fixture.py": "c410707fdc043b1b777cca1097ed06a59b87dd06499cc20162f3240080c8dbba",
        "tools/tests/test_owner_objective_anchor_successor.py": "319cfebb1cd280ee3ce9b71bb6ca14604be611d95d84bfc29199714b95b100cc",
        "tools/tests/test_owner_objective_authority_enrollment.py": "7bbcad3b7e038cae10adbd606bf10c87feeec8353bbc4ce16de8b2272cf2ccf0",
        "tools/tests/test_owner_objective_current_install.py": "32e59c963548f73f023cbe96b54fc5a497c3771e4fcb9a973256ae42a8dfe76c",
        "tools/tests/test_pmv4_teams_objective_admission.py": "6983d92b242ed0a2f16f3fc13cc8598650e0cc4943e889f9edf9d629742d4021",
    }
    prior = tmp_path / "prior"
    prior.mkdir()
    # Support packages, fixture data and all transitive project imports come
    # from the fixed baseline. Never copy the working tree or inherit its paths.
    import io
    import tarfile
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path),
           "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
    # Even an inherited candidate import path must never reach either child.
    poisoned = tmp_path / "candidate-import"
    (poisoned / "tools").mkdir(parents=True)
    (poisoned / "tools/__init__.py").write_text("raise AssertionError('candidate import')\n")
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join((str(poisoned), str(repo))))
    # Git objects are data; no replace refs, checkout filters, or hooks.
    archive = subprocess.check_output(
        ["/usr/bin/git", "--no-replace-objects", "archive", base],
        cwd=repo, env=env)
    with tarfile.open(fileobj=io.BytesIO(archive)) as stream:
        stream.extractall(prior, filter="data")
    for name, expected in files.items():
        data = subprocess.check_output(
            ["/usr/bin/git", "--no-replace-objects", "cat-file", "blob", harness + ":" + name],
            cwd=repo, env=env)
        assert sha256(data).hexdigest() == expected
        target = prior / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    # Invoke this standalone test with an isolated interpreter containing only
    # third-party dependencies; it must not import any candidate packages.
    python = sys.executable
    assert Path(python).is_absolute()
    runner = r"""
import sys
from pathlib import Path
import subprocess
from functools import lru_cache
root = Path.cwd() / "prior"
sys.path[:0] = [str(root)]
from tools import owner_objective_prior_verifier as v
assert Path(v.__file__).resolve() == root / "tools/owner_objective_prior_verifier.py"
assert v.BASE == sys.argv[2]
@lru_cache(None)
def read(ref, name):
    return subprocess.check_output(
        ["/usr/bin/git", "--no-replace-objects", "cat-file", "blob", ref + ":" + name],
        cwd=sys.argv[1])
source = v.project(read)
for ref, path in ((v.BASE, v.WORKER), (v.HISTORY, v.INSTALL), (v.BASE, v.SUCCESSOR)):
    try:
        v.project(lambda sha, name: read(sha, name) + (b" " if (sha, name) == (ref, path) else b""))
    except PermissionError as error:
        assert str(error) == "PRIOR_VERIFIER_SOURCE_MISMATCH"
    else:
        raise AssertionError("altered immutable source accepted")
for name, raw in source.items():
    compile(raw, name, "exec")
    for folder, data in ((root, raw), (root.parent / "original", read(v.BASE, name))):
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
"""
    subprocess.run([python, "-I", "-B", "-c", runner, str(repo), base],
                   check=True, cwd=tmp_path, env=env, timeout=180)
    # Start a fresh interpreter after the projection is written. In particular,
    # no modules imported by the projection builder are carried into the proof.
    proof = r"""
import sys
from pathlib import Path
root = Path.cwd() / "prior"
sys.path[:0] = [str(root / name) for name in (
    ".", "tools/tests", "tools", "implementation", "implementation/runtime_service/src",
    "implementation/mcp_service/src", "implementation/connectors/openclaw/src",
    "implementation/cap-007/src")]
import pytest
result = pytest.main(["-q", "-p", "no:cacheprovider", "--import-mode=importlib",
                      "-c", str(root.parent / "pytest.ini"), "--noconftest", "--confcutdir", str(root),
                      str(root / "tools/tests/prior_verifier_cases.py")])
for name, module in tuple(sys.modules.items()):
    if name.split(".")[0] in {"tools", "kernel", "orchestrator", "jason_openclaw",
                              "jason_runtime", "jason_mcp", "connectors"}:
        origin = getattr(module, "__file__", None)
        assert origin is None or Path(origin).resolve().is_relative_to(root), (name, origin)
        assert all(Path(path).resolve().is_relative_to(root)
                   for path in getattr(module, "__path__", ())), name
raise SystemExit(result)
"""
    (tmp_path / "pytest.ini").write_text("[pytest]\n")
    subprocess.run([python, "-I", "-B", "-c", proof],
                   check=True, cwd=tmp_path, env=env, timeout=180)
