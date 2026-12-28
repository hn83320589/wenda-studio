---
title: 後台按「匯出全部」轉了一分鐘跳出 504，再按一次主機記憶體就滿了：大量匯出別一次載入，改成分批串流或背景產檔
date: 2026-12-28
category: 開發實作
summary: 一個後台的「匯出全部訂單」，資料少的時候一切正常，長到幾十萬筆後開始 504、記憶體暴衝。這篇用示範情境實際量測一次載入與分批串流的記憶體和回應時間，說明 504 是誰回的、為什麼把逾時拉長治標不治本；也實際重現串流到一半出錯時，使用者會拿到一份「看起來完整」的檔案，最後改成背景產檔、查進度、失敗自動重試再下載。程式都在沙盒以 .NET 8 實際執行過。
---

一間網路商店的後台有個「匯出全部訂單」按鈕，會計每個月月初按一次，把整年的訂單匯成 CSV 拿去對帳。系統剛上線那年，按下去幾秒就開始下載，沒人在意它怎麼寫的。

兩年後訂單累積到幾十萬筆，會計開始反映：按下去轉了一分鐘，畫面跳出 `504 Gateway Time-out`。她以為是網路不穩，又按了一次，這次轉到一半，其他同事的後台也全部卡住，接著被登出。工程師查了一下，主機的記憶體在那幾分鐘衝到上限，程式被重新啟動。

第一個想到的修法是把反向代理的逾時從 60 秒拉長到 5 分鐘。這樣確實不會再看到 504，但記憶體的問題還在，而且資料只會越來越多。

以下的系統名稱、筆數、時間都是虛構的示範情境。程式在 Ubuntu 24.04 沙盒以 .NET 8（SDK 8.0.134）實際執行；資料庫用一個依編號產生訂單的假類別代替，每查 1,000 筆花 20 毫秒；反向代理用 nginx 1.24.0，逾時從常見的 60 秒縮成 5 秒。下面會說明每一段怎麼對應到正式環境。

## 原本的寫法：全部載入、組成一個字串再回傳

```csharp
// 原本的寫法：全部載入、組成一個字串、轉成 byte[] 再回傳
public static async Task<IResult> Old(OrderSource src)
{
    var sw = Stopwatch.StartNew();
    var orders = await src.GetAllAsync();
    var sb = new StringBuilder();
    sb.AppendLine(Csv.Header);
    foreach (var o in orders) sb.AppendLine(Csv.Line(o));
    var body = Encoding.UTF8.GetBytes(sb.ToString());
    var bytes = Encoding.UTF8.GetPreamble().Concat(body).ToArray();   // 加 BOM，Excel 開才不會亂碼
    Log.Write($"[舊版] 組好檔案：{orders.Count:N0} 筆，{bytes.Length:N0} bytes，{sw.ElapsedMilliseconds:N0} ms");
    return Results.File(bytes, "text/csv; charset=utf-8", "orders.csv");
}
```

寫法很直覺，資料少的時候也完全沒問題。`OrderSource` 是代替資料庫的假類別，有兩個方法：`GetAllAsync()` 代表 `db.Orders.OrderBy(o => o.Id).ToList()`，一次把全部訂單讀進來；`GetBatchAsync(afterId, maxId, size, ct)` 代表 `WHERE id > @afterId AND id <= @maxId ORDER BY id LIMIT @size`，一次讀一批，後面會用到。每筆訂單有編號、建立時間、客戶、地址、金額、狀態六個欄位，匯出來一行大約 100 bytes。

## 第一步：量清楚多少筆、多大、花多久、吃多少記憶體

在動手改之前，先把「資料量變大時發生什麼事」量出來。每次量測都重新啟動一支伺服器，用 curl 下載一次，從 `/proc/<pid>/status` 讀這支程式的峰值記憶體（`VmHWM`）：

```bash
#!/bin/bash
# 每次量測都重開一支伺服器，記錄峰值記憶體（VmHWM）、第一個 byte 與整個下載的時間
cd "$(dirname "$0")"
for n in 100000 300000 600000; do
  for mode in old stream; do
    env ORDER_COUNT=$n $ENVX dotnet bin/Release/net8.0/ExportDemo.dll --urls http://127.0.0.1:5000 > /dev/null &
    pid=$!
    until curl -s http://127.0.0.1:5000/ping > /dev/null; do sleep 0.2; done
    base=$(awk '/VmHWM/{print $2}' /proc/$pid/status)
    t=$(curl -s -o out-$mode.csv -w "%{time_starttransfer} %{time_total} %{http_code}" http://127.0.0.1:5000/export/$mode)
    peak=$(awk '/VmHWM/{print $2}' /proc/$pid/status)
    size=$(stat -c %s out-$mode.csv)
    lines=$(wc -l < out-$mode.csv)
    printf "%-6s %8d 筆  檔案 %6.1f MB  第一個byte %6.2f s  全部 %6.2f s  HTTP %s  峰值記憶體 %6.0f MB（啟動後 %3.0f MB）\n" \
      $mode $((lines-1)) $(echo "$size/1048576" | bc -l) $t $(echo "$peak/1024" | bc -l) $(echo "$base/1024" | bc -l)
    kill $pid; wait $pid 2>/dev/null
  done
done
```

`old` 是上面的原本寫法，`stream` 是後面會介紹的分批串流。不限制記憶體時的實際輸出：

```text
old      100000 筆  檔案    9.3 MB  第一個byte   2.21 s  全部   2.22 s  HTTP 200  峰值記憶體    164 MB（啟動後  68 MB）
stream   100000 筆  檔案    9.3 MB  第一個byte   0.04 s  全部   2.26 s  HTTP 200  峰值記憶體    124 MB（啟動後  68 MB）
old      300000 筆  檔案   28.0 MB  第一個byte   6.57 s  全部   6.60 s  HTTP 200  峰值記憶體    375 MB（啟動後  68 MB）
stream   300000 筆  檔案   28.0 MB  第一個byte   0.04 s  全部   6.57 s  HTTP 200  峰值記憶體    212 MB（啟動後  68 MB）
old      600000 筆  檔案   56.0 MB  第一個byte  12.92 s  全部  12.99 s  HTTP 200  峰值記憶體    676 MB（啟動後  68 MB）
stream   600000 筆  檔案   56.0 MB  第一個byte   0.04 s  全部  13.13 s  HTTP 200  峰值記憶體    339 MB（啟動後  68 MB）
```

這張表有三件事值得看：

**原本的寫法要全部做完，才送出第一個 byte。** 「第一個 byte」和「全部」幾乎一樣：60 萬筆要等 12.9 秒，這段時間瀏覽器只看得到轉圈。串流版 0.04 秒就開始送，但總時間和原本差不多。串流不會讓匯出變快，它只是讓資料一邊產生一邊送出去。

**原本的寫法多吃的記憶體，大約是檔案大小的 10～11 倍。** 56 MB 的檔案，峰值比啟動後多了 608 MB。回頭看程式，同一份資料在記憶體裡至少有這幾份：60 萬個訂單物件（每筆還帶著幾個字串）、`StringBuilder` 裡的內容（.NET 字串一個字元佔 2 bytes）、`sb.ToString()` 複製出來的整個字串、`GetBytes` 轉出來的 byte 陣列，以及為了加 BOM 用 `Concat().ToArray()` 再組一次的陣列。資料多一倍，這幾份就一起多一倍。

**串流版的記憶體也跟著筆數往上長，但那是還沒回收的垃圾。** 60 萬筆跑完後查 GC 的統計，`gen0=0 gen1=0 gen2=0`：整段匯出 GC 一次都沒跑。ASP.NET Core 預設用 Server GC，記憶體充足時它不急著回收。把 gen0 的額度限制在 4 MB（`DOTNET_GCgen0size=0x400000`）再跑一次，gen0 回收了 19 次，峰值只有 112 MB。用工作管理員或 `docker stats` 看記憶體時要記得這件事，數字高不一定代表東西還在用。

## 把記憶體限制住：原本的寫法 30 萬筆就 OutOfMemoryException

正式環境的程式通常不是一個人用一整台主機，容器也常設了記憶體上限。依 .NET 文件，容器有記憶體上限時，GC 堆積的上限預設是那個上限的 75%。本文環境沒有 Docker，改用 `DOTNET_GCHeapHardLimit` 直接把堆積上限設成 200 MB，同一支量測腳本再跑一次：

```bash
ENVX="DOTNET_GCHeapHardLimit=0xC800000" ./measure.sh
```

```figure caption="實際執行結果：GC 堆積上限 200 MB 時，原本的寫法從 30 萬筆開始回 500；分批串流的峰值記憶體維持在 106～114 MB" width="760"
<div style="font-family:var(--sans);font-size:14px;color:#1B2B3A;background:#F7F5F0;border-radius:10px;padding:18px 20px">
<div style="font-weight:700;margin-bottom:10px">峰值記憶體（VmHWM，啟動後 68 MB）與 HTTP 結果</div>
<table style="width:100%;border-collapse:collapse;line-height:1.5">
<thead><tr style="border-bottom:2px solid #1B2B3A;text-align:left"><th style="padding:6px 8px;white-space:nowrap">筆數</th><th style="padding:6px 8px">寫法</th><th style="padding:6px 8px;width:46%">峰值記憶體</th><th style="padding:6px 8px;white-space:nowrap">結果</th></tr></thead>
<tbody>
<tr><td style="padding:6px 8px" rowspan="2">10 萬</td><td style="padding:6px 8px">原本</td><td style="padding:6px 8px"><div style="display:flex;align-items:center;gap:8px"><div style="height:14px;width:46%;background:#D9A441;border-radius:3px"></div><span style="white-space:nowrap">166 MB</span></div></td><td style="padding:6px 8px">200</td></tr>
<tr style="border-bottom:1px solid #D9D4C7"><td style="padding:6px 8px">串流</td><td style="padding:6px 8px"><div style="display:flex;align-items:center;gap:8px"><div style="height:14px;width:29%;background:#3F8A5C;border-radius:3px"></div><span style="white-space:nowrap">106 MB</span></div></td><td style="padding:6px 8px">200</td></tr>
<tr><td style="padding:6px 8px" rowspan="2">30 萬</td><td style="padding:6px 8px">原本</td><td style="padding:6px 8px"><div style="display:flex;align-items:center;gap:8px"><div style="height:14px;width:75%;background:#B03A2E;border-radius:3px"></div><span style="white-space:nowrap">271 MB</span></div></td><td style="padding:6px 8px;color:#B03A2E;font-weight:700">500</td></tr>
<tr style="border-bottom:1px solid #D9D4C7"><td style="padding:6px 8px">串流</td><td style="padding:6px 8px"><div style="display:flex;align-items:center;gap:8px"><div style="height:14px;width:31%;background:#3F8A5C;border-radius:3px"></div><span style="white-space:nowrap">112 MB</span></div></td><td style="padding:6px 8px">200</td></tr>
<tr><td style="padding:6px 8px" rowspan="2">60 萬</td><td style="padding:6px 8px">原本</td><td style="padding:6px 8px"><div style="display:flex;align-items:center;gap:8px"><div style="height:14px;width:76%;background:#B03A2E;border-radius:3px"></div><span style="white-space:nowrap">276 MB</span></div></td><td style="padding:6px 8px;color:#B03A2E;font-weight:700">500</td></tr>
<tr><td style="padding:6px 8px">串流</td><td style="padding:6px 8px"><div style="display:flex;align-items:center;gap:8px"><div style="height:14px;width:32%;background:#3F8A5C;border-radius:3px"></div><span style="white-space:nowrap">114 MB</span></div></td><td style="padding:6px 8px">200</td></tr>
</tbody></table>
<div style="margin-top:10px;font-size:13px;color:#5B6770">原本的寫法回 500 的兩次，伺服器紀錄都是 System.OutOfMemoryException，分別等了 6.46 秒與 13.12 秒才失敗。串流版三次的檔案分別是 9.3、28.0、56.0 MB，筆數完整。</div>
</div>
```

30 萬筆那次，伺服器的紀錄：

```text
fail: Microsoft.AspNetCore.Server.Kestrel[13]
      Connection id "0HNR4FSBIUGP6", Request id "0HNR4FSBIUGP6:00000001": An unhandled exception was thrown by the application.
      System.OutOfMemoryException: Exception of type 'System.OutOfMemoryException' was thrown.
         at System.Text.Encoding.GetBytes(String s)
```

另一次執行是在 `StringBuilder.ToString()` 失敗，位置不固定，都是在「再複製一份」的那一步撐不住。開頭的情境就是這樣：會計第二次按下去，兩個匯出同時在組字串，記憶體撐不住，整個程式被重啟，其他人的後台跟著斷線。

## 504 是誰回的：代理在等「下一段資料」

在程式前面放一台 nginx，設定和正式機常見的寫法一樣，只是逾時縮成 5 秒：

```nginx
location / {
    proxy_pass http://127.0.0.1:5000;
    proxy_read_timeout 5s;
}
```

30 萬筆，分別經過 nginx 下載兩種寫法：

```figure caption="實際執行結果（節錄）：原本的寫法 5 秒時被 nginx 回 504，伺服器 1.4 秒後才把檔案組好；串流版總共 6.6 秒，超過 5 秒也照樣下載完成" width="760"
<div style="font-family:var(--mono);font-size:13px;line-height:1.75;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left;overflow-wrap:anywhere">
<div style="color:#8FA3AD">== 經過 nginx：舊版</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">HTTP 504  第一個byte 5.005800s  全部 5.005890s  收到 176 bytes</div>
<div style="color:#8FA3AD">== 經過 nginx：串流</div>
<div style="background:rgba(63,138,92,.35);border-left:3px solid #6FBF8A;margin:0 -12px;padding:0 9px;color:#fff">HTTP 200  第一個byte 0.033338s  全部 6.603025s  收到 29337040 bytes</div>
<div style="color:#8FA3AD">== nginx error.log</div>
<div>2026/12/28 09:08:54 [error] upstream timed out (110: Connection timed out) <span style="color:#FFB4A8">while reading response header from upstream</span>, request: "GET /export/old HTTP/1.1"</div>
<div style="color:#8FA3AD">== 伺服器紀錄</div>
<div style="background:rgba(217,164,65,.22);border-left:3px solid #D9A441;margin:0 -12px;padding:0 9px;color:#fff">09:08:56.153 [舊版] 組好檔案：300,000 筆，29,337,040 bytes，6,415 ms</div>
<div>09:09:04.351 [串流] 完成：300,000 筆，6,597 ms</div>
</div>
```

nginx 文件對 `proxy_read_timeout` 的說明是：這個逾時只算「兩次讀取之間」的間隔，不是整個回應的傳輸時間。所以 504 的意思不是「匯出太久」，而是「5 秒內沒有收到任何東西」。原本的寫法要把檔案全部組好才送出第一個 byte，連回應的標頭都還沒出來；串流版每批 1,000 筆就送一次，總時間超過 5 秒也不會被切斷。

```mermaid caption="同樣 30 萬筆：原本的寫法在組好檔案前什麼都沒送，代理等滿 5 秒就回 504；串流版每批都有資料送出，代理一直有東西可讀"
sequenceDiagram
    participant B as 瀏覽器
    participant N as nginx（逾時 5 秒）
    participant A as 程式
    B->>N: GET /export/old
    N->>A: 轉送
    Note over A: 讀全部、組字串<br/>還沒送出任何東西
    N-->>B: 5 秒到，504
    Note over A: 6.4 秒組好檔案<br/>已經沒人在等
    B->>N: GET /export/stream
    N->>A: 轉送
    A-->>N: 標頭＋第 1 批（0.03 秒）
    A-->>N: 第 2 批、第 3 批……
    A-->>N: 第 300 批（6.6 秒）
    N-->>B: 200，下載完成
```

注意伺服器紀錄的時間：nginx 在 09:08:54 就回了 504，程式到 09:08:56 才組好檔案。使用者已經看到錯誤，伺服器還在替他做事。直接連程式、讓 curl 在 2 秒時放棄，也是一樣：

```text
09:09:18.040 [串流] 使用者中斷，停在第 92,000 筆，2,000 ms
09:09:20.331 [舊版] 組好檔案：300,000 筆，29,337,040 bytes，6,302 ms
```

原本的寫法在 curl 放棄後又跑了 4.3 秒，把 30 萬筆全部組完；串流版在 curl 放棄的同一個時間點就停了。差別在串流版把 `HttpContext.RequestAborted` 傳給每一次查詢，連線一斷，下一次查詢就被取消。

回到開頭「把逾時拉長到 5 分鐘」的修法：504 會消失，但記憶體一樣是檔案的 10 倍以上，使用者關掉分頁之後伺服器一樣做到完，連按兩次就有兩份。逾時只是把問題藏起來。

## 改成分批串流：每批 1,000 筆，寫完就送出去

```csharp
// 分批查詢、邊查邊寫：每批 1,000 筆，寫完就送出去
public static async Task Stream(HttpContext ctx, OrderSource src)
{
    var ct = ctx.RequestAborted;                    // 使用者關掉分頁或連線中斷時會被取消
    var sw = Stopwatch.StartNew();
    var maxId = src.MaxId();                        // 只匯出「按下去那一刻」以前的資料
    ctx.Response.ContentType = "text/csv; charset=utf-8";
    ctx.Response.Headers.ContentDisposition = "attachment; filename=orders.csv";

    var rows = 0;
    try
    {
        await using var w = new StreamWriter(ctx.Response.Body, new UTF8Encoding(true), 64 * 1024);
        await w.WriteLineAsync(Csv.Header);
        long last = 0;
        while (true)
        {
            var batch = await src.GetBatchAsync(last, maxId, 1000, ct);
            if (batch.Count == 0) break;
            foreach (var o in batch) await w.WriteLineAsync(Csv.Line(o));
            await w.FlushAsync(ct);
            last = batch[^1].Id;
            rows += batch.Count;
        }
        Log.Write($"[串流] 完成：{rows:N0} 筆，{sw.ElapsedMilliseconds:N0} ms");
    }
    catch (OperationCanceledException) when (ct.IsCancellationRequested)
    {
        Log.Write($"[串流] 使用者中斷，停在第 {rows:N0} 筆，{sw.ElapsedMilliseconds:N0} ms");
    }
    catch (Exception ex)
    {
        Log.Write($"[串流] 失敗：{ex.Message}，已送出 {rows:N0} 筆");
        throw;
    }
}
```

幾個細節：

- **用「上一批最後一筆的編號」接著抓，不用 OFFSET。** 匯出途中有人新增或改狀態，OFFSET 分頁會重複或跳過資料，原因在〈[匯出 3,000 筆訂單，筆數完全對，會計卻找到 61 張重複、61 張不見](https://hn83320589.github.io/wenda-studio/blog/offset-pagination-export/)〉寫過。這裡再加上 `maxId`：開始時記下最大編號，匯出途中新成立的訂單不會混進來，檔案內容就是「按下去那一刻」的資料。
- **BOM 交給 `StreamWriter`。** `new UTF8Encoding(true)` 會在檔案開頭寫入 `EF BB BF`，下載後用 `od` 檢查過，兩種寫法的檔案大小一樣都是 29,337,040 bytes。
- **一定要用 `await using`。** 實際改成 `using` 試過：Kestrel 預設不允許同步寫入，`StreamWriter` 在同步 `Dispose` 時會把緩衝區同步寫出去，丟出 `InvalidOperationException: Synchronous operations are disallowed`，使用者拿到 500。
- **每批 `FlushAsync` 一次。** 不 flush 的話，資料會先堆在 64 KB 的緩衝區；批次大小決定了記憶體用量和查詢次數之間的取捨。

## 串流的代價：送出 200 之後就不能反悔

串流解決了記憶體和 504，但多了一個原本沒有的問題。讓假資料庫在第 120 批查詢時逾時（`FAIL_AT_BATCH=120`），看看使用者拿到什麼：

```text
== 第 120 批查詢逾時
HTTP 200  收到 11637011 bytes
curl 結束代碼 18
檔案行數 119001
A000118999,2024-09-04 21:57:00,劉怡君,示範市中正區測試路 200 號 8 樓,2063,已取消
A000119000,2024-09-04 22:00:00,王小明,示範市中正區測試路 201 號 9 樓,2100,已付款
```

HTTP 狀態碼是 200。原本的寫法失敗時會回 500，因為什麼都還沒送；串流版在第一批就把 200 和標頭送出去了，之後出錯也改不回來。程式能做的只有讓連線不正常地結束：例外往外丟，Kestrel 就中斷這條連線，curl 回報結束代碼 18（傳輸沒完成）。

麻煩的是檔案本身。每批 flush 一次，所以最後一行是完整的，檔案停在第 119,000 筆，看不出被截斷。如果程式把例外吞掉，情況更糟。下面是常見的寫法，迴圈和上面的串流版相同，catch 改成只記 log、沒有 `throw`：

```csharp
catch (Exception ex)
{
    Log.Write($"[吞掉] 匯出時發生錯誤：{ex.Message}，已送出 {rows:N0} 筆");   // 沒有 throw
}
```

```figure caption="實際執行結果：同樣在第 120 批查詢逾時，兩種寫法給出的檔案一模一樣；差別只在下載端知不知道它不完整" width="760"
<div style="font-family:var(--sans);font-size:14px;color:#1B2B3A;background:#F7F5F0;border-radius:10px;padding:18px 20px">
<table style="width:100%;border-collapse:collapse;line-height:1.5">
<thead><tr style="border-bottom:2px solid #1B2B3A;text-align:left"><th style="padding:6px 8px">出錯時</th><th style="padding:6px 8px">HTTP</th><th style="padding:6px 8px">curl 結束代碼</th><th style="padding:6px 8px">瀏覽器下載</th><th style="padding:6px 8px;text-align:right">檔案行數</th></tr></thead>
<tbody>
<tr style="border-bottom:1px solid #D9D4C7"><td style="padding:6px 8px">往外丟（串流版）</td><td style="padding:6px 8px">200</td><td style="padding:6px 8px">18（傳輸沒完成）</td><td style="padding:6px 8px">失敗（canceled）</td><td style="padding:6px 8px;text-align:right">119,001</td></tr>
<tr style="background:rgba(176,58,46,.10)"><td style="padding:6px 8px">吞掉，只記 log</td><td style="padding:6px 8px">200</td><td style="padding:6px 8px;color:#B03A2E;font-weight:700">0（正常）</td><td style="padding:6px 8px;color:#B03A2E;font-weight:700">成功</td><td style="padding:6px 8px;text-align:right">119,001</td></tr>
</tbody></table>
<div style="margin-top:10px;font-size:13px;color:#5B6770">完整的檔案應該是 300,001 行（含標題列）。「瀏覽器下載」是用 Playwright 驅動 Chromium 點下載連結，讀取 download.failure() 的結果；一般 Chrome 介面上的顯示文字沒有在本文驗證。</div>
</div>
```

吞掉例外的版本，對下載端來說就是一次成功的下載，會計會拿著 11 萬 9 千筆去對帳。就算例外有往外丟，瀏覽器標示失敗，使用者也可能已經打開過那份檔案。用 curl 或排程下載的程式，沒檢查結束代碼的話一樣會留下半份檔案。

所以串流適合「失敗了重按一次就好」的匯出。如果檔案要拿去對帳、要交給別人，需要有人在檔案交出去之前確認它是完整的。這件事在一個 HTTP 請求裡做不到，因為確認的時候，資料早就送出去了。

## 改成背景產檔：按下去先登記，做好再下載

做法是把「產生檔案」和「下載檔案」拆成兩件事：

```mermaid caption="背景產檔的流程：請求只負責登記與查詢，檔案在背景寫完、確認筆數後才換成正式檔名"
flowchart TD
    A["使用者按「匯出全部」"] --> B{"這個人已經有<br/>排隊中或產檔中的匯出？"}
    B -->|"有"| C["回傳同一筆工作"]
    B -->|"沒有"| D["新增一筆工作：排隊中<br/>立刻回 202"]
    D --> E["背景程式依序取出<br/>一次只做一筆"]
    E --> F["記下最大編號與總筆數<br/>分批寫到 .tmp 檔<br/>每批更新進度"]
    F -->|"出錯"| G{"試過 3 次了嗎？"}
    G -->|"還沒"| H["刪掉 .tmp<br/>等 2、4 秒後重新排隊"] --> E
    G -->|"是"| I["標記失敗，留下原因"]
    F -->|"寫完"| J{"寫入筆數 = 開始時的總筆數？"}
    J -->|"不符"| G
    J -->|"相符"| K["改成正式檔名，標記完成"]
    K --> L["使用者下載<br/>確認是本人才給檔案"]
    C --> M["前端每幾秒查一次進度"]
    D --> M
    M --> L
```

三個 API：

```csharp
// 按下「匯出全部」：登記一筆工作就回應，不在這個請求裡產檔
app.MapPost("/exports", (HttpContext ctx, ExportJobStore store, Channel<int> queue) =>
{
    var user = ctx.Request.Headers["X-User"].ToString();   // 示範用；正式環境取登入者
    var (job, created) = store.CreateOrGetActive(user);
    if (created) queue.Writer.TryWrite(job.Id);
    return Results.Accepted($"/exports/{job.Id}", new { job.Id, job.Status, created });
});

// 前端每隔幾秒查一次進度
app.MapGet("/exports/{id:int}", (int id, HttpContext ctx, ExportJobStore store) =>
{
    var job = store.Get(id);
    if (job == null || job.UserId != ctx.Request.Headers["X-User"].ToString()) return Results.NotFound();
    var percent = job.TotalRows == 0 ? 0 : job.Rows * 100 / job.TotalRows;
    return Results.Ok(new { job.Id, job.Status, job.Rows, job.TotalRows, percent, job.Attempts, job.Error });
});

// 完成後下載：直接從檔案串流，不讀進記憶體
app.MapGet("/exports/{id:int}/file", (int id, HttpContext ctx, ExportJobStore store) =>
{
    var job = store.Get(id);
    if (job == null || job.UserId != ctx.Request.Headers["X-User"].ToString()) return Results.NotFound();
    if (job.Status != "完成") return Results.Conflict(new { job.Status });
    return Results.File(Path.GetFullPath(job.FilePath!), "text/csv; charset=utf-8", $"orders-{id}.csv");
});
```

`CreateOrGetActive` 在同一把鎖裡檢查「這個人是不是已經有排隊中或產檔中的工作」，有就回傳那一筆，沒有才新增，所以連按幾次都只會有一份。查進度和下載都會比對工作是不是這個人的，不是就回 404，避免別人改網址裡的編號就拿到檔案。

背景程式的主體（節錄 `ExecuteAsync` 裡的迴圈，`MaxAttempts` 是 3）：

```csharp
// 一次只產一個檔：十個人同時按，資料庫也只多一支匯出查詢
await foreach (var id in queue.Reader.ReadAllAsync(stoppingToken))
{
    var job = store.Get(id)!;
    job.Attempts++;
    job.Status = "產檔中";
    job.Rows = 0;
    var tmp = Path.Combine(Dir, $"{id}.csv.tmp");
    var final = Path.Combine(Dir, $"{id}.csv");
    Log.Write($"[背景] #{id} 第 {job.Attempts} 次開始");
    try
    {
        var maxId = src.MaxId();
        job.TotalRows = src.Count(maxId);
        await using (var fs = new FileStream(tmp, FileMode.Create))
        await using (var w = new StreamWriter(fs, new UTF8Encoding(true), 64 * 1024))
        {
            await w.WriteLineAsync(Csv.Header);
            long last = 0;
            while (true)
            {
                var batch = await src.GetBatchAsync(last, maxId, 1000, stoppingToken);
                if (batch.Count == 0) break;
                foreach (var o in batch) await w.WriteLineAsync(Csv.Line(o));
                last = batch[^1].Id;
                job.Rows += batch.Count;
            }
        }
        if (job.Rows != job.TotalRows)
            throw new InvalidOperationException($"筆數不符：寫入 {job.Rows}，開始時是 {job.TotalRows}");
        File.Move(tmp, final, overwrite: true);       // 寫完整才換成正式檔名
        job.FilePath = final;
        job.Status = "完成";
        job.Error = null;
        Log.Write($"[背景] #{id} 完成：{job.Rows:N0} 筆");
    }
    catch (Exception ex) when (!stoppingToken.IsCancellationRequested)
    {
        File.Delete(tmp);                              // 寫到一半的檔案不留
        job.Error = ex.Message;
        if (job.Attempts < MaxAttempts)
        {
            job.Status = "排隊中";
            var delay = TimeSpan.FromSeconds(2 * job.Attempts);
            Log.Write($"[背景] #{id} 失敗：{ex.Message}，{delay.TotalSeconds} 秒後重試");
            _ = Task.Delay(delay, stoppingToken).ContinueWith(_ => queue.Writer.TryWrite(id));
        }
        else
        {
            job.Status = "失敗";
            Log.Write($"[背景] #{id} 已試 {MaxAttempts} 次，標記失敗：{ex.Message}");
        }
    }
}
```

和串流版比，多了三個在請求裡做不到的檢查：開始時用 `COUNT(*) WHERE id <= @maxId` 記下應該有幾筆，寫完後比對；比對通過才把 `.tmp` 改成正式檔名；出錯就刪掉 `.tmp`，等一下從頭再做一次。匯出只讀不寫，從頭重做不會弄髒資料，比記住做到哪一批再接著寫簡單得多。如果匯出途中有訂單被刪除，筆數會對不上，這裡選擇讓它重試、最後標記失敗，寧可多做一次，也不要交出筆數不明的檔案。

## 結果：連按四次只有一份，第一次失敗自動重試

用同樣的 200 MB 堆積上限，讓第 120 批在第一次執行時逾時（`FAIL_ONCE=1`），模擬會計連按四次、每 2 秒查一次進度、最後下載，再換另一個帳號下載同一個編號：

```figure caption="實際執行結果：四次按下都拿到同一筆工作 #1；第一次在 11.9 萬筆時逾時，2 秒後自動重來，第二次寫完 30 萬筆；筆數相符才開放下載，別人來下載回 404" width="840"
<div style="font-family:var(--mono);font-size:13px;line-height:1.75;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left;overflow-wrap:anywhere">
<div style="color:#8FA3AD">== 連按四次「匯出全部」</div>
<div>{"id":1,"status":"排隊中","created":true}</div>
<div>{"id":1,"status":"產檔中","created":false}　<span style="color:#8FA3AD">（第 3、4 次相同）</span></div>
<div style="color:#8FA3AD">== 每 2 秒查一次進度</div>
<div>09:11:47 {"status":"產檔中","rows":94000,"percent":31,"attempts":1,"error":null}</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">09:11:49 {"status":"排隊中","rows":119000,"percent":39,"attempts":1,"error":"模擬：第 120 批查詢逾時"}</div>
<div>09:11:51 {"status":"產檔中","rows":69000,"percent":23,"attempts":2,…}</div>
<div>09:11:55 {"status":"產檔中","rows":259000,"percent":86,"attempts":2,…}</div>
<div style="background:rgba(63,138,92,.35);border-left:3px solid #6FBF8A;margin:0 -12px;padding:0 9px;color:#fff">09:11:57 {"status":"完成","rows":300000,"percent":100,"attempts":2,"error":null}</div>
<div style="color:#8FA3AD">== 下載</div>
<div>HTTP 200  收到 29337040 bytes　curl 結束代碼 0　檔案行數 300001</div>
<div style="color:#8FA3AD">== 換別人來下載</div>
<div>HTTP 404</div>
<div style="color:#8FA3AD">== 伺服器紀錄</div>
<div>09:11:45.719 [背景] #1 第 1 次開始</div>
<div style="background:rgba(217,164,65,.22);border-left:3px solid #D9A441;margin:0 -12px;padding:0 9px;color:#fff">09:11:48.327 [背景] #1 失敗：模擬：第 120 批查詢逾時，2 秒後重試</div>
<div>09:11:50.329 [背景] #1 第 2 次開始</div>
<div>09:11:56.718 [背景] #1 完成：300,000 筆</div>
<div style="color:#8FA3AD">峰值記憶體 124 MB；exports/ 資料夾裡只有 1.csv，沒有留下 .tmp</div>
</div>
```

（節錄：進度查詢省略了 `"id":1`、`"totalRows":300000` 與部分時間點，`…` 是第一次失敗的原因，重試期間會一直帶著，直到完成才清空。）

進度回到 23% 是因為第二次從頭寫，前端顯示時可以把「第幾次」一起秀出來，使用者才不會以為進度倒退是壞掉。

## 還沒做、上線前要補的

上面的示範有幾個地方是為了好讀而簡化的，正式環境要補上（以下都沒有在本文執行）：

- **工作紀錄要放資料表。** 示範放在記憶體，程式一重啟就全部消失；放進資料表，重啟後才知道哪些工作做到一半。做到一半的工作怎麼接回來，〈[每次上新版，就有十幾位客人收到兩封出貨簡訊](https://hn83320589.github.io/wenda-studio/blog/background-service-graceful-stop/)〉寫過租約的做法。
- **檔案要定期清。** 每天刪掉超過保存期限的匯出檔，不然磁碟會被匯出檔慢慢塞滿。
- **多台主機時，檔案要放共用的位置。** 背景程式在 A 台產檔、使用者的下載請求被分到 B 台，就會找不到檔案。
- **先問「全部」是不是真的要全部。** Excel 一個工作表最多 1,048,576 列，超過的部分打開時就看不到。會計要的常常是「某個月」或「某個狀態」，匯出畫面先給篩選條件，大部分的量就不見了。

## 怎麼選

| 匯出的特性 | 建議做法 |
| --- | --- |
| 筆數少，幾秒內完成 | 一次載入也可以，但記得量一次會不會長大 |
| 可能超過代理逾時、會吃記憶體，失敗重按就好 | 分批串流，傳 `RequestAborted`，例外不要吞 |
| 要拿去對帳或交給別人、使用者會離開頁面、很多人會同時按 | 背景產檔，確認筆數後才開放下載 |

## 學到什麼

- **504 是代理在說「我等不到下一段資料」。** `proxy_read_timeout` 算的是兩次讀取之間的間隔，先送出資料就不會被切斷；拉長逾時只是把等待藏起來。
- **一次載入的記憶體跟著資料量走。** 示範裡多吃的記憶體約是檔案的 10～11 倍，有記憶體上限時，30 萬筆就 OutOfMemoryException。
- **看記憶體數字要分清楚「還在用」和「還沒回收」。** Server GC 在記憶體充足時可以整段匯出都不回收，峰值高不代表有洩漏。
- **連線斷了就該停手。** 把 `HttpContext.RequestAborted` 傳到每一次查詢，使用者關掉分頁，伺服器就不會繼續做白工。
- **串流送出 200 之後，錯誤只能用中斷連線來表達。** 例外吞掉的話，半份檔案看起來和完整的一樣。
- **要交給別人的檔案，在背景產好、核對筆數，再開放下載。** 寫到 `.tmp`、筆數相符才改名、失敗刪檔重試、同一人同時只能有一份。

如果你的後台也有一按就轉圈、逾時、或匯出時整個系統變慢的功能，問達工作室可以先量出它在不同資料量下的時間和記憶體，再依用途改成分批串流或背景產檔，讓資料變多之後也撐得住。

> 本文的示範程式、量測腳本、nginx 代理測試、中斷與出錯測試、背景產檔流程都在 Ubuntu 24.04 沙盒（.NET SDK 8.0.134、nginx 1.24.0）實際執行過，文中的程式碼與執行時相同，輸出為實際輸出或其節錄，數字未更動；伺服器紀錄只保留本文相關的行，nginx error.log 刪去了程序編號與 client、server、upstream、host 欄位。資料庫是依編號產生訂單的假類別（每 1,000 筆固定延遲 20 毫秒），所以時間的絕對值不代表任何真實資料庫；記憶體限制用 `DOTNET_GCHeapHardLimit` 模擬，容器記憶體上限 75% 的預設值與 nginx `proxy_read_timeout` 的定義取自官方文件，沒有用 Docker 驗證。每次執行的時間會有些微差異，例如原本的寫法 OutOfMemoryException 發生的位置，另一次是在 `StringBuilder.ToString()`。「還沒做、上線前要補的」一節與 Excel 列數上限沒有在本文執行。
