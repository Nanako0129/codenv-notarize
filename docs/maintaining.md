# 維護者文件

給這個 repo 的維護者，也就是保管 Apple 金鑰並核准每一版的人。流程總覽見 [README](../README.md)。

## 審核一個版本

1. 從 GitHub 的審核通知打開那次 run。
2. **只看 `inspect` 的摘要**，並確認裡面的 commit 跟 run 標題的 40 碼相同。`build` 會執行主 repo 的程式，所以它也能寫出假的摘要，而且會排在前面；**`build` 底下只要出現摘要，就按 Reject**。
3. 看「跟上次核准的差異」：先看建置設定與相依套件，再看 `Sources/`。GitHub 可能收起部分檔案，完整差異用摘要附的 `git diff` 指令看，**不要省略 `--text`**：少了它，塞了特殊字元的原始碼只會顯示「Binary files differ」。摘要列出「差異頁看不到內容」的檔案裡如果有原始碼或腳本，就當成可疑。
4. 沒問題就按 **Review deployments → apple-notarize → Approve and deploy**；有疑慮就按 **Reject**。核准的期限是 30 天。

判斷時注意：

- 主程式 `Workbench` 無法自動比對，只能靠看差異。其他檔案都已逐一比對。
- 「建置設定、相依套件與內附腳本的變動」要特別看：這些會在編譯時執行、直接編進主程式，或讓差異頁把檔案收起來。編譯時會另外下載東西（`Package.resolved` 以外）就拒絕。
- 摘要顯示「整份審核」，代表沒有可用的上次核准紀錄，或這次不是接在上次之後。
- 核准一律由維護者本人在瀏覽器操作，不交給自動化工具。

## 設定

1. repo 要公開，預設分支 `main`。免費方案只有公開 repo 能用審核人。
2. **Settings → Actions → General**
   - Actions permissions：只允許指定的 actions，勾 *Allow actions created by GitHub*，並打開 *Require actions to be pinned to a full-length commit SHA*。
   - Workflow permissions：*Read repository contents*。
3. **Settings → Rules**：保護 `main`，禁止強制推送與刪除。
4. **Settings → Environments → `apple-notarize`**
   - *Required reviewers*：只填維護者一人。多一個人，那個人就能單獨核准，所以 `request` 會擋下來。
   - *Prevent self-review*：**不勾**。觸發用的 token 由維護者簽發，觸發者會顯示成維護者，勾了就沒有人能核准。
   - *Allow administrators to bypass configured protection rules*：**不勾**。
   - *Deployment branches and tags*：選 *Selected*，只加一條 branch `main`。
   - 變數 `APPLE_TEAM_ID`：10 碼 Team ID。
   - 密鑰：

     | 名稱 | 內容 |
     |---|---|
     | `APPLE_CERT_P12_BASE64` | Developer ID Application 憑證含私鑰，匯出成 .p12 後 `base64 -i cert.p12` |
     | `APPLE_CERT_PASSWORD` | 匯出 .p12 時設的密碼 |
     | `NOTARY_KEY_P8` | App Store Connect API 的 Team Key（.p8）全文，角色 Developer |
     | `NOTARY_KEY_ID` | 上面那把的 Key ID |
     | `NOTARY_ISSUER_ID` | Issuer ID |

5. **Settings → Environments → `publish-callback`**
   - 不設審核人，*Deployment branches* 一樣只准 `main`。
   - 密鑰 `CODENV_ACTIONS_TOKEN`：由主 repo 擁有者簽發的 token。
6. 簽發給主 repo 的 token：**Settings → Developer settings → Fine-grained tokens**
   - *Repository access* 只選 `codenv-notarize`。
   - *Permissions* **只勾 Actions：Read and write**（Metadata 唯讀會自動帶上）。
   - **不勾 Deployments**：有 Deployments 寫入權限的 token 能代替維護者按核准，人工關卡就沒了。
   - **不用 classic token**：它的 `repo` 範圍同樣能核准。
   - 設到期日，私下交給主 repo 擁有者。

密鑰一定要放在環境裡，不要放成 repo 層級的 secret；repo 層級的不受審核人保護。

`request` 每次都會檢查 `apple-notarize` 的審核人、管理員略過與分支限制，設定不對就停下來。

## 問題排解

| 狀況 | 做法 |
|---|---|
| 簽章或公證失敗 | 由主 repo 重新送出請求，再重新核准。`sign` 不接受重跑；重跑時 `result` 會顯示失敗並說明原因 |
| 核准後 `sign` 排不到機器 | GitHub 的 macOS 機器不夠時，排隊太久的工作會被取消。`sign` 不接受重跑，所以一樣由主 repo 重新送出請求，再重新核准 |
| 新的請求一直排隊 | 同一個標籤還有一次在等核准，先核准或拒絕那一次 |
| `callback` 失敗 | 按 *Re-run failed jobs*，只會重送通知，不會重簽 |
| 公證等到一半斷線 | 會用同一個編號接著等，約 60 分鐘沒結果才算失敗 |
| 「App 裡卻沒有的資源」 | 主 repo 新增了沒有複製進 App 的檔案，或編譯時漏掉了。看過之後才加進 `policy.json` 的 `source_excluded` |
| 「白名單外的可執行檔」 | 主 repo 新增了工具。看過之後加進 `policy.json` |
| token 外洩 | 立刻撤銷重簽。拿到的人能觸發、取消、重跑、刪除 run，不能核准、讀不到金鑰、改不了程式 |
| Apple 憑證外洩 | 到 Apple Developer 撤銷憑證；已公證的舊版可能也會打不開 |

## 修改流程時

- **不要使用 actions/cache**：`build` 會執行主 repo 的程式，快取可能被它寫入，再影響別的步驟。
- 測試：`python3 -m unittest discover -s tests`，上傳後 `selftest` 也會自動跑。
- `check_request.sh`、`fetch_artifact.sh`、`verify_signed.sh` 跟主 repo `scripts/notarize/` 的同名檔案內容相同，要一起改。
- 目前只做 arm64。要改成 Universal：主 repo 的 `build.sh` 編譯加 `--arch arm64 --arch x86_64` 並改產物路徑；這裡改 `policy.json` 的 `archs`、`bundle_guard.py` 的 `parse_macho`（現在只收單一架構）、`notarize.yml` 驗收那行的架構；主 repo `publish-signed.yml` 的架構也要一起改。
