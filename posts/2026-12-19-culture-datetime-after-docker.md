---
title: 搬進 Docker 後舊訂單一讀就 FormatException，補上 LANG 不報錯了，下午的訂單卻變成凌晨：存檔的時間別跟著地區設定走
date: 2026-12-19
category: 部署與環境
summary: 一支 .NET 程式從舊主機搬進 Linux 容器，舊訂單開始讀取失敗；補上 LANG=zh_TW.UTF-8 之後錯誤消失，下午的訂單卻被讀成凌晨；改在程式裡指定 zh-TW，換到精簡映像檔又直接起不來。這篇用一個示範情境把三種情況實際重現，說明原因、怎麼找出程式裡有問題的地方，以及怎麼轉換已經存進去的三種格式。程式都實際執行過。
---

週六晚上，一個小型網購後台從舊主機搬進 Linux 的 Docker 容器。程式沒改一行，隔天早上出貨排程的 log 出現一整排：

```text
The string '2026/11/28 下午 02:40:10' was not recognized as a valid DateTime. There is an unknown word starting at index '11'.
```

負責的工程師查了一下，判斷是「容器裡沒有中文地區設定」，在 Dockerfile 加上 `ENV LANG=zh_TW.UTF-8` 重新部署。錯誤不見了，報表上的星期也從 `Saturday` 變回「星期六」，看起來修好了。

兩天後客服反映：下午兩點多下的訂單，被排進了上午那一批出貨。後台的時間欄寫著 `2026/12/6 2:20:00`，沒有人看得出這是上午還是下午。

這篇整理這類問題最常踩到的三個坑：

1. **容器沒設 LANG：日期變成美式、舊資料讀不回來**
2. **補上 LANG=zh_TW.UTF-8：不報錯了，下午卻變成凌晨**
3. **在程式裡寫死 zh-TW：時間一樣沒有下午，換到精簡映像檔還直接起不來**

以下的系統名稱、訂單、時間都是虛構的示範情境，資料縮成幾筆方便看。程式在 Ubuntu 24.04 沙盒以 .NET 8 實際執行；沙盒裡沒有 Docker，容器的差異用環境變數模擬（下面會說明怎麼對應）。

## 示範程式：時間存成字串，讀回來再轉

這個後台早期把訂單時間存在文字欄位裡。下面這支小程式保留了原本的寫法：存檔時把 `DateTime` 直接放進字串，讀回來用 `DateTime.Parse`，兩邊都沒有指定格式。

```csharp
// 原本的寫法：訂單時間存成字串、讀回來再轉，全部跟著「目前的文化設定」走
using System.Globalization;

var appCulture = Environment.GetEnvironmentVariable("APP_CULTURE");   // 坑三才加上的設定
if (!string.IsNullOrEmpty(appCulture))
    CultureInfo.DefaultThreadCurrentCulture = CultureInfo.CurrentCulture = new CultureInfo(appCulture);

var file = args[0];
var createdAt = DateTime.ParseExact(args[3], "yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture); // 模擬「現在」

// 1. 新訂單：時間直接放進字串存檔
File.AppendAllText(file, $"{args[1]},{args[2]},{createdAt}\n");

// 2. 出貨排程：讀回所有訂單
Console.WriteLine($"文化設定：[{CultureInfo.CurrentCulture.Name}]");
foreach (var c in File.ReadAllLines(file).Select(l => l.Split(',')))
{
    try
    {
        var at = DateTime.Parse(c[2]);
        Console.WriteLine($"  {c[0]}  存的是「{c[2]}」→ 讀回 {at:yyyy-MM-dd HH:mm}  {at:dddd}");
    }
    catch (FormatException ex)
    {
        Console.WriteLine($"  {c[0]}  讀取失敗：{ex.Message}");
    }
}
```

`orders.csv` 一開始有 3 筆舊主機寫入的訂單，格式是「年/月/日 上午或下午 時:分:秒」：

```text
A1001,王小明,2026/11/28 上午 09:15:00
A1002,陳美玲,2026/11/28 下午 02:40:10
A1003,林志強,2026/11/29 下午 08:05:33
```

> 這 3 筆是依繁體中文 Windows 常見的時間格式建立的示範資料。本文沙盒沒有 Windows，舊主機實際會寫出什麼格式，要看那台機器的地區設定，請以自己的資料為準。

.NET 在 Linux 上依 `LANG`（或 `LC_ALL`）決定 `CultureInfo.CurrentCulture`。容器的映像檔通常沒有設定 `LANG`，所以下面用「不設 `LANG`」模擬新容器，用 `LANG=zh_TW.UTF-8` 模擬補上設定之後，用 `DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1` 模擬沒有文化資料的精簡映像檔。三次依序寫進同一個檔案：

```figure caption="實際執行結果：同一支程式、同一個檔案，換三種環境各跑一次（較長的錯誤訊息以 … 省略，例外的堆疊沒有列出）" width="720"
<div style="font-family:var(--mono);font-size:12.5px;line-height:1.7;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:16px 20px;text-align:left">
<div style="color:#8FA3AD">$ dotnet Legacy.dll orders.csv A1101 張雅婷 "2026-12-05 15:04:05"　　# 不設 LANG</div>
<div>文化設定：[]</div>
<div style="background:rgba(176,58,46,.35);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px">  A1001  讀取失敗：The string '2026/11/28 上午 09:15:00' was not recognized as a valid DateTime. There is an unknown word starting at index '11'.</div>
<div style="background:rgba(176,58,46,.35);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px">  A1002  讀取失敗：The string '2026/11/28 下午 02:40:10' was not recognized as … index '11'.</div>
<div style="background:rgba(176,58,46,.35);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px">  A1003  讀取失敗：The string '2026/11/29 下午 08:05:33' was not recognized as … index '11'.</div>
<div>  A1101  存的是「<span style="color:#E9B85C">12/05/2026 15:04:05</span>」→ 讀回 2026-12-05 15:04  <span style="color:#E9B85C">Saturday</span></div>
<div style="height:10px"></div>
<div style="color:#8FA3AD">$ LANG=zh_TW.UTF-8 dotnet Legacy.dll orders.csv A1102 黃建國 "2026-12-06 14:20:00"</div>
<div>文化設定：[zh-TW]</div>
<div>  A1001  存的是「2026/11/28 上午 09:15:00」→ 讀回 2026-11-28 09:15  星期六</div>
<div>  A1002  存的是「2026/11/28 下午 02:40:10」→ 讀回 2026-11-28 14:40  星期六</div>
<div>  A1003  存的是「2026/11/29 下午 08:05:33」→ 讀回 2026-11-29 20:05  星期日</div>
<div>  A1101  存的是「12/05/2026 15:04:05」→ 讀回 2026-12-05 15:04  星期六</div>
<div style="background:rgba(176,58,46,.35);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px">  A1102  存的是「2026/12/6 2:20:00」→ 讀回 2026-12-06 <span style="color:#fff;font-weight:700">02:20</span>  星期日</div>
<div style="height:10px"></div>
<div style="color:#8FA3AD">$ DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1 APP_CULTURE=zh-TW dotnet Legacy.dll orders.csv A1103 李大華 "2026-12-08 16:45:00"</div>
<div style="background:rgba(176,58,46,.35);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px">Unhandled exception. System.Globalization.CultureNotFoundException: Only the invariant culture is supported in globalization-invariant mode. … (Parameter 'name')<br>zh-TW is an invalid culture identifier.</div>
<div style="color:#8FA3AD">（結束代碼 134，A1103 沒有寫入）</div>
</div>
```

## 坑一：容器沒設 LANG，程式用的是 InvariantCulture

第一次執行時，`CultureInfo.CurrentCulture.Name` 是空字串，也就是 `InvariantCulture`（不屬於任何地區的「中性」設定）。這時候：

- `$"{createdAt}"` 寫出來的是 `12/05/2026 15:04:05`：月/日/年，24 小時制。
- `{at:dddd}` 是 `Saturday`，報表上的星期變成英文。
- 舊資料裡的「上午」「下午」，InvariantCulture 不認得，第 11 個字元開始就解析失敗。

程式本身沒有錯誤處理以外的問題，它只是照「目前的文化設定」做事，而這個設定換了一台機器就變了。

## 坑二：補上 LANG=zh_TW.UTF-8，下午變成凌晨

第二次執行補上了 `LANG`，舊資料都讀得回來，星期也是中文，看起來一切正常。問題出在**新寫入的那一筆**：14:20 存成 `2026/12/6 2:20:00`，讀回來是 02:20。

原因是沙盒裡 zh-TW 的時間格式本身就沒有「上午／下午」：

```csharp
var f = new CultureInfo("zh-TW").DateTimeFormat;
Console.WriteLine($"short=[{f.ShortDatePattern}] longtime=[{f.LongTimePattern}] AM=[{f.AMDesignator}] PM=[{f.PMDesignator}]");
```

```text
short=[yyyy/M/d] longtime=[h:mm:ss] AM=[上午] PM=[下午]
```

`AMDesignator`、`PMDesignator` 都有值，但 `LongTimePattern` 是 `h:mm:ss`：12 小時制，卻沒有放上午／下午的 `tt`。所以 `ToString()` 寫出的時間，下午 2:20 和凌晨 2:20 是同一個字串；`DateTime.Parse` 讀回來時沒有線索，就當成上午。

這種錯誤最麻煩的地方是**完全沒有錯誤訊息**。程式不會當掉，log 很乾淨，只是時間差了 12 小時，要等到有人對出貨單才會發現。

> 這是本文沙盒（.NET 8.0.34、ICU 74.2）實際看到的格式。Linux 上的 .NET 用 ICU 程式庫提供各地區的格式；同一台沙盒用 Node.js（v22.23.5，內建 ICU 78.3）的 `Intl.DateTimeFormat` 輸出 zh-TW 時間，會帶「下午」（`下午3:04:05`），所以 ICU 的資料本身有時段文字，是轉成 .NET 的格式時沒有保留下來。確切原因本文沒有查證；不同的 .NET、ICU 版本或作業系統，結果可能不同。重點不在哪個版本對，而是**這個格式不在你的程式控制之內**。

## 坑三：在程式裡寫死 zh-TW，換到精簡映像檔直接起不來

另一種常見的修法，是在程式啟動時指定文化設定，不依賴主機：

```csharp
CultureInfo.DefaultThreadCurrentCulture = CultureInfo.CurrentCulture = new CultureInfo("zh-TW");
```

這行在沙盒裡實際跑過兩種情況：

- **主機有 ICU**（不設 `LANG`、`APP_CULTURE=zh-TW`）：程式能啟動，但 16:45 一樣被存成 `2026/12/8 4:45:00`、讀回 04:45。用的是同一份 zh-TW 格式，坑二還在。
- **invariant 模式**（用前面那個環境變數開啟）：.NET 只提供 InvariantCulture，`new CultureInfo("zh-TW")` 直接丟出 `CultureNotFoundException`，程式在第 6 行就結束了。

有些精簡的映像檔為了不裝 ICU 而開啟 invariant 模式；你的環境有沒有開，要看你用的映像檔與專案設定（`InvariantGlobalization`），本文沒有逐一查證。換映像檔這種「只是讓容器小一點」的調整，就可能讓程式起不來。

## 先找出程式裡跟著文化設定走的地方

.NET SDK 內建的程式碼分析規則 CA1305，會標出「沒有指定 `IFormatProvider`」的呼叫。本文的專案用預設設定建置時沒有顯示這個警告，在專案目錄加一個 `.editorconfig` 打開：

```ini
root = true
[*.cs]
dotnet_diagnostic.CA1305.severity = warning
```

```text
$ dotnet build -c Release --no-incremental
Legacy/Program.cs(20,18): warning CA1305: The behavior of 'DateTime.Parse(string)' could vary based on the current user's locale settings. Replace this call in '<top-level-statements-entry-point>' with a call to 'DateTime.Parse(string, IFormatProvider)'.
```

（輸出只保留警告這一行，去掉了路徑前段、說明網址與專案檔名。）

讀取那一行抓到了，但**寫入那一行 `$"{createdAt}"` 沒有被標出來**。字串插值裡的 `DateTime` 一樣跟著目前的文化設定，這次建置的 CA1305 沒有涵蓋到。用 grep 補搜常見的寫法也一樣抓不到它：

```text
$ grep -rnE 'DateTime\.(Try)?Parse\(|Convert\.ToDateTime|To(Short|Long)(Date|Time)String|new CultureInfo\(' --include=*.cs Legacy
Legacy/Program.cs:6:    CultureInfo.DefaultThreadCurrentCulture = CultureInfo.CurrentCulture = new CultureInfo(appCulture);
Legacy/Program.cs:20:        var at = DateTime.Parse(c[2]);
```

所以工具只能找到一部分。剩下的要從「資料往外寫的地方」反過來找：寫進資料庫文字欄位、組 CSV、組 API 回應、寫檔名或 log 的程式，逐一確認時間是用什麼格式轉成字串的。

## 修正：機器讀的用固定格式，人看的自己定義

把時間轉成字串的地方分成兩種，各自寫死規則，都不看主機：

```csharp
static class AppTime
{
    // 機器讀的（資料庫文字欄位、CSV、API、log）：固定格式＋InvariantCulture
    public const string StoreFormat = "yyyy-MM-dd HH:mm:ss";
    public static string ToStore(DateTime t) => t.ToString(StoreFormat, CultureInfo.InvariantCulture);
    public static DateTime FromStore(string s) => DateTime.ParseExact(s, StoreFormat, CultureInfo.InvariantCulture);

    // 人看的（畫面、報表）：格式和文字自己定義，不依賴主機有沒有 zh-TW 文化資料
    public static readonly DateTimeFormatInfo ZhText = CreateZhText();
    public static string ToDisplay(DateTime t) => t.ToString("yyyy/MM/dd tt hh:mm:ss（dddd）", ZhText);

    static DateTimeFormatInfo CreateZhText()
    {
        var f = (DateTimeFormatInfo)CultureInfo.InvariantCulture.DateTimeFormat.Clone();
        f.AMDesignator = "上午";
        f.PMDesignator = "下午";
        f.DayNames = new[] { "星期日", "星期一", "星期二", "星期三", "星期四", "星期五", "星期六" };
        return f;
    }
}
```

兩個重點：

- **存檔用 24 小時制的固定格式**，讀回來用 `ParseExact`。格式對不上就直接報錯，不會「猜一個」。
- **顯示用的上午／下午、星期是從 InvariantCulture 複製一份再自己填**，所以在 invariant 模式下也能用，也不會因為 ICU 版本不同而變。格式字串裡明確寫了 `tt`，上午下午一定會出現。

如果能改資料表，時間欄位直接改成資料庫的日期時間型別（例如 SQL Server 的 `datetime2`、MySQL 的 `DATETIME`），讓驅動程式處理轉換，連格式問題都沒有。上面的做法適合「表一時改不了」或「本來就要輸出成文字」的地方。

## 已經寫進去的資料：三種格式混在同一個欄位

程式修好之後，還有一個問題：搬家後這幾天，同一個欄位已經混了三種格式，其中一種只看字串是分不出上午下午的。

```figure caption="orders.csv 目前的內容：三段時期寫入的三種格式；紅底那一種只看字串無法判斷" width="720"
<div style="font-family:var(--sans);color:#1B2B3A;padding:4px 0">
<table style="border-collapse:collapse;width:100%;font-size:14px;text-align:left">
<thead>
<tr style="background:#1B2B3A;color:#fff">
<th style="background:#1B2B3A;color:#fff;padding:9px 8px">訂單</th><th style="background:#1B2B3A;color:#fff;padding:9px 8px">存的字串</th><th style="background:#1B2B3A;color:#fff;padding:9px 8px">什麼時候寫入</th><th style="background:#1B2B3A;color:#fff;padding:9px 8px">能不能還原</th>
</tr>
</thead>
<tbody>
<tr style="border-bottom:1px solid #DCE3E6"><td style="padding:8px;font-family:var(--mono)">A1001～A1003</td><td style="font-family:var(--mono)">2026/11/28 下午 02:40:10</td><td>舊主機</td><td style="background:#E3F0E6">可以，有上午／下午</td></tr>
<tr style="border-bottom:1px solid #DCE3E6"><td style="padding:8px;font-family:var(--mono)">A1101</td><td style="font-family:var(--mono)">12/05/2026 15:04:05</td><td>新容器，沒設 LANG</td><td style="background:#E3F0E6">可以，24 小時制</td></tr>
<tr><td style="padding:8px;font-family:var(--mono)">A1102</td><td style="font-family:var(--mono)">2026/12/6 2:20:00</td><td>補上 LANG=zh_TW.UTF-8 之後</td><td style="background:#F6DAD6;color:#B03A2E">不行，可能是 02:20 或 14:20</td></tr>
</tbody>
</table>
<div style="font-size:13px;color:#5A6B75;margin-top:10px">三種格式的開頭不同（年/月/日、月/日/年），中間有沒有「上午／下午」也不同，所以可以用格式本身分辨是哪一段時期寫的。</div>
</div>
```

轉換程式的原則是**只轉認得的格式，認不得或無法判斷的列出來，不要猜**：

```csharp
static class LegacyTime
{
    static readonly (string Kind, string Format, IFormatProvider Provider)[] Known =
    {
        ("新格式",          AppTime.StoreFormat,   CultureInfo.InvariantCulture),
        ("舊主機格式",      "yyyy/M/d tt hh:mm:ss", AppTime.ZhText),
        ("沒設 LANG 期間",  "MM/dd/yyyy HH:mm:ss",  CultureInfo.InvariantCulture),
    };

    public static (string Kind, DateTime[] Candidates) Parse(string s)
    {
        foreach (var k in Known)
            if (DateTime.TryParseExact(s, k.Format, k.Provider, DateTimeStyles.None, out var t))
                return (k.Kind, new[] { t });

        // LANG=zh_TW.UTF-8 期間寫入的：12 小時制、沒有上午／下午，只看字串分不出來
        if (DateTime.TryParseExact(s, "yyyy/M/d h:mm:ss", CultureInfo.InvariantCulture, DateTimeStyles.None, out var h))
        {
            var am = h.Date.AddHours(h.Hour % 12).AddMinutes(h.Minute).AddSeconds(h.Second);
            return ("沒有上午／下午", new[] { am, am.AddHours(12) });
        }
        return ("無法辨識", Array.Empty<DateTime>());
    }
}
```

主程式逐筆呼叫 `LegacyTime.Parse`，寫出新格式的檔案；有任何一筆無法判斷或無法辨識，結束代碼就是 1，提醒你還不能拿去取代舊資料。查證過的時間放在另一個檔案（`訂單編號,yyyy-MM-dd HH:mm:ss`），第二次執行時優先使用：

```text
$ dotnet Fixed.dll convert orders.csv orders_new.csv
  A1001  「2026/11/28 上午 09:15:00」舊主機格式 → 2026-11-28 09:15:00
  A1002  「2026/11/28 下午 02:40:10」舊主機格式 → 2026-11-28 14:40:10
  A1003  「2026/11/29 下午 08:05:33」舊主機格式 → 2026-11-29 20:05:33
  A1101  「12/05/2026 15:04:05」沒設 LANG 期間 → 2026-12-05 15:04:05
  A1102  「2026/12/6 2:20:00」沒有上午／下午：可能是 02:20:00 或 14:20:00，要用其他紀錄確認
轉換 4 筆，無法判斷 1 筆，無法辨識 0 筆
$ echo $?
1

$ echo "A1102,2026-12-06 14:20:00" > manual.csv      # 查過付款紀錄後填入
$ dotnet Fixed.dll convert orders.csv orders_new.csv manual.csv
  …（前 4 筆同上）
  A1102  「2026/12/6 2:20:00」人工查證 → 2026-12-06 14:20:00
轉換 5 筆，無法判斷 0 筆，無法辨識 0 筆
$ echo $?
0
```

「其他紀錄」通常找得到：金流的付款通知、網站伺服器的存取 log、出貨單、寄給客人的確認信，很多都是 24 小時制或帶時區的時間。用訂單編號對回去，就能決定是 02:20 還是 14:20。如果這段時間不長、筆數不多，人工對是最快的；筆數多時，再寫一支程式用付款紀錄自動比對。

## 啟動時印出環境指紋

最後在程式啟動時印一次「這台機器的文化設定」，寫進 log。下次搬家、換映像檔，新舊 log 一比就知道環境變了什麼：

```csharp
static class StartupCheck
{
    // 啟動時印出環境指紋，並確認存檔格式來回轉換不變；不通過就不啟動
    public static int Run()
    {
        var name = CultureInfo.CurrentCulture.Name;
        bool invariantMode;
        try { CultureInfo.GetCultureInfo("zh-TW"); invariantMode = false; }
        catch (CultureNotFoundException) { invariantMode = true; }

        var sample = new DateTime(2026, 12, 5, 15, 4, 5);
        var roundTrip = AppTime.FromStore(AppTime.ToStore(sample)) == sample;

        Console.WriteLine($"  LANG={Environment.GetEnvironmentVariable("LANG") ?? "(未設定)"}");
        Console.WriteLine($"  目前文化設定：{(name == "" ? "Invariant" : name)}　invariant 模式：{(invariantMode ? "是" : "否")}");
        Console.WriteLine($"  存檔格式：{AppTime.ToStore(sample)}　來回轉換：{(roundTrip ? "一致" : "不一致")}");
        Console.WriteLine($"  畫面顯示：{AppTime.ToDisplay(sample)}");
        return roundTrip ? 0 : 1;
    }
}
```

判斷 invariant 模式的方式，是試著取得 zh-TW：invariant 模式下會丟出 `CultureNotFoundException`。修正後的程式在三種環境各跑一次，環境指紋不同，存檔與顯示的結果完全相同：

```figure caption="實際執行結果：修正後的程式在三種環境下，存檔格式與畫面顯示都一樣；不一樣的只有環境指紋" width="720"
<div style="font-family:var(--mono);font-size:13px;line-height:1.75;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:16px 20px;text-align:left">
<div style="color:#8FA3AD">$ dotnet Fixed.dll check　　　　　　　　　　　　　　　# 不設 LANG</div>
<div style="color:#E9B85C">  LANG=(未設定)</div>
<div style="color:#E9B85C">  目前文化設定：Invariant　invariant 模式：否</div>
<div>  存檔格式：2026-12-05 15:04:05　來回轉換：一致</div>
<div>  畫面顯示：2026/12/05 下午 03:04:05（星期六）</div>
<div style="height:8px"></div>
<div style="color:#8FA3AD">$ LANG=zh_TW.UTF-8 dotnet Fixed.dll check</div>
<div style="color:#E9B85C">  LANG=zh_TW.UTF-8</div>
<div style="color:#E9B85C">  目前文化設定：zh-TW　invariant 模式：否</div>
<div>  存檔格式：2026-12-05 15:04:05　來回轉換：一致</div>
<div>  畫面顯示：2026/12/05 下午 03:04:05（星期六）</div>
<div style="height:8px"></div>
<div style="color:#8FA3AD">$ DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1 dotnet Fixed.dll check</div>
<div style="color:#E9B85C">  LANG=(未設定)</div>
<div style="color:#E9B85C">  目前文化設定：Invariant　invariant 模式：是</div>
<div>  存檔格式：2026-12-05 15:04:05　來回轉換：一致</div>
<div>  畫面顯示：2026/12/05 下午 03:04:05（星期六）</div>
<div style="height:8px"></div>
<div style="color:#8FA3AD"># 三種環境各跑一次 add，輸出相同</div>
<div style="color:#8FA3AD">$ dotnet Fixed.dll add orders_new.csv A1103 李大華 "2026-12-08 16:45:00"</div>
<div>  A1102  黃建國  2026/12/06 下午 02:20:00（星期日）</div>
<div style="background:rgba(47,127,120,.35);border-left:3px solid #5FB3A9;margin:0 -12px;padding:0 9px">  A1103  李大華  2026/12/08 下午 04:45:00（星期二）</div>
</div>
```

（最後一段只列出最後兩筆，前 4 筆在三種環境的輸出也相同。）

## 整個排查與修正流程

```mermaid caption="搬家後日期讀不回來、時間對不上時的處理順序"
flowchart TB
    S["搬家或換映像檔之後<br/>日期讀取失敗、星期變英文、時間差 12 小時"] --> F["比對新舊環境指紋<br/>LANG、CurrentCulture、invariant 模式"]
    F --> A["找出時間轉成字串的地方<br/>CA1305＋grep＋從資料寫出的地方反查"]
    A --> P["改程式：存檔固定格式＋InvariantCulture<br/>顯示用自己定義的格式與文字"]
    P --> D["盤點欄位裡已有的格式<br/>依格式分辨是哪段時期寫入"]
    D --> C{"轉換程式<br/>每一筆都認得？"}
    C -- "無法判斷" --> M["用付款紀錄、存取 log<br/>出貨單對回正確時間"]
    M --> C
    C -- "全部轉換" --> R["取代舊資料<br/>啟動時寫出環境指紋"]
    style A fill:#F6D5CF,stroke:#B03A2E
    style M fill:#F6D5CF,stroke:#B03A2E
    style R fill:#DCEAE7,stroke:#2F7F78
```

## 結論

搬家後的日期問題，難的是它常常「看起來修好了」：

- **`ToString()`、字串插值、`DateTime.Parse` 沒指定格式，就是跟著主機走。** 容器沒設 `LANG` 時是 InvariantCulture，日期變成月/日/年、星期變英文。
- **補上 `LANG` 或在程式裡指定 zh-TW，格式仍然不在你手上。** 本文沙盒裡 zh-TW 的時間格式沒有上午／下午，下午的時間被讀成凌晨，而且沒有任何錯誤訊息。
- **invariant 模式下不能建立 zh-TW。** 程式裡寫死 `new CultureInfo("zh-TW")`，換到精簡映像檔就起不來。
- **機器讀的用固定格式＋InvariantCulture，人看的自己定義文字。** 能改資料表的話，時間欄位改用日期時間型別最好。
- **舊資料只轉認得的格式，分不出來的用其他紀錄對回去。** 轉換程式不要替你猜上午還是下午。

如果你的系統搬家後也出現日期對不上、時間差了 12 小時這種沒有錯誤訊息的問題，問達工作室可以先比對新舊環境、找出受影響的程式與資料範圍，再一起決定怎麼改、舊資料怎麼補。

> 本文的 `Legacy`、`Fixed` 兩支程式、CA1305 建置警告與 grep 都在 Ubuntu 24.04（.NET SDK 8.0.134、.NET 8.0.34 runtime、ICU 74.2）實際執行過，文中的輸出與實際輸出相同（`Legacy` 較長的例外訊息以 … 省略、堆疊沒有列出，CA1305 警告去掉了路徑前段與說明網址，`convert` 第二次執行的前 4 筆以「同上」省略）。Node.js 的輸出是在同一台沙盒用 v22.23.5 執行。沙盒沒有 Docker：Dockerfile 的 `ENV LANG` 沒有實際執行，容器環境是用 `LANG` 與 `DOTNET_SYSTEM_GLOBALIZATION_INVARIANT` 環境變數模擬；舊主機（Windows）的時間格式沒有實際重現，是依常見格式建立的示範資料。zh-TW 時間格式沒有上午／下午的確切原因、各映像檔是否預設開啟 invariant 模式，本文都沒有查證。
