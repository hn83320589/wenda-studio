---
title: 貨態同步跑到一半，開始出現 Cannot assign requested address，隔天重跑又正常：每查一筆就 new 一個 HttpClient 的代價
date: 2026-12-10
category: 接手舊系統
summary: 串接外部 API 的程式，平常好好的，量一大就連不上，重跑又正常。這篇用一個示範情境重現問題：每次 new 一個 HttpClient 用完就 Dispose，會留下一大堆 TIME_WAIT 連線把埠號用光；改成共用之後，還要設定連線壽命，才跟得上對方換主機。文中 C# 都實際執行過。
---

早上打開後台，前一晚的貨態同步紀錄有一大片紅字：

```text
HttpRequestException: Cannot assign requested address (api.logistics.test:5080)
```

前面幾萬筆都成功，後面開始一筆接一筆失敗。物流商說他們的 API 整晚都正常。早上手動按一次重跑，全部成功。

這套後台是接手來的。每天晚上，它會把「還沒送達」的貨件拿去向物流商查一次貨態。平常一晚幾千筆，從來沒出過事；這次檔期過後，未送達的貨件變成好幾萬筆，加上前一陣子有人把同步改成平行查詢、想讓它跑快一點，問題就冒出來了。

這種「量一大就壞、重跑又好」的錯誤，很容易被當成對方主機不穩，加個重試就結案。這篇示範怎麼確認問題其實在自己這一端，以及修好之後還要注意的第二個坑。

以下的系統、物流商、網址、筆數與錯誤時間都是虛構的示範情境。文中的 C# 程式都在 Ubuntu 24.04、.NET SDK 8.0.134 實際執行過，輸出與文中相同。

## 先看錯誤訊息在說什麼

`Cannot assign requested address` 是 Linux 回給程式的錯誤（`EADDRNOTAVAIL`），意思是：**要開一條新連線時，本機找不到可用的來源埠號。** 錯誤發生在連線建立之前，請求根本沒送出去，所以物流商那邊的紀錄當然一切正常。

每條 TCP 連線都要占用一個本機的來源埠號。Linux 預設可用的範圍是 32768 到 60999，大約兩萬八千個。照理說，同時開著的連線不可能有這麼多，那埠號是被誰占走的？

答案是 `TIME_WAIT`。TCP 連線關閉時，**先關閉的那一方**要讓這個連線在 `TIME_WAIT` 狀態停留一段時間（Linux 是 60 秒），確保網路上殘留的封包不會被誤認成下一條連線的資料。停留期間，這個埠號不能拿來連同一個目的地。

所以，如果程式每查一筆就開一條新連線、用完就關掉，每一筆都會留下一個 60 秒的 `TIME_WAIT`。查得夠快、夠多，埠號就會被用光；停下來等一分鐘，它們自然消失，重跑又正常。和這次的症狀完全吻合。

## 在沙盒裡重現：1,000 筆之後全部失敗

先用一支示範程式重現。示範的物流 API 是本機的 ASP.NET Core 小程式，用 `/etc/hosts` 把 `api.logistics.test` 指到 `127.0.0.2`。

接手的程式是這樣寫的：

```csharp
// 舊程式：每次查詢都建立一個 HttpClient、用完就 Dispose
static class TrackingOld
{
    public static async Task<string> GetStatusAsync(string baseUrl, string no)
    {
        using var client = new HttpClient();
        return await client.GetStringAsync($"{baseUrl}/track/{no}");
    }
}
```

看起來很規矩：`HttpClient` 實作了 `IDisposable`，用 `using` 包起來、用完就釋放，是很多人學 C# 時養成的好習慣。問題就出在這個「好習慣」：`Dispose` 會把底下的連線一起關掉，而且是我們這一端先關，`TIME_WAIT` 就留在我們的主機上。

測試的主程式依序查 3,000 筆，失敗時印出前三筆的錯誤（以下為節錄）：

```csharp
for (int i = 1; i <= count; i++)
{
    try
    {
        var no = $"T{i:D6}";
        var json = mode switch
        {
            "old" => await TrackingOld.GetStatusAsync(baseUrl, no),
            "shared" => await TrackingShared.GetStatusAsync(baseUrl, no),
            _ => await TrackingFinal.GetStatusAsync(baseUrl, no),
        };
        ok++;
    }
    catch (Exception ex)
    {
        fail++;
        if (fail <= 3) Console.WriteLine($"第 {i} 筆失敗：{ex.GetType().Name}: {ex.Message}");
    }
}
Console.WriteLine($"{mode}：{count} 筆，成功 {ok}、失敗 {fail}，耗時 {sw.Elapsed.TotalSeconds:F1} 秒");
```

要在沙盒裡重現幾萬筆的情況太花時間，所以先把可用的埠號縮小到 1,000 個（50000 到 50999）；另外，Linux 對本機（loopback）連線預設允許重用 `TIME_WAIT` 的埠號，示範的 API 剛好在本機，所以也把這個重用關掉，讓行為接近連到外部主機的情況：

```text
$ sysctl -w net.ipv4.ip_local_port_range="50000 50999"
$ sysctl -w net.ipv4.tcp_tw_reuse=0
```

然後執行舊程式，再用 `ss` 依目的地統計 `TIME_WAIT`：

```figure caption="實際執行結果：可用埠號只有 1,000 個時，第 1,001 筆開始全部失敗；1,000 個 TIME_WAIT 全部指向同一個目的地" width="720"
<div style="font-family:var(--mono);font-size:14px;line-height:1.85;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="white-space:pre;color:#8FA3AD">$ dotnet run -- old 3000</div>
<div style="white-space:pre;background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">第 1001 筆失敗：HttpRequestException: Cannot assign requested
  address (api.logistics.test:5080)</div>
<div style="white-space:pre;color:#C9D6DB">第 1002 筆失敗：（同上）</div>
<div style="white-space:pre;color:#C9D6DB">第 1003 筆失敗：（同上）</div>
<div style="white-space:pre;color:#fff">old：3000 筆，成功 1000、<span style="color:#FF9C8F">失敗 2000</span>，耗時 1.8 秒</div>
<div style="height:10px"></div>
<div style="white-space:pre;color:#8FA3AD">$ ss -tan state time-wait | awk 'NR>1 {print $4}' \
    | sort | uniq -c | sort -rn | head -3</div>
<div style="white-space:pre;background:rgba(201,134,31,.22);border-left:3px solid #C9861F;margin:0 -12px;padding:0 9px;color:#fff">   1000 127.0.0.2:5080</div>
</div>
```

（第 1002、1003 筆的錯誤訊息和第 1001 筆相同，圖中以「同上」表示；錯誤訊息與 `ss` 指令因為太長，在圖中換行。）

剛好 1,000 筆成功，第 1,001 筆開始全部失敗，留下 1,000 個 `TIME_WAIT`，全部指向物流 API。過了 30 多秒再看，還是 1,000 個；過了一分多鐘再看，變成 0 個，這時再跑 500 筆，全部成功。這就是「隔天重跑又正常」的原因：不需要重開任何東西，只要等它們過期。

在正式主機上，可用埠號是兩萬八千個左右，不是 1,000 個。粗略估算，要對**同一個目的地**每秒開超過 470 條新連線（28,232 ÷ 60），才會在 60 秒內把埠號用完。依序一筆一筆查，加上網路延遲，通常到不了這個速度；改成平行查詢之後就很有可能，這也是為什麼這個問題在「改成平行」之後才出現。這個數字只是估算，實際門檻還會受作業系統設定與其他連線影響；Windows 的預設值也不一樣，本文沒有在 Windows 上執行。

## 現場怎麼確認是這個問題

遇到類似症狀，不用先讀程式，兩個指令就能確認方向：

1. **在出錯的主機上數 `TIME_WAIT`，並依目的地分組**（上圖的 `ss` 指令）。如果某一個目的地有成千上萬個，幾乎可以確定是「每次開新連線、用完就關」。
2. **在程式碼裡找出所有 `new HttpClient(`**，看它放在哪裡。

第二步用 `grep` 就夠了。下面是在一個示範專案裡執行的結果：

```text
$ grep -rn --include="*.cs" "new HttpClient(" .
./Jobs/ExchangeRateJob.cs:3:    private static readonly HttpClient Http = new HttpClient();
./Services/LogisticsService.cs:5:        using (var client = new HttpClient())
./Services/SmsService.cs:5:        var client = new HttpClient();
```

三個結果，三種情況：

- `ExchangeRateJob` 放在 `static readonly` 欄位，整個程式只建一次，這是對的。
- `LogisticsService` 在方法裡建立、用 `using` 包起來，就是本文的問題寫法。
- `SmsService` 在方法裡建立、**沒有** Dispose。這種寫法不會立刻留下 `TIME_WAIT`，但一樣是每次開一條新連線，而且連線會一直開著。實際用示範程式這樣查 500 筆，查完後去看，有 500 條連線還開在 `ESTABLISHED` 狀態，各占一個埠號；程式結束後，這 500 條才關掉、變成 `TIME_WAIT`。

搜尋結果只要出現「在方法裡 new」，不管有沒有 Dispose，都值得改。

## 修正一：整個程式共用一個 HttpClient

`HttpClient` 本身就是設計來重複使用的：它內部有連線池，同一個目的地的連線用完會留著給下一個請求，而且可以同時被多個執行緒使用。所以修正方式是**只建立一次**：

```csharp
// 修正一：整個程式共用同一個 HttpClient
static class TrackingShared
{
    static readonly HttpClient client = new HttpClient();
    public static Task<string> GetStatusAsync(string baseUrl, string no)
        => client.GetStringAsync($"{baseUrl}/track/{no}");
}
```

兩種寫法的差別：

```mermaid caption="每次 new：每一筆都要建立連線、用完由我方關閉，留下 60 秒的 TIME_WAIT；共用：連線留在連線池裡，下一筆直接沿用"
flowchart TB
    subgraph B["共用一個 HttpClient"]
        direction TB
        B1["第 1 筆：建立連線、查詢"] --> B2["連線放回連線池"]
        B2 --> B3["第 2 筆起：直接沿用"] --> B4["整批只用 1 條連線"]
    end
    subgraph A["每次 new HttpClient"]
        direction TB
        A1["第 1 筆：建立連線、查詢"] --> A2["Dispose：我方先關<br/>留下 TIME_WAIT 60 秒"]
        A2 --> A3["第 2 筆：再建立一條、查詢"] --> A4["Dispose：再留下一個<br/>每筆占住 1 個埠號"]
    end
    style A2 fill:#F6D5CF,stroke:#B03A2E
    style A4 fill:#F6D5CF,stroke:#B03A2E
    style B4 fill:#DCEAE7,stroke:#2F7F78
```

同樣在只有 1,000 個埠號的沙盒裡跑 3,000 筆：

```text
$ dotnet run -- shared 3000
shared：3000 筆，成功 3000、失敗 0，耗時 0.5 秒
$ ss -tan state time-wait '( dport = :5080 )' | tail -n +2 | wc -l
1
```

3,000 筆全部成功，只留下 1 個 `TIME_WAIT`：整個過程只用了一條連線，程式結束時關掉它。耗時從 1.8 秒變成 0.5 秒，不過這是本機連線的數字；連到外部主機、而且是 HTTPS 時，每條新連線都要多做一次 TCP 與 TLS 握手，省下來的時間通常更明顯，實際差多少要看網路狀況，本文沒有量測。

## 修正二：共用之後，對方換主機你卻還連舊的

改成共用、部署上線，同步再也沒出錯。過了一陣子，物流商通知：API 要搬到新主機，網址不變，DNS 會在某天改指到新的 IP，舊主機保留一週後關閉。

DNS 改完的隔天，物流商說新主機上看不到我們的查詢，全部還打在舊主機上。原因是：**共用的 `HttpClient` 只有在建立新連線時才會查 DNS。** 連線一直有人用、一直沒斷，就會一直連在舊的 IP 上。如果沒人發現，一週後舊主機關閉，同步又會開始失敗。

這也可以在沙盒裡重現：準備兩台示範 API（舊主機 A 在 `127.0.0.2`，新主機 B 在 `127.0.0.3`），程式每秒查一次，在第 5.5 秒把 `/etc/hosts` 改指到新主機。

`.NET` 的做法是用 `SocketsHttpHandler` 設定 `PooledConnectionLifetime`：連線最多使用多久，時間到了就不再沿用，下一個請求重新建立連線，也就會重新查 DNS。示範用 10 秒，方便觀察：

```csharp
var client = fixedLifetime
    ? new HttpClient(new SocketsHttpHandler { PooledConnectionLifetime = TimeSpan.FromSeconds(10) })
    : new HttpClient();
```

```figure caption="實際執行結果（節錄）：預設設定在 DNS 改指之後，20 秒內每一次都還連到舊主機；設定連線最多用 10 秒之後，第 10 秒起換到新主機" width="720"
<div style="font-family:var(--mono);font-size:14px;line-height:1.8;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left;display:flex;gap:28px">
<div style="flex:1">
<div style="font-family:var(--sans);color:#8FA3AD;margin-bottom:6px">預設 new HttpClient()</div>
<div style="white-space:pre">  0.1s  舊主機 A</div>
<div style="white-space:pre">  5.1s  舊主機 A</div>
<div style="white-space:pre;color:#E9B85C;font-family:var(--sans);font-size:13px;padding:2px 0">── 5.5s DNS 改指新主機 B ──</div>
<div style="white-space:pre;background:rgba(176,58,46,.38);margin:0 -8px;padding:0 8px;color:#fff">  6.1s  舊主機 A</div>
<div style="white-space:pre;background:rgba(176,58,46,.38);margin:0 -8px;padding:0 8px;color:#fff">  9.1s  舊主機 A</div>
<div style="white-space:pre;background:rgba(176,58,46,.38);margin:0 -8px;padding:0 8px;color:#fff"> 10.1s  舊主機 A</div>
<div style="white-space:pre;background:rgba(176,58,46,.38);margin:0 -8px;padding:0 8px;color:#fff"> 11.1s  舊主機 A</div>
<div style="white-space:pre;background:rgba(176,58,46,.38);margin:0 -8px;padding:0 8px;color:#fff"> 19.1s  舊主機 A</div>
</div>
<div style="flex:1">
<div style="font-family:var(--sans);color:#8FA3AD;margin-bottom:6px">PooledConnectionLifetime = 10 秒</div>
<div style="white-space:pre">  0.1s  舊主機 A</div>
<div style="white-space:pre">  5.1s  舊主機 A</div>
<div style="white-space:pre;color:#E9B85C;font-family:var(--sans);font-size:13px;padding:2px 0">── 5.5s DNS 改指新主機 B ──</div>
<div style="white-space:pre">  6.1s  舊主機 A</div>
<div style="white-space:pre">  9.1s  舊主機 A</div>
<div style="white-space:pre;background:rgba(47,127,120,.35);margin:0 -8px;padding:0 8px;color:#fff"> 10.1s  新主機 B</div>
<div style="white-space:pre;background:rgba(47,127,120,.35);margin:0 -8px;padding:0 8px;color:#fff"> 11.1s  新主機 B</div>
<div style="white-space:pre;background:rgba(47,127,120,.35);margin:0 -8px;padding:0 8px;color:#fff"> 19.1s  新主機 B</div>
</div>
</div>
```

（每秒一筆、共 20 筆，圖中只列出部分時間點；未列出的時間點，結果與前後相同。）

右邊在 10.1 秒換到新主機：第一條連線在 0.1 秒左右建立，用滿 10 秒後被淘汰，下一個請求重新查 DNS。左邊在整整 20 秒的示範裡，一次都沒有換過去。

正式環境不需要設成 10 秒。Microsoft 官方文件的範例用 15 分鐘，並建議依「對方的 DNS 可能多久變更一次」來決定。15 分鐘換一次連線，多出來的握手成本幾乎可以忽略，又能確保搬家後最多 15 分鐘就跟上。

最後採用的寫法，順便把逾時設短一點（`HttpClient` 預設的逾時是 100 秒，物流 API 卡住時，每一筆都要等很久才失敗）：

```csharp
// 修正二：共用，而且連線最多用 15 分鐘就換新，讓 DNS 變更跟得上
static class TrackingFinal
{
    static readonly HttpClient client = new HttpClient(new SocketsHttpHandler
    {
        PooledConnectionLifetime = TimeSpan.FromMinutes(15),
    })
    {
        Timeout = TimeSpan.FromSeconds(10),
    };

    public static Task<string> GetStatusAsync(string baseUrl, string no)
        => client.GetStringAsync($"{baseUrl}/track/{no}");
}
```

在同樣只有 1,000 個埠號的沙盒裡跑 3,000 筆，結果和修正一相同：

```text
$ dotnet run -- final 3000
final：3000 筆，成功 3000、失敗 0，耗時 0.5 秒
```

## 如果是 ASP.NET Core 專案

ASP.NET Core 專案可以交給內建的 `IHttpClientFactory` 管理連線，不用自己寫 `static` 欄位。下面是一個「具型別的用戶端」（typed client）寫法：

```csharp
// ASP.NET Core 專案：交給 IHttpClientFactory 管理連線
var builder = WebApplication.CreateBuilder(args);
builder.Logging.ClearProviders();
builder.Services.AddHttpClient<LogisticsClient>(c =>
{
    c.BaseAddress = new Uri("http://api.logistics.test:5080");
    c.Timeout = TimeSpan.FromSeconds(10);
});

var app = builder.Build();
app.MapGet("/shipments/{no}", (string no, LogisticsClient api) => api.GetStatusAsync(no));
app.Run();

public class LogisticsClient(HttpClient http)
{
    public Task<string> GetStatusAsync(string no) => http.GetStringAsync($"/track/{no}");
}
```

這段程式在沙盒裡實際執行過：透過它查了 201 筆，連到物流 API 的連線始終只有 1 條。依官方文件，`IHttpClientFactory` 預設每 2 分鐘輪替一次底層的連線處理器，DNS 變更也會被跟上；這個輪替行為本文沒有另外驗證。官方文件也提醒，`LogisticsClient` 這類 typed client 不要放進 singleton 的服務裡長期持有，否則它拿到的 `HttpClient` 會被一直留住，又回到修正二要處理的問題。

## 整個排查流程

```mermaid caption="從「量大就連不上」到修正完成的排查順序"
flowchart TB
    S["症狀：量大時連線失敗<br/>停一陣子、重跑又正常"] --> M["讀錯誤訊息<br/>Cannot assign requested address"]
    M --> T["在出錯主機數 TIME_WAIT<br/>依目的地分組"]
    T --> Q{"某個目的地<br/>特別多？"}
    Q -- 否 --> O["往其他方向查：<br/>對方限流、DNS、網路設備"]
    Q -- 是 --> G["grep 找出所有<br/>new HttpClient<br/>標出在方法裡建立的"]
    G --> F1["修正一：改成共用"]
    F1 --> F2["修正二：<br/>設定連線壽命與逾時"]
    F2 --> V["用相同筆數重跑<br/>確認失敗 0、TIME_WAIT 只剩個位數"]
    style T fill:#DCEAE7,stroke:#2F7F78
    style F2 fill:#DCEAE7,stroke:#2F7F78
```

## 結論

「量一大就壞、重跑又好」的問題，最容易被當成偶發的網路不穩，用重試蓋過去。這次的根本原因在自己這一端：

- **先讀懂錯誤訊息。** `Cannot assign requested address` 說的是本機沒有埠號可用，請求根本沒送出去，和對方主機穩不穩無關。
- **數 `TIME_WAIT`，依目的地分組。** 某個目的地有成千上萬個，就去找「每次開新連線、用完就關」的程式。
- **`HttpClient` 建一次、一直用。** 在方法裡 `new`，不管有沒有 Dispose，量大時都會出事。
- **共用之後，設定連線壽命。** 不然對方換主機、換 IP，你的程式會一直連在舊的地方，直到舊主機關掉那天才發現。
- **修完用同樣的量重跑一次。** 失敗數歸零、`TIME_WAIT` 只剩個位數，才算修好。

如果你手上的系統也有「量大才壞、重跑又好」的毛病，問達工作室可以先在出錯的主機和程式碼裡把原因找出來，再決定要改哪裡。

> 本文的 C# 程式（舊寫法、修正一、修正二、不 Dispose 的寫法、DNS 改指示範、`IHttpClientFactory` 寫法）都在 Ubuntu 24.04、.NET SDK 8.0.134 實際執行過，示範的物流 API 是本機的 ASP.NET Core 程式；文中的執行結果、`ss` 與 `grep` 的輸出都與實際輸出相同，執行結果圖是把終端機輸出重排成圖片，節錄的地方有標註。重現時把可用埠號縮小到 1,000 個、並關閉本機連線的 `TIME_WAIT` 重用，正式主機的數字會不同。`IHttpClientFactory` 預設 2 分鐘輪替處理器、`HttpClient` 預設逾時 100 秒、官方範例的 15 分鐘連線壽命，都是依 Microsoft 官方文件，本文沒有另外驗證；Windows 上的行為與預設值本文沒有執行。
