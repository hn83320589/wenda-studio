---
title: 免運門檻從 1,500 改成 2,000，順手整理程式後 VIP 每單少收 1 元：改舊系統前，先替「現在的行為」補測試
date: 2026-12-07
category: 測試
summary: 沒有測試的舊程式，改一個數字也不知道會不會牽動別的地方。這篇用一個示範情境，說明怎麼替舊程式補「特性測試」：先開一個縫讓日期能從外面給，用 192 組輸入把現在的結果全部記下來，把這次需求寫成「預期的差異」，改完一比對就抓到順手整理時弄錯的四捨五入。文中 C# 都實際執行過。
---

老闆傳來一句話：「下個月開始，免運門檻從 1,500 改成 2,000。」

聽起來只是改一個數字。打開計算運費的程式，是一段寫了好幾年、經手過好幾個人的函式：VIP 打折、新會員折價券、12 月週年慶、離島運費，全部擠在同一個方法裡。沒有測試，沒有規格文件，網站上寫的活動說明也不確定還跟程式一不一致。

改那個數字只要十秒。難的是改完之後，怎麼確定其他規則沒有跟著變？手動下幾張單看看？VIP、折價券、週年慶、本島離島，光是組合就有 16 種，每種還要挑幾個不同的金額，點不完，也記不住哪些點過。

這篇示範的做法是：**在動手之前，先把程式「現在的行為」全部記下來，當成測試。** 改完之後，所有結果拿出來比，該變的有變、不該變的沒變，才算改完。

以下的商店、程式、金額與活動規則都是虛構的示範情境。文中的 C# 程式都在 Ubuntu 24.04、.NET SDK 8.0.134 實際執行過，輸出與文中相同。

## 舊程式不需要先「對」，要先被記下來

一般寫測試，是先知道「正確答案」，再檢查程式有沒有算出來。舊系統的麻煩在於，沒有人說得清楚正確答案是什麼：當初的需求文件找不到，寫的人離職了，網站上的活動說明可能早就跟程式對不上。

這時候程式本身就是唯一的規格。與其去猜它「應該」怎麼算，不如先記錄它「現在」怎麼算：給一組輸入，把輸出原封不動存起來，之後每次修改都拿來比對。這種測試叫做「特性測試」（characterization test），它不判斷對錯，只回答一個問題：**這次修改，有沒有改到我沒打算改的東西？**

示範的舊程式長這樣：

```csharp
// 示範用的「舊程式」：寫了好幾年、經手過好幾個人，沒有任何測試
public class PriceResult
{
    public int Items;      // 商品折扣後金額
    public int Shipping;   // 運費
    public int Total => Items + Shipping;
}

public static class OrderPricing
{
    public static PriceResult Calculate(int subtotal, string level, string region, string coupon)
    {
        decimal amt = subtotal;
        if (level == "VIP")
            amt = Math.Round(amt * 0.95m, MidpointRounding.AwayFromZero);
        if (coupon == "NEW100")
        {
            if (amt >= 1000) amt = amt - 100;
        }
        var now = DateTime.Now;
        if (now.Month == 12 && now.Day <= 10)   // 週年慶
        {
            if (amt >= 2000) amt -= 50;
        }
        var r = new PriceResult();
        r.Items = (int)amt;
        if (region == "離島") r.Shipping = 150;
        else if (amt > 1500) r.Shipping = 0;
        else r.Shipping = 80;
        return r;
    }
}
```

規則依序是：VIP 打 95 折（四捨五入到元）、`NEW100` 折價券在滿 1,000 時折 100、12 月 1 日到 10 日週年慶滿 2,000 再折 50，最後依地區算運費：離島一律 150，本島超過 1,500 免運，否則 80。

整個流程如下，後面一步一步說明：

```mermaid caption="特性測試的流程：先記錄現況、把需求寫成預期的差異，改完後只有「符合需求的變更」才放行"
flowchart TB
    B["開一個縫：日期從外面給"] --> D["列出輸入組合<br/>用舊程式記錄 golden.tsv"]
    D --> E{"記錄兩次<br/>結果一樣？"}
    E -- 不一樣 --> B
    E -- 一樣 --> F["把需求寫成預期的差異"]
    F --> G["修改程式"]
    G --> H{"比對"}
    H -- 有非預期 --> I["查原因、修正"]
    I --> G
    H -- 只有預期的變更 --> J["重新記錄基準<br/>和程式一起提交"]
    style D fill:#DCEAE7,stroke:#2F7F78
    style I fill:#F6D5CF,stroke:#B03A2E
```

## 第一步：開一個縫，讓日期可以從外面給

舊程式裡有一行 `DateTime.Now`。這代表同一組輸入，12 月 5 日跑和 12 月 15 日跑，結果會不一樣：今天記下來的結果，下週拿來比對就會「失敗」，但程式根本沒改。這種時好時壞的測試，很快就沒人相信。

所以在記錄之前，要先做一個最小的改動：把日期變成參數，原本的方法保留，改成用 `DateTime.Now` 呼叫新方法。這種「不改變行為、只讓外面能控制某個值」的切入點，常被稱為「縫」（seam）。

```diff
@@ -9,6 +9,9 @@ public class PriceResult
 public static class OrderPricing
 {
     public static PriceResult Calculate(int subtotal, string level, string region, string coupon)
+        => Calculate(subtotal, level, region, coupon, DateTime.Now);   // 原本的呼叫端不用改
+
+    public static PriceResult Calculate(int subtotal, string level, string region, string coupon, DateTime today)
     {
         decimal amt = subtotal;
         if (level == "VIP")
@@ -17,7 +20,7 @@ public static class OrderPricing
         {
             if (amt >= 1000) amt = amt - 100;
         }
-        var now = DateTime.Now;
+        var now = today;
         if (now.Month == 12 && now.Day <= 10)   // 週年慶
         {
             if (amt >= 2000) amt -= 50;
```

（上面是 `git diff` 的實際輸出，只拿掉了最前面的檔名與 index 幾行。）

這是補測試之前唯一允許的修改，而且要小到用眼睛就能確認行為沒變。其他想整理的地方，全部等測試補好再說。

## 第二步：列出輸入組合，把現在的結果全部記下來

接下來決定要餵哪些輸入。會員等級、地區、折價券、日期各兩種，全部組合起來是 16 種；金額不可能每一元都測，挑法是**看程式裡的每一個比較和每一次進位，在它兩邊各放一個值**：

- `amt > 1500`：放 1,500 和 1,501
- `amt >= 2000`、新門檻 2,000：放 2,000 和 2,001
- `amt >= 1000`（折價券）：放 990、1,030、1,099，VIP 打折後會落在 1,000 的兩側
- `Math.Round`：放幾個打 95 折後剛好是 .5 的金額，例如 1,030 × 0.95 = 978.5

最後挑了 12 個金額，乘上 16 種組合，共 192 組。記錄的程式很短，用舊程式把每一組算一次，結果寫成一個以 tab 分隔的文字檔：

```csharp
// 用法：dotnet run -- record golden.tsv   用目前的程式記錄所有組合的結果
//       dotnet run -- verify golden.tsv   用目前的程式重算，和記錄比對
var mode = args[0];
var file = args[1];

int[] subtotals = { 990, 1030, 1099, 1500, 1501, 1550, 1610, 2000, 2001, 2110, 2150, 3000 };
string[] levels = { "一般", "VIP" };
string[] regions = { "本島", "離島" };
string[] coupons = { "-", "NEW100" };
DateTime[] dates = { new(2026, 11, 20), new(2026, 12, 5) };   // 週年慶期間外、期間內

if (mode == "record")
{
    var lines = new List<string> { "小計\t會員\t地區\t折扣碼\t日期\t商品金額\t運費\t應付" };
    foreach (var s in subtotals) foreach (var l in levels) foreach (var r in regions)
    foreach (var c in coupons) foreach (var d in dates)
    {
        var p = OrderPricing.Calculate(s, l, r, c, d);
        lines.Add($"{s}\t{l}\t{r}\t{c}\t{d:yyyy-MM-dd}\t{p.Items}\t{p.Shipping}\t{p.Total}");
    }
    File.WriteAllLines(file, lines);
    Console.WriteLine($"已記錄 {lines.Count - 1} 組到 {file}");
    return;
}
```

記錄兩次，確認結果完全一樣，這份檔案才能當基準。如果兩次不一樣，代表程式裡還有別的不固定因素（時間、亂數、資料庫裡會變的資料），要回頭再開縫：

```text
$ dotnet run -- record golden.tsv
已記錄 192 組到 golden.tsv
$ dotnet run -- record golden2.tsv
$ sha256sum golden.tsv golden2.tsv
887e1ce3de71cf66ca9e043d167ae2616ac107498e90c20b9c0e8055090046a9  golden.tsv
887e1ce3de71cf66ca9e043d167ae2616ac107498e90c20b9c0e8055090046a9  golden2.tsv
```

這份 `golden.tsv` 要和程式一起放進版本控制。它就是這段程式目前的「規格」，而且是可以被執行檢查的規格。

## 記錄時看到奇怪的結果：照記，不要順手修

把檔案打開來看，通常會發現幾個怪地方。這個示範裡就有兩個：

```figure caption="golden.tsv 節錄（實際輸出）：剛好 1,500 元還是收運費；用了折價券之後跌破門檻，也要付運費" width="720"
<div style="font-family:var(--mono);font-size:14px;line-height:1.85;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="white-space:pre;color:#8FA3AD"><span style="display:inline-block;width:62px">小計</span><span style="display:inline-block;width:56px">會員</span><span style="display:inline-block;width:56px">地區</span><span style="display:inline-block;width:80px">折扣碼</span><span style="display:inline-block;width:112px">日期</span><span style="display:inline-block;width:84px;text-align:right">商品金額</span><span style="display:inline-block;width:56px;text-align:right">運費</span><span style="display:inline-block;width:64px;text-align:right">應付</span></div>
<div style="white-space:pre;background:rgba(201,134,31,.22);border-left:3px solid #C9861F;margin:0 -12px;padding:0 9px;color:#fff"><span style="display:inline-block;width:62px">1500</span><span style="display:inline-block;width:56px">一般</span><span style="display:inline-block;width:56px">本島</span><span style="display:inline-block;width:80px">-</span><span style="display:inline-block;width:112px">2026-11-20</span><span style="display:inline-block;width:84px;text-align:right">1500</span><span style="display:inline-block;width:56px;text-align:right">80</span><span style="display:inline-block;width:64px;text-align:right">1580</span></div>
<div style="white-space:pre"><span style="display:inline-block;width:62px">1501</span><span style="display:inline-block;width:56px">一般</span><span style="display:inline-block;width:56px">本島</span><span style="display:inline-block;width:80px">-</span><span style="display:inline-block;width:112px">2026-11-20</span><span style="display:inline-block;width:84px;text-align:right">1501</span><span style="display:inline-block;width:56px;text-align:right">0</span><span style="display:inline-block;width:64px;text-align:right">1501</span></div>
<div style="white-space:pre"><span style="display:inline-block;width:62px">1550</span><span style="display:inline-block;width:56px">一般</span><span style="display:inline-block;width:56px">本島</span><span style="display:inline-block;width:80px">-</span><span style="display:inline-block;width:112px">2026-11-20</span><span style="display:inline-block;width:84px;text-align:right">1550</span><span style="display:inline-block;width:56px;text-align:right">0</span><span style="display:inline-block;width:64px;text-align:right">1550</span></div>
<div style="white-space:pre;background:rgba(201,134,31,.22);border-left:3px solid #C9861F;margin:0 -12px;padding:0 9px;color:#fff"><span style="display:inline-block;width:62px">1550</span><span style="display:inline-block;width:56px">一般</span><span style="display:inline-block;width:56px">本島</span><span style="display:inline-block;width:80px">NEW100</span><span style="display:inline-block;width:112px">2026-11-20</span><span style="display:inline-block;width:84px;text-align:right">1450</span><span style="display:inline-block;width:56px;text-align:right">80</span><span style="display:inline-block;width:64px;text-align:right">1530</span></div>
</div>
```

1. **剛好 1,500 元還是要付 80 元運費。** 網站寫「滿 1,500 免運」，程式寫的是 `amt > 1500`，差一個等號。
2. **用了折價券之後跌破門檻，就要付運費。** 1,550 元的訂單用 `NEW100` 折成 1,450，再加 80 元運費，實付 1,530，只比不用折價券少 20 元。

看到這種結果，直覺會想順手修掉。先不要。理由有三個：

- **你不知道這是 bug 還是當初刻意的。** 「折價後未滿門檻要付運費」很可能是老闆當年的決定。
- **可能有別的地方依賴它。** 例如報表或對帳程式，是照「現在的算法」去核對金額的。
- **混在一起改，出事時分不清是哪個改動造成的。** 這次的任務是改門檻，就只改門檻。

正確的做法是照現在的結果記下來，另外列一張「待確認」清單拿去問老闆。確認是 bug，再開一次獨立的修改，到時候這份基準一樣能幫你確認「只改到那一個地方」。

這裡也順帶留了一個問題：新門檻要寫成 `> 2000` 還是 `>= 2000`？為了不改到其他行為，這次先沿用原本的 `>`，和「剛好 1,500 要不要收運費」一起放進待確認清單。

## 第三步：把這次的需求寫成「預期的差異」

有了基準，比對就不是「結果完全一樣」，而是「只有該變的地方變了」。這次的需求翻成程式的語言是：**本島、商品金額在 1,501 到 2,000 之間的組合，原本免運，之後要收 80 元；其他所有組合，結果一律不變。**

```csharp
// verify：舊結果套上「這次需求預期的變化」，和新程式算出來的比
int same = 0, changed = 0;
var unexpected = new List<string>();
foreach (var line in File.ReadLines(file).Skip(1))
{
    var f = line.Split('\t');
    int s = int.Parse(f[0]), oldItems = int.Parse(f[5]), oldShip = int.Parse(f[6]);
    var d = DateTime.Parse(f[4]);

    // 這次的需求：本島免運門檻 1,500 → 2,000，其他規則一律不變
    int expItems = oldItems;
    int expShip = (f[2] == "本島" && oldItems > 1500 && oldItems <= 2000) ? 80 : oldShip;

    var p = OrderPricing.Calculate(s, f[1], f[2], f[3], d);
    if (p.Items == expItems && p.Shipping == expShip)
    {
        if (expShip == oldShip) same++; else changed++;
    }
    else
    {
        unexpected.Add($"{s,5} {f[1],-3} {f[2]} {f[3],-6} {d:MM/dd}  預期 {expItems}+{expShip}={expItems + expShip}  實際 {p.Items}+{p.Shipping}={p.Total}");
    }
}
Console.WriteLine($"共 {same + changed + unexpected.Count} 組：不變 {same}、符合需求的變更 {changed}、非預期 {unexpected.Count}");
unexpected.ForEach(Console.WriteLine);
Environment.ExitCode = unexpected.Count == 0 ? 0 : 1;
```

寫好之後，**先在還沒改的程式上跑一次**。這時它應該要失敗，而且失敗的範圍剛好是這次要改的部分：

```text
$ dotnet run -- verify golden.tsv
共 192 組：不變 159、符合需求的變更 0、非預期 33
 1501 一般  本島 -      11/20  預期 1501+80=1581  實際 1501+0=1501
 1501 一般  本島 -      12/05  預期 1501+80=1581  實際 1501+0=1501
 1550 一般  本島 -      11/20  預期 1550+80=1630  實際 1550+0=1550
（以下 30 列略）
```

這一步是在檢查「需求寫對了沒」。33 組都是本島、金額落在 1,501 到 2,000 之間、原本免運的組合，和預期一致。如果這裡一列都沒有失敗，或失敗的範圍很奇怪，代表規則寫錯了，改程式之前就要先修正它。

## 第四步：改程式，比對抓到一個「順手」的錯

真正修改時，工程師覺得原本的程式太亂，順手整理了一下：數字抽成常數、`if` 改成三元運算、週年慶判斷抽成方法。看起來乾淨很多：

```csharp
public static class OrderPricing
{
    const decimal VipRate = 0.95m;
    const decimal FreeShippingThreshold = 2000m;   // 原本 1500
    const int MainIslandShipping = 80;
    const int OuterIslandShipping = 150;

    public static PriceResult Calculate(int subtotal, string level, string region, string coupon)
        => Calculate(subtotal, level, region, coupon, DateTime.Now);

    public static PriceResult Calculate(int subtotal, string level, string region, string coupon, DateTime today)
    {
        decimal amt = subtotal;
        if (level == "VIP") amt = Math.Round(amt * VipRate);
        if (coupon == "NEW100" && amt >= 1000) amt -= 100;
        if (IsAnniversary(today) && amt >= 2000) amt -= 50;

        return new PriceResult
        {
            Items = (int)amt,
            Shipping = region == "離島" ? OuterIslandShipping
                     : amt > FreeShippingThreshold ? 0
                     : MainIslandShipping,
        };
    }

    static bool IsAnniversary(DateTime d) => d.Month == 12 && d.Day <= 10;
}
```

編譯通過。用一般會員、本島、不用折價券試 1,500、1,800、2,500 三個金額，應付分別是 1,580、1,880、2,500，都符合新門檻。然後跑比對：

```figure caption="實際執行結果：門檻的 33 組變更裡有 27 組符合預期，另外 40 組非預期，全部是 VIP、而且打折後剛好是 .5 的金額（40 列中節錄 6 列）" width="760"
<div style="font-family:var(--mono);font-size:14px;line-height:1.85;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="color:#8FA3AD;white-space:pre">$ dotnet run -- verify golden.tsv</div>
<div style="white-space:pre;color:#fff">共 192 組：不變 125、符合需求的變更 27、<span style="color:#FF9C8F">非預期 40</span></div>
<div style="white-space:pre;background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">  990 VIP 本島 -      11/20  預期 941+80=1021  實際 940+80=1020</div>
<div style="white-space:pre;background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff"> 1030 VIP 本島 -      11/20  預期 979+80=1059  實際 978+80=1058</div>
<div style="white-space:pre;background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff"> 1550 VIP 本島 -      11/20  預期 1473+80=1553  實際 1472+80=1552</div>
<div style="white-space:pre;background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff"> 2110 VIP 本島 -      11/20  預期 2005+0=2005  實際 2004+0=2004</div>
<div style="white-space:pre;background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff"> 2110 VIP 本島 NEW100 11/20  預期 1905+80=1985  實際 1904+80=1984</div>
<div style="white-space:pre;background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff"> 2150 VIP 本島 -      11/20  預期 2043+0=2043  實際 2042+0=2042</div>
<div style="white-space:pre;color:#8FA3AD">（其餘 34 列略）</div>
<div style="height:14px;border-bottom:1px dashed #3C5163;margin-bottom:12px"></div>
<div style="color:#8FA3AD;font-family:var(--sans)">把 MidpointRounding.AwayFromZero 加回去之後</div>
<div style="white-space:pre;color:#8FA3AD">$ dotnet run -- verify golden.tsv</div>
<div style="white-space:pre;color:#7FC4A8">共 192 組：不變 159、符合需求的變更 33、非預期 0</div>
</div>
```

40 組非預期，全部是 VIP，差額都是 1 元。原因在這一行：

```csharp
if (level == "VIP") amt = Math.Round(amt * VipRate);
```

舊程式寫的是 `Math.Round(amt * 0.95m, MidpointRounding.AwayFromZero)`，整理時第二個參數不見了。`Math.Round` 不指定進位方式時，預設是 `MidpointRounding.ToEven`：剛好是 .5 的時候，捨入到最接近的**偶數**，也就是常說的「銀行家捨入」。978.5 會變成 978，不是 979。

這個錯有幾個特性，讓它很難靠手動測出來。下表左邊是小計乘上 0.95 的原始結果，「舊」是舊程式的 `AwayFromZero`，「新」是整理後的 `ToEven`：

| 小計 | × 0.95 | 舊 | 新 |
| --- | --- | --- | --- |
| 990 | 940.5 | 941 | 940 |
| 1,030 | 978.5 | 979 | 978 |
| 1,550 | 1,472.5 | 1,473 | 1,472 |
| 1,610 | 1,529.5 | 1,530 | 1,530 |
| 2,110 | 2,004.5 | 2,005 | 2,004 |
| 2,150 | 2,042.5 | 2,043 | 2,042 |

- **只有 VIP、而且打折後剛好是 .5 的金額才會錯。** 手動試的 1,500、1,800、2,500 都不是。
- **就算挑到 .5，也可能剛好不會錯。** 1,610 × 0.95 = 1,529.5，往偶數捨入和四捨五入都是 1,530。這組在比對結果裡沒有出現，不是因為它被測漏，而是兩種算法剛好一樣。
- **錯了也不會報錯。** 每張單少收 1 元，系統照常運作，要到月底對帳差了一些零頭，才會有人開始找。

修正就是把參數加回去：

```csharp
if (level == "VIP") amt = Math.Round(amt * VipRate, MidpointRounding.AwayFromZero);
```

再跑一次比對，如上圖下半部：不變 159、符合需求的變更 33、非預期 0，結束代碼 0。33 組變更和第三步「還沒改程式時失敗的 33 組」是同一批，需求做到了，其他地方沒動到。

## 第五步：更新基準，差異拿給老闆看

確認之後，用新程式重新記錄一次基準，連同程式一起提交。`git diff` 剛好 33 列改變：

```text
$ dotnet run -- record golden.tsv
已記錄 192 組到 golden.tsv
$ git diff --stat golden.tsv
 golden.tsv | 66 +++++++++++++++++++++++++++++++-------------------------------
 1 file changed, 33 insertions(+), 33 deletions(-)
```

這份差異不只是給工程師看的。它是一張「這次修改之後，哪些訂單的金額會變」的清單，非技術背景的老闆也看得懂。例如其中這兩列：

```text
-2000	一般	本島	-	2026-12-05	1950	0	1950
+2000	一般	本島	-	2026-12-05	1950	80	2030
```

週年慶期間買 2,000 元，折 50 變成 1,950，在新規則下沒有超過 2,000，要付 80 元運費，實付 2,030。舊規則下這筆是免運的。這是不是老闆想要的結果？程式沒辦法回答，但現在至少有人會在上線前看到它，而不是等客人來問。

## 先從哪裡開始補

一個沒有測試的舊系統，不可能一次全部補上，也沒有必要。比較實際的順序是：

1. **這次要改的那段。** 像本文一樣，改之前先補，改完就有一份基準留下來。
2. **最常被改、最常出問題的地方。** 看版本控制的修改紀錄，哪些檔案最常被動；看問題回報，哪些功能最常被抱怨。
3. **先挑純計算的函式。** 價格、運費、薪資、報表數字這類「給輸入、得輸出」的程式最好記錄。會讀寫資料庫或檔案的程式也能做，但要先開縫把資料來源換掉，或改成記錄它寫出去的內容，工作量大很多，值得的時候再做。

另外，本文為了在沙盒裡能實際執行（沙盒無法下載套件），用一支 console 程式示範記錄和比對。實際專案裡，可以把同樣的做法放進團隊用的測試框架，例如 xUnit 或 NUnit：讀入 `golden.tsv`，每一列當成一個測試案例，就能和其他測試一起在建置時自動跑。框架的寫法本文沒有實際執行。

## 結論

改舊系統最怕的不是改不出來，而是改完不知道動到了什麼。特性測試處理的就是這件事：

- **先記錄，不判斷。** 程式現在怎麼算就怎麼記，奇怪的結果另外列待確認，不在同一次修改裡修。
- **先開縫，再記錄。** 時間、亂數這類每次跑都會變的東西，要先能從外面固定，基準才可靠。
- **挑值看程式。** 每個比較的兩側、每次進位的 .5，都要有一組輸入。
- **需求寫成預期的差異。** 改之前先跑一次，失敗的範圍要剛好等於這次要改的範圍；改之後，非預期要是 0。
- **基準跟著程式走。** 放進版本控制，下一個接手的人改之前就有東西可以比。

這次抓到的是 1 元的四捨五入，在別的系統可能是報表少一欄、批次少算一天。如果你手上的系統也是「改一行就怕壞三個地方」，問達工作室可以先幫你找出這次要動的範圍、補上這類測試，再開始修改。

> 本文的 C# 程式（舊程式、加上日期參數後的版本、記錄與比對程式、整理後的版本與修正）都在 Ubuntu 24.04、.NET SDK 8.0.134 實際執行過，文中的輸出（記錄結果、雜湊值、三次比對結果、`git diff`）與實際輸出相同；比對結果太長的地方有節錄並標註，執行結果圖是把終端機輸出重排成圖片，文字未更動。xUnit、NUnit 的寫法沒有實際執行。`Math.Round` 的預設進位方式（`MidpointRounding.ToEven`）由本文的比對結果實際觀察到，與 .NET 官方文件的說明一致。
