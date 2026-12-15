---
title: 前一位工程師說「系統都正常」，健檢一跑：備份 12 天是空的、同步 43 天沒成功：接手前先做一份老闆看得懂的系統健檢
date: 2026-12-15
category: 系統分析
summary: 接手一套別人維護的系統，第一件事是弄清楚它現在的狀況。這篇用一個示範情境，說明健檢要看哪些面向、怎麼用一支只讀的程式收集事實並附上出處、為什麼腳本說「正常」也要再看一眼，最後把事實翻成老闆看得懂的一頁摘要。文中 C# 程式實際執行過。
---

年底，維護預約系統的外包工程師說明年不續約了。交接那天，他留下原始碼壓縮檔、主機帳號，和一句話：「系統都正常，沒什麼問題。」

新的維護人員下個月才進來。老闆在那之前想先知道三件事：

1. 這套系統還能不能繼續用？
2. 有什麼事要馬上處理？
3. 有沒有什麼是我們根本還不知道的？

「都正常」回答不了這三個問題。它沒有說檢查了什麼、怎麼檢查、哪天檢查的。這篇示範的做法，是在接手前做一次**系統健檢**：用一支只讀的程式把主機上查得到的事實列出來，每一項附上出處，再由人逐項確認，最後翻成老闆五分鐘看得懂的一頁摘要。

以下的系統名稱、帳號、時間、檔案與數字都是虛構的示範情境。文中的 C# 程式在 Ubuntu 24.04、.NET SDK 8.0.134 實際執行過，輸出與文中相同。

## 健檢要回答的是老闆的問題，不是工程師的

很多健檢報告一打開就是幾十頁：框架版本太舊、命名不一致、某個函式太長、沒有單元測試。這些可能都是真的，但老闆看完還是不知道「那我現在該怎麼辦」。

接手前的健檢，範圍要先收斂到會讓系統**停擺、資料不見、資料外洩、或沒人能接手**的事情。實際上就是這幾個面向：

- **資料**：有沒有備份、備份能不能用
- **每日作業**：排程有沒有在跑、有沒有一直失敗
- **對外服務**：網站憑證、網域什麼時候到期
- **權限與設定**：誰有管理權限、密碼放在哪裡、正式機有沒有開著不該開的東西
- **程式與交接**：正式機上跑的，是不是你手上那份原始碼

程式寫得好不好看，等系統穩下來、要加功能的時候再評估。如果真的走到「要不要整套重寫」，那是另一個問題，可以參考〈[修補還是重寫](https://hn83320589.github.io/wenda-studio/blog/patch-or-rewrite/)〉那篇的判斷方式。

整個流程如下：

```mermaid caption="健檢流程：程式只負責收集事實與出處，判斷影響和排順序由人來做；處理完再跑一次同一支程式確認"
flowchart TB
    A["取得唯讀資料<br/>排程、log、備份清單、設定、<br/>憑證、帳號、程式碼"] --> B["用程式收集事實<br/>每一項附出處"]
    B --> C["人工逐項確認<br/>打開原始檔、問相關的人"]
    C --> D["翻成「會發生什麼事」<br/>評估影響與可能性"]
    D --> E["一頁摘要給老闆<br/>事實清單當附錄"]
    D -- 已經在發生的 --> U["當天就通知<br/>不等報告寫完"]
    E --> F["處理完<br/>重跑同一支程式確認"]
    F --> B
    style U fill:#F6D5CF,stroke:#B03A2E
    style B fill:#DCEAE7,stroke:#2F7F78
```

## 第一步：只拿唯讀的東西，不在正式機上做任何修改

健檢期間有一個原則：**不改正式機上的任何東西。** 還沒看清楚全貌就動手，出了事分不清是原本的問題還是你造成的。

要拿的東西大致是：

- 排程設定（Linux 的 `crontab -l`，Windows 的工作排程器匯出）
- 排程寫出的 log
- 備份目錄的檔案清單（檔名、大小、時間）
- 網站設定檔（`.env`、`appsettings.json` 之類）
- 網站憑證
- 後台管理者帳號清單與最後登入時間
- 正式機上目前的程式檔
- 外包交付的原始碼

怎麼匯出要看主機與系統，這份清單的匯出指令本文沒有在真實主機上執行。示範情境改用一支腳本，建立一套虛構的「正式機匯出」與「交付的原始碼」目錄，下面的程式就是讀這兩個目錄。

設定檔裡有密碼，複製出來之後要和正式機一樣小心保管，健檢結束就刪除；下面的程式也刻意不把密碼印出來。

## 第二步：用程式收集事實，每一項都附出處

這些東西用眼睛一個一個看也可以，但寫成程式有兩個好處：**每一項結論都有出處**，別人可以照著出處去核對；**處理完可以再跑一次**，確認問題真的消失，而不是「應該好了」。

程式只做六件事，全部是讀檔案：

```csharp
// 系統健檢：只讀檔案、不改任何東西，把查到的「事實」和出處列出來
// 用法：dotnet run -- <正式機匯出目錄> <交付的原始碼目錄> <檢查日期>
using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;
using System.Text.RegularExpressions;

string server = args[0], source = args[1];
var today = DateTime.Parse(args[2]);
var facts = new List<(string Level, string Area, string Fact, string Evidence)>();
void Add(string level, string area, string fact, string evidence) => facts.Add((level, area, fact, evidence));
string Local(string p) => Path.Combine(server, p.Replace("/opt/booking/", ""));  // 正式機路徑 → 匯出目錄

// 1. 排程：每支腳本在不在、有沒有寫 log、最後一次成功是哪天
foreach (var line in File.ReadLines(Path.Combine(server, "crontab.txt")))
{
    if (line.StartsWith('#') || line.Trim() == "") continue;
    var f = line.Split(' ', 6, StringSplitOptions.RemoveEmptyEntries);
    var cmd = f[5];
    var script = cmd.Split(' ')[0];
    var name = Path.GetFileNameWithoutExtension(script);
    if (!File.Exists(Local(script)))
    {
        Add("風險", "排程", $"{name}：排程照常觸發，但腳本不存在", $"crontab.txt：{script}");
        continue;
    }
    var m = Regex.Match(cmd, @">>\s*(\S+)");
    if (!m.Success)
    {
        Add("注意", "排程", $"{name}：沒有寫 log，無法從主機上確認有沒有成功", "crontab.txt");
        continue;
    }
    var log = File.ReadAllLines(Local(m.Groups[1].Value));
    var okIndex = Array.FindLastIndex(log, l => l.Contains(" OK "));
    var allowDays = f[4] == "*" ? 1 : 7;                      // 每天跑的允許 1 天，每週跑的 7 天
    if (okIndex < 0)
    {
        Add("風險", "排程", $"{name}：log 裡找不到任何一次成功", m.Groups[1].Value);
        continue;
    }
    var lastOk = DateTime.Parse(log[okIndex][..10]);
    var gap = (today - lastOk).Days;
    var failsAfter = log.Skip(okIndex + 1).Count(l => l.Contains("ERROR"));
    if (gap > allowDays)
        Add("風險", "排程", $"{name}：最後一次成功是 {lastOk:yyyy-MM-dd}（{gap} 天前），之後 {failsAfter} 次都是 ERROR",
            $"logs/{name}.log 最後一行：{log[^1]}");
    else
        Add("正常", "排程", $"{name}：最後一次成功是 {lastOk:yyyy-MM-dd}", $"logs/{name}.log");
}

// 2. 備份：最新一份是哪天、大小有沒有突然掉下來
var backups = new DirectoryInfo(Path.Combine(server, "backups")).GetFiles("db-*.sql.gz").OrderBy(x => x.Name).ToList();
var normal = backups.Max(x => x.Length);
var tiny = backups.Where(x => x.Length < normal / 10).ToList();
var newest = backups[^1];
Add((today - newest.LastWriteTime.Date).Days <= 1 ? "正常" : "風險", "備份",
    $"最新一份備份是 {newest.Name[3..13]}", "backups/");
if (tiny.Count > 0)
    Add("風險", "備份", $"從 {tiny[0].Name[3..13]} 起 {tiny.Count} 份備份都只有約 {tiny[^1].Length / 1024.0:F1} KB，之前約 {normal / 1024.0 / 1024:F0} MB",
        string.Join("、", tiny.Take(2).Select(x => $"{x.Name} {x.Length:N0} bytes")) + "…");

// 3. 憑證：還有幾天到期
var cert = X509Certificate2.CreateFromPem(File.ReadAllText(Path.Combine(server, "ssl/site.pem")));
var certDays = (cert.NotAfter.Date - today).Days;
Add(certDays <= 30 ? "注意" : "正常", "憑證", $"網站憑證 {certDays} 天後到期（{cert.NotAfter:yyyy-MM-dd}）", "ssl/site.pem");

// 4. 設定：除錯模式、資料庫帳號、原始碼裡有沒有正式機密碼（密碼本身不印出來）
Dictionary<string, string> Env(string dir) => File.ReadLines(Path.Combine(dir, ".env"))
    .Where(l => l.Contains('=')).ToDictionary(l => l[..l.IndexOf('=')], l => l[(l.IndexOf('=') + 1)..]);
var env = Env(server);
if (env["APP_ENV"] == "production" && env["APP_DEBUG"] == "true")
    Add("風險", "設定", "正式機開著除錯模式（APP_DEBUG=true）", ".env");
if (env["DB_USERNAME"] == "root")
    Add("注意", "設定", "網站用資料庫的 root 帳號連線", ".env：DB_USERNAME");
if (File.Exists(Path.Combine(source, ".env")) && Env(source).GetValueOrDefault("DB_PASSWORD") == env["DB_PASSWORD"])
    Add("風險", "設定", "交付的原始碼裡有正式機的資料庫密碼", "原始碼 .env 的 DB_PASSWORD 與正式機相同");

// 5. 原始碼：正式機上的程式和交付的原始碼是不是同一份
Dictionary<string, string> Hashes(string root) => new[] { "app", "public" }
    .SelectMany(d => Directory.EnumerateFiles(Path.Combine(root, d), "*", SearchOption.AllDirectories))
    .ToDictionary(p => Path.GetRelativePath(root, p),
                  p => Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(p))));
var onServer = Hashes(server);
var inSource = Hashes(source);
var changed = onServer.Keys.Where(k => inSource.ContainsKey(k) && inSource[k] != onServer[k]).Order().ToList();
var serverOnly = onServer.Keys.Except(inSource.Keys).Order().ToList();
if (changed.Count + serverOnly.Count == 0)
    Add("正常", "原始碼", $"正式機 {onServer.Count} 個檔案與原始碼一致", "app/、public/");
else
    Add("注意", "原始碼", $"正式機有 {changed.Count} 個檔案和原始碼不同、{serverOnly.Count} 個檔案原始碼裡沒有",
        string.Join("、", changed.Concat(serverOnly)));

// 6. 帳號：管理者帳號多久沒登入
var admins = File.ReadLines(Path.Combine(server, "admin_users.csv")).Skip(1).Select(l => l.Split(','))
    .Where(c => c[1] == "管理者").ToList();
var idle = admins.Where(c => (today - DateTime.Parse(c[2])).Days > 180).ToList();
Add(idle.Count > 0 ? "注意" : "正常", "帳號",
    $"管理者帳號 {admins.Count} 個，其中 {idle.Count} 個超過 180 天沒登入",
    string.Join("、", idle.Select(c => $"{c[0]}（最後登入 {c[2]}）")));

// 輸出：風險 → 注意 → 正常
string[] order = { "風險", "注意", "正常" };
Console.WriteLine($"系統健檢：事實清單（檢查日 {today:yyyy-MM-dd}）");
Console.WriteLine(string.Join("｜", order.Select(o => $"{o} {facts.Count(x => x.Level == o)}")));
foreach (var x in facts.OrderBy(x => Array.IndexOf(order, x.Level)))
{
    Console.WriteLine($"[{x.Level}] {x.Area}｜{x.Fact}");
    Console.WriteLine($"       出處：{x.Evidence}");
}
```

幾個寫法上的選擇：

- **檢查日期從外面給。** 「幾天前」「幾天後到期」都跟今天有關，日期寫死在參數裡，同一份資料什麼時候跑結果都一樣，報告上的數字也對得起來。
- **比對檔案用雜湊值，不看修改時間。** 檔案被複製、解壓縮時修改時間常常會變，內容有沒有變要看雜湊。
- **程式裡的「風險、注意、正常」只是初步分類。** 真正的輕重，要等下一步由人確認之後才定。

在示範資料上執行的結果：

```text
$ dotnet run -- ../demo/server ../demo/source 2026-12-15
系統健檢：事實清單（檢查日 2026-12-15）
風險 5｜注意 5｜正常 2
[風險] 排程｜nightly-sync：最後一次成功是 2026-11-02（43 天前），之後 43 次都是 ERROR
       出處：logs/nightly-sync.log 最後一行：2026-12-15 02:00:04 ERROR partner api 401 Unauthorized
[風險] 排程｜cleanup：排程照常觸發，但腳本不存在
       出處：crontab.txt：/opt/booking/scripts/cleanup.sh
[風險] 備份｜從 2026-12-04 起 12 份備份都只有約 2.1 KB，之前約 47 MB
       出處：db-2026-12-04.sql.gz 2,112 bytes、db-2026-12-05.sql.gz 2,115 bytes…
[風險] 設定｜正式機開著除錯模式（APP_DEBUG=true）
       出處：.env
[風險] 設定｜交付的原始碼裡有正式機的資料庫密碼
       出處：原始碼 .env 的 DB_PASSWORD 與正式機相同
[注意] 排程｜backup：沒有寫 log，無法從主機上確認有沒有成功
       出處：crontab.txt
[注意] 憑證｜網站憑證 20 天後到期（2027-01-04）
       出處：ssl/site.pem
[注意] 設定｜網站用資料庫的 root 帳號連線
       出處：.env：DB_USERNAME
[注意] 原始碼｜正式機有 2 個檔案和原始碼不同、1 個檔案原始碼裡沒有
       出處：app/Http/BookingController.php、app/Services/SmsService.php、public/fix_slot.php
[注意] 帳號｜管理者帳號 4 個，其中 2 個超過 180 天沒登入
       出處：chen.dev（最後登入 2025-03-02）、vendor（最後登入 2024-08-19）
[正常] 排程｜report-mail：最後一次成功是 2026-12-15
       出處：logs/report-mail.log
[正常] 備份｜最新一份備份是 2026-12-15
       出處：backups/
```

十二項事實，五項風險。「系統都正常」這句話，在交接當天其實就不成立了。

## 第三步：逐項確認，腳本說「正常」的也要再看一眼

注意最後一行：**「最新一份備份是 2026-12-15」，被分類成正常。** 單看這一項沒錯，今天確實有產生備份檔。但往上看三項，同一個目錄裡從 12 月 4 日起，每一份都只有 2 KB 左右，之前是 47 MB。

這就是「有備份」和「備份能用」的差別。如果只檢查「今天有沒有檔案」，這套系統的備份每天都會顯示正常，直到要還原那天才發現什麼都沒有。程式分成兩項檢查，就是為了不讓其中一項的「正常」蓋掉另一項。就算大小正常，也要實際還原一次才算數，做法可以參考〈[備份每天都顯示成功，要還原時才發現只有一張表](https://hn83320589.github.io/wenda-studio/blog/backup-restore-drill/)〉。

其他項目也要逐一回到原始檔或找人確認，程式給的只是線索：

- **nightly-sync 43 天都是 `401 Unauthorized`。** 401 代表對方的 API 不接受我們的帳號或金鑰，常見原因是對方換了金鑰或帳號過期。程式回答不了的問題是：**這 43 天少同步了哪些資料？** 要問老闆這支同步是做什麼用的，再決定要不要補資料。
- **cleanup 的腳本不存在。** 可能是有人刪了腳本、忘了改排程，也可能是搬主機時漏了。要問：這支原本在清什麼？不清的話會不會有東西一直長大（例如暫存檔把磁碟塞滿）？
- **正式機上的 `public/fix_slot.php`。** 原始碼裡沒有，名字看起來是手動修資料用的。Laravel 的 `public/` 目錄通常就是網站根目錄，放在這裡的檔案，知道網址的人可能就能直接執行。這一項確認之後，等級可能要從「注意」升成「風險」。
- **兩個和原始碼不同的檔案。** 有人直接在正式機上改過程式。下一個人如果拿交付的原始碼重新部署，這些修改就會消失，而且沒人知道消失的是什麼。要先把正式機的版本拿回來，比對差異，補進原始碼。
- **除錯模式開著。** Laravel 官方文件的說法是，正式環境的 `APP_DEBUG` 應該一律設為 `false`，否則可能把敏感的設定值暴露給使用者。
- **原始碼裡有正式機的密碼。** 這份壓縮檔經過幾個人的手、放過哪些地方，現在已經沒辦法確認。比較實際的做法是直接換密碼，順便把網站改用權限較小的資料庫帳號，不再用 root。

這一步也會產生一張「**還不知道**」的清單：備份能不能還原（沒有演練紀錄）、同步失敗期間少了哪些資料、`fix_slot.php` 是誰放的、做什麼用。查不到的事要明確寫成「不知道」，不能因為沒查到問題就寫成「沒問題」。

另外有兩項不能等報告寫完：**備份是空的、同步一直失敗，都是「已經在發生」的事。** 確認的當天就該通知老闆，健檢報告晚幾天再交沒關係。

## 第四步：把事實翻成「會發生什麼事」

老闆不需要知道什麼是 401、什麼是 `APP_DEBUG`。他需要知道的是：**如果不處理，會發生什麼事？多可能發生？要多快處理？**

所以每一項事實都要翻成一句白話的影響：

| 查到的事實 | 翻成老闆的話 | 時程 |
| --- | --- | --- |
| 12 月 4 日起的備份只有 2 KB | 這 12 天如果主機壞掉或資料被誤刪，資料救不回來 | 今天 |
| nightly-sync 43 天失敗 | 和合作方的資料已經 43 天沒同步，少了哪些還不知道 | 本週 |
| 原始碼裡有正式機密碼、用 root 連線 | 拿過這份原始碼的人，都能直接進資料庫 | 本週 |
| 除錯模式開著 | 網站出錯時，可能把系統設定顯示給訪客看 | 本週 |
| 正式機有原始碼沒有的檔案 | 有人直接改過正式機；重新部署會蓋掉，其中一個可能誰都能執行 | 本週確認 |
| 憑證 20 天後到期 | 沒續期的話，網站會被瀏覽器擋下來，客人無法預約 | 兩週內確認續期方式 |
| 2 個管理者帳號超過 180 天沒登入 | 已經不在的人可能還能登入後台 | 兩週內 |
| cleanup 腳本不存在 | 原本定期清理的東西已經沒人清，影響還不確定 | 一個月內確認 |

處理時程是依「影響有多大」和「多可能發生」排的。畫成一張圖，老闆一眼就能看出先後：

```figure caption="依影響與可能性排序（示範情境的判斷）：右上角是已經在發生、影響又大的，要先處理；排序是人的判斷，不是程式算出來的" width="720"
<div style="font-family:var(--sans);color:#1B2B3A;font-size:14px;line-height:1.5">
<div style="display:grid;grid-template-columns:76px 1fr 1fr 1fr;gap:6px">
<div style="display:flex;align-items:center;justify-content:center;font-weight:700;color:#5A6B75;text-align:center">已經在<br>發生</div>
<div style="background:#F6E7CC;border-radius:6px;padding:10px;min-height:84px"><div style="background:#fff;border:1.5px solid #C9861F;border-radius:5px;padding:5px 8px">cleanup 沒在跑<br><span style="color:#5A6B75;font-size:12.5px">影響待確認，暫放這格</span></div></div>
<div style="background:#F6D5CF;border-radius:6px;padding:10px;min-height:84px"></div>
<div style="background:#F0B9B0;border-radius:6px;padding:10px;min-height:84px;display:flex;flex-direction:column;gap:6px"><div style="background:#fff;border:1.5px solid #B03A2E;border-radius:5px;padding:5px 8px;font-weight:700">備份是空的</div><div style="background:#fff;border:1.5px solid #B03A2E;border-radius:5px;padding:5px 8px;font-weight:700">同步 43 天失敗</div></div>
<div style="display:flex;align-items:center;justify-content:center;font-weight:700;color:#5A6B75">可能</div>
<div style="background:#EEF3F2;border-radius:6px;padding:10px;min-height:84px"></div>
<div style="background:#F6E7CC;border-radius:6px;padding:10px;min-height:84px"><div style="background:#fff;border:1.5px solid #C9861F;border-radius:5px;padding:5px 8px">舊管理者帳號</div></div>
<div style="background:#F6D5CF;border-radius:6px;padding:10px;min-height:84px;display:flex;flex-direction:column;gap:6px"><div style="background:#fff;border:1.5px solid #B03A2E;border-radius:5px;padding:5px 8px">原始碼裡有密碼</div><div style="background:#fff;border:1.5px solid #B03A2E;border-radius:5px;padding:5px 8px">憑證快到期</div></div>
<div style="display:flex;align-items:center;justify-content:center;font-weight:700;color:#5A6B75">不太<br>可能</div>
<div style="background:#EEF3F2;border-radius:6px;padding:10px;min-height:84px"></div>
<div style="background:#EEF3F2;border-radius:6px;padding:10px;min-height:84px"></div>
<div style="background:#F6E7CC;border-radius:6px;padding:10px;min-height:84px;display:flex;flex-direction:column;gap:6px"><div style="background:#fff;border:1.5px solid #C9861F;border-radius:5px;padding:5px 8px">除錯模式開著</div><div style="background:#fff;border:1.5px solid #C9861F;border-radius:5px;padding:5px 8px">正式機多出的檔案</div></div>
<div></div>
<div style="text-align:center;font-weight:700;color:#5A6B75;padding-top:4px">影響小</div>
<div style="text-align:center;font-weight:700;color:#5A6B75;padding-top:4px">影響中</div>
<div style="text-align:center;font-weight:700;color:#5A6B75;padding-top:4px">影響大</div>
</div>
</div>
```

「除錯模式開著」放在「不太可能」，是因為它要網站剛好出錯、又剛好被有心人看到才會造成損害；但它改一行設定就能處理，所以時程還是排在本週。**排序不等於處理順序**，便宜又快的事可以先做掉。

這張圖裡的每一個位置都是判斷，不是計算。同樣的事實，換一家公司、換一套系統，位置可能完全不同。例如憑證：如果主機已經設定好自動續期，而且最近一次續期有成功，它就會往下移。這也是為什麼程式只負責收集事實，判斷要留給人，而且要把理由寫出來。

## 第五步：寫成一頁摘要，細節放附錄

最後交給老闆的，是一頁就看得完的摘要。程式的事實清單和上面的對照表放在附錄，給之後接手的工程師用：

```figure caption="一頁摘要示意（示範情境）：先給一句結論，再列各面向燈號、前三件事和還不知道的事；技術細節都在附錄" width="720"
<div style="font-family:var(--sans);color:#1B2B3A;background:#fff;border:1px solid #C9D6DB;border-radius:8px;padding:22px 26px;font-size:14.5px;line-height:1.7">
<div style="display:flex;justify-content:space-between;align-items:baseline;border-bottom:2px solid #1B2B3A;padding-bottom:6px;margin-bottom:12px"><div style="font-size:19px;font-weight:700">預約系統健檢摘要</div><div style="color:#5A6B75;font-size:13px">檢查日 2026-12-15</div></div>
<div style="background:#EEF3F2;border-left:4px solid #2F7F78;padding:8px 12px;margin-bottom:14px"><b>結論：</b>目前查到的問題都能在現有系統上處理，沒有看到非重寫不可的理由。但<b>備份從 12/4 起是空的</b>、<b>每晚的資料同步從 11/3 起沒有成功過</b>，這兩件事今天已經通知，要先處理。</div>
<div style="font-weight:700;margin-bottom:6px">各面向狀況</div>
<div style="display:grid;grid-template-columns:1fr 1fr;gap:6px 18px;margin-bottom:14px">
<div><span style="display:inline-block;width:12px;height:12px;border-radius:50%;background:#B03A2E;margin-right:8px"></span>資料備份：12 天份不能用</div>
<div><span style="display:inline-block;width:12px;height:12px;border-radius:50%;background:#B03A2E;margin-right:8px"></span>每日作業：同步失敗 43 天</div>
<div><span style="display:inline-block;width:12px;height:12px;border-radius:50%;background:#C9861F;margin-right:8px"></span>權限與密碼：需要更換</div>
<div><span style="display:inline-block;width:12px;height:12px;border-radius:50%;background:#C9861F;margin-right:8px"></span>網站憑證：20 天後到期</div>
<div><span style="display:inline-block;width:12px;height:12px;border-radius:50%;background:#C9861F;margin-right:8px"></span>程式與交接：正式機被直接改過</div>
<div><span style="display:inline-block;width:12px;height:12px;border-radius:50%;background:#2F7F78;margin-right:8px"></span>每日報表信：正常</div>
</div>
<div style="font-weight:700;margin-bottom:4px">要先做的三件事</div>
<div style="margin-bottom:14px">1. 修好備份並實際還原一次（今天）<br>2. 確認同步失敗的原因，盤點 43 天少了哪些資料（本週）<br>3. 更換資料庫密碼、關閉除錯模式、停用舊管理者帳號（本週）</div>
<div style="font-weight:700;margin-bottom:4px">還不知道的事</div>
<div style="color:#5A6B75">・備份能不能還原：沒有任何還原紀錄<br>・同步失敗期間少了哪些資料<br>・正式機上 fix_slot.php 是誰放的、做什麼用</div>
</div>
```

這一頁有幾個刻意的寫法：

- **結論放第一句，而且回答老闆的問題。** 「能不能繼續用」的答案是能；「要馬上處理什麼」的答案是那兩件。
- **燈號用白話，不用技術名詞。** 「同步失敗 43 天」比「nightly-sync 回傳 401」有用。
- **前三件事寫上時程。** 摘要不是問題清單，是行動清單。
- **「還不知道的事」獨立一區。** 這一區最容易被省略，卻是老闆最需要知道的。報告沒寫，老闆會以為那些都沒問題。

## 健檢做完之後

處理一項，就重跑一次同一支程式。風險從 5 項降到 0 項，比「我改好了」更有說服力，也留下一份前後對照。

這支程式也可以留下來，放進每天或每週的排程，讓健檢變成例行檢查：備份大小掉下來、排程連續失敗、憑證剩 30 天，在變成事故之前就有人知道。憑證的部分，可以參考〈[憑證到期讓網站掛掉](https://hn83320589.github.io/wenda-studio/blog/tls-cert-expiry-check/)〉那篇，直接檢查網站實際送出的憑證，比讀主機上的檔案更準。

示範的程式只看了六個面向，實際的系統還會有別的：網域到期日、磁碟空間、資料庫有沒有開放到外網、第三方服務的合約和帳單是誰在付。原則一樣：**能用程式查的寫成程式並附上出處，不能查的列進「還不知道」，判斷和排序由人來做。**

## 結論

接手一套系統，最危險的不是問題多，而是不知道有哪些問題。這次的示範裡，「系統都正常」的背後是空的備份、失敗了 43 天的同步，和一份帶著正式機密碼的原始碼。

- **範圍先收斂。** 先看會讓系統停擺、資料不見、資料外洩、沒人能接手的事，程式寫得好不好之後再說。
- **只讀不改。** 健檢期間不動正式機，出了事才分得清楚。
- **事實要有出處。** 用程式收集，每一項都能被別人核對，處理完可以重跑。
- **「正常」也要看一眼。** 單一檢查的正常，可能蓋掉旁邊的異常。
- **已經在發生的事當天就說。** 報告可以晚，通知不能晚。
- **翻成老闆的話，寫成一頁。** 結論、燈號、前三件事、還不知道的事，細節放附錄。

如果你手上也有一套「應該沒問題吧」的系統，不管是準備接手、要換維護廠商，還是只是想知道現在的狀況，問達工作室可以先幫你做一次健檢，把查到的事和還不知道的事寫成你看得懂的報告。

> 本文的 C# 健檢程式在 Ubuntu 24.04、.NET SDK 8.0.134 實際執行過，文中的執行結果與實際輸出相同。示範用的「正式機匯出」與「交付的原始碼」是用腳本建立的虛構檔案（備份檔只有檔案大小，沒有實際內容；憑證是自簽的示範憑證，在 2026-12-15 建立、20 天後到期）；從真實主機匯出這些資料的指令依環境而異，本文沒有實際執行。風險排序圖與一頁摘要是示意圖，裡面的判斷屬於示範情境。`APP_DEBUG` 的說明依據 Laravel 官方部署文件。
