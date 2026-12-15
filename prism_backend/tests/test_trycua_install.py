"""Release archive verification without network or installing a driver."""
import hashlib
import io
import tarfile
import unittest

from tools.install_trycua_driver import unpack_driver


def make_archive(name, data=b"", *, kind=tarfile.REGTYPE):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        member = tarfile.TarInfo(name)
        member.type = kind
        if kind == tarfile.SYMTYPE:
            member.linkname = "/outside"
        member.size = len(data)
        tar.addfile(member, io.BytesIO(data))
    return buf.getvalue()


class TryCuaInstallerTests(unittest.TestCase):
    def test_extracts_only_checked_driver(self):
        data = make_archive("cua-driver", b"test binary")
        self.assertEqual(unpack_driver(data, hashlib.sha256(data).hexdigest()), b"test binary")

    def test_rejects_digest_mismatch(self):
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            unpack_driver(make_archive("cua-driver", b"test binary"), "0" * 64)

    def test_does_not_follow_archive_symlink(self):
        data = make_archive("cua-driver", kind=tarfile.SYMTYPE)
        with self.assertRaisesRegex(ValueError, "archive layout"):
            unpack_driver(data, hashlib.sha256(data).hexdigest())
