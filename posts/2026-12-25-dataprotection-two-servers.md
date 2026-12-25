---
title: 加開第二台主機後，後台每按幾下就跳回登入頁、預約表單送出變 400：兩台主機各用各的 Data Protection 金鑰
date: 2026-12-25
category: 部署與環境
summary: 一套 ASP.NET Core 後台加開第二台主機、用負載平衡輪流分配後，員工常被踢回登入頁，顧客的預約表單送出時偶爾出現 400，新主機每重新部署一次所有人都要重新登入。這篇用示範情境把狀況實際重現，說明登入 cookie 和表單 token 是靠哪一把金鑰解開、怎麼確認兩台主機用的不是同一把，以及「只共用金鑰資料夾」為什麼還不夠。程式都實際執行過。
---

年底促銷前，一間家具門市的系統多了一台主機。原本的後台跑在一台舊主機上，主機商另外用容器開了一台新的，前面放負載平衡，請求輪流分給兩台。程式沒有改，兩台跑的是同一版。

上線隔天，兩邊都有人反映：

- **門市人員**：後台看訂單看到一半，突然跳回登入頁；登入後按幾下又跳回去。最氣的是編輯完按儲存，也被送回登入頁，剛填的東西不見了。
- **顧客**：網站上的「到府丈量預約」表單，送出時偶爾出現 400，再按一次又成功了。

工程師打開兩台主機的 log，登入的部分什麼都沒有。

後來回頭整理才發現，還有一個早就存在、只是沒人把它當成問題的現象：新主機每重新部署一次，所有被分到那台的人都要重新登入。

以下的系統名稱、帳號、主機路徑都是虛構的示範情境。程式在 Ubuntu 24.04 沙盒以 .NET 8 實際執行；沙盒裡只有一台機器，「兩台主機」是用兩個獨立的檔案系統視角（Linux mount namespace）模擬，負載平衡則用一支 curl 腳本把請求輪流送到兩個 port，下面會說明怎麼對應。

## 示範程式：登入用 cookie，表單用 antiforgery token

ASP.NET Core 的登入 cookie 和表單的 antiforgery token，內容都經過加密。負責加密的是框架內建的 Data Protection，金鑰預設由每台主機自己產生、自己保存。這支示範程式保留了「沒有特別設定」的寫法：

```csharp
// 原本的程式（示範用）：員工登入用 cookie、前台預約表單用 antiforgery token，兩者都靠 Data Protection 加解密
using System.Security.Claims;
using Microsoft.AspNetCore.Antiforgery;
using Microsoft.AspNetCore.Authentication;
using Microsoft.AspNetCore.Authentication.Cookies;

var builder = WebApplication.CreateBuilder(args);
var hostName = Environment.GetEnvironmentVariable("HOST_NAME") ?? "?";

builder.Services.AddAuthentication(CookieAuthenticationDefaults.AuthenticationScheme)
    .AddCookie(o => { o.LoginPath = "/login"; o.ExpireTimeSpan = TimeSpan.FromHours(8); });
builder.Services.AddAuthorization();
builder.Services.AddAntiforgery();

var app = builder.Build();
app.UseAuthentication();
app.UseAuthorization();

app.MapGet("/login", async (HttpContext ctx, string user) =>
{
    var id = new ClaimsIdentity(new[] { new Claim(ClaimTypes.Name, user) },
        CookieAuthenticationDefaults.AuthenticationScheme);
    await ctx.SignInAsync(new ClaimsPrincipal(id));
    return $"[{hostName}] {user} 已登入";
});

app.MapGet("/orders", (ClaimsPrincipal u) => $"[{hostName}] {u.Identity!.Name} 的訂單列表")
   .RequireAuthorization();

// 前台預約表單：不用登入，但送出時要帶 antiforgery token
app.MapGet("/booking", (HttpContext ctx, IAntiforgery af) => af.GetAndStoreTokens(ctx).RequestToken);

app.MapPost("/booking", async (HttpContext ctx, IAntiforgery af) =>
{
    try { await af.ValidateRequestAsync(ctx); }
    catch (AntiforgeryValidationException ex)
    {
        app.Logger.LogWarning("[{Host}] 預約表單驗證失敗：{Message} {Inner}",
            hostName, ex.Message, ex.InnerException?.Message);
        return Results.Text($"[{hostName}] 表單驗證失敗", statusCode: 400);
    }
    return Results.Text($"[{hostName}] 預約已送出");
});

app.Run();
```

為了方便看，登入用網址參數代替帳號密碼，預約表單的 token 也直接回傳成文字。兩台主機的差別如下：

| | 主機 A（舊主機） | 主機 B（新主機的容器） |
| --- | --- | --- |
| 部署路徑 | `/srv/admin` | `/app` |
| 執行帳號 | 服務帳號 app，家目錄 `/home/app` | root，家目錄 `/root` |
| `appsettings.json` | 專案範本預設值 | 同左 |

## 第一步：繞過負載平衡，同一個人輪流打兩台

使用者說「有時候會、有時候不會」，最快的確認方法是不要經過負載平衡，自己決定每個請求送到哪一台。下面這支腳本模擬同一個瀏覽器：在 A 登入，接著分別向 A、B 要訂單；另一個瀏覽器在 A 打開預約表單，送出時被分到 B。

```bash
#!/bin/bash
# 模擬負載平衡把同一個人的請求輪流送到 A、B
A=http://127.0.0.1:5001; B=http://127.0.0.1:5002; body=$(mktemp)
s() { printf '%-28s' "$1"; shift; curl -s -o $body -w '%{http_code}' "$@"; printf '  %s\n' "$(cat $body)"; }
jar=$(mktemp)   # 員工 amy 的瀏覽器
s "A  GET  /login?user=amy" -b $jar -c $jar "$A/login?user=amy"
s "A  GET  /orders" -b $jar -c $jar "$A/orders"
s "B  GET  /orders" -b $jar -c $jar "$B/orders"
jar2=$(mktemp)  # 顧客的瀏覽器：在 A 打開預約表單，送出時被分到 B
tok=$(curl -s -b $jar2 -c $jar2 $A/booking)
echo "A  GET  /booking            （取得表單）"
s "B  POST /booking" -b $jar2 -c $jar2 -X POST -H "RequestVerificationToken: $tok" "$B/booking"
s "A  POST /booking" -b $jar2 -c $jar2 -X POST -H "RequestVerificationToken: $tok" "$A/booking"
rm -f $jar $jar2 $body
```

```figure caption="實際執行結果：在 A 登入、在 A 取得表單，只要下一個請求落在 B 就失敗；兩台主機的金鑰資料夾裡各有一把不同的金鑰" width="720"
<div style="font-family:var(--mono);font-size:13px;line-height:1.75;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="color:#8FA3AD">$ ./check.sh</div>
<div style="white-space:pre">A  GET  /login?user=amy     200  [A] amy 已登入</div>
<div style="white-space:pre">A  GET  /orders             200  [A] amy 的訂單列表</div>
<div style="white-space:pre;background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">B  GET  /orders             302  （被導回 /login）</div>
<div style="white-space:pre">A  GET  /booking            （取得表單）</div>
<div style="white-space:pre;background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">B  POST /booking            400  [B] 表單驗證失敗</div>
<div style="white-space:pre">A  POST /booking            200  [A] 預約已送出</div>
<div style="margin-top:12px;color:#8FA3AD">A$ ls /home/app/.aspnet/DataProtection-Keys</div>
<div>key-<b style="color:#fff">8308d8f7</b>-3739-4c93-b98d-047a9c694531.xml</div>
<div style="margin-top:6px;color:#8FA3AD">B$ ls /root/.aspnet/DataProtection-Keys</div>
<div>key-<b style="color:#fff">a4a39d7b</b>-3e49-4d0c-8646-63d72940a94b.xml</div>
</div>
```

（「被導回 /login」是補充說明，實際輸出這一欄是空的，因為 302 沒有內容。）

結果很一致：請求留在同一台就沒事，換到另一台就失敗。使用者說的「有時候」，其實是「這一次剛好被分到哪一台」。

## 第二步：log 為什麼什麼都沒有

用專案範本建立的 ASP.NET Core 專案，`appsettings.json` 長這樣：

```json
{
  "Logging": {
    "LogLevel": {
      "Default": "Information",
      "Microsoft.AspNetCore": "Warning"
    }
  },
  "AllowedHosts": "*"
}
```

`Microsoft.AspNetCore` 開頭的記錄只留 Warning 以上，而登入 cookie 解不開時，框架記的是 Information。在 B 上暫時把驗證相關的記錄層級調低（用環境變數，不用改檔案）：

```bash
Logging__LogLevel__Microsoft.AspNetCore.Authentication=Information
```

再跑一次腳本，B 的 log 多了這兩行：

```text
info: Microsoft.AspNetCore.Authentication.Cookies.CookieAuthenticationHandler[7]
      Cookies was not authenticated. Failure message: Unprotect ticket failed
```

`Unprotect ticket failed` 的意思是 B 收到了 cookie，但解不開。預約表單那邊，示範程式本來就會自己記 Warning，B 的 log 寫的是：

```text
[B] 預約表單驗證失敗：The required antiforgery cookie ".AspNetCore.Antiforgery.VyLW6ORzMgk" is not present. (null)
```

這一行很容易誤會成「瀏覽器沒送 cookie」。實際上瀏覽器有送，只是名稱對不上：分別向兩台要一次表單，看回應的 `Set-Cookie`：

```text
A：Set-Cookie: .AspNetCore.Antiforgery.djkV-kZHrm4=…
B：Set-Cookie: .AspNetCore.Antiforgery.VyLW6ORzMgk=…
```

cookie 名稱最後那一段，是框架依「應用程式名稱」算出來的，實測會跟著部署路徑和名稱設定改變。兩台的名稱不同，代表框架把 A 和 B 當成兩個不同的應用程式。沒有特別設定時，這個名稱跟部署路徑有關；A 放在 `/srv/admin`、B 放在 `/app`，所以不一樣（下面「只共用金鑰還不夠」會實際驗證）。

所以兩台主機之間有兩個差異：

1. **金鑰不同。** 每台第一次用到時自己產生一把，存在自己的家目錄底下，`ls` 看得到兩個不同的檔名。
2. **應用程式名稱不同。** 就算金鑰一樣，用來加解密的「用途」也會跟著名稱變，一樣解不開。

```mermaid caption="示意：在 A 登入拿到的 cookie，被分到 B 時解不開（時序為說明用，不是實際紀錄）"
sequenceDiagram
    participant U as 員工的瀏覽器
    participant LB as 負載平衡
    participant A as 主機 A<br/>金鑰 8308…
    participant B as 主機 B<br/>金鑰 a4a3…
    U->>LB: 登入
    LB->>A: 轉給 A
    A-->>U: 用 A 的金鑰加密的登入 cookie
    U->>LB: 看訂單（帶著 cookie）
    LB->>B: 這次轉給 B
    B->>B: 用 B 的金鑰解密：失敗
    B-->>U: 302 導回登入頁
```

## 第三步：新主機每部署一次，全部人都要重新登入

金鑰存在家目錄底下，對舊主機 A 沒有影響：服務重啟，家目錄還在，金鑰也還在。新主機 B 是容器，金鑰存在容器裡的 `/root/.aspnet`，重新部署時容器重建，這個資料夾就跟著消失，框架再產生一把新的。

實際測一次：在某台登入後重啟它，看同一個 cookie 還能不能用（B 重啟前先刪掉容器裡的金鑰資料夾，模擬容器重建）：

```text
A 重啟前  GET /orders  200
A 重啟後  GET /orders  200
B 重啟前  GET /orders  200
B 重啟後  GET /orders  302
```

其實 B 每次啟動時，log 第一行就提醒過了（這是 Warning，範本設定也看得到）：

```text
warn: Microsoft.AspNetCore.DataProtection.Repositories.FileSystemXmlRepository[60]
      Storing keys in a directory '/root/.aspnet/DataProtection-Keys' that may not be persisted outside of the container. Protected data will be unavailable when container is destroyed. For more information go to https://aka.ms/aspnet/dataprotectionwarning
```

這一行在只有一台主機時就存在，只是「部署完大家重新登入」看起來像正常現象，沒人追。

## 修正：金鑰放兩台都讀得到的地方，名稱寫死

要讓兩台互相解得開，需要兩件事都一樣：同一份金鑰、同一個應用程式名稱。程式只多了幾行，位置與名稱放在設定裡：

```csharp
using Microsoft.AspNetCore.DataProtection;

// 修正時加上的兩個設定：金鑰放共用位置、固定應用程式名稱
var keysDir = builder.Configuration["DataProtection:KeysDir"];
var appName = builder.Configuration["DataProtection:AppName"];
var dp = builder.Services.AddDataProtection();
if (!string.IsNullOrEmpty(keysDir)) dp.PersistKeysToFileSystem(new DirectoryInfo(keysDir));
if (!string.IsNullOrEmpty(appName)) dp.SetApplicationName(appName);
```

另外在 `app.Build()` 之後加一行啟動紀錄，讓之後每次部署都能直接比對兩台：

```csharp
using Microsoft.AspNetCore.DataProtection.KeyManagement;

// 啟動時印一行：這台主機的金鑰放哪裡、有哪幾把（先加密一次，沒有金鑰時框架會在這裡建立）
app.Services.GetRequiredService<IDataProtectionProvider>().CreateProtector("startup-check").Protect("ping");
var keys = app.Services.GetRequiredService<IKeyManager>().GetAllKeys();
app.Logger.LogWarning("[{Host}] 金鑰位置 {Dir}，應用程式名稱 {App}，金鑰 {Keys}",
    hostName, keysDir ?? "（框架預設）", appName ?? "（框架預設）",
    keys.Count == 0 ? "（無）" : string.Join("、", keys.Select(k => k.KeyId.ToString()[..8])));
```

兩台的環境變數設成：

```bash
DataProtection__KeysDir=/srv/shared/dp-keys
DataProtection__AppName=shop-admin
```

`/srv/shared/dp-keys` 在實際環境是兩台都掛得到的共用資料夾（例如 NFS），B 的容器用 volume 把它掛進來。示範環境裡兩台本來就在同一台機器上，B 再用 bind mount 模擬 volume。

### 只共用金鑰還不夠

先只設 `KeysDir`、不設 `AppName`，兩台的啟動紀錄是同一把金鑰：

```text
[A] 金鑰位置 /srv/shared/dp-keys，應用程式名稱 （框架預設），金鑰 18d79221
[B] 金鑰位置 /srv/shared/dp-keys，應用程式名稱 （框架預設），金鑰 18d79221
```

但跑腳本，B 照樣回 302 和 400。改成同一個部署路徑再試一次（兩台都放 `/srv/admin`），不設名稱也通過了。可見剩下的差異就是部署路徑帶出來的應用程式名稱。兩台主機的部署路徑本來就很難保證永遠一樣（舊主機和容器的慣例就不同），名稱直接寫死比較保險。

```figure caption="實際執行結果：三種設定各跑一次檢查腳本與重啟測試；「B 重建後」是在 B 登入、刪掉容器內金鑰資料夾再重啟，看原本的 cookie 還能不能用" width="720"
<div style="font-family:var(--sans);font-size:15px;color:#1B2B3A;background:#F7F5F0;border-radius:10px;padding:20px 22px">
<table style="width:100%;margin:0;border-collapse:collapse;font-family:var(--sans);line-height:1.4;font-variant-numeric:tabular-nums">
<thead><tr style="text-align:left;border-bottom:2px solid #1B2B3A">
<th style="padding:8px 6px">設定</th><th style="padding:8px 6px;text-align:center">B 讀 A 的登入</th><th style="padding:8px 6px;text-align:center">B 收 A 的表單</th><th style="padding:8px 6px;text-align:center">B 重建後</th></tr></thead>
<tbody>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(176,58,46,.10)"><td style="padding:8px 6px">原本（都用預設）</td><td style="padding:8px 6px;text-align:center;color:#B03A2E;font-weight:700">302</td><td style="padding:8px 6px;text-align:center;color:#B03A2E;font-weight:700">400</td><td style="padding:8px 6px;text-align:center;color:#B03A2E;font-weight:700">302</td></tr>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(217,164,65,.14)"><td style="padding:8px 6px">只共用金鑰</td><td style="padding:8px 6px;text-align:center;color:#B03A2E;font-weight:700">302</td><td style="padding:8px 6px;text-align:center;color:#B03A2E;font-weight:700">400</td><td style="padding:8px 6px;text-align:center">200</td></tr>
<tr style="background:rgba(47,127,120,.14)"><td style="padding:8px 6px;font-weight:700">共用金鑰＋固定名稱</td><td style="padding:8px 6px;text-align:center;color:#2F7F78;font-weight:700">200</td><td style="padding:8px 6px;text-align:center;color:#2F7F78;font-weight:700">200</td><td style="padding:8px 6px;text-align:center;color:#2F7F78;font-weight:700">200</td></tr>
</tbody></table>
<div style="margin-top:12px;font-size:13px;color:#5A6B73">A 部署在 /srv/admin、B 部署在 /app。另外測過：兩台都放 /srv/admin、只共用金鑰不設名稱，前兩欄都是 200。</div>
</div>
```

兩項都設好之後，兩台的啟動紀錄與表單 cookie 名稱都一致：

```text
[A] 金鑰位置 /srv/shared/dp-keys，應用程式名稱 shop-admin，金鑰 056d0bf3
[B] 金鑰位置 /srv/shared/dp-keys，應用程式名稱 shop-admin，金鑰 056d0bf3
A：Set-Cookie: .AspNetCore.Antiforgery.mzmvxy6rpJQ=…
B：Set-Cookie: .AspNetCore.Antiforgery.mzmvxy6rpJQ=…
```

## 上線前要先知道的三件事

**換上修正版的那一次，所有人要重新登入一次。** 舊的 cookie 是用各台原本的金鑰和名稱加密的。實測在 A 用舊版登入，換成修正版後同一個 cookie 回 302。就算把 A 原本的金鑰檔先複製進共用資料夾，只要名稱改了，舊 cookie 一樣解不開。安排在離峰時間，先跟門市說一聲。

**金鑰檔要當成密碼保管。** 每台建立金鑰時，log 都有一行 Warning：`No XML encryptor configured. Key {…} may be persisted to storage in unencrypted form.`，打開金鑰檔也看得到 `<!-- Warning: the key below is in an unencrypted form. -->`。拿到這個檔案的人，可以自己做出能通過驗證的登入 cookie。示範環境裡框架建立的檔案權限是 `-rw-------`（只有擁有者能讀），共用資料夾也要限制成只有執行程式的帳號能讀寫，不要放進 git、不要跟網站檔案放在一起。框架也提供用憑證把金鑰加密後再存檔的設定（`ProtectKeysWithCertificate`），本文沒有實際執行。

**金鑰會輪替，舊的不要刪。** 金鑰檔裡寫著到期日，是建立後 90 天（示範中建立於 2026-12-25、到期 2027-03-25）。依框架的設計，快到期時會自動產生新的一把，舊的留著用來解開之前發出的 cookie（本文沒有實際等到輪替）。看到資料夾裡檔案變多，不要手動清掉。

共用資料夾之外，也可以把金鑰存在 Redis 或資料庫（需要另外安裝對應的套件），本文環境連不到套件來源，沒有實際執行。在負載平衡設定「同一個人固定到同一台」（sticky session）可以讓症狀暫時消失，但 B 重建後要重新登入的問題還在，而且那台一掛，上面的人一樣全部登出，只適合當成修好之前的過渡。

## 整個排查與修正流程

```mermaid caption="多台主機之後登入常掉、表單送出 400 時的處理順序"
flowchart TD
    S["症狀：有時跳回登入頁<br/>表單偶爾 400"] --> A["繞過負載平衡<br/>同一個 cookie 輪流打每一台"]
    A -->|"只在換主機時失敗"| B["比對每台的金鑰資料夾<br/>與表單 cookie 名稱"]
    A -->|"同一台也會失敗"| X["另外查：cookie 過期、<br/>網域與 HTTPS 設定"]
    B --> C["log 調低驗證記錄層級<br/>確認 Unprotect ticket failed"]
    C --> D["金鑰放共用位置<br/>名稱寫死"]
    D --> E["啟動紀錄：每台的<br/>金鑰與名稱一致"]
    E --> F["重跑檢查腳本＋重啟測試<br/>離峰上線、通知重新登入"]
```

## 學到什麼

- **「有時候會、有時候不會」，先問有幾台主機。** 繞過負載平衡、自己指定每個請求送到哪一台，偶發問題通常就變成每次都會發生。
- **範本的 log 設定會把線索藏起來。** `Microsoft.AspNetCore` 設成 Warning 時，登入 cookie 解不開不會留下紀錄；排查時暫時用環境變數調低，查完再調回來。
- **登入和表單都靠同一套金鑰。** 從一台變兩台，或從主機搬進容器，都要先決定金鑰放哪裡。
- **共用金鑰之外，名稱也要一樣。** 沒設定時名稱跟部署路徑有關，路徑不同就算同一把金鑰也解不開。
- **啟動時把金鑰位置和金鑰編號印出來。** 之後每次部署、加主機，比對一行字就知道兩台是不是同一套。
- **部署後大家要重新登入，不是正常現象。** 那是金鑰沒有保存下來的訊號。

如果你的系統加了主機、搬進容器之後也開始出現登入常掉、表單送不出去這類「重試就好」的問題，問達工作室可以先繞過負載平衡逐台重現，找出各台設定的差異，再把金鑰保存與部署步驟一起整理好，讓之後加主機時有一份照著做的清單。

> 本文的示範程式、檢查腳本、重啟測試與三種設定的比對，都在 Ubuntu 24.04 沙盒（.NET SDK 8.0.134）實際執行過，文中的輸出與實際輸出相同；結果圖是把實際輸出重排成圖片，數字未更動，第一張圖的「被導回 /login」為補充說明。「兩台主機」是同一台機器上的兩個程式，各自用獨立的 mount namespace 掛上自己的家目錄，port 分別是 5001 和 5002；「負載平衡」由檢查腳本代替，沒有實際架設；B 的容器以環境變數 `DOTNET_RUNNING_IN_CONTAINER=true` 模擬，容器重建以刪除容器內的金鑰資料夾模擬，共用資料夾與 volume 以同一台機器上的資料夾和 bind mount 模擬。金鑰編號每次執行都會不同。`ProtectKeysWithCertificate`、Redis 或資料庫保存金鑰、負載平衡的 sticky session 都沒有在本文環境執行。
