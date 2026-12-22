"""白名單檢查：正常的 tar 要過，每一種動過手腳的都要被擋。"""
import copy
import io
import json
import os
import plistlib
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.dont_write_bytecode = True
import bundle_guard as g  # noqa: E402

with open(os.path.join(ROOT, "policy.json"), encoding="utf-8") as f:
    POLICY = json.load(f)
VER = "00.10.09"
MAIN = "Contents/MacOS/Workbench"


def lc_str(kind, s, pad=24):
    raw = s.encode() + b"\0"
    n = (pad + len(raw) + 7) // 8 * 8
    return struct.pack("<3I", kind, n, pad) + b"\0" * (pad - 12) + raw.ljust(n - pad, b"\0")


def macho(cpu=0x0100000C, ftype=2, dylibs=("/usr/lib/libSystem.B.dylib",), rpaths=("/usr/lib/swift",), minos=0x0E0000, extra=()):
    cmds = [lc_str(0xC, d) for d in dylibs] + [lc_str(0x8000001C, r, 12) for r in rpaths]
    cmds += [struct.pack("<6I", 0x32, 24, 1, minos, minos, 0)] + list(extra)
    body = b"".join(cmds)
    return struct.pack("<8I", 0xFEEDFACF, cpu, 0, ftype, len(cmds), len(body), 0, 0) + body + b"code"


def info(**kw):
    d = {"CFBundleIdentifier": POLICY["bundle_id"], "CFBundleShortVersionString": VER, "CFBundleVersion": VER,
         "CFBundlePackageType": "APPL", "CFBundleExecutable": "Workbench", "CodenvSourceDir": ""}
    d.update(kw)
    return plistlib.dumps(d)


def base():
    files = {MAIN: (macho(), 0o755), "Contents/Info.plist": (info(), 0o644),
             "Contents/Resources/AppIcon.icns": (b"icns....", 0o644), "Contents/Resources/chat/index.html": (b"<html>", 0o644)}
    for s in POLICY["allowed_scripts"]:
        files[s] = (b"#!/bin/bash\n", 0o755)
    return files


class GuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.tar = os.path.join(self.dir, "unsigned.tar")

    def tearDown(self):
        self.tmp.cleanup()

    def pack(self, files, raw=(), mode="w:"):
        with tarfile.open(self.tar, mode, format=tarfile.PAX_FORMAT) as t:
            for p, (data, m) in files.items():
                ti = tarfile.TarInfo("codenv.app/" + p)
                ti.size, ti.mode = len(data), m
                t.addfile(ti, io.BytesIO(data))
            for ti, data in raw:
                ti.size = len(data)
                t.addfile(ti, io.BytesIO(data))

    def ok(self, files):
        self.pack(files)
        return g.load(self.tar, POLICY, VER)

    def bad(self, files, text, raw=(), mode="w:"):
        self.pack(files, raw, mode)
        with self.assertRaises(g.Reject) as c:
            g.load(self.tar, POLICY, VER)
        self.assertIn(text, str(c.exception))

    def with_(self, **kw):
        f = base()
        for k, v in kw.items():
            f[k] = v
        return f

    def source(self, files):
        """把 App 的資源放回原始碼的位置，做成一個 commit。回傳 (repo, commit)"""
        repo = os.path.join(self.dir, "src")
        for p, (data, _) in files.items():
            if p == MAIN:
                continue
            src = "Info.plist" if p.endswith("Info.plist") else next(d + p[len(s):] for s, d in POLICY["source_map"] if p.startswith(s))
            dst = os.path.join(repo, src)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "wb") as f:
                f.write(data)
        with open(os.path.join(repo, "Resources", "chat", "test.html"), "wb") as f:
            f.write(b"not shipped")           # build.sh 本來就不複製這個檔，不能因此被擋
        run = lambda *a: subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"] + list(a), check=True, stdout=subprocess.PIPE).stdout  # noqa: E731
        run("init", "-q")
        run("add", "-A")
        run("commit", "-qm", "x")
        return repo, run("rev-parse", "HEAD").decode().strip()

    def test_normal_and_extract(self):
        repo, head = self.source(base())
        # 內容相同、位元組不同的 Info.plist：可以過，但寫出來的要是重新產生的那份
        odd = info().replace(b"<dict>", b"<!-- odd --><dict>", 1)
        self.ok(self.with_(**{"Contents/Info.plist": (odd, 0o644)}))
        dest, lst = os.path.join(self.dir, "o"), os.path.join(self.dir, "l")
        a = ["extract", "--tar", self.tar, "--policy", os.path.join(ROOT, "policy.json"), "--version", VER, "--dest", dest, "--macho-list", lst,
             "--repo", repo, "--commit", head]
        self.assertEqual(g.main(a), 0)
        self.assertEqual(os.stat(os.path.join(dest, "codenv.app", MAIN)).st_mode & 0o7777, 0o755)
        self.assertEqual(os.path.getsize(lst), 0)
        with open(os.path.join(dest, "codenv.app/Contents/Info.plist"), "rb") as f:
            self.assertEqual(f.read(), info())
        self.assertEqual(g.main(a), 1)  # 目的地已存在就不蓋

    def test_extract_compares_with_source(self):
        repo, head = self.source(base())
        self.pack(self.with_(**{"Contents/Resources/chat/index.html": (b"<script>", 0o644)}))
        dest = os.path.join(self.dir, "o")
        a = ["extract", "--tar", self.tar, "--policy", os.path.join(ROOT, "policy.json"), "--version", VER, "--dest", dest,
             "--macho-list", os.path.join(self.dir, "l")]
        self.assertEqual(g.main(a + ["--repo", repo, "--commit", head]), 1)   # 資源被改過
        self.pack(base())
        self.assertEqual(g.main(a), 1)                                         # 沒給原始碼就不解開
        self.assertFalse(os.path.exists(dest))

    def test_rejected_tar_writes_nothing(self):
        self.pack(dict(base(), **{"Contents/Resources/evil": (macho(), 0o755)}))
        dest = os.path.join(self.dir, "o")
        self.assertEqual(g.main(["extract", "--tar", self.tar, "--policy", os.path.join(ROOT, "policy.json"), "--version", VER,
                                 "--dest", dest, "--macho-list", os.path.join(self.dir, "l")]), 1)
        self.assertFalse(os.path.exists(dest))

    def test_paths(self):
        for name in ("/etc/x", "codenv.app/../x", "codenv.app/./x", "other/x", "codenv.app//x", "codenv.app/a\nb", "codenv.app/a\u202eb", "codenv.app/a`b"):
            with self.subTest(name):
                self.bad(base(), "", raw=[(tarfile.TarInfo(name), b"x")])
        self.bad(base(), "雜檔", raw=[(tarfile.TarInfo("codenv.app/Contents/Resources/._x"), b"x")])
        self.bad(base(), "雜檔", raw=[(tarfile.TarInfo("codenv.app/Contents/Resources/bin/__pycache__/x.pyc"), b"x")])

    def test_links_and_devices(self):
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE, tarfile.CHRTYPE):
            ti = tarfile.TarInfo("codenv.app/Contents/Resources/link")
            ti.type, ti.linkname = kind, "/etc/passwd"
            self.bad(base(), "只收一般檔案", raw=[(ti, b"")])

    def test_duplicates(self):
        self.bad(base(), "重複", raw=[(tarfile.TarInfo("codenv.app/" + MAIN), macho())])
        self.bad(base(), "重複", raw=[(tarfile.TarInfo("codenv.app/Contents/Resources/CHAT/index.html"), b"x")])
        self.bad(base(), "重複", raw=[(tarfile.TarInfo("codenv.app/Contents/Resources/chat"), b"x")])
        self.bad(base(), "重複", raw=[(tarfile.TarInfo("codenv.app/Contents/Resources/chat/index.html/x"), b"x")])

    def test_modes_xattr_compressed(self):
        self.bad(self.with_(**{MAIN: (macho(), 0o4755)}), "setuid")
        ti = tarfile.TarInfo("codenv.app/Contents/Resources/x")
        ti.pax_headers = {"SCHILY.xattr.com.apple.quarantine": "1"}
        self.bad(base(), "額外屬性", raw=[(ti, b"x")])
        self.bad(base(), "讀不懂", mode="w:gz")

    def test_limits(self):
        p = copy.deepcopy(POLICY)
        self.pack(base())
        p["max_files"] = 3
        with self.assertRaisesRegex(g.Reject, "上限"):
            g.load(self.tar, p, VER)
        p = dict(POLICY, max_total_bytes=20000)
        self.pack(dict(base(), **{"Contents/Resources/big": (b"x" * 20001, 0o644)}))
        with self.assertRaises(g.Reject):
            g.load(self.tar, p, VER)

    def test_extra_code(self):
        self.bad(self.with_(**{"Contents/MacOS/helper": (macho(), 0o755)}), "Mach-O 跟白名單不同")
        self.bad(self.with_(**{"Contents/Resources/data.bin": (macho(), 0o644)}), "Mach-O 跟白名單不同")
        self.bad(self.with_(**{"Contents/Resources/fat.bin": (b"\xca\xfe\xba\xbe....", 0o644)}), "Mach-O 跟白名單不同")
        self.bad(self.with_(**{"Contents/MacOS/run.sh": (b"#!/bin/sh", 0o755)}), "不是 Mach-O")
        self.bad(self.with_(**{"Contents/Resources/bin/new-tool": (b"#!/bin/sh", 0o755)}), "白名單外的可執行檔")
        self.bad(self.with_(**{"Contents/Library/LaunchAgents/x.plist": (b"x", 0o644)}), "白名單外的位置")
        self.bad(self.with_(**{"Contents/Resources/x.zip": (b"PK\x03\x04", 0o644)}), "zip")
        f = base()
        del f[MAIN]
        self.bad(f, "Mach-O 跟白名單不同")
        f = base()
        del f["Contents/Resources/bin/codenv-todo"]
        self.bad(f, "少了內附工具")
        self.bad(self.with_(**{"Contents/Resources/bin/codenv-todo": (b"#!/bin/bash", 0o644)}), "沒有執行權限")

    def test_macho(self):
        for kw, text in (({"cpu": 0x01000007}, "架構"), ({"ftype": 6}, "種類"), ({"dylibs": ["/tmp/evil.dylib"]}, "函式庫"),
                         ({"dylibs": ["@executable_path/../Resources/evil.dylib"]}, "函式庫"), ({"dylibs": ["/usr/lib/../../tmp/x"]}, "函式庫"),
                         ({"rpaths": ["/tmp"]}, "rpath"), ({"minos": 0x1B0000}, "最低系統"),
                         ({"extra": [lc_str(0x27, "DYLD_INSERT_LIBRARIES=/tmp/x", 12)]}, "DYLD"),
                         ({"extra": [lc_str(0xE, "/tmp/dyld", 12)]}, "dyld"),
                         ({"extra": [struct.pack("<6I", 0x32, 24, 1, 0x0D0000, 0, 0)]}, "重複"),
                         ({"extra": [struct.pack("<3I", 0xC, 16, 12) + b"abcd"]}, "損壞"),
                         ({"extra": [struct.pack("<2I", 0xC, 0)]}, "損壞")):
            with self.subTest(text):
                self.bad(self.with_(**{MAIN: (macho(**kw), 0o755)}), text)
        self.bad(self.with_(**{MAIN: (macho()[:60], 0o755)}), "超出")

    def test_plist(self):
        for kw, text in (({"CFBundleIdentifier": "com.evil"}, "CFBundleIdentifier"), ({"CFBundleVersion": "1"}, "CFBundleVersion"),
                         ({"LSEnvironment": {"DYLD_INSERT_LIBRARIES": "x"}}, "禁止"), ({"CodenvSourceDir": "/tmp"}, "CodenvSourceDir")):
            with self.subTest(text):
                self.bad(self.with_(**{"Contents/Info.plist": (info(**kw), 0o644)}), text)
        self.bad(self.with_(**{"Contents/Info.plist": (b"junk", 0o644)}), "讀不懂")

    def test_compare_with_source(self):
        files = base()
        repo, head = self.source(files)
        self.assertEqual(g.compare(self.ok(files), POLICY, repo, head), [MAIN])
        dropped = {p: v for p, v in files.items() if p != "Contents/Resources/chat/index.html"}
        with self.assertRaisesRegex(g.Reject, "App 裡卻沒有的資源"):
            g.compare(self.ok(dropped), POLICY, repo, head)
        for path, data, text in (("Contents/Resources/chat/index.html", b"<script>", "編譯時被改過"),
                                 ("Contents/Resources/bin/codenv-todo", b"#!/bin/sh\nevil", "編譯時被改過"),
                                 ("Contents/Resources/chat/new.js", b"evil", "找不到對應"),
                                 ("Contents/Resources/AppIcon.icns2", b"icns....", "找不到對應"),
                                 ("Contents/Info.plist", info(NSAppTransportSecurity={"NSAllowsArbitraryLoads": True}), "跟原始碼不同")):
            with self.subTest(path):
                f = dict(files)
                f[path] = (data, files.get(path, (b"", 0o644))[1])
                with self.assertRaisesRegex(g.Reject, text):
                    g.compare(self.ok(f), POLICY, repo, head)


if __name__ == "__main__":
    unittest.main()
