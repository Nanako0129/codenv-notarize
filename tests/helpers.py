"""測試共用：假的 repo 與假的指令（不連網、不碰鑰匙圈）。"""
import os
import subprocess
import tempfile
import unittest


class ScriptCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.bin = os.path.join(self.dir, "bin")
        os.mkdir(self.bin)
        self.env = dict(os.environ, PATH=self.bin + ":" + os.environ["PATH"], FAKE=self.dir, TMPDIR=self.dir)

    def path(self, *p):
        return os.path.join(self.dir, *p)

    def write(self, name, text, mode=0o644):
        p = self.path(name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)
        os.chmod(p, mode)
        return p

    def fake(self, name, body):
        self.write("bin/" + name, "#!/bin/bash\n" + body, 0o755)

    def run_(self, *a, **env):
        r = subprocess.run(list(a), env=dict(self.env, **env), stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
                           timeout=60)  # 腳本卡住就讓測試失敗，不要空轉到 job 逾時
        self.out, self.err = r.stdout, r.stderr
        return r.returncode

    def git(self, repo, *a):
        r = subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
                            "-c", "tag.gpgsign=false"] + list(a), check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        return r.stdout.strip()

    def source(self):
        """main：a → b；fork 分支另有一個不在 main 上的 commit。回傳 (repo, a, b, 外面的 commit)"""
        repo = self.path("source")
        os.mkdir(repo)
        self.git(repo, "init", "-q", "-b", "main")
        out = []
        for n in ("a", "b"):
            self.write("source/Package.swift", n + "\n")
            self.git(repo, "add", "-A")
            self.git(repo, "commit", "-qm", n)
            out.append(self.git(repo, "rev-parse", "HEAD"))
        self.git(repo, "checkout", "-q", "-b", "fork")
        self.write("source/evil", "x")
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-qm", "evil")
        out.append(self.git(repo, "rev-parse", "HEAD"))
        self.git(repo, "checkout", "-q", "main")
        self.env["SOURCE_URL"] = "file://" + repo
        return [repo] + out
