# codenv-notarize

[codenv](https://github.com/olilllioli287/codenv) 的 macOS 簽章與公證流程。codenv 推出新版本時，由這裡從公開的原始碼編譯、經人工審核後，以 Apple Developer ID 簽章並送 Apple 公證。

這個 repo 不提供下載。codenv 的安裝檔與問題回報都在[主 repo](https://github.com/olilllioli287/codenv)。

> 目前還在建置，尚未簽過任何正式版本。

## 誰負責什麼

| 角色 | 負責 |
|---|---|
| [olilllioli287](https://github.com/olilllioli287) | 開發 codenv、推版本標籤、發布 Release；這套流程的原作者 |
| [Nanako0129](https://github.com/Nanako0129) | 維護這個 repo、保管 Apple 金鑰、審核並核准每一版 |

## 流程

```text
主 repo 推 v* 標籤，送來「標籤＋40 碼 commit」
  request   確認核准關卡的設定、標籤指著這個 commit、commit 在 main 上
  build     從這個 commit 編譯                    執行 codenv 的程式，沒有金鑰
  inspect   白名單檢查、跟原始碼比對、寫審核摘要  另一台機器，不執行 codenv 的程式
  ── 等審核人核准 ──
  sign      再比對一次 → 簽章 → 公證 → DMG → 驗收  有金鑰，不執行 codenv 的程式
  callback  通知主 repo；主 repo 重新驗過才建立 Release
```

## 安全設計

- **金鑰隔離**：Apple 金鑰只放在需要審核人核准的環境裡，主 repo 拿不到，編譯用的機器也拿不到。
- **每一版都由人核准**：審核人只有一位，管理員也不能略過。
- **核准的就是簽的那一份**：簽章前會核對 SHA-256、標籤與 commit，並再跟原始碼比對一次。
- **內容比對**：App 裡的每個資源檔都必須跟該 commit 的原始碼一致；多出來的執行檔、連結或函式庫一律拒絕。

**做不到的事**：主程式是編譯出來的，無法自動證明它跟原始碼一致，只能靠審核人看原始碼差異判斷。公證代表 Apple 的自動檢查沒有發現已知的惡意內容，不等於程式沒有問題。

## 驗證下載的安裝檔

```bash
spctl --assess -vv --type open --context context:primary-signature codenv-<版本>.dmg
```

兩行都要符合：

- `source=Notarized Developer ID`：Apple 公證過。只看這行不夠，任何開發者公證過的檔案都會這樣顯示。
- `origin=Developer ID Application: …（Team ID）`：簽署者的 Team ID 要跟這裡公布的一樣。Team ID 會在第一個正式版發布前補上。

## 加了哪些權限

簽章時只加一條 entitlement：`com.apple.security.automation.apple-events`。

使用者在 codenv 的終端機或聊天室執行 `osascript` 這類指令控制其他 App 時，macOS 會把權限算在 codenv 頭上。少了這條，系統會直接拒絕（錯誤 `-1743`）；有這條，系統會詢問使用者要不要允許。

沒有加 JIT、停用函式庫驗證、允許 DYLD 環境變數、麥克風或相機。

## 檔案

| 檔案 | 用途 |
|---|---|
| `.github/workflows/notarize.yml` | 主流程 |
| `.github/workflows/selftest.yml` | 上傳變更時自動測試，不使用金鑰 |
| `policy.json` | 白名單，以及 App 檔案與原始碼的對應 |
| `entitlements.plist` | 簽章時加的權限 |
| `scripts/`、`tests/` | 每一步的腳本與測試 |
| [`docs/maintaining.md`](docs/maintaining.md) | 維護者文件：審核步驟、設定、問題排解 |
