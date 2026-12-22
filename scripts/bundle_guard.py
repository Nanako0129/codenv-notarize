#!/usr/bin/env python3
"""檢查未簽章的 App 壓縮檔（unsigned.tar）。只讀資料，不執行裡面的任何東西；只用標準函式庫。

  check    白名單檢查，可另存清單（--manifest）
  compare  跟原始碼 commit 逐檔比對，找出「編譯時被改過」的資源
  extract  白名單檢查、跟原始碼比對都通過後才解開，並列出要簽的 Mach-O（由內往外）
"""
import argparse
import hashlib
import json
import os
import plistlib
import re
import struct
import subprocess
import sys
import tarfile
import unicodedata

MH_EXECUTE = 2
CPU = {0x0100000C: "arm64", 0x01000007: "x86_64"}
MACHO_MAGICS = {b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xfe\xed\xfa\xce",
                b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca", b"\xca\xfe\xba\xbf", b"\xbf\xba\xfe\xca"}
# 會藏程式的容器或別的平台的執行檔：一律不收（要收的話先改這裡，審核人看得到）
OTHER_BINARY = {b"!<arch>\n": "靜態函式庫", b"\x7fELF": "ELF 執行檔", b"PK\x03\x04": "zip 壓縮檔",
                b"\x1f\x8b": "gzip 壓縮檔", b"\xfd7zXZ": "xz 壓縮檔", b"BZh": "bzip2 壓縮檔", b"xar!": "安裝包",
                b"dex\n": "Android 程式", b"BC\xc0\xde": "LLVM bitcode"}
PAX_OK = {"path", "size", "mtime", "atime", "ctime", "uid", "gid", "uname", "gname"}
LC_DYLIBS = {0xC, 0x80000018, 0x8000001F, 0x20, 0x80000023}  # LOAD、WEAK、REEXPORT、LAZY、UPWARD
LC_RPATH = 0x8000001C
LC_LOAD_DYLINKER = 0xE
LC_DYLD_ENVIRONMENT = 0x27
LC_VERSION_MIN_MACOSX = 0x24
LC_BUILD_VERSION = 0x32


class Reject(Exception):
    pass


def ver(s):
    return tuple(int(x) for x in s.split("."))


def _cstr(cmd, off):
    if off < 12 or b"\0" not in cmd[off:]:
        raise Reject("Mach-O 載入指令損壞")
    return cmd[off:].split(b"\0", 1)[0].decode("utf-8", "strict")


def parse_macho(data):
    """只收單一架構、64 位元、小端序的 Mach-O。"""
    if data[:4] != b"\xcf\xfa\xed\xfe":
        raise Reject("Mach-O 不是單一架構 64 位元（Universal 要先改 policy 與這支程式）")
    if len(data) < 32:
        raise Reject("Mach-O 檔頭不完整")
    _, cpu, _, ftype, ncmds, size, _, _ = struct.unpack_from("<8I", data, 0)
    end = 32 + size
    if end > len(data) or ncmds > 4096:
        raise Reject("Mach-O 載入指令超出檔案")
    out = {"arch": CPU.get(cpu, hex(cpu)), "filetype": ftype, "dylibs": [], "rpaths": [], "minos": None}
    off = 32
    for _ in range(ncmds):
        if off + 8 > end:
            raise Reject("Mach-O 載入指令損壞")
        kind, n = struct.unpack_from("<2I", data, off)
        if n < 8 or off + n > end:
            raise Reject("Mach-O 載入指令損壞")
        cmd = data[off:off + n]
        if kind in LC_DYLIBS or kind == LC_RPATH:
            if n < 12:
                raise Reject("Mach-O 載入指令損壞")
            s = _cstr(cmd, struct.unpack_from("<I", cmd, 8)[0])
            out["rpaths" if kind == LC_RPATH else "dylibs"].append(s)
        elif kind == LC_LOAD_DYLINKER:
            if n < 12 or _cstr(cmd, struct.unpack_from("<I", cmd, 8)[0]) != "/usr/lib/dyld":
                raise Reject("Mach-O 的載入程式不是系統的 dyld")
        elif kind == LC_DYLD_ENVIRONMENT:
            raise Reject("Mach-O 內嵌 DYLD 環境變數")
        elif kind in (LC_BUILD_VERSION, LC_VERSION_MIN_MACOSX):
            if n < 16 or out["minos"]:
                raise Reject("Mach-O 的版本指令損壞或重複")
            if kind == LC_BUILD_VERSION and struct.unpack_from("<I", cmd, 8)[0] != 1:
                raise Reject("Mach-O 不是 macOS 平台")
            v = struct.unpack_from("<I", cmd, 12 if kind == LC_BUILD_VERSION else 8)[0]
            out["minos"] = "%d.%d" % (v >> 16, (v >> 8) & 0xFF)
        off += n
    return out


def check_macho(path, data, policy):
    m = parse_macho(data)
    if m["filetype"] != MH_EXECUTE:
        raise Reject("%s：Mach-O 種類不是執行檔（%d）" % (path, m["filetype"]))
    if [m["arch"]] != policy["archs"]:
        raise Reject("%s：架構是 %s，預期 %s" % (path, m["arch"], policy["archs"]))
    if not m["minos"] or ver(m["minos"]) > ver(policy["max_minos"]):
        raise Reject("%s：最低系統版本 %s 高於 %s" % (path, m["minos"], policy["max_minos"]))
    for d in m["dylibs"]:
        # @rpath 的函式庫沒有包在 App 裡，使用者的電腦上會開不起來，所以也不收
        if not any(d.startswith(p) for p in policy["allowed_dylib_prefixes"]) or ".." in d.split("/"):
            raise Reject("%s：連到白名單外的函式庫 %s" % (path, d))
    for r in m["rpaths"]:
        if not any(re.fullmatch(x, r) for x in policy["allowed_rpaths"]):
            raise Reject("%s：白名單外的 rpath %s" % (path, r))
    return m


def check_name(name, app):
    if not name or len(name.encode("utf-8")) > 1000 or name.startswith("/") or "\\" in name:
        raise Reject("不合格的路徑：%r" % name)
    if any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Co", "Cn") for c in name) or "`" in name or "|" in name or "<" in name:
        raise Reject("路徑有控制字元或特殊符號：%r" % name)
    parts = name.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise Reject("路徑會跳出資料夾：%r" % name)
    if parts[0] != app:
        raise Reject("不在 %s 裡的檔案：%r" % (app, name))
    if any(p.startswith("._") or p in (".DS_Store", "__pycache__") for p in parts):
        raise Reject("不該出現的雜檔：%r" % name)


def load(tar_path, policy, version):
    """回傳 {App 內相對路徑: (內容, 是否可執行)}；有任何不合格就丟 Reject。"""
    app = policy["app_name"]
    files, seen, total = {}, {}, 0
    if os.path.getsize(tar_path) > policy["max_total_bytes"] * 1.2:
        raise Reject("壓縮檔太大")
    try:
        with tarfile.open(tar_path, mode="r:") as t:
            for i, m in enumerate(t):
                if i >= policy["max_files"]:
                    raise Reject("檔案數超過上限 %d" % policy["max_files"])
                name = m.name[:-1] if m.isdir() and m.name.endswith("/") else m.name
                check_name(name, app)
                if not (m.isreg() or m.isdir()) or m.issparse():
                    raise Reject("只收一般檔案與資料夾（連結、裝置檔都不收）：%s" % name)
                extra = set(m.pax_headers) - PAX_OK
                if extra:
                    raise Reject("%s 帶有額外屬性：%s" % (name, sorted(extra)))
                if m.mode & 0o7000:
                    raise Reject("%s 有 setuid／setgid／sticky" % name)
                # macOS 檔案系統不分大小寫、會正規化：同名的第二份可能蓋掉第一份
                parts = name.split("/")
                for n in range(1, len(parts) + 1):
                    p = "/".join(parts[:n])
                    key = unicodedata.normalize("NFC", p).casefold()
                    kind = "dir" if n < len(parts) or m.isdir() else "file"
                    if key in seen and (seen[key] != (p, "dir") or kind != "dir"):
                        raise Reject("重複或只差大小寫的路徑：%s" % p)
                    seen[key] = (p, kind)
                if m.isdir():
                    continue
                if name == app:
                    raise Reject("%s 不是資料夾" % app)
                if m.size < 0 or total + m.size > policy["max_total_bytes"]:
                    raise Reject("解開後超過大小上限")
                total += m.size
                data = t.extractfile(m).read()
                if len(data) != m.size:
                    raise Reject("%s 內容不完整" % name)
                files[name[len(app) + 1:]] = (data, bool(m.mode & 0o111))
    except (tarfile.TarError, UnicodeError, EOFError) as e:
        raise Reject("壓縮檔讀不懂：%s" % e)
    check_files(files, policy, version)
    return files


def check_files(files, policy, version):
    machos = set()
    for path, (data, is_exec) in files.items():
        parts = path.split("/")
        if parts[0] != "Contents" or len(parts) < 2 or parts[1] not in policy["allowed_top"]:
            raise Reject("白名單外的位置：%s" % path)
        if data[:4] in MACHO_MAGICS:
            machos.add(path)
            continue
        for magic, what in OTHER_BINARY.items():
            if data.startswith(magic):
                raise Reject("%s 是%s，不收" % (path, what))
        if parts[1] == "MacOS":
            raise Reject("MacOS 資料夾裡有不是 Mach-O 的檔案：%s" % path)
        if is_exec and path not in policy["allowed_scripts"]:
            raise Reject("白名單外的可執行檔：%s" % path)
    if machos != set(policy["allowed_machos"]):
        raise Reject("Mach-O 跟白名單不同：多了 %s，少了 %s" % (
            sorted(machos - set(policy["allowed_machos"])), sorted(set(policy["allowed_machos"]) - machos)))
    for path in sorted(machos):
        if not files[path][1]:
            raise Reject("%s 沒有執行權限" % path)
        check_macho(path, files[path][0], policy)
    missing = [s for s in policy["allowed_scripts"] if s not in files]
    if missing:
        raise Reject("少了內附工具：%s" % missing)
    dead = [s for s in policy["allowed_scripts"] if not files[s][1]]
    if dead:
        raise Reject("內附工具沒有執行權限：%s" % dead)
    if "Contents/Info.plist" not in files:
        raise Reject("沒有 Info.plist")
    info = read_plist(files["Contents/Info.plist"][0])
    want = {"CFBundleIdentifier": policy["bundle_id"], "CFBundleShortVersionString": version, "CFBundleVersion": version,
            "CFBundlePackageType": "APPL", "CFBundleExecutable": policy["main_executable"].rsplit("/", 1)[1]}
    want.update(policy["plist_build_keys"])
    for k, v in want.items():
        if info.get(k) != v:
            raise Reject("Info.plist 的 %s 是 %r，預期 %r" % (k, info.get(k), v))
    bad = [k for k in policy["forbidden_plist_keys"] if k in info]
    if bad:
        raise Reject("Info.plist 有禁止的欄位：%s" % bad)


def read_plist(data):
    try:
        d = plistlib.loads(data)
    except Exception as e:  # plistlib 對壞檔會丟很多種例外
        raise Reject("Info.plist 讀不懂：%s" % e)
    if not isinstance(d, dict):
        raise Reject("Info.plist 不是字典")
    return d


def git(repo, *args, stdin=None):
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null")
    return subprocess.run(["git", "-C", repo] + list(args), check=True, stdout=subprocess.PIPE, env=env, input=stdin).stdout


def compare(files, policy, repo, commit):
    """每個資源都要跟 commit 裡的 git blob 一樣。回傳無法這樣比對的檔案。"""
    tree = {}
    for rec in git(repo, "ls-tree", "-r", "-z", commit).split(b"\0"):
        if rec:
            meta, path = rec.split(b"\t", 1)
            mode, _, oid = meta.split(b" ")
            tree[path.decode("utf-8")] = (mode.decode(), oid.decode())
    unverified, used = [], set()
    for path, (data, _) in sorted(files.items()):
        if path in policy["allowed_machos"]:
            unverified.append(path)
            continue
        if path == "Contents/Info.plist":
            src = read_plist(git(repo, "cat-file", "blob", "%s:%s" % (commit, policy["plist_source"])))
            got = read_plist(data)
            for k in policy["plist_build_keys"]:
                src.pop(k, None)
                got.pop(k, None)
            if src != got:
                raise Reject("Info.plist 跟原始碼不同：%s" % sorted(k for k in set(src) | set(got) if src.get(k) != got.get(k)))
            continue
        origin = next((dst + path[len(pre):] for pre, dst in policy["source_map"]
                       if path == pre or (pre.endswith("/") and path.startswith(pre))), None)
        if origin not in tree:
            raise Reject("原始碼裡找不到對應的檔案：%s" % path)
        mode, oid = tree[origin]
        if mode == "120000" or hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() != oid:
            raise Reject("跟原始碼不同（編譯時被改過）：%s ← %s" % (path, origin))
        used.add(origin)
    missing = sorted(p for p in tree if p not in used and p not in policy["source_excluded"]
                     and any(p == r or (r.endswith("/") and p.startswith(r)) for r in policy["source_required"]))
    if missing:
        raise Reject("原始碼有、App 裡卻沒有的資源（共 %d 個）：%s" % (len(missing), missing[:20]))
    return unverified


def write_out(files, policy, dest):
    if os.path.lexists(dest):
        raise Reject("目的地已經存在：%s" % dest)
    root = os.path.join(dest, policy["app_name"])
    for path, (data, is_exec) in sorted(files.items()):
        if path == "Contents/Info.plist":
            # 寫出「檢查過的內容」，不沿用原始位元組：Python 與 macOS 對怪異 XML 的解讀可能不同
            data = plistlib.dumps(read_plist(data))
        p = os.path.join(root, path)
        os.makedirs(os.path.dirname(p), mode=0o755, exist_ok=True)
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o755 if is_exec else 0o644)
        with os.fdopen(fd, "wb") as f:
            f.write(data)


def manifest(files):
    return {p: {"sha256": hashlib.sha256(d).hexdigest(), "bytes": len(d), "exec": x} for p, (d, x) in sorted(files.items())}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check", "compare", "extract"])
    ap.add_argument("--tar", required=True)
    ap.add_argument("--policy", required=True)
    ap.add_argument("--version", required=True)
    ap.add_argument("--manifest")
    ap.add_argument("--repo")
    ap.add_argument("--commit")
    ap.add_argument("--dest")
    ap.add_argument("--macho-list")
    a = ap.parse_args(argv)
    with open(a.policy, encoding="utf-8") as f:
        policy = json.load(f)
    try:
        if not re.fullmatch(r"[0-9]{2}\.[0-9]{2}\.[0-9]{2}", a.version):
            raise Reject("版本格式不對")
        files = load(a.tar, policy, a.version)
        if a.cmd in ("compare", "extract"):  # extract 也要比對：兩台機器的 tar 解析可能不同，不能只信 inspect 比過
            if not a.repo or not re.fullmatch(r"[0-9a-f]{40}", a.commit or ""):
                raise Reject("要有 --repo 與 40 碼的 --commit")
            print("無法跟原始碼比對的檔案：%s" % "、".join(compare(files, policy, a.repo, a.commit)))
        if a.cmd == "extract":
            write_out(files, policy, a.dest)
            # 路徑越深越裡面，先簽；主程式由簽 App 本身時一起簽
            inner = sorted((p for p in policy["allowed_machos"] if p != policy["main_executable"]), key=lambda p: -p.count("/"))
            with open(a.macho_list, "w", encoding="utf-8") as f:
                f.writelines(p + "\n" for p in inner)
        if a.manifest:
            with open(a.manifest, "w", encoding="utf-8") as f:
                json.dump(manifest(files), f, ensure_ascii=False, indent=1)
    except Reject as e:
        print("拒絕：%s" % e, file=sys.stderr)
        return 1
    print("通過：%d 個檔案" % len(files))
    return 0


if __name__ == "__main__":
    sys.exit(main())
