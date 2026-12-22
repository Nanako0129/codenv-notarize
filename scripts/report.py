#!/usr/bin/env python3
"""產生給審核人看的摘要（Markdown）。在乾淨的機器上跑，不執行主 repo 的程式。"""
import argparse
import json
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bundle_guard import git  # noqa: E402

MAX_ROWS = 300


def clean(s):
    """放進程式碼區塊前，拿掉控制字元、反引號與表格分隔線，避免檔名偽造版面。"""
    return "".join(c if c.isprintable() and c not in "`|" else "?" for c in s)


def changed(repo, base, head):
    raw = git(repo, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--numstat", "-z", base, head)
    rows = []
    for rec in raw.split(b"\0"):
        if rec:
            a, d, p = rec.split(b"\t", 2)
            rows.append((a.decode(), d.decode(), p.decode("utf-8", "replace")))
    return rows


def main():
    ap = argparse.ArgumentParser()
    for x in ("tag", "commit", "tar-sha256", "manifest", "policy", "repo"):
        ap.add_argument("--" + x, required=True)
    ap.add_argument("--base", default="")
    a = ap.parse_args()
    with open(a.policy, encoding="utf-8") as f:
        policy = json.load(f)
    with open(a.manifest, encoding="utf-8") as f:
        files = json.load(f)
    url = "https://github.com/" + policy["source_repo"]
    o = ["## 請審核：codenv %s" % a.tag, ""]
    base = a.base if re.fullmatch(r"[0-9a-f]{40}", a.base) else ""
    if base:
        try:
            git(a.repo, "merge-base", "--is-ancestor", base, a.commit)
        except subprocess.CalledProcessError:
            o += ["> ⚠️ 上次核准的 commit `%s` 不在這次的歷史裡（可能是退版），改成整份審核。" % base, ""]
            base = ""
    if base == a.commit:
        o += ["**跟上次核准的是同一個 commit**，原始碼沒有變動。", ""]
    elif base:
        o += ["**跟上次核准的差異**：[%s…%s](%s/compare/%s...%s)" % (base[:12], a.commit[:12], url, base, a.commit), ""]
    else:
        o += ["**整份審核（full）**：[%s](%s/tree/%s)" % (a.commit[:12], url, a.commit), ""]
    o += ["| 項目 | 內容 |", "|---|---|", "| 版本 | `%s` |" % a.tag[1:], "| Bundle ID | `%s` |" % policy["bundle_id"],
          "| commit | `%s` |" % a.commit, "| 架構 | %s |" % "、".join(policy["archs"]),
          "| unsigned.tar SHA-256 | `%s` |" % a.tar_sha256, "| App 內檔案數 | %d |" % len(files), ""]
    o += ["### 執行檔與腳本", "", "| 檔案 | 位元組 | SHA-256 |", "|---|---:|---|"]
    for p, f in files.items():
        if f["exec"] or p in policy["allowed_machos"]:
            o.append("| `%s` | %d | `%s` |" % (clean(p), f["bytes"], f["sha256"]))
    o += ["", "已確認：標籤指著這個 commit、commit 在 main 上；除了主程式，App 裡每個檔案都跟原始碼一致。", "",
          "**無法自動確認**：主程式 `%s` 是編譯出來的，只能靠看原始碼差異判斷。請先看建置設定與相依套件，再看 Sources/。" % policy["main_executable"], ""]
    if base and base != a.commit:
        rows = changed(a.repo, base, a.commit)
        hot = [r for r in rows if any(r[2] == s or (s.endswith("/") and r[2].startswith(s)) for s in policy["sensitive_paths"])]
        for title, part in (("建置設定、相依套件與內附腳本的變動", hot), ("全部變動", rows)):
            o += ["### %s：%d 個檔案" % (title, len(part)), ""]
            if part:
                o += ["```text"] + ["+%s -%s  %s" % (x, y, clean(p)) for x, y, p in part[:MAX_ROWS]] + ["```", ""]
            if len(part) > MAX_ROWS:
                o += ["> 只列前 %d 個，還有 %d 個。GitHub 的差異頁也可能顯示不完，請在本機跑 `git diff %s %s`。" % (
                    MAX_ROWS, len(part) - MAX_ROWS, base, a.commit), ""]
    print("\n".join(o))


if __name__ == "__main__":
    main()
