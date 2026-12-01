---
title: 錯誤訊息看不懂沒關係：截對這幾個地方、補一段話，工程師就能直接找到那一筆
date: 2026-12-01
category: 接手舊系統
summary: 回報系統問題時，你不需要看懂錯誤訊息，只要給出能讓工程師在 log 裡找到「那一筆」的線索：時間、帳號、做了什麼，還有畫面上那串看不懂的代碼。這篇用一個示範情境和一支實際執行過的小程式，說明每多一項資訊，工程師要翻的範圍會縮小多少，以及系統負責人怎麼讓錯誤畫面自己帶出線索。
---

> 以下的系統名稱、帳號、訂單編號、時間都是虛構的，是為了說明而設計的示範情境。

星期三下午，業務助理在群組裡傳了一張用手機拍的螢幕照片。螢幕反光，只看得出一個紅色框框和「發生錯誤」四個字，底下附一句：「出貨報表又壞了，很急。」

負責系統的工程師開始追問：大概幾點？用哪個帳號？按了什麼？她已經把視窗關掉、重開了好幾次，記不太清楚，只記得「下午」。工程師只好打開出貨報表的程式從頭讀，想找出哪裡可能出錯。

其實原因寫得清清楚楚，就躺在系統的 log 裡。問題是那一天的 log 有好幾千行，工程師不知道該看哪一行。

**錯誤訊息看不懂沒關係，你不需要看懂。** 工程師要的不是你幫忙解讀錯誤，而是能讓他在 log 裡找到「那一筆」的線索。這篇說明三件事：工程師拿到回報後實際在做什麼、回報時要截哪幾個地方，以及系統負責人可以怎麼讓錯誤畫面自己帶出線索。

## 工程師拿到回報，第一件事是翻 log

大部分的系統都會寫 log（系統紀錄檔）：幾點幾分、誰、做了什麼、成功或失敗、失敗的原因，一個動作一行。使用者畫面上通常只會看到「發生錯誤，請洽系統管理員」，真正的原因只寫在 log 裡。

所以你回報的每一項資訊，對工程師來說都是一個篩選條件。為了讓這件事看得見，我做了一份示範 log：一天 4,240 行，其中 40 筆錯誤，來自 8 個帳號、各種不同的功能。再寫一支小程式，模擬回報內容每多一項，工程師能把範圍縮到多小。

以下程式在 .NET 8 實際執行過（示範 log 由另一支 Python 小程式用固定亂數產生，內容全為虛構）：

```csharp
using System.Globalization;
using System.Text.RegularExpressions;

// 讀進一天的 log，只留 ERROR，拆出時間、帳號、追蹤碼、路徑、訊息
var logFile = args.Length > 0 ? args[0] : "app-2026-11-26.log";
var lineRe = new Regex(@"^(\S+ \S+) ERROR user=(\S+) trace=(\S+) (\S+ \S+) \d+ (.*)$");

var allLines = File.ReadLines(logFile).ToList();
var errors = allLines
    .Select(l => lineRe.Match(l))
    .Where(m => m.Success)
    .Select(m => new LogError(
        DateTime.ParseExact(m.Groups[1].Value, "yyyy-MM-dd HH:mm:ss.fff", CultureInfo.InvariantCulture),
        m.Groups[2].Value, m.Groups[3].Value, m.Groups[4].Value, m.Groups[5].Value))
    .ToList();

Console.WriteLine($"這一天的 log 共 {allLines.Count} 行，其中錯誤 {errors.Count} 筆");
Console.WriteLine();

// 回報內容每多一項資訊，就多一個篩選條件
var reported = new (string Label, Func<LogError, bool> Filter)[]
{
    ("只說「系統壞了」",              e => true),
    ("＋「下午」",                    e => e.Time.Hour is >= 12 and < 18),
    ("＋帳號 amy",                    e => e.User == "amy"),
    ("＋時間 14:32（前後 3 分鐘）",   e => Math.Abs((e.Time - e.Time.Date.AddHours(14).AddMinutes(32)).TotalMinutes) <= 3),
    ("＋畫面上的錯誤代碼 7f3a9c2e",   e => e.Trace == "7f3a9c2e"),
};

IEnumerable<LogError> current = errors;
foreach (var (label, filter) in reported)
{
    current = current.Where(filter).ToList();
    Console.WriteLine($"剩 {current.Count(),2} 筆  {label}");
}

Console.WriteLine();
foreach (var e in current)
    Console.WriteLine($"{e.Time:HH:mm:ss} {e.User} {e.Path}\n  {e.Message}");

record LogError(DateTime Time, string User, string Trace, string Path, string Message);
```

實際執行的輸出：

```text
$ dotnet run --project LogSearch -- app-2026-11-26.log
這一天的 log 共 4240 行，其中錯誤 40 筆

剩 40 筆  只說「系統壞了」
剩 21 筆  ＋「下午」
剩  4 筆  ＋帳號 amy
剩  2 筆  ＋時間 14:32（前後 3 分鐘）
剩  1 筆  ＋畫面上的錯誤代碼 7f3a9c2e

14:32:08 amy POST /reports/shipping/export
  匯出失敗：訂單 S-24117 第 3 項的數量「12箱」無法轉換為數字
```

```figure caption="實際執行結果：回報內容每多一項，工程師要看的錯誤就少一大截" width="720"
<div style="font-family:var(--sans);text-align:left">
<div style="font-size:13px;color:#5B6B75;margin-bottom:10px">示範 log：一天 4,240 行，錯誤 40 筆</div>
<div style="display:grid;grid-template-columns:230px 1fr 64px;gap:10px 14px;align-items:center;font-size:15px;color:#1B2B3A">
<div>只說「系統壞了」</div><div style="height:22px;background:#E8C9C3;border-radius:4px;width:100%"></div><div style="font-family:var(--mono);text-align:right">40 筆</div>
<div>＋「下午」</div><div style="height:22px;background:#E8C9C3;border-radius:4px;width:52.5%"></div><div style="font-family:var(--mono);text-align:right">21 筆</div>
<div>＋帳號 amy</div><div style="height:22px;background:#F1DDB8;border-radius:4px;width:10%"></div><div style="font-family:var(--mono);text-align:right">4 筆</div>
<div>＋時間 14:32 前後 3 分鐘</div><div style="height:22px;background:#F1DDB8;border-radius:4px;width:5%"></div><div style="font-family:var(--mono);text-align:right">2 筆</div>
<div style="font-weight:700;color:#2F7F78">＋畫面上的錯誤代碼</div><div style="height:22px;background:#2F7F78;border-radius:4px;width:2.5%"></div><div style="font-family:var(--mono);text-align:right;font-weight:700;color:#2F7F78">1 筆</div>
</div>
<div style="margin-top:16px;font-family:var(--mono);font-size:13px;line-height:1.7;background:#F4F7F7;border:1px solid #DCE3E6;border-radius:6px;padding:10px 14px;color:#1B2B3A">
14:32:08 amy POST /reports/shipping/export<br>
&nbsp;&nbsp;匯出失敗：訂單 S-24117 第 3 項的數量「12箱」無法轉換為數字
</div>
</div>
```

幾個值得注意的地方：

- **「下午」只砍掉一半。** 光說「下午」，工程師還是要看 21 筆，而且不同人、不同功能的錯誤混在一起。
- **帳號加時間，就從 40 筆縮到 2 筆。** 剩下的兩筆，是同一個人在一分多鐘內按了兩次匯出，錯誤內容完全一樣。到這裡已經足夠判斷了。
- **有錯誤代碼，直接剩 1 筆。** 畫面上那串看不懂的英數字，是整張截圖裡最有用的部分。

找到這一行之後，答案其實很單純：有一張訂單的數量被手動輸入成「12箱」，報表程式把它當數字處理時失敗。**這是一筆資料的問題，不是程式壞掉。** 先把那筆資料改回數字，報表就能匯出；接著才討論要不要在輸入時就擋下非數字。

如果沒有這些線索，工程師很可能會像開頭那樣，從出貨報表的程式開始讀，花上大半天，最後才發現程式沒有錯。

## 回報時要截到的四個地方

下面是一個示意的錯誤畫面，標出截圖時一定要包含的位置：

```figure caption="示意畫面：截圖要包含整個螢幕，這四個地方都要看得到" width="720"
<div style="font-family:var(--sans);text-align:left;position:relative">
<div style="border:1px solid #C9D3D6;border-radius:8px;overflow:hidden;background:#fff">
<div style="background:#EEF2F3;padding:8px 12px;display:flex;align-items:center;gap:8px;border-bottom:1px solid #DCE3E6">
<span style="width:10px;height:10px;border-radius:50%;background:#D0D7DA;display:inline-block"></span><span style="width:10px;height:10px;border-radius:50%;background:#D0D7DA;display:inline-block"></span><span style="width:10px;height:10px;border-radius:50%;background:#D0D7DA;display:inline-block"></span>
<div style="flex:1;margin-left:8px;background:#fff;border:2px solid #C9861F;border-radius:5px;padding:3px 10px;font-family:var(--mono);font-size:13px;color:#1B2B3A">https://erp.example.test/reports/shipping/export?month=2026-11</div>
<span style="background:#C9861F;color:#fff;border-radius:50%;width:22px;height:22px;display:inline-flex;align-items:center;justify-content:center;font-size:13px;font-weight:700">1</span>
</div>
<div style="display:flex">
<div style="width:150px;background:#F4F7F7;border-right:1px solid #DCE3E6;padding:14px 12px;font-size:13px;color:#5B6B75;line-height:2">訂單管理<br>客戶資料<br><b style="color:#1B2B3A">出貨報表</b><br>庫存</div>
<div style="flex:1;padding:18px 22px">
<div style="display:flex;justify-content:flex-end;align-items:center;gap:8px;font-size:13px;color:#5B6B75;margin-bottom:14px"><span style="border:2px solid #C9861F;border-radius:5px;padding:1px 8px">登入帳號：amy</span><span style="background:#C9861F;color:#fff;border-radius:50%;width:22px;height:22px;display:inline-flex;align-items:center;justify-content:center;font-size:13px;font-weight:700">2</span></div>
<div style="border:1px solid #E3B6AE;background:#FBEDE9;border-radius:6px;padding:14px 16px">
<div style="font-weight:700;color:#B03A2E;font-size:16px">發生錯誤，請洽系統管理員</div>
<div style="margin-top:8px;font-size:14px;color:#1B2B3A;display:flex;align-items:center;gap:8px">錯誤代碼：<span style="font-family:var(--mono);border:2px solid #C9861F;border-radius:5px;padding:1px 8px">7f3a9c2e</span><span style="background:#C9861F;color:#fff;border-radius:50%;width:22px;height:22px;display:inline-flex;align-items:center;justify-content:center;font-size:13px;font-weight:700">3</span></div>
</div>
</div>
</div>
<div style="background:#1F2D38;color:#E4ECEE;padding:6px 12px;display:flex;justify-content:flex-end;align-items:center;gap:8px;font-size:13px"><span style="border:2px solid #E2A84E;border-radius:5px;padding:0 8px;font-family:var(--mono)">下午 02:32　2026/11/26</span><span style="background:#C9861F;color:#fff;border-radius:50%;width:22px;height:22px;display:inline-flex;align-items:center;justify-content:center;font-size:13px;font-weight:700">4</span></div>
</div>
<div style="display:grid;grid-template-columns:1fr 1fr;gap:6px 18px;margin-top:12px;font-size:14px;color:#1B2B3A">
<div><b style="color:#C9861F">1</b> 網址列：知道你在哪個功能、帶了什麼條件</div>
<div><b style="color:#C9861F">2</b> 登入帳號：同一個功能，不同帳號權限可能不同</div>
<div><b style="color:#C9861F">3</b> 錯誤代碼：有的話，直接找到那一筆</div>
<div><b style="color:#C9861F">4</b> 螢幕右下角的時間：對 log 的時間範圍</div>
</div>
</div>
```

實際要做的是這三張圖，外加一段話：

1. **錯誤畫面，整個螢幕。** 不要裁切，也不要用手機拍。反光和角度會讓錯誤代碼看不清楚，裁切則常常剛好切掉網址列和右下角的時間。Windows 可以按 `Win + Shift + S`，Mac 按 `Command + Shift + 3`，手機上的 App 就用手機本身的截圖功能。
2. **出錯前一步的畫面。** 你選了哪個月份、填了什麼內容、按了哪個按鈕。很多錯誤只在特定條件下才會發生，例如只有 11 月的資料會錯。
3. **錯誤訊息展開後的畫面。** 如果訊息旁邊有「詳細資料」「顯示更多」之類的連結，點開再截一張。

再補一段文字，照這個格式寫就夠了：

```text
時間：11/26 下午 2:32 左右（按了兩次，兩次都錯）
帳號：amy
在做什麼：出貨報表 → 月份選 2026-11 → 按「匯出」
每次都會嗎：選 10 月可以匯出，11 月每次都錯
別人會不會：還沒請別人試
```

最後兩行看起來像閒聊，其實很關鍵。工程師會用它們判斷問題出在哪一層：

```mermaid caption="回報裡的每一項，工程師分別拿來做什麼"
flowchart LR
    subgraph R["你回報的內容"]
        direction TB
        r1["時間、帳號"]
        r2["錯誤代碼"]
        r3["做了哪些步驟"]
        r4["每次都會嗎？<br/>換條件會嗎？"]
        r5["別人會不會？"]
    end
    subgraph E["工程師拿來做什麼"]
        direction TB
        e1["縮小 log 範圍"]
        e2["直接找到那一筆"]
        e3["在測試環境照做一次，重現問題"]
        e4["只有特定資料會錯<br/>→ 先查資料"]
        e5["只有這個帳號會錯<br/>→ 先查權限與帳號設定"]
    end
    r1 --> e1
    r2 --> e2
    r3 --> e3
    r4 --> e4
    r5 --> e5
    style r2 fill:#F6E7CC,stroke:#C9861F
    style e2 fill:#F6E7CC,stroke:#C9861F
```

開頭那個例子裡，「10 月可以、11 月不行」這一句，就已經在暗示是 11 月的某筆資料有問題，而不是匯出功能整個壞了。

## 截圖前，先做兩件事

**第一，先截圖，再重試。** 看到錯誤時，下意識會按重新整理或關掉視窗再試一次。錯誤畫面一旦消失，錯誤代碼通常就找不回來了。先截，再試；如果重試成功，也請把「重試後就好了」一起告訴工程師，這本身就是線索。

**第二，遮掉不該外流的資料，但不要遮線索。** 截圖如果會傳到群組或寄給外部的工程師，先用圖片編輯把密碼、身分證字號、客戶的電話和地址塗掉。但時間、帳號、網址、錯誤代碼不要遮，那些是工程師要用的。

## 給系統負責人：讓錯誤畫面自己帶出線索

上面的做法有一個前提：系統的錯誤畫面上要有錯誤代碼，而且 log 裡記著同一組代碼。如果你的系統出錯時只顯示「發生錯誤」，使用者再怎麼認真截圖，也給不出那串代碼。

這是可以補上的。以 ASP.NET Core 為例，把沒被處理的例外集中到一個地方：寫 log 時帶上錯誤代碼，同時在畫面上顯示同一組代碼和時間。以下程式在 .NET 8 實際執行過（前面的 `using`、建立 `builder` 和 log 格式設定省略）：

```csharp
// 沒被處理的例外一律交給這裡：寫進 log，並在畫面上顯示同一組錯誤代碼與時間
app.UseExceptionHandler(errorApp => errorApp.Run(async ctx =>
{
    var ex = ctx.Features.Get<IExceptionHandlerPathFeature>();
    var code = (Activity.Current?.TraceId.ToString() ?? ctx.TraceIdentifier)[..8];
    var now = DateTimeOffset.Now;
    var user = ctx.Request.Headers["X-Demo-User"].ToString();   // 示範用；實際系統從登入資訊取得

    app.Logger.LogError(ex?.Error,
        "user={User} trace={Code} {Method} {Path} 500 {Message}",
        user, code, ctx.Request.Method, ex?.Path, ex?.Error.Message);

    ctx.Response.StatusCode = 500;
    ctx.Response.ContentType = "text/html; charset=utf-8";
    await ctx.Response.WriteAsync($"""
        <h1>系統發生錯誤</h1>
        <p>請把整個畫面截圖給系統負責人，並告訴他你剛剛在做什麼。</p>
        <p>錯誤代碼：<b>{code}</b><br>時間：{now:yyyy-MM-dd HH:mm:ss}（UTC{now:zzz}）<br>帳號：{user}</p>
        """);
}));

// 示範：出貨報表匯出時，遇到數量欄位不是數字的資料
app.MapPost("/reports/shipping/export", () =>
{
    var qty = "12箱";   // 模擬資料庫裡被手動輸入的數量
    if (!int.TryParse(qty, out _))
        throw new FormatException($"匯出失敗：訂單 S-24117 第 3 項的數量「{qty}」無法轉換為數字");
    return Results.Ok();
});
```

用時區設為臺灣時間的環境啟動，再用 `curl` 觸發一次錯誤，實際的回應與 log 如下（錯誤代碼每次執行都不同；log 只留這一行，啟動訊息與堆疊省略）：

```text
$ curl -s -X POST -H "X-Demo-User: amy" http://localhost:5080/reports/shipping/export
<h1>系統發生錯誤</h1>
<p>請把整個畫面截圖給系統負責人，並告訴他你剛剛在做什麼。</p>
<p>錯誤代碼：<b>4977015b</b><br>時間：2026-12-01 09:04:51（UTC+08:00）<br>帳號：amy</p>

（伺服器 log）
2026-12-01 09:04:51 fail: ErrorPageDemo[0] user=amy trace=4977015b POST /reports/shipping/export 500 匯出失敗：訂單 S-24117 第 3 項的數量「12箱」無法轉換為數字
```

使用者看到的畫面長這樣：

```figure caption="實際執行結果（依回應內容與 log 重繪）：使用者畫面上的代碼與時間，和伺服器 log 對得起來" width="720"
<div style="font-family:var(--sans);text-align:left">
<div style="border:1px solid #C9D3D6;border-radius:8px;overflow:hidden;background:#fff">
<div style="background:#EEF2F3;padding:8px 12px;border-bottom:1px solid #DCE3E6"><div style="background:#fff;border:1px solid #DCE3E6;border-radius:5px;padding:3px 10px;font-family:var(--mono);font-size:13px;color:#1B2B3A">http://localhost:5080/reports/shipping/export</div></div>
<div style="padding:18px 24px;color:#1B2B3A">
<div style="font-size:24px;font-weight:700;margin-bottom:8px">系統發生錯誤</div>
<div style="font-size:15px;margin-bottom:10px">請把整個畫面截圖給系統負責人，並告訴他你剛剛在做什麼。</div>
<div style="font-size:15px;line-height:1.8">錯誤代碼：<b style="font-family:var(--mono);background:#F6E7CC;padding:0 4px">4977015b</b><br>時間：<span style="background:#F6E7CC;padding:0 4px">2026-12-01 09:04:51</span>（UTC+08:00）<br>帳號：amy</div>
</div>
</div>
<div style="margin-top:12px;font-size:13px;color:#5B6B75">伺服器 log</div>
<div style="margin-top:4px;font-family:var(--mono);font-size:12.5px;line-height:1.7;background:#1F2D38;color:#E4ECEE;border-radius:6px;padding:10px 14px">
<span style="background:#5A4A2A;padding:0 3px">2026-12-01 09:04:51</span> fail: ErrorPageDemo[0] user=amy trace=<span style="background:#5A4A2A;padding:0 3px">4977015b</span> POST /reports/shipping/export 500 匯出失敗：訂單 S-24117 第 3 項的數量「12箱」無法轉換為數字
</div>
</div>
```

幾個設計上的考量：

- **畫面上只給代碼，不給錯誤細節。** 「訂單 S-24117 數量無法轉換」這種內部訊息、程式堆疊，只寫進 log，不顯示給使用者看。一方面使用者看不懂，另一方面錯誤細節顯示在畫面上，等於把系統內部結構攤給任何人看。
- **時間標上時區。** 伺服器如果用 UTC，畫面卻顯示臺灣時間，使用者回報的時間和 log 會差 8 小時。這類坑在〈[搬到雲端主機後，早上八點前的訂單從報表消失](https://hn83320589.github.io/wenda-studio/blog/timezone-after-deploy/)〉寫過。
- **代碼只取前 8 碼，方便唸和抄。** 長時間下來可能有重複，所以要搭配時間和帳號一起看，就不容易找錯。如果 log 會集中到 Seq、Elasticsearch 這類工具，可以另外記完整的 trace ID 方便關聯，畫面上仍然只顯示短碼。

## 結論

回報系統問題時，你不需要看懂錯誤訊息，也不需要猜原因。只要做到：

- 先截圖，再重試
- 截整個螢幕：網址列、帳號、錯誤代碼、右下角時間都要看得到
- 補一段話：時間、帳號、做了什麼、每次都會嗎、別人會不會
- 遮掉個資，但不要遮線索

工程師拿到這些，多半能直接在 log 裡找到那一筆，而不是從程式碼的第一行開始讀。如果你的系統出錯時只有一句「發生錯誤」、log 裡也找不到對應的紀錄，這正是問達工作室平常在處理的事：先把線索找出來，再決定要修的是資料還是程式。
