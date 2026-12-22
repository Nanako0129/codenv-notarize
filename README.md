# codenv-notarize

替 [olilllioli287/codenv](https://github.com/olilllioli287/codenv) 做 Apple 簽章與公證。

- Apple 金鑰只放在這個 repo 的 `apple-notarize` 環境裡，主 repo 拿不到。
- 每一版都要這個 repo 的擁有者看過差異、親自按核准才會簽。
- 持有金鑰的那一步不會執行主 repo 的任何程式。

流程與腳本的原始版本由 [olilllioli287](https://github.com/olilllioli287) 撰寫，檢查規則由這個 repo 維護。

## 流程

```text
主 repo 推 v* 標籤，送來「標籤＋40 碼 commit」
  request   確認核准關卡的設定、標籤真的指著這個 commit、commit 在 main 上
  build     從這個 commit 編譯，產出 unsigned.tar          會執行主 repo 的程式，沒有金鑰
  inspect   白名單檢查、逐檔跟原始碼比對、寫審核摘要        另一台機器，不執行主 repo 的程式
  ── 停在這裡等你核准（最多 30 天）──
  sign      確認是你核准的那一份、再比對一次原始碼 → 簽章 → 公證 → DMG → 驗收   有金鑰，不執行主 repo 的程式
  callback  通知主 repo；主 repo 重新驗過才建立 Release
```

## 每次要做的事

1. 收到 GitHub 的審核通知，打開那次 run。
2. **只看 `inspect` 的摘要**，並確認裡面的 commit 跟 run 標題的 40 碼相同。`build` 會執行主 repo 的程式，所以它也能寫出假的摘要，而且會排在前面；**`build` 底下只要出現摘要，就按 Reject**。
3. 點「跟上次核准的差異」。先看建置設定與相依套件，再看 `Sources/`。GitHub 可能收起部分檔案，要看完整的就用摘要附的 `git diff` 指令。
4. 沒問題就按 **Review deployments → apple-notarize → Approve and deploy**；有疑慮就按 **Reject**。

要注意的地方：

- 主程式 `Workbench` 是編譯出來的，沒辦法自動證明它等於原始碼，只能靠看差異。其他檔案都已逐一比對。
- 「建置設定、相依套件與內附腳本的變動」有東西時請多看兩眼：這些會在編譯時執行、直接編進主程式，或讓差異頁把檔案收起來。看到編譯時會另外下載東西（`Package.resolved` 以外）就拒絕。
- 摘要顯示「整份審核」時，代表沒有可用的上次核准紀錄，或這次不是接在上次之後。

## 第一次設定

1. 建立公開 repo `codenv-notarize`，放進這個資料夾的全部內容，預設分支 `main`。免費方案只有公開 repo 能用審核人。
2. **Settings → Actions → General**：
   - Actions permissions 選只允許指定的 actions，勾 *Allow actions created by GitHub*，並打開 *Require actions to be pinned to a full-length commit SHA*。
   - Workflow permissions 選 *Read repository contents*。
3. **Settings → Rules**：保護 `main`，禁止強制推送與刪除。
4. **Settings → Environments** 建立 `apple-notarize`：
   - *Required reviewers* 只填你自己；多一個人，那個人就能單獨核准，所以 `request` 會擋下來。
   - *Prevent self-review* **不要勾**：觸發用的 token 是你簽的，觸發者會顯示成你，勾了自己就不能核准。
   - *Allow administrators to bypass configured protection rules* **取消勾選**。
   - *Deployment branches and tags* 選 *Selected*，只加一條 branch `main`。
   - 變數（Variables）`APPLE_TEAM_ID`：10 碼 Team ID。
   - 密鑰（Secrets）：

     | 名稱 | 內容 |
     |---|---|
     | `APPLE_CERT_P12_BASE64` | Developer ID Application 憑證含私鑰，匯出成 .p12 後 `base64 -i cert.p12` |
     | `APPLE_CERT_PASSWORD` | 匯出 .p12 時設的密碼 |
     | `NOTARY_KEY_P8` | App Store Connect API 的 Team Key（.p8）全文，角色 Developer |
     | `NOTARY_KEY_ID` | 上面那把的 Key ID |
     | `NOTARY_ISSUER_ID` | Issuer ID |

5. 建立環境 `publish-callback`：不設審核人，*Deployment branches* 一樣只准 `main`；密鑰 `CODENV_ACTIONS_TOKEN` 填主 repo 擁有者給你的 token。
6. 簽一把給主 repo 的 token：**Settings → Developer settings → Fine-grained tokens**。
   - *Repository access* 只選 `codenv-notarize`。
   - *Permissions* **只勾 Actions：Read and write**（Metadata 唯讀會自動帶上）。
   - **不要勾 Deployments**：有 Deployments 寫入權限的 token 能替你按核准，人工關卡就沒了。
   - **不要用 classic token**：它的 `repo` 範圍同樣能核准。
   - 設到期日，私下交給主 repo 擁有者。
7. 密鑰一定要放在環境裡，不要放成 repo 層級的 secret；repo 層級的不受審核人保護。

`request` 每次都會檢查第 4 步的審核人、管理員略過與分支限制，設定不對就停下來。

## 出問題時

| 狀況 | 做法 |
|---|---|
| 簽章或公證失敗 | 請主 repo 重新送出請求，重新核准。`sign` 不接受重跑，重跑會被略過 |
| 新的請求一直排隊 | 同一個標籤還有一次在等核准，先核准或拒絕那一次 |
| `callback` 失敗 | 按 *Re-run failed jobs*，只會重送通知，不會重簽 |
| 公證等到一半斷線 | 會用同一個編號接著等，約 60 分鐘沒結果才算失敗 |
| 「App 裡卻沒有的資源」 | 主 repo 新增了沒有複製進 App 的檔案，或編譯時漏掉了。看過之後才加進 `policy.json` 的 `source_excluded` |
| 「白名單外的可執行檔」 | 主 repo 新增了工具。看過之後加進 `policy.json` |
| token 外洩 | 立刻撤銷重簽。拿到的人能觸發、取消、重跑、刪除 run，不能核准、讀不到金鑰、改不了程式 |
| Apple 憑證外洩 | 到 Apple Developer 撤銷憑證；已公證的舊版可能也會打不開 |

這個 repo **不要使用 actions/cache**：`build` 會執行主 repo 的程式，快取可能被它寫入，再影響別的步驟。

## 檔案

| 檔案 | 用途 |
|---|---|
| `.github/workflows/notarize.yml` | 主流程 |
| `.github/workflows/selftest.yml` | 改腳本時自動測試，沒有金鑰 |
| `policy.json` | 白名單：Bundle ID、架構、允許的執行檔、函式庫位置、跟原始碼的對應 |
| `entitlements.plist` | 簽章時加的權限 |
| `scripts/` | 每一步的腳本，開頭有說明 |
| `tests/` | `python3 -m unittest discover -s tests` |

### 加了哪些 entitlement

只有 `com.apple.security.automation.apple-events`。codenv 的終端機與聊天室會執行使用者的指令，其中 `osascript` 這類控制其他 App 的指令，系統會把權限算在 codenv 頭上；開了 hardened runtime 之後，沒有這條就不會詢問使用者，直接拒絕。系統仍會逐一詢問使用者要不要允許。

這點實測過：沒加時會直接拒絕（錯誤 -1743），不跳詢問。

沒有加 JIT、停用函式庫驗證、允許 DYLD 環境變數、麥克風、相機。網頁的 JavaScript 由系統的 WebContent 程序執行，不需要替 codenv 開 JIT。

### 要改成 Universal（Apple Silicon＋Intel）

目前只做 arm64，跟主 repo 的 `build.sh` 一致。要改的話：主 repo 的 `build.sh` 編譯加 `--arch arm64 --arch x86_64` 並改產物路徑；這裡改 `policy.json` 的 `archs`、`bundle_guard.py` 的 `parse_macho`（現在只收單一架構）、`notarize.yml` 驗收那行的架構；主 repo `publish-signed.yml` 的架構也要一起改。
