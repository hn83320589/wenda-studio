---
title: AI 寫的匯入程式每天都說「完成」，資料卻少了幾筆：先找出被吞掉的例外
date: 2026-11-30
category: AI 生成程式
summary: 一支請 AI 寫的訂單匯入程式，每晚都印出「匯入完成」、排程也顯示成功，但月底對帳發現訂單少了。原因是程式裡的 try/catch 把錯誤接住後什麼都沒做。這篇用一個示範情境，說明怎麼用三個數字確認資料有沒有少、怎麼用一支小程式把可疑的 catch 找出來，以及怎麼改成「只接住能處理的錯誤，其餘讓它失敗」。程式都實際執行過。
---

> 以下的系統名稱、檔案、訂單編號、時間都是虛構的，是為了說明而設計的示範情境。

月底對帳，會計發現有幾張訂單在電商後台查得到，在內部系統裡卻找不到。負責的同事去看夜間匯入的排程：每天都是綠色的「成功」，log 也每天都寫著「匯入完成」，一次錯誤都沒有。

這支匯入程式是幾個月前請 AI 幫忙寫的。當時的要求很簡單：「每天把電商後台匯出的訂單 CSV 匯進系統，遇到錯誤不要讓程式中斷。」程式確實沒有中斷過。問題就出在這一句。

**程式從不報錯，不代表沒出錯。** 這篇用這個示範情境說明三件事：怎麼確認資料真的少了、怎麼找出把錯誤藏起來的地方，以及怎麼改成出錯時有人會知道。

## 第一步：對三個數字

先不要翻程式碼。拿出某一天的來源檔案，對三個數字：

1. **log 說匯入了幾筆**
2. **來源檔案有幾筆**（扣掉標題列）
3. **資料表裡實際有幾筆**（正式環境是 `SELECT COUNT(*)`，這個示範用一個 CSV 檔模擬資料表）

這三個數字應該一樣，或至少差異要說得出原因。用示範資料實際跑一次的結果是這樣：

```figure caption="實際執行結果：同一次匯入，log、來源檔案、資料表三個數字都不一樣" width="720"
<div style="font-family:var(--sans);text-align:left">
<div style="display:flex;gap:14px">
<div style="flex:1;border:1px solid #DCE3E6;border-radius:8px;padding:16px 18px;background:#fff">
<div style="font-size:13px;color:#5B6B75">log 顯示</div>
<div style="font-size:34px;font-weight:700;color:#1B2B3A;margin:4px 0">9 筆</div>
<div style="font-family:var(--mono);font-size:12.5px;color:#5B6B75">匯入完成：9 筆<br>結束代碼：0</div>
</div>
<div style="flex:1;border:1px solid #DCE3E6;border-radius:8px;padding:16px 18px;background:#fff">
<div style="font-size:13px;color:#5B6B75">來源檔案 orders.csv</div>
<div style="font-size:34px;font-weight:700;color:#1B2B3A;margin:4px 0">12 筆</div>
<div style="font-family:var(--mono);font-size:12px;color:#5B6B75;white-space:nowrap">tail -n +2 orders.csv | wc -l</div>
</div>
<div style="flex:1;border:2px solid #B03A2E;border-radius:8px;padding:16px 18px;background:#FBEDE9">
<div style="font-size:13px;color:#B03A2E">資料表（imported.csv）</div>
<div style="font-size:34px;font-weight:700;color:#B03A2E;margin:4px 0">8 筆</div>
<div style="font-family:var(--mono);font-size:12.5px;color:#5B6B75">wc -l &lt; imported.csv</div>
</div>
</div>
<div style="margin-top:14px;font-size:14px;color:#1B2B3A;line-height:1.7;border-left:3px solid #C9861F;padding:4px 12px;background:#FBF4E8">
沒進資料表的訂單：<b style="font-family:var(--mono)">A1004、A1008、A1011</b><br>
另外 <b style="font-family:var(--mono)">A1003</b> 在檔案裡出現兩次，第二次沒有寫入，但也沒有任何紀錄
</div>
</div>
```

三個數字都不一樣，而且 log 的 9 筆連「實際寫進去的 8 筆」都對不上。也就是說，**這支程式的 log 本身就不可信**，不能再拿它當成「有沒有成功」的依據。

找出少了哪幾筆，用訂單編號比對就可以。這個示範用的是：

```text
$ comm -23 <(tail -n +2 orders.csv | cut -d, -f1 | sort -u) <(cut -d, -f1 imported.csv | sort -u)
A1004
A1008
A1011
```

正式環境的資料在資料庫裡，做法一樣：把來源檔案的編號匯入一張暫存表，再用 `LEFT JOIN` 找出資料表裡沒有的編號。

## 第二步：錯誤去哪了？把 catch 一個一個找出來

確定資料會少之後，才開始看程式。這是那支匯入程式的主體（最下面模擬資料表的 `OrderRepository` 類別省略，和後面新版的寫法相同，只差在丟出的例外類型）：

```csharp
using System.Globalization;

var source = args.Length > 0 ? args[0] : "orders.csv";
var repo = new OrderRepository("imported.csv");

try
{
    var orders = File.ReadLines(source)
        .Skip(1)                       // 跳過標題列
        .Select(ParseLine)
        .Where(o => o != null)
        .ToList();

    foreach (var order in orders)
    {
        try
        {
            repo.Save(order!);
        }
        catch
        {
            // 忽略寫入錯誤，繼續處理下一筆
        }
    }

    Console.WriteLine($"匯入完成：{orders.Count} 筆");
}
catch (Exception ex)
{
    Console.WriteLine($"匯入失敗：{ex.Message}");
}

static Order? ParseLine(string line)
{
    try
    {
        var c = line.Split(',');
        if (string.IsNullOrWhiteSpace(c[1]))
            throw new ArgumentException("客戶編號空白");

        return new Order(
            c[0],
            c[1],
            DateTime.ParseExact(c[2], "yyyy-MM-dd", CultureInfo.InvariantCulture),
            decimal.Parse(c[3], CultureInfo.InvariantCulture));
    }
    catch
    {
        return null;   // 格式有問題的資料就跳過
    }
}

record Order(string OrderNo, string CustomerId, DateTime OrderDate, decimal Amount);
```

這段程式有三個 `try/catch`，每一個都在「讓程式不要中斷」，代價是把錯誤藏起來：

- **第 47 行 `catch { return null; }`**：任何一筆解析失敗，就回傳 `null`，接著被第 11 行的 `Where(o => o != null)` 濾掉。這一筆從此消失，沒有任何紀錄。
- **第 20 行空的 `catch`**：寫入失敗（例如訂單編號重複）時什麼都不做。更糟的是，最後印出的筆數是「解析成功的筆數」，不是「寫入成功的筆數」，所以 log 寫 9 筆、資料表只有 8 筆。
- **第 28 行最外層的 `catch`**：就算整個檔案讀不到，也只是印一行訊息，程式照樣以結束代碼 0 結束。排程只看結束代碼，所以永遠是綠色的。

最外層這個特別容易被忽略。用一個不存在的檔名實際跑一次：

```text
$ dotnet run --project OrderImport -- nofile.csv
匯入失敗：Could not find file '/opt/order-import/nofile.csv'.
結束代碼：0
```

畫面上有寫「失敗」，但沒有人會半夜盯著這個畫面看；排程和監控看到的是 0，也就是成功。

被吞掉的三筆，實際原因各不相同：

| 訂單 | 原本的資料 | 為什麼失敗 |
| --- | --- | --- |
| A1004 | `"1,980"` | 金額有千分位逗號，被雙引號包住；程式用 `Split(',')` 切欄位，把它切成兩半 |
| A1008 | `2026/11/02` | 日期用斜線，程式只接受 `yyyy-MM-dd` |
| A1011 | 客戶編號空白 | 來源資料本身缺欄位 |
| A1003（第二次） | 和前面重複 | 同一張訂單出現兩次；擋下來是對的，但應該要留下紀錄 |

第一個是程式的錯，第二、三個是資料的問題，第四個是程式做對了、卻沒有說出來。**這四種情況需要的處理完全不同，但原本的程式把它們全部變成同一個結果：安靜地消失。**

### 用一支小程式把可疑的 catch 列出來

專案小的時候可以用肉眼找，檔案一多就容易漏。下面這支小程式會掃過資料夾裡所有 `.cs` 檔，列出 catch 區塊裡「沒有把錯誤往外丟」的地方：空的、只回傳 `null` 或預設值的、只有 `continue` 的，以及裡面沒有 `throw`、也沒有設定結束代碼的。

```csharp
using System.Text.RegularExpressions;

// 用法：dotnet run -- <專案資料夾>
// 列出所有 catch 區塊裡「沒有把錯誤往外丟」的地方。這只是粗篩，結果要逐一人工確認。
var root = args.Length > 0 ? args[0] : ".";
int hits = 0;

foreach (var file in Directory.EnumerateFiles(root, "*.cs", SearchOption.AllDirectories)
                              .Where(p => !p.Contains("/obj/") && !p.Contains("/bin/"))
                              .Order())
{
    var code = StripComments(File.ReadAllText(file));

    foreach (Match m in Regex.Matches(code, @"\bcatch\b"))
    {
        int i = SkipSpace(code, m.Index + m.Length);
        if (i < code.Length && code[i] == '(') i = SkipSpace(code, SkipParens(code, i));   // catch (Exception ex)
        if (code.AsSpan(i).StartsWith("when"))                                              // when (...) 篩選條件
            i = SkipSpace(code, SkipParens(code, SkipSpace(code, i + 4)));
        if (i >= code.Length || code[i] != '{') continue;

        int end = MatchBrace(code, i);
        string body = Regex.Replace(code[(i + 1)..end], @"\s+", " ").Trim();
        string? kind = Classify(body);
        if (kind is null) continue;

        int line = code[..m.Index].Count(c => c == '\n') + 1;
        Console.WriteLine($"{Path.GetRelativePath(root, file)}:{line}  [{kind}]  {{ {Shorten(body)} }}".Replace("{  }", "{ }"));
        hits++;
    }
}
Console.WriteLine($"共 {hits} 處需要確認");

static string? Classify(string body)
{
    if (body == "") return "空的 catch";
    if (Regex.IsMatch(body, @"^return (null|default|false|0|-1)\s*;$")) return "回傳預設值";
    if (body == "continue;") return "直接跳過";
    if (!Regex.IsMatch(body, @"\bthrow\b|Environment\.Exit|ExitCode")) return "沒有往外丟";
    return null;   // 有 throw 或設定結束代碼，視為有處理
}

static string Shorten(string s) => s.Length <= 40 ? s : s[..40] + "…";

static int SkipSpace(string s, int i) { while (i < s.Length && char.IsWhiteSpace(s[i])) i++; return i; }

static int SkipParens(string s, int i)
{
    int depth = 0;
    for (; i < s.Length; i++)
    {
        if (s[i] == '(') depth++;
        else if (s[i] == ')' && --depth == 0) return i + 1;
    }
    return i;
}

static int MatchBrace(string s, int i)
{
    int depth = 0;
    for (; i < s.Length; i++)
    {
        if (s[i] == '{') depth++;
        else if (s[i] == '}' && --depth == 0) return i;
    }
    return s.Length - 1;
}

// 把註解換成空白（保留換行，行號才不會跑掉）；字串裡的 // 或 /* 沒有特別處理
static string StripComments(string code) =>
    Regex.Replace(code, @"//[^\n]*|/\*.*?\*/", m => Regex.Replace(m.Value, @"[^\n]", " "),
                  RegexOptions.Singleline);
```

對原本的匯入程式跑一次：

```figure caption="實際執行結果：掃描原本的匯入程式，三個 catch 都被列出來" width="720"
<div style="font-family:var(--mono);font-size:14px;line-height:1.85;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="color:#8FA3AD;white-space:pre">$ dotnet run --project CatchScan -- OrderImport</div>
<div style="white-space:pre">Program.cs:20  [空的 catch]  { }</div>
<div style="white-space:pre">Program.cs:28  [沒有往外丟]  { Console.WriteLine($&quot;匯入失敗：{ex.Message}&quot;); }</div>
<div style="white-space:pre">Program.cs:47  [回傳預設值]  { return null; }</div>
<div style="white-space:pre">共 3 處需要確認</div>
<div style="white-space:pre"> </div>
<div style="color:#8FA3AD;white-space:pre">$ dotnet run --project CatchScan -- OrderImportFixed   # 改好之後再掃一次</div>
<div style="white-space:pre">Program.cs:29  [沒有往外丟]  { errors.Add(new ImportError(lineNo, order… }</div>
<div style="white-space:pre">共 1 處需要確認</div>
</div>
```

改好之後的版本還是會被列出一處，這是預期中的結果：那個 catch 是刻意保留的，它把錯誤記錄下來，最後用結束代碼回報。**這支小程式只負責把「可能有問題」的地方找出來，每一處是不是真的有問題，還是要人看過才算數。** 它也有明顯的限制：用正規表示式比對，沒有真的解析 C# 語法，字串裡出現 `catch` 或 `//` 時可能誤判；catch 裡如果是寫到一個沒人看的 log 檔，它會列成「沒有往外丟」，要人工判斷。

## 為什麼 AI 容易寫出這種程式

「遇到錯誤不要讓程式中斷」這個要求，用 `try/catch` 把整段包起來是最快能做到的方法，而且測試時通常用的是乾淨的資料，看起來完全沒問題。AI 會照字面完成你的要求，但它不知道「不中斷」和「不回報」是兩回事，除非你明確告訴它：出錯的資料要記下來、要讓排程知道失敗了。

所以拿到 AI 寫的程式，除了確認「會動」，還要問一句：**這支程式出錯的時候，誰會知道？**

## 改法：只接住能處理的錯誤，其餘讓它失敗

改的原則只有一條：**catch 只接住「知道該怎麼處理」的錯誤，處理的方式是留下紀錄，而不是假裝沒事。** 其他錯誤不要接，讓程式直接失敗。

```mermaid caption="同一筆有問題的資料，在舊版和新版裡的去向"
flowchart LR
    subgraph OLD["舊版"]
        direction TB
        a1["一筆資料有問題"] --> a2["catch 後回傳 null"]
        a2 --> a3["被 Where 濾掉"]
        a3 --> a4["消失，log 照寫完成<br/>結束代碼 0"]
    end
    subgraph NEW["新版"]
        direction TB
        b1["一筆資料有問題"] --> b2["只接住 BadRowException<br/>與 DuplicateOrderException"]
        b2 --> b3["記下行號、編號、原因<br/>另存 import-errors.csv"]
        b3 --> b4["結束代碼 1<br/>排程看得到失敗"]
        c1["檔案讀不到<br/>資料庫連不上"] --> c2["不接，程式直接失敗<br/>結束代碼不是 0"]
    end
    OLD ~~~ NEW
    style a4 fill:#F6D5CF,stroke:#B03A2E
    style b4 fill:#DCEAE7,stroke:#2F7F78
    style c2 fill:#DCEAE7,stroke:#2F7F78
```

改好的版本：

```csharp
using System.Globalization;
using Microsoft.VisualBasic.FileIO;   // TextFieldParser：.NET 內建，能處理引號內的逗號

var source = args.Length > 0 ? args[0] : "orders.csv";
var repo = new OrderRepository("imported.csv");
var errors = new List<ImportError>();
int total = 0, saved = 0;

using (var parser = new TextFieldParser(source))
{
    parser.SetDelimiters(",");
    parser.HasFieldsEnclosedInQuotes = true;
    parser.ReadFields();                       // 跳過標題列

    while (!parser.EndOfData)
    {
        long lineNo = parser.LineNumber;       // 這一筆在檔案裡的行號
        string[] f = parser.ReadFields() ?? [];
        string orderNo = f.Length > 0 ? f[0] : "";
        total++;

        try
        {
            repo.Save(ParseFields(f));
            saved++;
        }
        // 只接住「這一筆資料有問題」的例外；
        // 檔案讀不到、資料庫連不上這類問題不在這裡處理，讓程式直接失敗
        catch (Exception ex) when (ex is BadRowException or DuplicateOrderException)
        {
            errors.Add(new ImportError(lineNo, orderNo, ex.Message));
        }
    }
}

Console.WriteLine($"讀取 {total} 筆，成功 {saved} 筆，失敗 {errors.Count} 筆");
foreach (var e in errors)
    Console.WriteLine($"  第 {e.LineNo} 行  {e.OrderNo,-6} {e.Reason}");

// 失敗的明細另存一份，交給負責資料的人處理
File.WriteAllLines("import-errors.csv",
    errors.Select(e => $"{e.LineNo},{e.OrderNo},{e.Reason}").Prepend("line,order_no,reason"));

// 有失敗就回傳 1，讓排程與監控看得到
return errors.Count == 0 ? 0 : 1;

static Order ParseFields(string[] f)
{
    if (f.Length != 4)
        throw new BadRowException($"欄位數不對：{f.Length} 欄（預期 4 欄）");
    if (string.IsNullOrWhiteSpace(f[1]))
        throw new BadRowException("客戶編號空白");
    if (!DateTime.TryParseExact(f[2], "yyyy-MM-dd", CultureInfo.InvariantCulture,
                                DateTimeStyles.None, out var date))
        throw new BadRowException($"日期格式不符：{f[2]}（預期 yyyy-MM-dd）");
    if (!decimal.TryParse(f[3], NumberStyles.Number, CultureInfo.InvariantCulture, out var amount))
        throw new BadRowException($"金額不是數字：{f[3]}");

    return new Order(f[0], f[1], date, amount);
}

record Order(string OrderNo, string CustomerId, DateTime OrderDate, decimal Amount);
record ImportError(long LineNo, string OrderNo, string Reason);

class BadRowException(string message) : Exception(message);
class DuplicateOrderException(string message) : Exception(message);

// 示範用：用一個 CSV 檔模擬資料表，訂單編號重複時丟出例外（就像資料庫的唯一鍵）
class OrderRepository
{
    private readonly string _path;
    private readonly HashSet<string> _keys = new();

    public OrderRepository(string path)
    {
        _path = path;
        File.WriteAllText(_path, "");
    }

    public void Save(Order o)
    {
        if (!_keys.Add(o.OrderNo))
            throw new DuplicateOrderException($"訂單編號重複：{o.OrderNo} 已經匯入過");
        File.AppendAllText(_path,
            $"{o.OrderNo},{o.CustomerId},{o.OrderDate:yyyy-MM-dd},{o.Amount}\n");
    }
}
```

幾個重點：

- **用 `TextFieldParser` 讀 CSV。** 它在 `Microsoft.VisualBasic.FileIO` 命名空間，.NET 8 內建，不用另外安裝套件，能正確處理雙引號裡的逗號，A1004 的 `"1,980"` 因此可以正常匯入。這是四個原因裡唯一屬於程式錯誤的，所以直接修掉。
- **資料有問題時丟出自訂的 `BadRowException`**，訊息寫清楚是哪個欄位、實際的值是什麼、預期是什麼。
- **`catch ... when (...)` 只接住兩種例外**：資料有問題、訂單重複。檔案讀不到、資料庫連不上這類問題不接，程式會直接失敗。
- **最後一行依失敗筆數回傳結束代碼。** 有任何一筆失敗就回傳 1。

用同一份檔案實際執行：

```text
$ dotnet run --project OrderImportFixed -- orders.csv
讀取 12 筆，成功 9 筆，失敗 3 筆
  第 9 行  A1008  日期格式不符：2026/11/02（預期 yyyy-MM-dd）
  第 12 行  A1011  客戶編號空白
  第 13 行  A1003  訂單編號重複：A1003 已經匯入過
結束代碼：1
```

日期格式和客戶編號空白這兩筆，程式沒有自己「猜」怎麼修，而是列出來交給負責資料的人：日期要不要接受斜線格式，應該先和資料提供方確認，確認後再改程式；客戶編號空白則要回頭補資料。重複的 A1003 照樣擋下，但現在有紀錄了。

檔案不存在時，新版不再假裝成功：

```text
$ dotnet run --project OrderImportFixed -- nofile.csv
Unhandled exception. System.IO.FileNotFoundException: Could not find file '/opt/order-import/nofile.csv'.
   at Microsoft.VisualBasic.FileIO.TextFieldParser.ValidatePath(String path)
   ...（以下堆疊省略）
結束代碼：134
```

134 是這次在 Linux 沙盒上的結果；在 Windows 上未處理例外的結束代碼是另一個數值（這一點本文沒有實際測試），重點是它不是 0，排程會把這次執行標成失敗。

## 套用到你的程式之前

- **先決定「部分成功」要不要接受。** 這個示範的做法是：好的資料照樣匯入，壞的列出來，整次執行回報失敗。如果你的資料不允許只匯入一部分（例如同一張訂單的明細分成好幾行），就要改成全部成功才寫入，之前那篇〈[批次跑到一半中斷](https://hn83320589.github.io/wenda-studio/blog/batch-safe-rerun/)〉有談到交易的做法。
- **可以設一個門檻。** 例如失敗超過一成就整批不匯入，因為那通常代表來源檔案的格式整個變了，而不是個別資料有問題。門檻要依你的資料決定，本文沒有示範。
- **結束代碼要有人看。** 排程顯示失敗之後，還要有通知（寄信、傳訊息）才有意義；只是畫面變紅，沒有人會發現。
- **錯誤清單要交給對的人。** `import-errors.csv` 要能讓負責資料的人拿到並處理，而不是留在主機上的某個資料夾裡。
- **其他語言也有一樣的問題。** PHP 的 `catch (\Exception $e) {}`、Python 的 `except: pass`，效果都相同。本文的掃描程式只看 C#，其他語言要用對應的方法找。

> 本文的三支程式（舊版匯入、新版匯入、catch 掃描）都在 Ubuntu 24.04 沙盒上用 .NET SDK 8.0.134（執行環境 .NET 8.0.34）實際編譯執行過，輸入是自行產生的 12 筆示範資料，文中的輸出與實際輸出相同；第一張圖是把指令輸出重排成卡片，數字未更動；檔案不存在那次的例外訊息只保留前兩行，其餘堆疊省略。`comm` 比對指令也在同一個沙盒上執行過。Windows 上的結束代碼、排程通知、資料庫的 `LEFT JOIN` 比對沒有實際執行。

## 學到什麼

- 「沒有報錯」和「沒有出錯」是兩件事。判斷一支匯入程式有沒有成功，要拿來源筆數和資料表筆數對，而不是看 log。
- `catch` 接住錯誤之後，只有三種合理的處理：修正後繼續、記錄後繼續並在最後回報、往外丟讓程式失敗。什麼都不做的 catch，等於把問題延後到月底對帳才爆出來。
- 不同的錯誤需要不同的處理：程式的錯要修，資料的問題要交給提供資料的人，重複的資料要擋但要留紀錄。把它們全部吞掉，就失去了分辨的機會。
- 請 AI 寫程式時，「不要中斷」要說清楚是什麼意思：出錯的資料怎麼記、失敗怎麼讓排程知道。

如果你手上也有一支「從來沒報過錯」、但結果總是對不太起來的程式，問達工作室可以幫你找出錯誤被藏在哪裡，改成出事時有人會知道的樣子。
