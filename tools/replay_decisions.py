"""Rebuild the local Rust Anything verification bridge, not the desktop extension."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from contextlib import suppress
from pathlib import Path
from tempfile import mkdtemp

from tools.decision_cases import ROOT, write_inputs


def verify(*, bench=False):
    version = subprocess.check_output(["rust-anything", "--version"], text=True).strip()
    if version != "rust-anything 6.3.0":
        raise RuntimeError("重放脚本使用 Rust Anything 6.3.0，请先核对版本")
    out = ROOT / ".build" / "rust-anything"
    out.mkdir(exist_ok=True, parents=True)
    # Every replay gets an isolated bridge. Existing evidence stays untouched.
    run = Path(mkdtemp(prefix="replay-", dir=out))
    print("本地验证目录", run, flush=True)
    reference = run / "reference"
    reference.mkdir()
    shutil.copyfile(ROOT / "backend/engine/decisions.py", reference / "decisions.py")
    inputs = run / "inputs.jsonl"
    print("本地样例", write_inputs(inputs), flush=True)
    crate = run / "pilot-decisions"
    env = {**os.environ, "PYO3_PYTHON": sys.executable, "PYTHONDONTWRITEBYTECODE": "1"}

    def rust(*args, capture=False):
        return subprocess.run(
            ["rust-anything", *args],
            env=env,
            cwd=run,
            check=True,
            stdout=subprocess.PIPE if capture else None,
            encoding="utf-8",
        ).stdout

    rust(
        "bridge",
        reference,
        "decisions.py",
        "--name",
        crate.name,
        "--end-state",
        "bindings",
        "-o",
        crate,
    )
    rust("record", crate, "--messages", "--inputs", inputs)
    port = ROOT / "rust/engine/src/port.rs"
    shutil.copyfile(port, crate / "src/port.rs")
    rust("refresh", crate)
    manifest = crate / "Cargo.toml"
    text = manifest.read_text("utf-8")
    if text.count('serde = "1"') != 1:
        raise RuntimeError("请核对 Rust Anything 生成的 serde 依赖")
    manifest.write_text(
        text.replace('serde = "1"', 'serde = { version = "1", features = ["derive"] }'),
        encoding="utf-8",
        newline="\n",
    )
    rust("build", crate)
    rust("diff", crate, "--redact")
    if bench:
        rust("bench", crate, "--explain")
    rust("gate", crate, "--held-out-cases", "160")
    contract = rust("contract", crate, capture=True)
    fingerprint = re.search(r"SHA-256 ([a-f0-9]{64})", contract)
    if not fingerprint:
        raise RuntimeError("无法确认录制摘要")
    rust("contract", crate, "--check", fingerprint[1])
    rust("shadow", crate)
    if (crate / "src/port.rs").read_bytes() != port.read_bytes():
        raise RuntimeError("重放内核和正式内核不一致")
    os.environ["RUST_ANYTHING_MODE"] = "shadow"
    sys.path.insert(0, str(crate / "shadow"))
    import pilot_decisions_shadow as shadow

    count = 0
    with inputs.open(encoding="utf-8") as rows:
        for line in rows:
            row = json.loads(line)
            # Deliberately incomplete inputs exercise exception parity.
            with suppress(KeyError, ValueError, IndexError):
                getattr(shadow, row["fn"])(*row["args"])
            count += 1
    if shadow.stats["calls"] != count or shadow.stats["mismatches"]:
        raise RuntimeError("影子调用存在差异或未完整运行")
    print(f"共 {count} 次本地影子调用，无差异。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="本地重放推荐函数，不启动应用")
    parser.add_argument("--bench", action="store_true", help="另测通用验证绑定的开销")
    verify(bench=parser.parse_args().bench)
