"""Run the real C runtime against a synthetic file and writable overlay."""
import pathlib
import subprocess
import sys
import tempfile

with tempfile.TemporaryDirectory(prefix="codrecomp-files-") as tmp:
    root = pathlib.Path(tmp)
    install, overlay, mods = root / "install", root / "overlay", root / "mods"
    install.mkdir()
    overlay.mkdir()
    (mods / "somemod").mkdir(parents=True)
    (mods / "somemod" / "mod.pk3").write_bytes(b"PK\x03\x04")
    (install / "fixture.pk3").write_bytes(b"PK\x03\x04")
    file_copy_fixture = bytes((i * 53 + 71) & 255 for i in range(16 * 1024 + 147))
    (install / "copy_fixture.bin").write_bytes(file_copy_fixture)
    (overlay / "temp.svg").write_bytes(b"new autosave content")
    (overlay / "autosave.svg").write_bytes(b"old")
    subprocess.run([sys.argv[1], str(install), str(overlay), str(mods)], check=True)
    assert (overlay / "autosave.svg").read_bytes() == b"new autosave content"
    assert not (overlay / "temp.svg").exists()
    assert (overlay / "copy_fixture.bin").read_bytes() == file_copy_fixture
    assert (overlay / "somemod" / "save.svg").exists()
    assert not (mods / "somemod" / "save.svg").exists()  # a mod is never written to
