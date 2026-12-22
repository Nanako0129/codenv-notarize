"""腳本測試：用本機假 repo 與假的 gh、security、codesign、xcrun。"""
import hashlib
import json
import os
import sys
import unittest
import zipfile

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import ScriptCase  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
S = os.path.join(ROOT, "scripts")
TAG = "v00.10.09"


class CheckRequest(ScriptCase):
    def check(self, tag, sha):
        self.n = getattr(self, "n", 0) + 1
        return self.run_(S + "/check_request.sh", tag, sha, self.path("g%d" % self.n))

    def test_all(self):
        repo, a, b, evil = self.source()
        self.git(repo, "tag", "-a", TAG, "-m", "x", b)
        self.git(repo, "tag", "v00.10.08", a)
        self.git(repo, "tag", "v00.10.10", evil)
        self.assertEqual(self.check(TAG, b), 0, self.err)
        self.assertEqual(self.check("v00.10.08", a), 0, self.err)
        self.assertEqual(self.check(TAG, a), 1)                      # 標籤不是指這個 commit
        self.assertIn("現在指著", self.err)
        self.assertEqual(self.check("v00.10.10", evil), 1)           # 只在別的分支（fork）
        self.assertIn("不在 main", self.err)
        self.assertNotEqual(self.check("v00.10.11", b), 0)           # 標籤不存在
        for tag, sha in (("v1", b), (TAG + "\n", b), ("v00.10.09;id", b), ("--upload-pack=x", b), (TAG, b[:39]), (TAG, "main"), (TAG, b.upper())):
            self.assertEqual(self.check(tag, sha), 1, (tag, sha))
        # 標籤被改指之後，原本的請求要失效
        self.git(repo, "tag", "-f", "-a", TAG, "-m", "x", a)
        self.assertEqual(self.check(TAG, b), 1)


class FetchArtifact(ScriptCase):
    def fetch(self, names, want="", aid="5"):
        with zipfile.ZipFile(self.path("a.zip"), "w") as z:
            for n in names:
                z.writestr(n, b"data")
        self.fake("gh", 'cat "$FAKE/a.zip"\n')
        return self.run_(S + "/fetch_artifact.sh", "o/r", aid, "unsigned.tar", self.path("out"), want)

    def test_all(self):
        good = hashlib.sha256(b"data").hexdigest()
        self.assertEqual(self.fetch(["unsigned.tar"], good), 0, self.err)
        self.assertEqual(self.out.strip(), good)
        os.remove(self.path("out"))
        for names, want, aid in ((["unsigned.tar"], "0" * 64, "5"), (["unsigned.tar", "x"], good, "5"), (["../unsigned.tar"], good, "5"),
                                 (["unsigned.tar"], "zz", "5"), (["unsigned.tar"], good, "5/../6")):
            self.assertEqual(self.fetch(names, want, aid), 1, (names, want, aid))
            self.assertFalse(os.path.exists(self.path("out")))


class LastApproved(ScriptCase):
    def last(self, runs, jobs):
        self.write("runs.json", json.dumps({"workflow_runs": runs}))
        for i, j in jobs.items():
            self.write("jobs%s.json" % i, json.dumps({"jobs": j}))
        self.fake("gh", 'F=runs.json; if [[ "$2" =~ /runs/([0-9]+)/jobs ]]; then F="jobs${BASH_REMATCH[1]}.json"; fi\njq -r "$4" "$FAKE/$F"\n')
        self.assertEqual(self.run_(S + "/last_approved.sh", GITHUB_REPOSITORY="o/r", GITHUB_RUN_ID="9", GH_TOKEN="x"), 0, self.err)
        return self.out.strip()

    def test_all(self):
        a, b, c = "a" * 40, "b" * 40, "c" * 40
        run = lambda i, s, t="notarize v00.10.0%d " % 1: {"id": i, "display_title": t + s, "conclusion": "success"}  # noqa: E731
        ok, skipped = [{"name": "sign", "conclusion": "success"}], [{"name": "sign", "conclusion": "skipped"}]
        self.assertEqual(self.last([], {}), "")
        # 9＝這次自己；8＝重跑造成 sign 略過但整個 run 顯示成功；7＝標題不合；6＝真的核准過
        self.assertEqual(self.last([run(9, a), run(8, b), run(7, c, "x "), run(6, c)], {9: ok, 8: skipped, 7: ok, 6: ok}), c)
        self.assertEqual(self.last([run(8, b)], {8: skipped}), "")


class CheckEnvironment(ScriptCase):
    def test_all(self):
        me = {"type": "User", "reviewer": {"login": "Nanako0129"}}
        other = {"type": "User", "reviewer": {"login": "someone"}}
        team = {"type": "Team", "reviewer": {"slug": "Nanako0129"}}
        good = {"protection_rules": [{"type": "required_reviewers", "reviewers": [me]}, {"type": "branch_policy"}],
                "can_admins_bypass": False, "deployment_branch_policy": {"protected_branches": False, "custom_branch_policies": True}}
        main = [{"name": "main", "type": "branch"}]
        self.fake("gh", 'case "$2" in */deployment-branch-policies) jq -r "$4" "$FAKE/p.json" ;; *) cat "$FAKE/e.json" ;; esac\n')
        for change, policies, rc in (({}, main, 0), ({"protection_rules": []}, main, 1), ({"can_admins_bypass": True}, main, 1),
                                     ({"protection_rules": [{"type": "required_reviewers", "reviewers": []}]}, main, 1),
                                     ({"protection_rules": [{"type": "required_reviewers", "reviewers": [other]}]}, main, 1),
                                     ({"protection_rules": [{"type": "required_reviewers", "reviewers": [me, other]}]}, main, 1),
                                     ({"protection_rules": [{"type": "required_reviewers", "reviewers": [team]}]}, main, 1),
                                     ({"deployment_branch_policy": None}, main, 1), ({}, main + [{"name": "*", "type": "branch"}], 1),
                                     ({}, [{"name": "main", "type": "tag"}], 1), ({}, [], 1)):
            self.write("e.json", json.dumps(dict(good, **change)))
            self.write("p.json", json.dumps({"branch_policies": policies}))
            self.assertEqual(self.run_(S + "/check_environment.sh", GITHUB_REPOSITORY="o/r"), rc, (change, policies))


class Workflows(unittest.TestCase):
    def test_no_cache_and_pinned(self):
        d = os.path.join(ROOT, ".github", "workflows")
        for name in os.listdir(d):
            with open(os.path.join(d, name), encoding="utf-8") as f:
                lines = [x.split(" #")[0].strip() for x in f if not x.strip().startswith("#")]
            for x in lines:
                self.assertNotRegex(x, r"actions/cache|^cache:")       # build 會執行主 repo 的程式，快取可能被它寫入
                if "uses:" in x:
                    self.assertRegex(x, r"uses: actions/(checkout|upload-artifact)@[0-9a-f]{40}$")


class Report(ScriptCase):
    def report(self, repo, base, head):
        self.write("m.json", json.dumps({"Contents/MacOS/Workbench": {"sha256": "ab" * 32, "bytes": 5, "exec": True}}))
        self.assertEqual(self.run_("python3", "-I", S + "/report.py", "--tag", TAG, "--commit", head, "--base", base, "--tar-sha256", "cd" * 32,
                                   "--manifest", self.path("m.json"), "--policy", ROOT + "/policy.json", "--repo", repo), 0, self.err)
        return self.out

    def test_all(self):
        repo, a, b, evil = self.source()
        self.assertIn("整份審核（full）", self.report(repo, "", b))
        r = self.report(repo, a, b)
        self.assertIn("/compare/%s...%s" % (a, b), r)
        self.assertIn("建置設定、相依套件與內附腳本的變動：1 個檔案", r)
        self.assertIn("ab" * 32, r)
        self.assertIn("git diff --text --no-ext-diff --no-textconv %s %s" % (a, b), r)
        self.assertNotIn("看不到內容", r)
        self.assertIn("重新編譯", self.report(repo, b, b))
        self.assertIn("不在這次的歷史裡", self.report(repo, evil, b))
        self.assertIn("不在這次的歷史裡", self.report(repo, "0" * 40, b))
        # 會影響編譯或藏差異的檔案，放在哪一層都要列進重點；一般檔案不列
        for n in ("Package@swift-6.2.swift", ".swiftpm/configuration/mirrors.json", "Sources/.gitattributes", ".gitmodules", "Sources/App.swift"):
            self.write("source/" + n, "x")
        self.git(repo, "add", "-A", "-f")
        self.git(repo, "commit", "-qm", "hot")
        hot = self.report(repo, b, self.git(repo, "rev-parse", "HEAD"))
        self.assertIn("建置設定、相依套件與內附腳本的變動：4 個檔案", hot)
        self.assertIn("全部變動：5 個檔案", hot)
        self.assertNotIn("Sources/App.swift", hot.split("### 全部變動")[0])
        # 差異頁看不到內容的原始碼要警告：塞 NUL 的、被 .gitattributes 收起來的；差異與整份審核都要列
        repo_base = self.git(repo, "rev-parse", "HEAD")
        self.write("source/Sources/Nul.swift", "// \0\ncode()\n")
        self.write("source/Sources/NoDiff.swift", "code()\n")
        self.write("source/Sources/Gen.swift", "code()\n")
        self.write("source/Sources/Plain.swift", "code()\n")
        self.write("source/Sources/.gitattributes", "NoDiff.swift -diff\nGen.swift linguist-generated\n")
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-qm", "dark")
        for start in (repo_base, ""):
            r = self.report(repo, start, self.git(repo, "rev-parse", "HEAD"))
            self.assertIn("看不到內容：3 個檔案", r)
            part = r.split("看不到內容")[1].split("```")[1]
            for n in ("Nul", "NoDiff", "Gen"):
                self.assertIn("Sources/%s.swift" % n, part)
            self.assertNotIn("Plain", part)
        self.write("source/x`\n## 假的標題", "x")
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-qm", "c")
        self.assertNotIn("\n## 假的標題", self.report(repo, b, self.git(repo, "rev-parse", "HEAD")))


class SignFlow(ScriptCase):
    """只驗流程順序、失敗時會停、金鑰有清掉；真的簽章與公證要到 GitHub 上才測得到。"""
    TEAM = "ABCDE12345"

    def sign(self, status="Accepted", identity=None, **env):
        identity = identity or '  1) %s "Developer ID Application: Test (%s)"' % ("A" * 40, self.TEAM)
        self.fake("security", 'echo "security $1" >> "$FAKE/log"\n[ "$1" != find-identity ] || cat "$FAKE/identity"\n'
                              '[ "$1" != import ] || cp "$2" "$FAKE/imported"\n')
        self.write("identity", identity + "\n")
        self.fake("codesign", 'echo "codesign ${!#} $*" >> "$FAKE/log"\n')
        self.fake("hdiutil", '[ ! -e "${!#}" ] || exit 1\ntouch "${!#}"\nif [ -f "$FAKE/busy" ]; then rm "$FAKE/busy"; exit 1; fi\n')
        self.fake("ditto", 'touch "${!#}" 2>/dev/null || true\n')
        self.fake("xcrun", 'if [ "$1 $2" = "stapler staple" ] && [ -f "$FAKE/flaky" ]; then rm "$FAKE/flaky"; exit 65; fi\necho "xcrun $1 $2 $(basename "$3")" >> "$FAKE/log"\n[ "$1 $2" != "notarytool submit" ] || echo "{\\"id\\":\\"i\\"}"\n'
                           'if [ "$1 $2" = "notarytool wait" ]; then\n'
                           '  if [ -f "$FAKE/drop" ]; then rm "$FAKE/drop"; echo "network error" >&2; exit 1; fi\n'
                           '  echo "{\\"id\\":\\"i\\",\\"status\\":\\"$FAKE_STATUS\\"}"\nfi\n')
        os.makedirs(self.path("app/codenv.app"), exist_ok=True)
        self.write("list", "Contents/Helpers/deep/a\nContents/Helpers/b\n")
        self.write("log", "")
        e = dict(GITHUB_ACTIONS="true", RETRY_DELAY="0", NOTARY_LIMIT="5", FAKE_STATUS=status, APPLE_TEAM_ID=self.TEAM, APPLE_CERT_P12_BASE64="c2VjcmV0", APPLE_CERT_PASSWORD="pw-secret",
                 NOTARY_KEY_P8="p8-secret", NOTARY_KEY_ID="k", NOTARY_ISSUER_ID="i")
        e.update(env)
        rc = self.run_(S + "/sign_and_notarize.sh", self.path("app/codenv.app"), "00.10.09", self.path("list"), self.path("codenv.dmg"), **e)
        with open(self.path("log")) as f:
            self.log = f.read()
        return rc

    def test_order(self):
        self.assertEqual(self.sign(), 0, self.err)
        steps = [x for x in self.log.splitlines() if x.startswith(("codesign", "xcrun"))]
        targets = [os.path.basename(x.split()[1]) if x.startswith("codesign") else " ".join(x.split()[1:]) for x in steps]
        self.assertEqual(targets, ["a", "b", "codenv.app", "codenv.app", "notarytool submit app.zip", "notarytool wait i", "stapler staple codenv.app",
                                   "codenv.dmg", "notarytool submit codenv.dmg", "notarytool wait i", "stapler staple codenv.dmg"])
        signing = [x for x in steps if " --sign " in x]
        self.assertTrue(all("--deep" not in x and "--timestamp" in x for x in signing))
        self.assertTrue(all("--options runtime" in x for x in signing[:3]))
        with open(self.path("imported")) as f:
            self.assertEqual(f.read(), "secret")
        self.assertIn("security delete-keychain", self.log)
        self.assertNotIn("secret", self.out + self.err + self.log)
        self.write("flaky", "")                      # 裝訂票據第一次失敗，重試要能接上
        self.assertEqual(self.sign(), 0, self.err)
        self.write("busy", "")                       # hdiutil 忙碌、留下半個檔案：清掉重做，不重簽
        self.assertEqual(self.sign(), 0, self.err)
        self.assertEqual(self.log.count("notarytool submit app.zip"), 1)
        self.write("drop", "")                       # 等公證時斷線：用同一個編號接著等，不重送
        self.assertEqual(self.sign(), 0, self.err)
        self.assertEqual(self.log.count("notarytool submit app.zip"), 1)
        self.assertEqual(self.log.count("notarytool wait i"), 3)
        left = [f for _, _, fs in os.walk(self.dir) for f in fs if f.endswith((".p8", ".p12"))]
        self.assertEqual(left, [])

    def test_stops(self):
        self.assertNotEqual(self.sign(status="Invalid"), 0)
        self.assertNotIn("stapler", self.log)
        self.assertIn("notarytool log", self.log)
        self.assertEqual(self.log.count("notarytool wait"), 1)          # 明確被退就停，不再等
        self.assertNotEqual(self.sign(status="In Progress", NOTARY_LIMIT="0"), 0)   # 一直沒結果：到上限就失敗
        self.assertNotIn("stapler", self.log)
        self.assertIn("security delete-keychain", self.log)
        self.assertNotEqual(self.sign(identity='  1) %s "Apple Development: T (%s)"' % ("A" * 40, self.TEAM)), 0)
        self.assertNotIn("codesign", self.log)
        self.assertNotEqual(self.sign(identity='  1) %s "Developer ID Application: T (ZZZZZ12345)"' % ("A" * 40)), 0)
        self.assertNotEqual(self.sign(NOTARY_KEY_P8=""), 0)
        self.assertEqual(self.log, "")
        self.assertNotEqual(self.sign(GITHUB_ACTIONS=""), 0)
        self.assertEqual(self.log, "")


if __name__ == "__main__":
    unittest.main()
