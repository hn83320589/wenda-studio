---
title: 新廠商說「整個重寫比較快」：先查問題集中在哪、舊規則會不會消失，再決定修補還是重寫
date: 2026-12-03
category: 接手舊系統
summary: 系統用了好幾年、小問題不斷，新廠商建議整個重寫。要不要答應，不該看程式碼漂不漂亮，而是先回答三個問題：問題集中在哪裡、重寫後舊規則會不會消失、舊平台還能不能安全地跑。這篇用一個示範情境，附上兩支實際執行過的 C# 小程式：一支從 git 紀錄找出修錯最集中的檔案與模組，一支拿舊系統的實收運費對照新規格，找出規格書漏掉的規則，最後整理成一張判斷表。
---

> 以下的公司、系統名稱、檔案、訂單與時間都是虛構的示範情境；程式在示範資料上實際執行過。

一家賣機車零件的網路商店，訂單系統用了七年，當初寫系統的外包工程師早就不接了。這一年來，運費算錯、月報表對不上的問題每隔幾週就出現一次，每次都是臨時找人修。

新找來的廠商看過程式碼後說：「架構太舊，到處都是補丁，建議整個重寫，大概要半年。」同時附上一份新系統的規格書。

老闆想知道的只有一件事：**真的要重寫嗎？還是修一修就好？**

## 把「要不要重寫」換成三個查得到答案的問題

「程式碼很亂」通常是真的，但它不足以決定要不要重寫。七年的系統，很少有不亂的。真正影響決定的是這三件事：

1. **問題集中在哪裡？** 如果一年來的問題都集中在一兩塊，要處理的就是那一兩塊，不是整套系統。
2. **重寫之後，舊規則會不會消失？** 重寫最大的風險往往不是新程式寫不好，而是舊程式默默在做、卻沒有寫在任何文件裡的規則，在重寫時被漏掉。
3. **舊平台還能不能安全地跑下去？** 這題決定「先不動」是不是一個選項。

前兩題可以用資料回答，下面各用一支小程式示範。

## 第一題：問題集中在哪裡？

只要系統有用版本控制（git），每一次修改都留下了紀錄：改了哪些檔案、改了幾行、commit 訊息寫了什麼。把最近一年的紀錄匯出來，就能算出「修錯」最常動到哪些檔案。這種做法常被稱為熱點（hotspot）分析。

先在專案目錄匯出紀錄。這一步只是讀取，不會改到任何東西，也可以請目前的維護者跑完把檔案傳給你：

```bash
git log --no-merges --since=2025-12-01 --date=short --format="--%h|%ad|%s" --numstat > changes.txt
```

下面這支 C# 程式讀這個檔案，用 commit 訊息判斷哪些是修錯，再統計每個檔案、每個模組（第一層資料夾）被修錯動到的次數：

```csharp
// HotspotReport：從 git log 統計「修錯」集中在哪些檔案、哪些模組
// 先在專案目錄產生紀錄檔（只看最近一年、不含 merge）：
//   git log --no-merges --since=2025-12-01 --date=short --format="--%h|%ad|%s" --numstat > changes.txt
// 用法：dotnet run -- changes.txt [列出幾個檔案]
using System.Text.RegularExpressions;

var file = args.Length > 0 ? args[0] : "changes.txt";
int top = args.Length > 1 ? int.Parse(args[1]) : 8;

// 哪些 commit 算「修錯」：依你們團隊寫 commit 訊息的習慣調整
// 注意：「修改」不算，所以用「修正、修復」而不是單一個「修」字
var isFixPattern = new Regex(@"修正|修復|錯誤|\bfix|\bbug|hotfix", RegexOptions.IgnoreCase);

var commits = new List<(string Subject, bool IsFix, List<(string Path, int Lines)> Files)>();
foreach (var line in File.ReadLines(file))
{
    if (line.StartsWith("--"))
    {
        var subject = line.Split('|', 3)[2];
        commits.Add((subject, isFixPattern.IsMatch(subject), new()));
    }
    else if (line.Trim() != "" && commits.Count > 0)
    {
        var p = line.Split('\t');                        // 新增行數 \t 刪除行數 \t 路徑
        int lines = p[0] == "-" ? 0 : int.Parse(p[0]) + int.Parse(p[1]);   // 二進位檔顯示 "-"
        commits[^1].Files.Add((p[2], lines));
    }
}

int total = commits.Count, fixes = commits.Count(c => c.IsFix);
Console.WriteLine($"期間內 commit：{total}，其中修錯：{fixes}（{Pct(fixes, total)}）\n");

// 一、檔案熱點：每個檔案被幾次修錯 commit 動到
var byFile = commits
    .SelectMany(c => c.Files.Select(f => (f.Path, f.Lines, c.IsFix)))
    .GroupBy(x => x.Path)
    .Select(g => (Path: g.Key, Fix: g.Count(x => x.IsFix), All: g.Count(), Lines: g.Sum(x => x.Lines)))
    .OrderByDescending(x => x.Fix).ThenByDescending(x => x.All)
    .ToList();

Console.WriteLine($"檔案熱點（依修錯次數，前 {top} 名）");
Console.WriteLine("  修錯  修改  增刪行數  檔案");
foreach (var f in byFile.Take(top))
    Console.WriteLine($"  {f.Fix,4}  {f.All,4}  {f.Lines,8}  {f.Path}");

// 二、模組：以第一層資料夾當模組，一個 commit 在同一模組只算一次
var byModule = commits.Where(c => c.IsFix)
    .SelectMany(c => c.Files.Select(f => Module(f.Path)).Distinct())
    .GroupBy(m => m)
    .Select(g => (Module: g.Key, Fix: g.Count()))
    .OrderByDescending(x => x.Fix)
    .ToList();

Console.WriteLine("\n各模組被修錯 commit 動到的次數（一個 commit 可能跨模組）");
foreach (var m in byModule)
    Console.WriteLine($"  {m.Module,-12}{m.Fix,4}  {Pct(m.Fix, fixes),6}  {new string('█', m.Fix)}");

// 三、集中度：修錯 commit 裡，有動到前 3 名檔案的比例
var top3 = byFile.Take(3).Select(f => f.Path).ToHashSet();
int hitTop3 = commits.Count(c => c.IsFix && c.Files.Any(f => top3.Contains(f.Path)));
Console.WriteLine($"\n期間內被改過的檔案共 {byFile.Count} 個；修錯 commit 中，有動到前 3 名檔案的：{hitTop3}/{fixes}（{Pct(hitTop3, fixes)}）");

static string Module(string path) => path.Contains('/') ? path[..path.IndexOf('/')] : "(根目錄)";
static string Pct(int a, int b) => b == 0 ? "-" : $"{100.0 * a / b:0.0}%";
```

在示範的系統上執行：

```figure caption="實際執行結果：一年內的修錯集中在運費（紅）與報表（橙）兩個模組" width="720"
<div style="font-family:var(--mono);font-size:13.5px;line-height:1.75;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="white-space:pre;color:#8FA3AD">$ dotnet run -- changes.txt 8</div>
<div style="white-space:pre;color:#FFFFFF">期間內 commit：108，其中修錯：51（47.2%）</div>
<div style="white-space:pre"> </div>
<div style="white-space:pre;color:#FFFFFF">檔案熱點（依修錯次數，前 8 名）</div>
<div style="white-space:pre;color:#8FA3AD"><span style="display:inline-block;width:6ch;text-align:right">修錯</span><span style="display:inline-block;width:6ch;text-align:right">修改</span><span style="display:inline-block;width:10ch;text-align:right">增刪行數</span><span style="display:inline-block;width:auto;text-align:left">  檔案</span></div>
<div style="white-space:pre;color:#F2A59A"><span style="display:inline-block;width:6ch;text-align:right">18</span><span style="display:inline-block;width:6ch;text-align:right">21</span><span style="display:inline-block;width:10ch;text-align:right">255</span><span style="display:inline-block;width:auto;text-align:left">  Shipping/ShippingFeeCalculator.cs</span></div>
<div style="white-space:pre;color:#F2A59A"><span style="display:inline-block;width:6ch;text-align:right">17</span><span style="display:inline-block;width:6ch;text-align:right">17</span><span style="display:inline-block;width:10ch;text-align:right">179</span><span style="display:inline-block;width:auto;text-align:left">  Shipping/ShippingRules.cs</span></div>
<div style="white-space:pre;color:#E2A84E"><span style="display:inline-block;width:6ch;text-align:right">12</span><span style="display:inline-block;width:6ch;text-align:right">14</span><span style="display:inline-block;width:10ch;text-align:right">187</span><span style="display:inline-block;width:auto;text-align:left">  Reports/MonthlyReport.cs</span></div>
<div style="white-space:pre;color:#E2A84E"><span style="display:inline-block;width:6ch;text-align:right">8</span><span style="display:inline-block;width:6ch;text-align:right">14</span><span style="display:inline-block;width:10ch;text-align:right">186</span><span style="display:inline-block;width:auto;text-align:left">  Reports/ExportExcel.cs</span></div>
<div style="white-space:pre"><span style="display:inline-block;width:6ch;text-align:right">4</span><span style="display:inline-block;width:6ch;text-align:right">14</span><span style="display:inline-block;width:10ch;text-align:right">176</span><span style="display:inline-block;width:auto;text-align:left">  Orders/OrderService.cs</span></div>
<div style="white-space:pre"><span style="display:inline-block;width:6ch;text-align:right">4</span><span style="display:inline-block;width:6ch;text-align:right">10</span><span style="display:inline-block;width:10ch;text-align:right">151</span><span style="display:inline-block;width:auto;text-align:left">  Web/Views/Checkout.cshtml</span></div>
<div style="white-space:pre;color:#F2A59A"><span style="display:inline-block;width:6ch;text-align:right">4</span><span style="display:inline-block;width:6ch;text-align:right">4</span><span style="display:inline-block;width:10ch;text-align:right">14</span><span style="display:inline-block;width:auto;text-align:left">  Shipping/IslandZipCodes.cs</span></div>
<div style="white-space:pre"><span style="display:inline-block;width:6ch;text-align:right">3</span><span style="display:inline-block;width:6ch;text-align:right">8</span><span style="display:inline-block;width:10ch;text-align:right">153</span><span style="display:inline-block;width:auto;text-align:left">  Inventory/StockService.cs</span></div>
<div style="white-space:pre"> </div>
<div style="white-space:pre;color:#FFFFFF">各模組被修錯 commit 動到的次數（一個 commit 可能跨模組）</div>
<div style="white-space:pre;color:#F2A59A"><span style="display:inline-block;width:13ch;text-align:left">  Shipping</span><span style="display:inline-block;width:4ch;text-align:right">27</span><span style="display:inline-block;width:8ch;text-align:right">52.9%</span><span style="display:inline-block;width:auto;text-align:left">  ███████████████████████████</span></div>
<div style="white-space:pre;color:#E2A84E"><span style="display:inline-block;width:13ch;text-align:left">  Reports</span><span style="display:inline-block;width:4ch;text-align:right">12</span><span style="display:inline-block;width:8ch;text-align:right">23.5%</span><span style="display:inline-block;width:auto;text-align:left">  ████████████</span></div>
<div style="white-space:pre"><span style="display:inline-block;width:13ch;text-align:left">  Web</span><span style="display:inline-block;width:4ch;text-align:right">6</span><span style="display:inline-block;width:8ch;text-align:right">11.8%</span><span style="display:inline-block;width:auto;text-align:left">  ██████</span></div>
<div style="white-space:pre"><span style="display:inline-block;width:13ch;text-align:left">  Orders</span><span style="display:inline-block;width:4ch;text-align:right">4</span><span style="display:inline-block;width:8ch;text-align:right">7.8%</span><span style="display:inline-block;width:auto;text-align:left">  ████</span></div>
<div style="white-space:pre"><span style="display:inline-block;width:13ch;text-align:left">  Inventory</span><span style="display:inline-block;width:4ch;text-align:right">3</span><span style="display:inline-block;width:8ch;text-align:right">5.9%</span><span style="display:inline-block;width:auto;text-align:left">  ███</span></div>
<div style="white-space:pre"><span style="display:inline-block;width:13ch;text-align:left">  Members</span><span style="display:inline-block;width:4ch;text-align:right">2</span><span style="display:inline-block;width:8ch;text-align:right">3.9%</span><span style="display:inline-block;width:auto;text-align:left">  ██</span></div>
<div style="white-space:pre"><span style="display:inline-block;width:13ch;text-align:left">  Common</span><span style="display:inline-block;width:4ch;text-align:right">1</span><span style="display:inline-block;width:8ch;text-align:right">2.0%</span><span style="display:inline-block;width:auto;text-align:left">  █</span></div>
<div style="white-space:pre"> </div>
<div style="white-space:pre-wrap;color:#9FD8CF">期間內被改過的檔案共 15 個；修錯 commit 中，有動到前 3 名檔案的：36/51（70.6%）</div>
</div>
```

這份結果說的事情很清楚：

- 一年 108 個 commit，將近一半是在修錯。這和「小問題不斷」的感覺一致。
- 但修錯不是平均分散的。**運費模組（Shipping）出現在 52.9% 的修錯 commit 裡**，報表模組（Reports）佔 23.5%，其他模組一年只被修錯動到 1～6 次。
- 前 3 名檔案出現在 70.6% 的修錯 commit 裡；其中前兩名都在運費模組。

換句話說，這不是一套「到處都在壞」的系統，而是運費這一塊特別不穩，月報表次之。這時候要討論的是「運費模組要不要重寫」，而不是整套系統。

**沒有用 git 怎麼辦？** 把過去一年的維修紀錄（工單、Email、LINE 回報）整理成一張表，每筆標上是哪個功能出問題，算法一樣：看問題是不是集中在少數功能。

## 第二題：重寫後，舊規則會不會消失？

新廠商的規格書裡，運費規則寫得很清楚：

> 基本運費 80 元；小計滿 1,000 元免運；離島加 100 元；大型件每件加 150 元；貨到付款加 30 元。

問題是：這份規格是訪談店裡的人整理出來的，而人會忘記。舊系統跑了七年，中間加過什麼特例，很可能只有程式碼知道。

要確認規格書有沒有漏，不必先讀懂舊程式。訂單資料表裡存著**每一筆訂單實際收了多少運費**，那就是舊規則最完整的紀錄。把最近三個月訂單計算運費需要的欄位匯出來：

```text
訂單編號,小計,離島,大型件數,會員等級,付款方式,實收運費
S26090001,1100,N,0,一般,信用卡,0
S26090002,1230,N,0,一般,信用卡,0
S26090003,180,N,0,一般,信用卡,80
S26090004,970,Y,0,一般,信用卡,180
```

然後用規格書的規則重算一次，和實收運費對照。對不上的訂單，再依特徵（滿千、離島、大型件、VIP、貨到付款）分組，同一組的差異通常指向同一條沒寫進規格的規則：

```csharp
// FeeCompare：拿舊系統「實際收過的運費」對照新規則，找出規格書沒寫到的規則
// orders.csv 欄位：訂單編號,小計,離島,大型件數,會員等級,付款方式,實收運費
// 用法：dotnet run -- orders.csv
var file = args.Length > 0 ? args[0] : "orders.csv";

// 新系統依規格書寫的運費規則：
// 基本 80 元；小計滿 1,000 免運；離島加 100；大型件每件加 150；貨到付款加 30
static int NewFee(Order o)
{
    int fee = o.Subtotal >= 1000 ? 0 : 80;
    if (o.Island) fee += 100;
    fee += 150 * o.BulkyItems;
    if (o.Payment == "貨到付款") fee += 30;
    return fee;
}

var orders = File.ReadLines(file).Skip(1)
    .Select(l => l.Split(','))
    .Select(c => new Order(c[0], int.Parse(c[1]), c[2] == "Y", int.Parse(c[3]), c[4], c[5], int.Parse(c[6])))
    .ToList();

var diffs = orders.Where(o => NewFee(o) != o.ChargedFee).ToList();
Console.WriteLine($"訂單 {orders.Count} 筆，新規則算出的運費與實收不同：{diffs.Count} 筆（{100.0 * diffs.Count / orders.Count:0.0}%）\n");

// 用訂單特徵分組：同一組的差異，通常是同一條沒寫進規格的規則
Console.WriteLine($"  筆數  {Pad("特徵", 30)}實收 → 新規則（範例訂單）");
foreach (var g in diffs.GroupBy(Tags).OrderByDescending(g => g.Count()))
{
    var o = g.First();
    Console.WriteLine($"  {g.Count(),4}  {Pad(g.Key, 30)}{o.ChargedFee,4} → {NewFee(o),-4}（{o.No}）");
}

// 每個特徵：出現在多少筆不一致的訂單裡
Console.WriteLine("\n各特徵的不一致比例");
foreach (var (name, has) in Features)
{
    int all = orders.Count(has), bad = diffs.Count(has);
    Console.WriteLine($"  {Pad(name, 10)}{bad,3} / {all,-4}（{(all == 0 ? 0 : 100.0 * bad / all),4:0.0}%）");
}

static string Tags(Order o) =>
    string.Join("、", Features.Where(f => f.Has(o)).Select(f => f.Name).DefaultIfEmpty("（無）"));

// 中文字在終端機佔兩格，補空白時要算進去，欄位才對得齊
static string Pad(string s, int width) => s + new string(' ', Math.Max(0, width - s.Sum(c => c > 0x2E80 ? 2 : 1)));

record Order(string No, int Subtotal, bool Island, int BulkyItems, string Level, string Payment, int ChargedFee);

static partial class Program
{
    static readonly (string Name, Func<Order, bool> Has)[] Features =
    [
        ("滿千", o => o.Subtotal >= 1000),
        ("離島", o => o.Island),
        ("大型件", o => o.BulkyItems > 0),
        ("VIP", o => o.Level == "VIP"),
        ("貨到付款", o => o.Payment == "貨到付款"),
    ];
}
```

示範資料共 1,200 筆訂單：

```figure caption="實際執行結果：照規格書算，94 筆訂單的運費與實收不同" width="720"
<div style="font-family:var(--mono);font-size:13.5px;line-height:1.75;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="white-space:pre;color:#8FA3AD">$ dotnet run -- orders.csv</div>
<div style="white-space:pre;color:#FFFFFF">訂單 1200 筆，新規則算出的運費與實收不同：94 筆（7.8%）</div>
<div style="white-space:pre"> </div>
<div style="white-space:pre;color:#8FA3AD"><span style="display:inline-block;width:6ch;text-align:right">筆數</span><span style="display:inline-block;width:17em;text-align:left">  特徵</span><span style="display:inline-block;width:5ch;text-align:right">實收</span><span style="display:inline-block;width:auto;text-align:left"> → 新規則（範例訂單）</span></div>
<div style="white-space:pre;color:#F2A59A"><span style="display:inline-block;width:6ch;text-align:right">52</span><span style="display:inline-block;width:17em;text-align:left">  VIP</span><span style="display:inline-block;width:5ch;text-align:right">0</span><span style="display:inline-block;width:auto;text-align:left"> → 80  （S26090009）</span></div>
<div style="white-space:pre;color:#E2A84E"><span style="display:inline-block;width:6ch;text-align:right">14</span><span style="display:inline-block;width:17em;text-align:left">  滿千、離島</span><span style="display:inline-block;width:5ch;text-align:right">180</span><span style="display:inline-block;width:auto;text-align:left"> → 100 （S26090010）</span></div>
<div style="white-space:pre"><span style="display:inline-block;width:6ch;text-align:right">9</span><span style="display:inline-block;width:17em;text-align:left">  VIP、貨到付款</span><span style="display:inline-block;width:5ch;text-align:right">30</span><span style="display:inline-block;width:auto;text-align:left"> → 110 （S26090442）</span></div>
<div style="white-space:pre"><span style="display:inline-block;width:6ch;text-align:right">6</span><span style="display:inline-block;width:17em;text-align:left">  離島、VIP</span><span style="display:inline-block;width:5ch;text-align:right">0</span><span style="display:inline-block;width:auto;text-align:left"> → 180 （S26090125）</span></div>
<div style="white-space:pre"><span style="display:inline-block;width:6ch;text-align:right">4</span><span style="display:inline-block;width:17em;text-align:left">  滿千、離島、大型件</span><span style="display:inline-block;width:5ch;text-align:right">480</span><span style="display:inline-block;width:auto;text-align:left"> → 400 （S26090035）</span></div>
<div style="white-space:pre"><span style="display:inline-block;width:6ch;text-align:right">4</span><span style="display:inline-block;width:17em;text-align:left">  滿千、離島、貨到付款</span><span style="display:inline-block;width:5ch;text-align:right">210</span><span style="display:inline-block;width:auto;text-align:left"> → 130 （S26090567）</span></div>
<div style="white-space:pre"><span style="display:inline-block;width:6ch;text-align:right">3</span><span style="display:inline-block;width:17em;text-align:left">  滿千、離島、VIP</span><span style="display:inline-block;width:5ch;text-align:right">0</span><span style="display:inline-block;width:auto;text-align:left"> → 100 （S26090106）</span></div>
<div style="white-space:pre"><span style="display:inline-block;width:6ch;text-align:right">1</span><span style="display:inline-block;width:17em;text-align:left">  滿千、離島、大型件、VIP</span><span style="display:inline-block;width:5ch;text-align:right">330</span><span style="display:inline-block;width:auto;text-align:left"> → 250 （S26090007）</span></div>
<div style="white-space:pre"><span style="display:inline-block;width:6ch;text-align:right">1</span><span style="display:inline-block;width:17em;text-align:left">  滿千、離島、大型件、貨到付款</span><span style="display:inline-block;width:5ch;text-align:right">360</span><span style="display:inline-block;width:auto;text-align:left"> → 280 （S26091088）</span></div>
<div style="white-space:pre"> </div>
<div style="white-space:pre;color:#FFFFFF">各特徵的不一致比例</div>
<div style="white-space:pre"><span style="display:inline-block;width:7em;text-align:left">  滿千</span><span style="display:inline-block;width:4ch;text-align:right">27</span><span style="display:inline-block;width:8ch;text-align:left"> / 370 </span><span style="display:inline-block;width:auto;text-align:left">（ 7.3%）</span></div>
<div style="white-space:pre;color:#E2A84E"><span style="display:inline-block;width:7em;text-align:left">  離島</span><span style="display:inline-block;width:4ch;text-align:right">33</span><span style="display:inline-block;width:8ch;text-align:left"> / 85  </span><span style="display:inline-block;width:auto;text-align:left">（38.8%）</span></div>
<div style="white-space:pre"><span style="display:inline-block;width:7em;text-align:left">  大型件</span><span style="display:inline-block;width:4ch;text-align:right">6</span><span style="display:inline-block;width:8ch;text-align:left"> / 86  </span><span style="display:inline-block;width:auto;text-align:left">（ 7.0%）</span></div>
<div style="white-space:pre;color:#F2A59A"><span style="display:inline-block;width:7em;text-align:left">  VIP</span><span style="display:inline-block;width:4ch;text-align:right">71</span><span style="display:inline-block;width:8ch;text-align:left"> / 105 </span><span style="display:inline-block;width:auto;text-align:left">（67.6%）</span></div>
<div style="white-space:pre"><span style="display:inline-block;width:7em;text-align:left">  貨到付款</span><span style="display:inline-block;width:4ch;text-align:right">14</span><span style="display:inline-block;width:8ch;text-align:left"> / 249 </span><span style="display:inline-block;width:auto;text-align:left">（ 5.6%）</span></div>
</div>
```

最大的兩組差異很好讀：

- **VIP、0 → 80**：舊系統沒向 VIP 收運費（這一組都沒有大型件），規格書沒有這條。
- **滿千、離島、180 → 100**：舊系統的離島訂單滿千也不免運，規格書寫成滿千一律免運。

其他組都是這兩條規則加上其他特徵的組合。下面的比例也指向同一個方向：VIP 訂單有 67.6% 對不上，離島有 38.8%，其他特徵都在 8% 以下。

有了方向，再回頭讀程式碼就只需要找兩個地方。在 `Shipping/ShippingFeeCalculator.cs` 裡搜尋 VIP 和離島，可以找到這段判斷（示範用，已簡化）：

```csharp
static int LegacyFee(Order o)
{
    int fee = 80;
    if (o.Island) fee += 100;
    if (o.Subtotal >= 1000 && !o.Island) fee = 0;
    fee += 150 * o.BulkyItems;
    if (o.Level == "VIP" && o.BulkyItems == 0) fee = 0;   // 2021/03 老闆交代：VIP 免運
    if (o.Payment == "貨到付款") fee += 30;
    return fee;
}
```

規格書漏了兩條：**離島不適用滿千免運**，以及 **VIP 免運，但有大型件時照收**。如果照規格書直接上線，在示範資料裡，每 100 筆訂單就有將近 8 筆運費算得和以前不一樣：VIP 顧客突然被收運費，非 VIP 的離島滿千訂單則少收 80 元。

把這兩條補進新規則再跑一次：

```csharp
static int NewFee(Order o)
{
    int fee = 80;
    if (o.Island) fee += 100;                          // 離島加 100，而且不適用滿千免運
    else if (o.Subtotal >= 1000) fee = 0;
    fee += 150 * o.BulkyItems;
    if (o.Level == "VIP" && o.BulkyItems == 0) fee = 0; // VIP 免運，但有大型件時照收
    if (o.Payment == "貨到付款") fee += 30;
    return fee;
}
```

```text
訂單 1200 筆，新規則算出的運費與實收不同：0 筆（0.0%）
```

這支對照程式的用處不只是找漏洞。之後不論是整體重寫還是只重寫運費模組，**它就是驗收標準**：新程式算出來的結果和舊系統的實收紀錄對不上，就還不能上線。

反過來說，如果一個模組的規則還沒辦法用這種方式鎖住（例如結果沒有存下來、或者資料量太少），重寫它的風險就很高。這時候比較安全的順序是先修補，同時在舊系統加上紀錄，把輸入和輸出存一段時間，再來談重寫。

## 第三題：舊平台還能不能安全地跑？

這題不需要寫程式，但要逐項確認：

- 作業系統、執行環境（例如 .NET、PHP）、資料庫的版本，是否還在原廠的支援期內、還有安全更新。
- 用到的套件，能不能在一台全新的主機上重新裝起來。裝不起來，代表主機一壞就很難救回來。
- 串接的外部服務（金流、物流、簡訊）有沒有公告要停用舊版介面。
- 有沒有人能在測試機上，照著步驟把整套系統跑起來。

示範情境裡，執行環境與資料庫都還在支援期內，系統也能在測試機上重建，所以「平台撐不住」不是重寫的理由。如果結果相反，例如核心執行環境已經停止支援、升級幾乎等於改寫，那天平就會往重寫倒。

## 一張判斷表

三題的答案整理起來，就是這張表。每一列各自看，往同一欄集中的越多，越傾向那個選擇：

| 看什麼 | 傾向修補 | 傾向局部重寫 | 傾向整體重寫 |
| --- | --- | --- | --- |
| 修錯集中在哪 | 少數幾個檔案 | 一兩個模組，模組內很多檔案都在修 | 平均散在各模組，修好一處又壞另一處 |
| 舊規則能不能鎖住 | 規則只在程式碼裡，還沒辦法對照 | 該模組已能用實際資料對照 | 大部分規則有文件或測試，且已對照過 |
| 舊平台 | 執行環境、資料庫、套件都還有更新 | 部分元件停止支援，但可以單獨替換 | 核心執行環境停止支援，升級等於改寫 |
| 未來一年的需求 | 流程穩定，只有小改 | 某一塊要大改（例如換物流商） | 營運方式要大改，舊結構撐不住 |
| 能不能邊跑邊換 | 不需要換 | 新模組能和舊模組並行，逐一切換 | 只能一次切換，需要完整的回退計畫 |

照著問題的順序走，就是下面這張流程：

```mermaid caption="修補還是重寫：依序回答三個問題"
flowchart TD
    A["有人建議重寫"] --> B{"舊平台還能<br/>安全地跑？"}
    B -->|否| C{"升級平台<br/>等於改寫？"}
    C -->|否| C1["先升級平台<br/>再回到這張圖"]
    C -->|是| R["評估整體重寫<br/>先用實際資料鎖住規則"]
    B -->|是| D{"修錯集中在哪？"}
    D -->|少數檔案| P["修補這幾個檔案<br/>補上對照測試"]
    D -->|一兩個模組| E{"這個模組的規則<br/>能用實際資料對照？"}
    E -->|能| M["局部重寫該模組<br/>新舊並行<br/>對照無差異才切換"]
    E -->|還不能| P2["先修補<br/>並開始記錄輸入與輸出"]
    P2 --> E
    D -->|散在各處| F{"整體規則<br/>說得清、對照得到？"}
    F -->|是| R
    F -->|否| P2
```

套回示範情境：

- **運費模組：局部重寫。** 修錯集中、規則已經能用實收運費對照。新模組上線前先和舊模組並行，每天跑一次對照，連續一段時間差異為 0 再切換。
- **月報表：修補。** 問題集中在 `MonthlyReport.cs` 一個檔案。先拿已經確認正確的幾個月報表當標準答案，修完逐月對照。
- **其他模組：維持現狀，正常維護。**

要處理的範圍，從「整套系統」縮小到一個模組和一個檔案。

## 套用到你的系統之前

- **修錯次數是線索，不是判決。** 某個檔案修得多，可能是它最常被用到，也可能是需求一直在變。打開那幾個 commit 看實際改了什麼，再下結論。
- **commit 訊息要寫得出東西才算得出來。** 如果訊息全是「update」，程式分不出哪些是修錯；這時改用維修紀錄。判斷修錯的關鍵字也要依你們的習慣調整，例如「修改」不能算成修錯。
- **對照用的資料要涵蓋特殊情況。** 三個月的訂單可能沒遇過年節、活動、停運等情況；筆數很少的特徵（例如只有幾筆的組合）要另外確認。
- **確認「實收」真的是系統算的。** 如果客服會手動調整運費，要先把手動調整過的訂單排除，否則會把人為修改誤當成規則。
- **範例的 CSV 解析很陽春。** `Split(',')` 只適合欄位裡不會出現逗號的資料；匯出地址、備註這類欄位時，要改用正式的 CSV 解析套件。
- **全程只讀資料，不動舊系統。** 匯出 git 紀錄和訂單資料都不會改到正式環境；如果要在舊系統加紀錄，那是一次正式的修改，要照一般上線流程走。

接手前不知道系統有哪些東西，可以先看〈[沒有文件的系統，一天內畫出它的樣子](https://hn83320589.github.io/wenda-studio/blog/legacy-system-map/)〉；決定修補之後，改欄位前的檢查可以參考〈[「只是把電話拆成兩欄」，隔天報表、出貨單、後台存檔一起壞](https://hn83320589.github.io/wenda-studio/blog/column-change-impact/)〉。

> 本文的 HotspotReport 與 FeeCompare 在 Ubuntu 24.04 沙盒上用 .NET SDK 8.0.134 實際編譯執行，文中的執行結果與實際輸出一致（圖中的顏色為說明用）。示範用的 git 紀錄（108 個 commit）和 1,200 筆訂單，是用固定亂數種子的腳本產生的虛構資料；HotspotReport 的修錯數與前 3 名檔案另外用 Python 交叉比對過，結果相同。文中的 `LegacyFee` 與補上規則後的 `NewFee`，也都在同一份訂單上實際執行過，與實收運費的差異都是 0 筆。Windows 與其他版本控制工具的情況沒有實際測試。

## 學到什麼

- 「程式碼很亂」不足以決定要不要重寫。先回答三個問題：問題集中在哪、舊規則會不會消失、舊平台還能不能安全地跑。
- 問題集中在哪，可以從 git 紀錄或維修紀錄算出來。集中在一兩塊，就處理那一兩塊。
- 舊系統的規則，記錄在它算出來的每一筆結果裡。拿實際資料對照新規格，比訪談更容易找出沒人記得的特例。
- 這份對照就是之後重寫的驗收標準。還沒辦法對照的模組，先修補、先記錄，再談重寫。

如果你也正在考慮要不要把舊系統打掉重做，問達工作室可以先替它量一次：問題集中在哪、哪些規則只存在程式碼裡，讓你拿著資料再做決定。
