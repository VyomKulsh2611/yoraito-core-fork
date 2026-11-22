import json
import zipfile

import pytest

from yoraito_core.evidence import EvidencePack, HashChain, sha256_bytes


def test_pack_round_trip(tmp_path):
    pack = EvidencePack(tool="test-tool", version="1.2.3", meta={"tenant": "demo"})
    pack.add_bytes("bank.csv", b"date,amount\n2026-01-01,10\n")
    pack.record("match", "TX-1", {"rule": "exact"})
    out = pack.write(tmp_path / "pack.zip", key=b"secret-key")
    report = EvidencePack.verify(out, key=b"secret-key")
    assert report["ok"], report["errors"]
    assert report["files"] == 1
    assert report["chain"] == 2  # file.added + match
    assert report["signed"] is True


def test_tampered_file_fails(tmp_path):
    pack = EvidencePack(tool="test-tool")
    pack.add_bytes("bank.csv", b"original")
    out = pack.write(tmp_path / "pack.zip")
    tampered = tmp_path / "tampered.zip"
    with zipfile.ZipFile(out) as src, zipfile.ZipFile(tampered, "w") as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == "files/bank.csv":
                data = b"changed"
            dst.writestr(item, data)
    report = EvidencePack.verify(tampered)
    assert not report["ok"]
    assert any("hash mismatch" in e for e in report["errors"])


def test_chain_tamper_fails(tmp_path):
    pack = EvidencePack(tool="test-tool")
    pack.add_bytes("a.txt", b"a")
    out = pack.write(tmp_path / "pack.zip")
    tampered = tmp_path / "tampered.zip"
    with zipfile.ZipFile(out) as src:
        manifest = json.loads(src.read("manifest.json"))
        manifest["chain"][0]["payload"]["bytes"] = 999
        with zipfile.ZipFile(tampered, "w") as dst:
            for item in src.infolist():
                data = src.read(item.filename)
                if item.filename == "manifest.json":
                    data = json.dumps(manifest).encode()
                dst.writestr(item, data)
    report = EvidencePack.verify(tampered)
    assert not report["ok"]
    assert any("chain" in e for e in report["errors"])


def test_wrong_key_fails(tmp_path):
    pack = EvidencePack(tool="test-tool")
    pack.add_bytes("a.txt", b"a")
    out = pack.write(tmp_path / "pack.zip", key=b"right")
    report = EvidencePack.verify(out, key=b"wrong")
    assert not report["ok"]
    assert any("signature" in e for e in report["errors"])


def test_chain_detects_deletion():
    chain = HashChain()
    chain.append("a", "one")
    chain.append("b", "two")
    del chain.entries[0]
    ok, why = chain.verify()
    assert not ok
    assert "sequence" in why or "previous" in why


def test_sha256_bytes():
    assert sha256_bytes(b"abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def test_links_are_recorded_and_verified(tmp_path):
    from yoraito_core.evidence import EvidencePack

    pack = EvidencePack(tool="test-tool")
    pack.add_bytes("support.csv", b"a,b\n")
    pack.link("match:TX-1", "support.csv", "supported_by", {"row": 4})
    out = pack.write(tmp_path / "pack.zip")
    report = EvidencePack.verify(out)
    assert report["ok"], report["errors"]
    import json, zipfile
    with zipfile.ZipFile(out) as z:
        manifest = json.loads(z.read("manifest.json"))
    assert manifest["links"] == [{"from": "match:TX-1", "to": "support.csv", "relation": "supported_by", "meta": {"row": 4}}]
