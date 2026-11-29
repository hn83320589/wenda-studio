---
title: 外包說下個月不接了：在他離開前，你手上一定要有的 5 樣東西
date: 2026-11-29
category: 接手舊系統
summary: 外包要離開，交給你一包原始碼，不代表交接完成。這篇用一個示範情境，說明離開前一定要拿到的 5 樣東西：正式機上那一份原始碼、在你名下的帳號、還原得回來的備份、密碼與金鑰的位置、別人照著做能上線的部署步驟，並附一支實際執行過的 C# 盤點程式。
---

星期一早上，網路禮品店的老闆收到外包工程師的訊息：「下個月開始要去公司上班，之後沒辦法再幫忙維護了。原始碼我整理好了，等一下傳給你。」半小時後，信箱裡多了一個 `giftshop.zip`。

這個網站是三年前請他做的，之後的修改、上線、主機續約也都是他處理。老闆鬆了一口氣：原始碼拿到了，以後找別人接手就好。

問題是，這包 zip 只是交接的一小部分。等到真的有人要接手時才發現缺東西，通常已經聯絡不到人了。

以下的公司、網域、帳號、檔案與時間都是虛構的示範情境；文中的 C# 盤點程式是在 .NET 8 上用自行產生的示範資料夾實際執行的，輸出與文中相同。

## 一包原始碼為什麼不等於交接

一個網站能正常運作，靠的不只是程式碼。它還連著網域、主機、資料庫、寄信服務、金流、LINE 官方帳號、備份空間；每一樣都有一個「帳號在誰名下」的問題。外包做了三年，這些東西很容易一樣一樣掛到他自己的帳號底下：當初申請時用他的 email 比較快，出問題時他也比較好處理。

示範情境裡，盤點完畫出來的樣子是這樣：

```mermaid caption="示範情境的盤點結果：紅色的四樣在外包名下，他一離開，這些就不在你手上"
flowchart TB
    W(("禮品店網站"))
    subgraph V["外包名下"]
        direction TB
        D["網域<br/>註冊商帳號是外包的 email"]
        G["原始碼 repo<br/>外包個人的 GitHub"]
        M["寄信帳號<br/>vendor.dev@…"]
        B["備份 FTP<br/>外包家裡的 NAS"]
        D ~~~ G ~~~ M ~~~ B
    end
    subgraph C["公司名下"]
        direction TB
        H["雲端主機與資料庫"]
        P["金流商店後台"]
        L["LINE 官方帳號"]
        H ~~~ P ~~~ L
    end
    W --> V
    W --> C
    style D fill:#F6D5CF,stroke:#B03A2E
    style G fill:#F6D5CF,stroke:#B03A2E
    style M fill:#F6D5CF,stroke:#B03A2E
    style B fill:#F6D5CF,stroke:#B03A2E
    style V fill:#FBEDEA,stroke:#B03A2E
```

這張圖不是程式畫的。程式能做的，是把「要去問的東西」列出來；帳號在誰名下，還是要一個一個登入後台確認。

## 先用一支程式盤點：交來的東西和正式機差多少

盤點需要兩個資料夾：

- `handover/`：外包交來的原始碼，也就是那包 zip 解開的內容
- `prod/`：從正式機複製下來的網站目錄，包含 `.env`

正式機的目錄可以請主機管理者、或在外包還在的時候請他一起，用 `tar` 打包下載（排除 `vendor/`、`node_modules/`、`storage/`）。這一步本文沒有實際執行。要注意 `prod/.env` 裡是真的密碼，複本只放在自己的電腦上，盤點完就刪掉，不要傳到雲端硬碟或通訊軟體。

接著執行這支 C# 程式。它做三件事：

1. **原始碼對照**：兩邊的檔案逐一算 SHA-256，列出內容不同、只在正式機、只在交接包的檔案。
2. **外部服務清單**：讀正式機的 `.env`，依前綴分組列出每一個外部服務；主機、網址、帳號名稱照原樣顯示，密碼和金鑰只顯示前 2 碼。交接包的 `.env.example` 沒提到的設定會特別標出來。
3. **寫死的密碼**：在正式機複本的程式碼裡找 `password = "..."`、`apiKey = '...'` 這類直接寫在程式裡的值。

```csharp
// 交接盤點：比對外包交來的原始碼與正式機複本，列出外部服務與寫死的密碼
// 用法：dotnet run -- <交接原始碼資料夾> <正式機複本資料夾>
using System.Security.Cryptography;
using System.Text.RegularExpressions;

if (args.Length != 2) { Console.WriteLine("用法：HandoverCheck <交接原始碼> <正式機複本>"); return 2; }
string handover = args[0], prod = args[1];
string[] skipDirs = { ".git", "vendor", "node_modules", "storage" };   // 套件與執行時產生的檔案不比
int issues = 0;

// 1. 交來的原始碼，是不是正式機上正在跑的那一份
Console.WriteLine("== 1. 原始碼對照 ==");
var a = Hashes(handover);
var b = Hashes(prod);
var same     = a.Keys.Where(k => b.TryGetValue(k, out var h) && h == a[k]).ToList();
var changed  = a.Keys.Where(k => b.TryGetValue(k, out var h) && h != a[k]).OrderBy(k => k).ToList();
var prodOnly = b.Keys.Except(a.Keys).OrderBy(k => k).ToList();
var handOnly = a.Keys.Except(b.Keys).OrderBy(k => k).ToList();
Console.WriteLine($"相同 {same.Count} 個檔案");
foreach (var f in changed)  Console.WriteLine($"  內容不同　　{f}");
foreach (var f in prodOnly) Console.WriteLine($"  只在正式機　{f}");
foreach (var f in handOnly) Console.WriteLine($"  只在交接包　{f}");
issues += changed.Count + prodOnly.Count;   // 只在交接包的，通常是還沒上線的功能，列出但不算問題

// 2. 正式機的 .env 用到哪些外部服務；交接文件（.env.example）有沒有提到
Console.WriteLine("\n== 2. 外部服務與帳號（正式機 .env）==");
var env = ReadEnv(Path.Combine(prod, ".env"));
var documented = ReadEnv(Path.Combine(handover, ".env.example")).Keys.ToHashSet();
foreach (var g in env.GroupBy(kv => kv.Key.Split('_')[0]))
{
    Console.WriteLine($"[{g.Key}]");
    foreach (var (key, value) in g)
    {
        bool inDoc = documented.Contains(key);
        if (!inDoc) issues++;
        string note = inDoc ? "" : "  ← .env.example 沒有";
        Console.WriteLine($"  {key,-22}{Show(key, value)}{note}");
    }
}

// 3. 寫死在程式碼裡的密碼、金鑰（交接後要換掉，並搬到 .env）
Console.WriteLine("\n== 3. 寫死在程式碼裡的密碼或金鑰（正式機複本）==");
var secret = new Regex(@"(password|passwd|secret|api_?key|token)\w*['""]?\s*(=>|=|:)\s*['""]([^'""]{6,})['""]",
                       RegexOptions.IgnoreCase);
int found = 0;
foreach (var file in Files(prod).Where(f => !Path.GetFileName(f).StartsWith(".env")).OrderBy(f => f))
{
    var lines = File.ReadAllLines(file);
    for (int i = 0; i < lines.Length; i++)
    {
        var m = secret.Match(lines[i]);
        if (!m.Success) continue;
        found++;
        Console.WriteLine($"  {Path.GetRelativePath(prod, file)}:{i + 1}  {Mask(m.Groups[3].Value)}");
    }
}
if (found == 0) Console.WriteLine("  沒有找到");
issues += found;

Console.WriteLine($"\n需要處理：{issues} 項");
return issues == 0 ? 0 : 1;

// ---- 小工具 ----
IEnumerable<string> Files(string root) =>
    Directory.EnumerateFiles(root, "*", SearchOption.AllDirectories)
             .Where(f => !Path.GetRelativePath(root, f).Split(Path.DirectorySeparatorChar)
                              .Any(part => skipDirs.Contains(part)));

Dictionary<string, string> Hashes(string root) =>
    Files(root).Where(f => !Path.GetFileName(f).StartsWith(".env"))   // .env 另外在第 2 項看
               .ToDictionary(f => Path.GetRelativePath(root, f).Replace('\\', '/'),
                             f => Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(f))));

Dictionary<string, string> ReadEnv(string path) =>
    !File.Exists(path) ? new() :
    File.ReadLines(path).Select(l => l.Trim())
        .Where(l => l.Length > 0 && !l.StartsWith('#') && l.Contains('='))
        .Select(l => l.Split('=', 2))
        .ToDictionary(p => p[0].Trim(), p => p[1].Trim().Trim('"'));

// 主機、網址、帳號名稱照原樣顯示（要拿去問是誰的）；密碼、金鑰只顯示前 2 碼
string Show(string key, string value) =>
    Regex.IsMatch(key, "PASSWORD|SECRET|KEY|IV|TOKEN") ? Mask(value) : value;

string Mask(string s) => s.Length <= 2 ? "**" : s[..2] + new string('*', 6) + $" ({s.Length} 碼)";
```

建立方式是 `dotnet new console -n HandoverCheck`，把 `Program.cs` 換成上面的內容，不需要安裝任何套件。對示範資料夾執行的結果：

```figure caption="實際執行結果：原始碼有兩個檔案和正式機對不上，5 個設定沒寫在交接文件裡，程式碼裡有 2 個寫死的密碼" width="720"
<div style="font-family:var(--mono);font-size:13.5px;line-height:1.75;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="color:#8FA3AD;white-space:pre">$ dotnet run --project HandoverCheck -- handover prod</div>
<div style="white-space:pre;color:#6CC0B5;font-weight:600">== 1. 原始碼對照 ==</div>
<div style="white-space:pre">相同 8 個檔案</div>
<div style="white-space:pre;background:rgba(176,58,46,.35);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">  內容不同　　app/Services/PaymentService.php</div>
<div style="white-space:pre;background:rgba(176,58,46,.35);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">  只在正式機　app/Console/Commands/DailyReport.php</div>
<div style="white-space:pre;color:#8FA3AD">  只在交接包　app/Http/Controllers/CouponController.php</div>
<div style="white-space:pre"> </div>
<div style="white-space:pre;color:#6CC0B5;font-weight:600">== 2. 外部服務與帳號（正式機 .env）==</div>
<div style="white-space:pre;color:#8FA3AD">[APP]</div>
<div style="white-space:pre">  APP_URL               https://shop.example.com.tw</div>
<div style="white-space:pre;color:#8FA3AD">[DB]</div>
<div style="white-space:pre">  DB_HOST               db.internal.example</div>
<div style="white-space:pre">  DB_DATABASE           giftshop</div>
<div style="white-space:pre">  DB_USERNAME           shop_app</div>
<div style="white-space:pre">  DB_PASSWORD           Xk****** (10 碼)</div>
<div style="white-space:pre;color:#8FA3AD">[MAIL]</div>
<div style="white-space:pre">  MAIL_HOST             smtp.mail-service.example</div>
<div style="white-space:pre">  MAIL_USERNAME         vendor.dev@mail-service.example</div>
<div style="white-space:pre">  MAIL_PASSWORD         ma****** (10 碼)</div>
<div style="white-space:pre;color:#8FA3AD">[PAYMENT]</div>
<div style="white-space:pre">  PAYMENT_MERCHANT_ID   M10086demo</div>
<div style="white-space:pre">  PAYMENT_HASH_KEY      hk****** (12 碼)</div>
<div style="white-space:pre">  PAYMENT_HASH_IV       iv****** (12 碼)</div>
<div style="white-space:pre;color:#8FA3AD">[LINE]</div>
<div style="white-space:pre;background:rgba(201,134,31,.25);border-left:3px solid #C9861F;margin:0 -12px;padding:0 9px;color:#fff">  LINE_CHANNEL_ID       2001234567  ← .env.example 沒有</div>
<div style="white-space:pre;background:rgba(201,134,31,.25);border-left:3px solid #C9861F;margin:0 -12px;padding:0 9px;color:#fff">  LINE_CHANNEL_SECRET   a1****** (15 碼)  ← .env.example 沒有</div>
<div style="white-space:pre;color:#8FA3AD">[BACKUP]</div>
<div style="white-space:pre;background:rgba(201,134,31,.25);border-left:3px solid #C9861F;margin:0 -12px;padding:0 9px;color:#fff">  BACKUP_FTP_HOST       nas.vendor-home.example  ← .env.example 沒有</div>
<div style="white-space:pre;background:rgba(201,134,31,.25);border-left:3px solid #C9861F;margin:0 -12px;padding:0 9px;color:#fff">  BACKUP_FTP_USER       giftshop  ← .env.example 沒有</div>
<div style="white-space:pre;background:rgba(201,134,31,.25);border-left:3px solid #C9861F;margin:0 -12px;padding:0 9px;color:#fff">  BACKUP_FTP_PASSWORD   bk****** (10 碼)  ← .env.example 沒有</div>
<div style="white-space:pre"> </div>
<div style="white-space:pre;color:#6CC0B5;font-weight:600">== 3. 寫死在程式碼裡的密碼或金鑰（正式機複本）==</div>
<div style="white-space:pre;background:rgba(176,58,46,.35);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">  app/Console/Commands/DailyReport.php:8  Rp****** (12 碼)</div>
<div style="white-space:pre;background:rgba(176,58,46,.35);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">  app/Services/SmsService.php:6  sk****** (22 碼)</div>
<div style="white-space:pre"> </div>
<div style="white-space:pre;color:#fff;font-weight:600">需要處理：9 項</div>
<div style="white-space:pre">結束代碼：1</div>
</div>
```

結束代碼是 1，代表有東西要處理。下面照順序看這 5 樣東西。

## 1. 原始碼：要是正式機上正在跑的那一份

第 1 項列出三個檔案。最要緊的是 **`PaymentService.php` 內容不同**，用 `diff` 比對兩邊：

```text
$ diff -u handover/app/Services/PaymentService.php prod/app/Services/PaymentService.php
--- handover/app/Services/PaymentService.php	2026-11-29 09:03:14.465646913 +0800
+++ prod/app/Services/PaymentService.php	2026-11-29 09:03:14.465745970 +0800
@@ -5,6 +5,8 @@
 {
     public function verify(array $data): bool
     {
+        // 2026-08 金流商改格式，直接在主機上修
+        $data['signature'] = strtoupper($data['signature']);
         return hash_equals($data['signature'], $this->mac($data));
     }
 }
```

多出來的兩行是外包直接在主機上修的，沒有放回他自己的原始碼。如果新的工程師拿 zip 重新部署，這兩行就會消失，金流回傳的驗證會開始失敗，而且多半要等到客人付款後訂單沒成立才會發現。

另外兩個：

- **`DailyReport.php` 只在正式機。** 每天寄營業額報表的排程，交接包裡沒有。
- **`CouponController.php` 只在交接包。** 通常是做到一半、還沒上線的功能。程式會列出來，但不算成問題。

拿到的原始碼要以正式機為準，請對方把主機上改過的部分放回 repo，再跑一次比對，直到沒有「內容不同」和「只在正式機」。repo 本身也要轉到公司的 GitHub 帳號或組織底下，而不是只拿一份 zip。

比對前要知道一件事：換行符號不同（Windows 的 CRLF 與 Linux 的 LF）也會讓雜湊值不同。如果整批檔案都顯示內容不同，先檢查是不是這個原因。

## 2. 帳號：每一個外部服務，你都要登得進去

第 2 項把 `.env` 依前綴分成 6 組：APP、DB、MAIL、PAYMENT、LINE、BACKUP。每一組就是一個要確認的帳號：

- **APP_URL** 對應網域：登入網域註冊商的後台，確認持有人與帳號 email 是公司的。示範情境裡，網域掛在外包的個人帳號底下，續約通知也寄到他那裡。
- **DB** 對應主機與資料庫：雲端主機的帳單與管理者帳號是不是公司的。
- **MAIL_USERNAME** 是 `vendor.dev@mail-service.example`：網站寄給客人的訂單通知信，是用外包的寄信帳號寄的。他把帳號關掉的那天，訂單通知就停了。
- **PAYMENT**、**LINE**：金流商店與 LINE 官方帳號通常是用公司資料申請的，但後台的管理者有誰、外包離開後要不要移除他，要一起確認。

程式另外標出 5 個設定是 `.env.example` 沒有的：LINE 與 BACKUP 這兩組，是後來才加上去的。交接文件沒有跟著更新，這種設定最容易被漏掉。

## 3. 備份：放在你管得到的地方，而且你還原過

BACKUP 這組的 `BACKUP_FTP_HOST` 是 `nas.vendor-home.example`，備份每天都有在跑，只是送到外包家裡的 NAS。這種情況下，備份「存在」，但不在你手上。

確認的方式只有一個：把備份改送到公司自己的空間，然後自己從備份還原一次，看資料筆數對不對得上。備份顯示成功不代表還原得回來，做法可以參考之前的〈[備份每天都顯示成功，要還原時才發現只有一張表](https://hn83320589.github.io/wenda-studio/blog/backup-restore-drill/)〉。

## 4. 密碼與金鑰：知道有哪些、放在哪，交接後全部換掉

第 3 項在正式機的程式碼裡找到兩個寫死的值：`SmsService.php` 第 6 行的簡訊 API 金鑰，以及 `DailyReport.php` 第 8 行的寄信密碼。寫死在程式碼裡的密碼有兩個問題：它會跟著原始碼被複製到每一個拿過 zip 的人手上；要換密碼時，得改程式、重新部署。

處理順序是：先把這些值搬到 `.env`，程式改成從設定讀取；等外包確定不再碰系統之後，把他知道的密碼全部換掉，包含資料庫、寄信、FTP、金流的金鑰。這支程式只看得到「有沒有寫死」，看不出密碼換過沒有，換密碼要另外列一張表逐項打勾。

程式用的比對規則很簡單，只會找出「關鍵字後面直接接一段字串」的寫法。像 `config/mail.php` 裡的 `'password' => env('MAIL_PASSWORD')` 不會被列出來，因為值來自 `env()`。反過來說，如果密碼被拆成兩段字串、或藏在 base64 裡，這支程式也找不到，它只是第一輪的篩選。

## 5. 部署步驟：別人照著做，就能把網站跑起來

這一項沒辦法用程式檢查。最直接的方法是找第三個人（不是外包本人）拿著部署文件，在一台乾淨的機器上從頭做一次。文件至少要寫到：

- PHP、資料庫、Node.js 的版本，以及需要的 PHP 擴充套件
- 安裝套件的指令；交接包裡要有 `composer.lock`，裝出來的版本才會和正式機相同
- `.env` 每一個設定的用途（就是第 2 項那份清單）
- 排程與背景工作：示範情境的 `DailyReport` 是靠排程每天執行的，文件沒寫的話，搬主機後報表就不會再寄出
- 上線的步驟：檔案怎麼放上去、要不要跑 migration、要清哪些快取

照著做卡住的地方，就是文件缺的地方，趁對方還聯絡得到時請他補上。

## 修完之後再跑一次

外包把主機上改過的程式放回 repo、密碼搬到 `.env`、`.env.example` 補齊、寄信帳號與備份空間改成公司的之後，對新的兩份資料夾再執行一次：

```text
$ dotnet run --project HandoverCheck -- handover prod
== 1. 原始碼對照 ==
相同 10 個檔案
  只在交接包　app/Http/Controllers/CouponController.php

== 2. 外部服務與帳號（正式機 .env）==
[APP]
  APP_URL               https://shop.example.com.tw
[DB]
  DB_HOST               db.internal.example
  DB_DATABASE           giftshop
  DB_USERNAME           shop_app
  DB_PASSWORD           Xk****** (10 碼)
[MAIL]
  MAIL_HOST             smtp.mail-service.example
  MAIL_USERNAME         noreply@shop.example.com.tw
  MAIL_PASSWORD         ne****** (12 碼)
[PAYMENT]
  PAYMENT_MERCHANT_ID   M10086demo
  PAYMENT_HASH_KEY      hk****** (12 碼)
  PAYMENT_HASH_IV       iv****** (12 碼)
[LINE]
  LINE_CHANNEL_ID       2001234567
  LINE_CHANNEL_SECRET   a1****** (15 碼)
[BACKUP]
  BACKUP_FTP_HOST       backup.shop.example.com.tw
  BACKUP_FTP_USER       giftshop
  BACKUP_FTP_PASSWORD   ne****** (11 碼)
[SMS]
  SMS_API_KEY           sk****** (22 碼)

== 3. 寫死在程式碼裡的密碼或金鑰（正式機複本）==
  沒有找到

需要處理：0 項
結束代碼：0
```

剩下的 `CouponController.php` 是還沒上線的功能，不算問題。這次的結束代碼是 0。

最後把整份清單整理成一張表，交接時一項一項對：

```figure caption="交接清單：每一項都要自己做過一次確認" width="720"
<div style="font-family:var(--sans);background:#FFFFFF;color:#1B2B3A;border:1px solid #C9D9D6;border-radius:10px;padding:22px 26px;text-align:left;font-size:15px;line-height:1.7">
<div style="font-size:18px;font-weight:700;margin-bottom:4px">外包離開前的交接清單</div>
<div style="color:#5A6B75;font-size:13px;margin-bottom:14px">每一項都要「自己做過一次」才算拿到，不是對方說有就算</div>
<table style="border-collapse:collapse;width:100%">
<thead><tr style="background:#DCEAE7"><th style="text-align:left;padding:7px 10px;width:26%">要拿到的東西</th><th style="text-align:left;padding:7px 10px">怎麼確認真的拿到了</th></tr></thead>
<tbody>
<tr><td style="padding:9px 10px;border-bottom:1px solid #E3ECEA;font-weight:600">1. 原始碼</td><td style="padding:9px 10px;border-bottom:1px solid #E3ECEA">和正式機上的檔案逐一比對雜湊值，沒有「內容不同」與「只在正式機」；repo 在公司的帳號底下</td></tr>
<tr><td style="padding:9px 10px;border-bottom:1px solid #E3ECEA;font-weight:600">2. 帳號</td><td style="padding:9px 10px;border-bottom:1px solid #E3ECEA">.env 裡每一個外部服務，你都能用公司的 email 登入後台；網域、主機、寄信、金流、LINE 都算</td></tr>
<tr><td style="padding:9px 10px;border-bottom:1px solid #E3ECEA;font-weight:600">3. 備份</td><td style="padding:9px 10px;border-bottom:1px solid #E3ECEA">備份存在你管得到的地方，而且你自己從備份還原過一次，資料筆數對得上</td></tr>
<tr><td style="padding:9px 10px;border-bottom:1px solid #E3ECEA;font-weight:600">4. 密碼與金鑰</td><td style="padding:9px 10px;border-bottom:1px solid #E3ECEA">程式碼裡沒有寫死的密碼；交接完成後，對方知道的密碼全部換掉</td></tr>
<tr><td style="padding:9px 10px;font-weight:600">5. 部署步驟</td><td style="padding:9px 10px">第三個人照著文件，在一台乾淨的機器上把網站跑起來，包含排程與背景工作</td></tr>
</tbody></table>
</div>
```

> 本文的 C# 盤點程式（.NET SDK 8.0.134，Ubuntu 24.04）與 `diff` 指令都實際執行過，文中的輸出與實際輸出相同；兩次執行的示範資料夾是另外寫程式產生的，不是真實系統，裡面的密碼與金鑰都是假的。從正式機打包下載目錄、登入各服務後台確認帳號、還原備份、在乾淨機器上照文件部署的部分沒有實際執行。

## 學到什麼

- 交接的重點不是「拿到原始碼」，而是「拿到正式機上正在跑的那一份」。直接在主機上修過的系統，zip 和正式機很可能不一樣。
- 每一個外部服務都是一個帳號，網域、寄信、備份最常掛在外包個人名下，而且平常不會出問題，直到對方離開。
- `.env` 是最好的盤點起點：它列出了系統實際連到哪些地方，比交接文件更接近真相。
- 每一項都要自己做過一次才算拿到：自己登入過、自己還原過、讓別人照著部署過。

如果外包已經離開，手上只剩一包不確定完不完整的原始碼，問達工作室可以幫你把正式機和原始碼對一遍，找出還缺什麼。
