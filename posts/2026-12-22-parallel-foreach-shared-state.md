---
title: 分店上傳 20,000 筆，系統只寫進 19,990 筆，再跑一次又變 19,965：AI 把匯入改成 Parallel.ForEach，迴圈裡的 List、Dictionary 和 += 都不安全
date: 2026-12-22
category: AI 生成程式
summary: 匯入程式請 AI 加速，foreach 換成 Parallel.ForEach 後從 22 秒變 6 秒，但同一份檔案跑十次得到十個不同的筆數與金額，偶爾還在半夜拋出 InvalidOperationException。這篇用示範情境實際重現：怎麼用「同一份資料跑多次」和「並行度設 1」確認是並行問題、為什麼 List.Add、Dictionary 與 += 會掉資料，以及兩種修法和上線前的比對方式。文中 C# 程式都在 .NET 8 實際執行過。
---

匯入程式每晚把各分店上傳的銷售明細寫進系統，順便產生日報：總金額、各分店幾筆。資料越來越多，跑得越來越久，於是請 AI「讓它跑快一點」。

AI 的改法很乾脆：把 `foreach` 換成 `Parallel.ForEach`，同時跑 16 筆。測試時跑一次，從 22 秒變成 6 秒，筆數看起來差不多，就上線了。

一週後會計對帳，發現三件事：

- 分店上傳 20,000 筆，系統明細只有 19,990 筆
- 日報的總金額，和上傳檔自己加起來的金額不一樣
- 某幾天半夜匯入失敗，錯誤是 `InvalidOperationException`，早上重跑一次又「成功」了

以下的系統、分店代號、金額都是虛構的示範情境。文中的 C# 程式都在 Ubuntu 24.04 沙盒（2 核心、.NET SDK 8.0.134、執行階段 8.0.34）實際執行過，輸出與文中相同。

## 示範程式

示範資料是 20,000 筆固定亂數種子產生的明細，每筆是「序號、分店、單價、數量」。每筆的處理用 `Thread.Sleep(1)` 模擬查一次商品資料的等待，所以逐筆跑大約 22 秒。

```csharp
public record SaleLine(int No, string Store, decimal Subtotal);

public class ImportResult
{
    public List<SaleLine> Lines { get; set; } = new();
    public decimal Total { get; set; }
    public Dictionary<string, int> CountByStore { get; set; } = new();
}

// 每一筆的驗證與換算；Thread.Sleep(1) 模擬每筆都要查一次商品資料的等待時間
public static SaleLine Parse(string line)
{
    var f = line.Split(',');
    var price = decimal.Parse(f[2], CultureInfo.InvariantCulture);
    var qty = int.Parse(f[3]);
    Thread.Sleep(1);
    return new SaleLine(int.Parse(f[0]), f[1], price * qty);
}
```

原本的寫法一筆一筆來，結果放進同一個 `ImportResult`：

```csharp
// 原本的寫法：一筆一筆來
public static ImportResult Original(string[] lines)
{
    var result = new ImportResult();
    foreach (var line in lines)
    {
        var sale = Parse(line);
        result.Lines.Add(sale);
        result.Total += sale.Subtotal;
        result.CountByStore[sale.Store] = result.CountByStore.GetValueOrDefault(sale.Store) + 1;
    }
    return result;
}
```

AI 改過的版本，迴圈裡面一個字都沒動，只換了外面那一層：

```csharp
// AI 改的「加速版」：迴圈換成 Parallel.ForEach，其他照舊
public static ImportResult AiParallel(string[] lines, int maxDop = 16)
{
    var result = new ImportResult();
    var options = new ParallelOptions { MaxDegreeOfParallelism = maxDop };
    Parallel.ForEach(lines, options, line =>
    {
        var sale = Parse(line);
        result.Lines.Add(sale);                       // List<T> 不是執行緒安全
        result.Total += sale.Subtotal;                // 讀、加、寫三步，不是一步
        result.CountByStore[sale.Store] =             // Dictionary 同時寫入會壞掉
            result.CountByStore.GetValueOrDefault(sale.Store) + 1;
    });
    return result;
}
```

註解是為了這篇文章加的，AI 給的版本沒有這三行提醒。也就是說，從程式碼表面看不出任何異狀：能編譯、沒有警告、大部分時候也不會報錯。

## 第一步：同一份檔案，跑十次

資料問題（格式錯、編碼錯、某幾筆被規則擋掉）有一個特性：同一份檔案跑幾次，錯的都是同樣那幾筆。所以先做最便宜的檢查，同一份檔案連跑十次，每次都是新開的程式：

```figure caption="實際執行結果：同一份 20,000 筆的檔案，AI 版跑十次（第 5 次的錯誤訊息與第 3 次相同，以「同上」省略）" width="760"
<div style="font-family:var(--mono);font-size:13px;line-height:1.8;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="color:#8FA3AD">$ for i in $(seq 1 10); do printf "第 %2d 次  " $i; ./SalesImport ai; done</div>
<div>第&nbsp;&nbsp;1 次&nbsp;&nbsp;明細 <b style="color:#fff">19,990</b> 筆&nbsp;&nbsp;合計 60,802,348.5&nbsp;&nbsp;各店筆數加總 <b style="color:#fff">19,995</b>&nbsp;&nbsp;6.00 秒</div>
<div>第&nbsp;&nbsp;2 次&nbsp;&nbsp;明細 <b style="color:#fff">19,992</b> 筆&nbsp;&nbsp;合計 60,813,082.5&nbsp;&nbsp;各店筆數加總 <b style="color:#fff">19,997</b>&nbsp;&nbsp;6.03 秒</div>
<div style="background:rgba(176,58,46,.28);border-left:3px solid #B03A2E;margin:0 -12px;padding:0 9px;color:#fff">第&nbsp;&nbsp;3 次&nbsp;&nbsp;失敗：InvalidOperationException：Operations that change non-concurrent collections must have exclusive access. A concurrent update was performed on this collection and corrupted its state. The collection's state is no longer correct.</div>
<div>第&nbsp;&nbsp;4 次&nbsp;&nbsp;明細 19,965 筆&nbsp;&nbsp;合計 60,707,597.0&nbsp;&nbsp;各店筆數加總 19,995&nbsp;&nbsp;6.03 秒</div>
<div style="background:rgba(176,58,46,.28);border-left:3px solid #B03A2E;margin:0 -12px;padding:0 9px;color:#fff">第&nbsp;&nbsp;5 次&nbsp;&nbsp;失敗：InvalidOperationException：（同上）</div>
<div>第&nbsp;&nbsp;6 次&nbsp;&nbsp;明細 19,987 筆&nbsp;&nbsp;合計 60,819,131.0&nbsp;&nbsp;各店筆數加總 19,999&nbsp;&nbsp;6.19 秒</div>
<div>第&nbsp;&nbsp;7 次&nbsp;&nbsp;明細 19,991 筆&nbsp;&nbsp;合計 60,796,966.0&nbsp;&nbsp;各店筆數加總 19,993&nbsp;&nbsp;6.13 秒</div>
<div>第&nbsp;&nbsp;8 次&nbsp;&nbsp;明細 19,991 筆&nbsp;&nbsp;合計 60,824,670.0&nbsp;&nbsp;各店筆數加總 19,995&nbsp;&nbsp;6.22 秒</div>
<div>第&nbsp;&nbsp;9 次&nbsp;&nbsp;明細 19,976 筆&nbsp;&nbsp;合計 60,729,067.0&nbsp;&nbsp;各店筆數加總 19,995&nbsp;&nbsp;6.26 秒</div>
<div>第 10 次&nbsp;&nbsp;明細 19,969 筆&nbsp;&nbsp;合計 60,692,368.5&nbsp;&nbsp;各店筆數加總 19,992&nbsp;&nbsp;5.87 秒</div>
<div style="margin-top:10px;color:#8FA3AD">$ ./SalesImport original</div>
<div style="background:rgba(47,127,120,.30);border-left:3px solid #2F7F78;margin:0 -12px;padding:0 9px;color:#fff">明細 20,000 筆&nbsp;&nbsp;合計 60,866,626.0&nbsp;&nbsp;各店筆數加總 20,000&nbsp;&nbsp;21.95 秒</div>
</div>
```

十次裡有八次「成功」，但八個答案沒有一個相同，也沒有一個是對的；另外兩次直接失敗。這就是半夜失敗、早上重跑又「成功」的原因：重跑只是換了一個錯法。

還有一個更直接的線索：**同一次執行裡，數字自己對不起來**。第 1 次的明細是 19,990 筆，各店筆數加起來卻是 19,995。兩個數字來自同一個迴圈、同一批資料，照理一定相等；不相等，代表迴圈裡同時有好幾個人在寫，各自掉了不同的資料。

## 第二步：並行度設成 1，再跑一次

要確認是並行造成的，不需要改程式邏輯，只要把同時執行的數量設成 1：

```
$ ./SalesImport ai-dop1      # 同一個 AiParallel，MaxDegreeOfParallelism = 1
明細 20,000 筆  合計   60,866,626.0  各店筆數加總 20,000  22.03 秒
```

一次只跑一筆，結果就和原本的逐筆版完全一樣，時間也回到 22 秒。程式邏輯沒錯，錯在「同時」。

整個判斷流程整理如下：

```mermaid caption="資料對不上時，先分清楚是資料問題還是並行問題"
flowchart TB
    A["筆數或金額對不上"] --> B{"同一份資料跑多次<br/>結果都一樣？"}
    B -->|一樣| C["資料或規則問題<br/>逐筆比對<br/>找出被擋掉的那幾筆"]
    B -->|每次不同| D["把並行度設成 1 再跑"]
    D -->|結果正確| E["確定是並行問題"]
    D -->|還是不同| F["找其他隨時間變動的來源<br/>例如讀到正在寫入的資料"]
    E --> G["找出所有平行執行的區塊"]
    G --> H["逐一檢查：迴圈裡有沒有<br/>寫入迴圈外面的變數或集合"]
```

接手的程式不只一個地方平行化時，先用 grep 把所有平行區塊找出來（示範程式的實際輸出，第 108 行是註解）：

```
$ grep -rnE "Parallel\.(For|ForEach)|AsParallel|Task\.WhenAll|Task\.Run" --include=*.cs .
./Program.cs:108:    // AI 改的「加速版」：迴圈換成 Parallel.ForEach，其他照舊
./Program.cs:113:        Parallel.ForEach(lines, options, line =>
./Program.cs:129:        Parallel.ForEach(lines, new ParallelOptions { MaxDegreeOfParallelism = 16 }, line =>
./Program.cs:145:        var sales = lines.AsParallel().AsOrdered().WithDegreeOfParallelism(16).Select(Parse).ToList();
```

找到之後，每一個區塊只問一個問題：**迴圈裡面有沒有寫入迴圈外面宣告的東西？** 讀可以，寫就要停下來看。

## 為什麼這三行會掉資料

### `total += x` 是三個動作

`result.Total += sale.Subtotal` 看起來是一行，實際上是「讀出目前的值、加上去、寫回去」。兩個執行緒同時做，就會互相蓋掉：

```mermaid caption="示意：兩個執行緒同時加總，其中一筆被蓋掉（時序為說明用，不是實際紀錄）"
sequenceDiagram
    participant A as 執行緒 A（+50）
    participant T as Total
    participant B as 執行緒 B（+30）
    A->>T: 讀出 100
    B->>T: 讀出 100
    A->>T: 寫回 150
    B->>T: 寫回 130
    Note over T: 應該是 180，A 的 50 不見了
```

想用 `Interlocked.Add` 解決的話，會先撞到另一件事：它只支援 `int` 和 `long`，沒有 `decimal` 的版本。實際編譯的結果：

```
error CS1503: Argument 1: cannot convert from 'ref decimal' to 'ref int'
error CS1503: Argument 2: cannot convert from 'decimal' to 'int'
```

金額要嘛改用「以分為單位的 `long`」，要嘛用 lock，要嘛乾脆不要在平行區塊裡加總（後面的修法二）。

### `List<T>.Add` 也是好幾個動作

`Add` 內部要把資料放進陣列的下一格、再把筆數加一。兩個執行緒同時拿到同一格，其中一筆就被蓋掉，筆數也可能少加。官方文件對 `List<T>` 的說明是：多個執行緒同時讀沒問題，但只要有寫入，就要自己同步。陣列容量不夠、要擴充的那一刻，也可能直接拋出例外；本文的執行沒有遇到這種情況。

### `Dictionary` 同時寫入：.NET 8 會發現並拋例外

各店筆數是「讀出目前的數字、加一、寫回去」，同樣會掉；更嚴重的是 `Dictionary` 內部結構可能被改壞。.NET 8 偵測到這種情況會丟出上面那個 `InvalidOperationException`，訊息直接寫明「A concurrent update was performed on this collection」。看到這句，幾乎就能確定是並行寫入。

較舊的 .NET Framework 沒有這個偵測，常見的症狀是程式卡在 `Dictionary` 裡、CPU 吃滿不動；這點本文沒有在 .NET Framework 上實際執行，是依常見案例整理，請自行確認。

同一類問題還有：共用同一個 `Random`、`StringBuilder`，或在平行區塊裡共用同一個資料庫連線、同一個 EF Core `DbContext`。`DbContext` 也不是執行緒安全的，這部分本文沒有實際執行。

## 兩種修法

### 修法一：共用的部分包進 lock

最小的改動是把「寫入共用結果」的三行包進 `lock`，慢的 `Parse` 留在外面：

```csharp
// 修法一：共用的部分全部包進 lock（Parse 在 lock 外面，才有加速）
public static ImportResult WithLock(string[] lines)
{
    var result = new ImportResult();
    var gate = new object();
    Parallel.ForEach(lines, new ParallelOptions { MaxDegreeOfParallelism = 16 }, line =>
    {
        var sale = Parse(line);
        lock (gate)
        {
            result.Lines.Add(sale);
            result.Total += sale.Subtotal;
            result.CountByStore[sale.Store] = result.CountByStore.GetValueOrDefault(sale.Store) + 1;
        }
    });
    return result;
}
```

如果把 `Parse` 也包進 lock，就等於又變回一次一筆，平行化白做了。

### 修法二：平行只負責「算」，加總回到單一執行緒

更好維護的做法，是讓平行的部分只做「讀輸入、回傳結果」，不碰任何共用的東西；收集、加總、分組都在平行結束之後，由單一執行緒做：

```csharp
// 修法二：平行只負責「算」，加總回到單一執行緒
public static ImportResult ComputeThenSum(string[] lines)
{
    var sales = lines.AsParallel().AsOrdered().WithDegreeOfParallelism(16).Select(Parse).ToList();
    return new ImportResult
    {
        Lines = sales,
        Total = sales.Sum(s => s.Subtotal),
        CountByStore = sales.GroupBy(s => s.Store).ToDictionary(g => g.Key, g => g.Count())
    };
}
```

這個寫法沒有任何 lock，也沒有要記得「哪裡要同步」，之後的人改加總規則時不會不小心踩到。`AsOrdered()` 讓結果維持原本檔案的順序，下面會看到這件事有多重要。

## 上線前：拿逐筆版當標準答案，比對 20 次

這次的教訓是「跑一次、看起來差不多」不算測試。示範程式加了一個檢查模式：逐筆版跑一次當標準答案，新版本跑 N 次，逐項比筆數、金額、各店筆數，再比明細順序：

```csharp
var expected = Import.Original(lines);
int same = 0, orderOnly = 0, wrong = 0, failed = 0;
for (int t = 0; t < times; t++)
{
    try
    {
        var r = run(lines);
        bool numbersOk = r.Lines.Count == expected.Lines.Count && r.Total == expected.Total
            && r.CountByStore.Count == expected.CountByStore.Count
            && r.CountByStore.All(kv => expected.CountByStore.GetValueOrDefault(kv.Key) == kv.Value);
        bool orderOk = numbersOk && r.Lines.Select(x => x.No).SequenceEqual(expected.Lines.Select(x => x.No));
        if (orderOk) same++; else if (numbersOk) orderOnly++; else wrong++;
    }
    catch { failed++; }
}
```

```figure caption="實際執行結果：四種寫法各比對 20 次；耗時是另外新開程式各跑一次的結果" width="720"
<div style="font-family:var(--sans);font-size:15px;color:#1B2B3A;background:#F7F5F0;border-radius:10px;padding:20px 22px">
<table style="width:100%;margin:0;border-collapse:collapse;font-family:var(--sans);line-height:1.4;font-variant-numeric:tabular-nums">
<thead><tr style="text-align:left;border-bottom:2px solid #1B2B3A">
<th style="padding:8px 6px">寫法</th><th style="padding:8px 6px;text-align:right">完全一致</th><th style="padding:8px 6px;text-align:right">只差順序</th><th style="padding:8px 6px;text-align:right">數字錯</th><th style="padding:8px 6px;text-align:right">例外</th><th style="padding:8px 6px;text-align:right">耗時</th></tr></thead>
<tbody>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(176,58,46,.10)"><td style="padding:8px 6px">AI 版（同時 16）</td><td style="padding:8px 6px;text-align:right">0</td><td style="padding:8px 6px;text-align:right">0</td><td style="padding:8px 6px;text-align:right;color:#B03A2E;font-weight:700">19</td><td style="padding:8px 6px;text-align:right;color:#B03A2E;font-weight:700">1</td><td style="padding:8px 6px;text-align:right">約 6 秒</td></tr>
<tr style="border-bottom:1px solid #D9D4C7"><td style="padding:8px 6px">AI 版（同時 1）</td><td style="padding:8px 6px;text-align:right">20</td><td style="padding:8px 6px;text-align:right">0</td><td style="padding:8px 6px;text-align:right">0</td><td style="padding:8px 6px;text-align:right">0</td><td style="padding:8px 6px;text-align:right;color:#9A6B12;font-weight:700">22.03 秒</td></tr>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(217,164,65,.14)"><td style="padding:8px 6px">修法一：lock</td><td style="padding:8px 6px;text-align:right">0</td><td style="padding:8px 6px;text-align:right;color:#9A6B12;font-weight:700">20</td><td style="padding:8px 6px;text-align:right">0</td><td style="padding:8px 6px;text-align:right">0</td><td style="padding:8px 6px;text-align:right">5.86 秒</td></tr>
<tr style="background:rgba(47,127,120,.14)"><td style="padding:8px 6px;font-weight:700">修法二：平行算、單一收</td><td style="padding:8px 6px;text-align:right;color:#2F7F78;font-weight:700">20</td><td style="padding:8px 6px;text-align:right">0</td><td style="padding:8px 6px;text-align:right">0</td><td style="padding:8px 6px;text-align:right">0</td><td style="padding:8px 6px;text-align:right">6.49 秒</td></tr>
</tbody></table>
<div style="margin-top:12px;font-size:13px;color:#5A6B73">標準答案：逐筆版 20,000 筆、合計 60,866,626.0、21.95 秒。AI 版耗時取自前面十次執行（5.87～6.26 秒）。</div>
</div>
```

lock 版的數字 20 次全對，但明細順序 20 次都和原本不同。如果後面的步驟有用到順序，例如依序編流水號、輸出檔案給分店比對、或「同一張單的第二筆覆蓋第一筆」這種規則，lock 版就會帶來新的問題；修法二的 `AsOrdered()` 則讓順序和原本一致。

修正後的結構：

```mermaid caption="修正後的匯入：平行的部分不碰共用狀態，收集與加總在平行結束後才做"
flowchart TB
    A["分店上傳檔<br/>20,000 筆"] --> B["平行處理每一筆<br/>只讀輸入、回傳結果"]
    B --> C["依原順序收集<br/>AsOrdered + ToList"]
    C --> D["單一執行緒<br/>加總、各店筆數、寫入"]
    D --> E["上線前：與逐筆版<br/>比對 20 次"]
```

## 學到什麼

- **同一份資料跑多次，結果不同，先懷疑並行。** 資料問題每次錯得一樣；並行問題每次錯得不一樣。
- **同一次執行的數字自己對不起來，是很強的訊號。** 明細 19,990 筆、各店加總 19,995 筆，來自同一個迴圈卻不相等。
- **並行度設 1 是最便宜的確認方法。** 不改邏輯，結果變正確，就確定錯在「同時」。
- **平行區塊裡不寫共用的變數與集合。** 讓平行只負責算、回傳結果，收集與加總回到單一執行緒，比到處加 lock 好維護。
- **「重跑就好了」不是修好了。** 偶發的例外和每天不同的筆數，常常是同一個原因。
- **AI 改的加速，要用同一份資料和原本的版本比對多次再上線。** 跑一次、筆數差不多，什麼都證明不了。

如果你的系統也有「重跑就正常」「每天差幾筆、差的還不一樣」的狀況，問達工作室可以先用同一份資料重現、確認是不是並行造成的，再把平行區塊改成不碰共用狀態的寫法，並留下一支上線前能重複執行的比對程式。

> 本文的示範資料、逐筆版、AI 版、兩種修法、比對模式與 grep，都在 Ubuntu 24.04 沙盒（2 核心、.NET SDK 8.0.134、執行階段 8.0.34）實際執行過，文中的輸出與實際輸出相同；十次執行與比對結果圖是把實際輸出重排成圖片，數字未更動。十次執行的結果是三輪實際執行中的第一輪，三輪 30 次共失敗 3 次，每輪的錯誤筆數都不同，並行問題每次執行結果本來就不會一樣，自行執行時數字會和文中不同；文中的 `./SalesImport` 指建置輸出的執行檔。`Thread.Sleep(1)` 是模擬每筆查詢的等待；加速幅度會依每筆實際花在等待還是計算上而不同，在 CPU 計算為主的情況下，2 核心沙盒的加速很有限。`Interlocked.Add` 不支援 `decimal` 有實際編譯確認；`List<T>` 擴充容量時拋例外、.NET Framework 的 `Dictionary` 並行寫入卡住、EF Core `DbContext` 不可共用，都沒有在本文環境執行。
