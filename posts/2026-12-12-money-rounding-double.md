---
title: 月結匯出比收據加總少了 154 元：AI 寫的金額計算用了 double 和 Math.Round，兩個預設值一起出錯
date: 2026-12-12
category: AI 生成程式
summary: 用 AI 產生的月結匯出程式，每個月都和收據加總差一百多元。逐張、逐行比對後，差異全落在「剛好 .5」的明細：一部分是 Math.Round 預設的銀行家捨入，一部分是 double 把 59.5 算成 59.49999999999999。這篇示範怎麼從差額找到這兩個原因、改用 decimal 並寫明捨入方式，最後把「在哪裡四捨五入」問清楚。文中 C# 程式都實際執行過。
---

會計傳來一張截圖：11 月的收據加總是 993,969 元，月結匯出的檔案寫 993,815 元，差了 154 元。

金額不大，但每個月都差，而且每個月差的數字都不一樣。這支匯出程式是老闆用 AI 產生的，跑了幾個月都沒有報錯，有人懷疑是有幾張訂單沒匯到，也有人懷疑收據開錯。

這篇示範怎麼從「差了 154 元」一路追到程式裡的兩行，以及修完之後還要問清楚的一條規則。

以下的商店、訂單編號、金額都是虛構的示範情境。文中的 C# 在 Ubuntu 24.04、.NET SDK 8.0.134 實際執行過，輸出與文中相同。示範資料是程式用固定亂數種子產生的 860 張訂單、2,108 行明細，折扣有 95 折、9 折、88 折、85 折、8 折、75 折、7 折。

## 先看程式怎麼算

匯出程式計算金額的部分只有這幾行：

```csharp
static class OldSettle
{
    internal static double LineAmount(double unitPrice, int qty, double discount)
    {
        return Math.Round(unitPrice * qty * discount);
    }

    public static Dictionary<string, double> Run(string path)
    {
        var totals = new Dictionary<string, double>();
        foreach (var l in Csv.Read(path))
        {
            var amount = LineAmount(double.Parse(l.UnitPrice), int.Parse(l.Qty), double.Parse(l.Discount));
            totals[l.OrderNo] = totals.GetValueOrDefault(l.OrderNo) + amount;
        }
        return totals;
    }
}
```

每一行明細「單價 × 數量 × 折扣」取整數，再加總成訂單金額。收據的規則也是這樣：每一行四捨五入到元。邏輯看起來一樣，問題不在流程，在兩個沒寫出來的預設值。不過一開始還不知道這件事，所以先從資料下手。

## 第一步：先確認「少了哪幾筆」還是「每筆都差一點」

差額有兩種可能：有訂單沒匯出，或是每張都算得有一點不一樣。這兩種的查法完全不同，所以先讓程式回答三個問題：訂單數對不對、差額多少、有幾張訂單金額不同。

```text
$ dotnet Settle.dll reconcile
訂單數　　　　860
收據加總　　　993,969
程式匯出　　　993,815
差額　　　　　-154
金額不同的訂單 146 張
```

訂單一張都沒少，但 860 張裡有 146 張金額不同，而且程式匯出的永遠比較少。這不是漏資料，是計算方式的問題。

## 第二步：拆到明細，看差異落在哪裡

146 張訂單太多，逐張看不完。改成逐行比對，把「程式算出來」和「收據」不同的明細挑出來，看它們有什麼共同點。結果很快就出來了：**所有不同的明細，精確值的小數部分都剛好是 .5。**

接著把「剛好 .5」的明細再分三組：

```figure caption="實際執行結果：差異只出現在精確值剛好 .5 的明細；整數部分是偶數的全部少 1 元，奇數的都正確，另外 3 行是 double 根本沒算出 .5" width="720"
<div style="font-family:var(--mono);font-size:13px;line-height:1.75;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div>明細共 2108 行，精確值剛好是 .5 的有 294 行：</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px">　double 也算出 .5、整數部分是偶數　151 行，與收據不同 <span style="color:#fff;font-weight:700">151</span> 行</div>
<div>　double 也算出 .5、整數部分是奇數　140 行，與收據不同 <span style="color:#fff;font-weight:700">　0</span> 行</div>
<div style="background:rgba(201,134,31,.30);border-left:3px solid #E9B85C;margin:0 -12px;padding:0 9px">　double 算出來不是 .5　　　　　　　　3 行，與收據不同 <span style="color:#fff;font-weight:700">　3</span> 行</div>
<div>精確值不是 .5 的明細，與收據不同 0 行</div>
<div style="height:10px"></div>
<div style="color:#8FA3AD">範例：</div>
<div style="white-space:pre;overflow:hidden">  N11-0002  450 × 1 × 0.85  精確 382.5  double 382.5             舊程式 <span style="color:#E06A5C">382</span>  收據 383</div>
<div style="white-space:pre;overflow:hidden">  N11-0010  65 × 1 × 0.9    精確 58.5   double 58.5              舊程式 <span style="color:#E06A5C">58</span>   收據 59</div>
<div style="white-space:pre;overflow:hidden">  N11-0001  175 × 3 × 0.7   精確 367.5  double 367.5             舊程式 368  收據 368</div>
<div style="white-space:pre;overflow:hidden">  N11-0042  85 × 1 × 0.7    精確 59.5   double <span style="color:#E9B85C">59.49999999999999</span> 舊程式 <span style="color:#E06A5C">59</span>   收據 60</div>
</div>
```

151 + 3 = 154 行，每行少 1 元，正好是差額 154 元。這張表把問題拆成兩個：

- **382.5 變成 382、58.5 變成 58，但 367.5 卻正確變成 368。** 同樣是 .5，整數部分是偶數的往下捨，奇數的往上進。
- **85 × 0.7 用 double 算出來是 59.49999999999999。** 數學上是 59.5，電腦裡已經差了一點點，取整數自然變成 59。

## 原因一：Math.Round 預設不是四捨五入

C# 的 `Math.Round(double)` 沒有指定捨入方式時，用的是 `MidpointRounding.ToEven`，也就是「銀行家捨入法」：剛好在中間時，取最接近的**偶數**。所以 382.5 → 382、367.5 → 368。這種做法在大量資料統計時可以讓誤差互相抵消，但它不是收據上的四捨五入。

```text
Math.Round(112.5)                                 = 112
Math.Round(112.5, MidpointRounding.AwayFromZero)  = 113
```

要四捨五入，就要明確寫 `MidpointRounding.AwayFromZero`。

## 原因二：double 存不精確 0.7

`double` 是二進位浮點數，0.7、0.1 這類十進位小數存不精確。大部分情況乘出來的結果剛好被修正回正確值（示範資料裡 85 折、9 折都沒出事），但遇到某些組合就會落在 .5 的下面一點：

```text
45 * 0.7（double）                                = 31.499999999999996
Math.Round(45 * 0.7, MidpointRounding.AwayFromZero)   = 31
Math.Round(45m * 0.7m, MidpointRounding.AwayFromZero) = 32
```

這代表**只改捨入方式還不夠**。實際把程式改成 `double` 加 `AwayFromZero` 再跑一次：

```text
舊程式：860 張訂單，合計 993,815 元
只改捨入方式：860 張訂單，合計 993,966 元
新程式：860 張訂單，合計 993,969 元
收據加總：860 張訂單，合計 993,969 元
```

差額從 154 元剩下 3 元，就是那 3 行 7 折的明細。如果只修第一個原因就收工，下個月會計會再寄一次截圖。

還有一個讓這個問題更難發現的地方：`double` 的值轉成 `decimal`，或用 `F2` 格式印出來時，會被修飾成看起來正常的數字。在 .NET 8 實際執行：

```csharp
double v = 45 * 0.7;
Console.WriteLine(v);                                            // 31.499999999999996
Console.WriteLine((decimal)v);                                   // 31.5
Console.WriteLine(v.ToString("F2", CultureInfo.InvariantCulture)); // 31.50
```

如果除錯時是把值轉成 `decimal` 或格式化後才印出來，會看到 31.5，然後百思不解為什麼取整數變成 31。這個示範的對帳程式一開始也是這樣把 3 行 double 誤差算錯組別，改成直接用 `double` 比較才分對。

把四種寫法放在一起比較：

```figure caption="實際執行結果重排成表格：只有 decimal 加 AwayFromZero 每一列都和收據規則一致；退貨（負數）要用哪一種，要先和會計確認" width="720"
<div style="font-family:var(--sans);color:#1B2B3A;padding:4px 0">
<table style="border-collapse:collapse;width:100%;font-size:14px;text-align:center">
<thead>
<tr style="background:#1B2B3A;color:#fff">
<th style="background:#1B2B3A;color:#fff;padding:9px 8px;text-align:left">算式</th><th style="background:#1B2B3A;color:#fff;padding:9px 8px">精確值</th><th style="background:#1B2B3A;color:#fff;padding:9px 8px">double<br>預設</th><th style="background:#1B2B3A;color:#fff;padding:9px 8px">double<br>AwayFromZero</th><th style="background:#1B2B3A;color:#fff;padding:9px 8px">decimal<br>預設</th><th style="background:#1B2B3A;color:#fff;padding:9px 8px">decimal<br>AwayFromZero</th>
</tr>
</thead>
<tbody style="font-family:var(--mono)">
<tr style="border-bottom:1px solid #DCE3E6"><td style="padding:8px;text-align:left">125 × 0.9</td><td>112.5</td><td style="background:#F6DAD6;color:#B03A2E">112</td><td>113</td><td style="background:#F6DAD6;color:#B03A2E">112</td><td style="background:#E3F0E6">113</td></tr>
<tr style="border-bottom:1px solid #DCE3E6"><td style="padding:8px;text-align:left">45 × 0.7</td><td>31.5</td><td style="background:#F6DAD6;color:#B03A2E">31</td><td style="background:#F6DAD6;color:#B03A2E">31</td><td>32</td><td style="background:#E3F0E6">32</td></tr>
<tr style="border-bottom:1px solid #DCE3E6"><td style="padding:8px;text-align:left">55 × 3 × 0.7</td><td>115.5</td><td style="background:#F6DAD6;color:#B03A2E">115</td><td style="background:#F6DAD6;color:#B03A2E">115</td><td>116</td><td style="background:#E3F0E6">116</td></tr>
<tr style="border-bottom:1px solid #DCE3E6"><td style="padding:8px;text-align:left">210 × 0.75</td><td>157.5</td><td>158</td><td>158</td><td>158</td><td style="background:#E3F0E6">158</td></tr>
<tr><td style="padding:8px;text-align:left">退貨 −112.5</td><td>−112.5</td><td>−112</td><td>−113</td><td>−112</td><td style="background:#FBF0DC">−113</td></tr>
</tbody>
</table>
<div style="font-size:13px;color:#5A6B75;margin-top:10px;text-align:left">紅底：和收據規則（每行四捨五入到元）不同。綠底：一致。黃底：負數的規則要先確認。</div>
</div>
```

`decimal + 預設` 在 45 × 0.7 那一列剛好對，是因為 31.5 最接近的偶數是 32，不是因為它做的是四捨五入；125 × 0.9 那一列就錯了。兩個條件要同時滿足。

## 修正：金額用 decimal，捨入方式寫出來

```csharp
static class NewSettle
{
    internal static decimal LineAmount(decimal unitPrice, int qty, decimal discount)
    {
        return Math.Round(unitPrice * qty * discount, 0, MidpointRounding.AwayFromZero);
    }

    public static Dictionary<string, decimal> Run(string path)
    {
        var totals = new Dictionary<string, decimal>();
        foreach (var l in Csv.Read(path))
        {
            var amount = LineAmount(
                decimal.Parse(l.UnitPrice, CultureInfo.InvariantCulture),
                int.Parse(l.Qty),
                decimal.Parse(l.Discount, CultureInfo.InvariantCulture));
            totals[l.OrderNo] = totals.GetValueOrDefault(l.OrderNo) + amount;
        }
        return totals;
    }
}
```

`decimal` 是十進位，0.7 就是 0.7，不會變成 0.6999…。改完後用同一份 11 月資料重跑，合計 993,969 元，和收據加總相同。

如果要找系統裡其他地方有沒有同樣的寫法，可以先用兩個 `grep` 粗篩：金額相關的程式裡有沒有 `double`／`float`，以及沒有指定捨入方式的 `Math.Round`。在示範專案放計算邏輯的資料夾執行：

```text
$ grep -rnwE 'double|float' Settlement/
Settlement/OldSettle.cs:4:    internal static double LineAmount(double unitPrice, int qty, double discount)
Settlement/OldSettle.cs:9:    public static Dictionary<string, double> Run(string path)
Settlement/OldSettle.cs:11:        var totals = new Dictionary<string, double>();
Settlement/OldSettle.cs:14:            var amount = LineAmount(double.Parse(l.UnitPrice), int.Parse(l.Qty), double.Parse(l.Discount));
$ grep -rn 'Math\.Round(' Settlement/ | grep -v MidpointRounding
Settlement/OldSettle.cs:6:        return Math.Round(unitPrice * qty * discount);
```

這只是粗篩：`Math.Round` 換行寫參數時第二個 `grep` 會漏掉，`double` 也不一定都和金額有關，找出來的位置還是要一個一個看。資料庫那一側同理，金額欄位如果是 `FLOAT`、`REAL` 這類浮點型別，也會有一樣的問題，應該用 `DECIMAL`（這一段沒有在本文執行）。

前端如果也在算金額，JavaScript 的數字同樣是 double，`Math.round` 在剛好 .5 時是往正無限大進位。在 Node.js 22 實際執行：`Math.round(112.5)` 是 113，`Math.round(-112.5)` 是 -112，`Math.round(45 * 0.7)` 是 31。前後端各算一次、規則又不同，就可能出現畫面和收據對不上的情況；比較好的做法是金額只由後端算，前端只負責顯示。

## 整理成排查順序

```mermaid caption="金額對不上時的排查順序：先分辨漏資料還是算法不同，再從明細的共同點判斷是哪一種原因"
flowchart TB
    A["月結和收據對不上"] --> B{"訂單數相同？"}
    B -- "不同" --> M["先查漏匯、重複匯<br/>（另一類問題）"]
    B -- "相同" --> C["逐行比對<br/>挑出金額不同的明細"]
    C --> D{"精確值剛好 .5？"}
    D -- "是，double 也是 .5<br/>只有偶數錯" --> E["銀行家捨入<br/>寫明 AwayFromZero"]
    D -- "是，但 double 是 .4999…" --> F["浮點數誤差<br/>改用 decimal"]
    D -- "不是 .5" --> G["捨入位置或規則不同<br/>和會計確認"]
    E --> H["同一份資料重跑對帳"]
    F --> H
    G --> H
    H --> I{"差額是 0？"}
    I -- "否" --> C
    I -- "是" --> J["規則寫下來<br/>留著當測試資料"]
```

## 修完之後還要問清楚：在哪裡四捨五入

程式改對了，還有一件事不是程式能決定的。同樣兩行 125 元、135 元打 9 折：

```text
兩行 125、135 元，打 9 折
每行先四捨五入再加總：113 + 122 = 235
整張加總後才四捨五入：260 × 0.9 = 234.0 → 234
```

兩種都是「四捨五入」，結果差 1 元。這個示範裡收據是每行四捨五入，所以程式也照做；但如果之後加了「整張訂單打折」的活動，或是會計那邊的報表是整張計算，就要先確認規則再改程式。

建議把這幾件事寫成一段文字，放在程式旁邊或文件裡：

1. **在哪裡捨入**：每一行、每張訂單，還是月結時才捨入。
2. **捨入到哪一位**：元，還是小數兩位（例如外幣）。
3. **剛好 .5 怎麼辦**：四捨五入，還是其他規則。
4. **負數怎麼辦**：退貨 −112.5 要變成 −113 還是 −112，和會計確認。

規則寫下來之後，再拿一個月的收據當成測試資料，每次修改都重跑一次對帳，差額是 0 才上線。

## 結論

這次的差額，起因是兩個沒寫出來的預設值，邏輯本身並沒有錯：

- **先分清楚是「少了幾筆」還是「每筆差一點」。** 訂單數、差額、金額不同的張數，三個數字就能分辨。
- **拆到明細找共同點。** 差異全在 .5，而且偶數才錯，幾乎就是銀行家捨入；.5 被算成 .4999，就是浮點數誤差。
- **金額用 `decimal`，`Math.Round` 一律寫明 `MidpointRounding`。** 兩個都要改，只改一個還會剩下幾元。
- **除錯時直接印原始的 double。** 轉成 decimal 或格式化後才印，會把誤差藏起來。
- **捨入的位置和負數的規則，要和會計一起決定並寫下來。**

AI 產生的程式能跑、不報錯，不代表算出來的數字是對的。如果你的系統也有「每個月都差一點」的對帳問題，問達工作室可以先用實際資料逐筆比對，找出差在哪一行、為什麼差，再決定怎麼修。

> 本文的 C# 程式（舊程式、只改捨入方式、新程式、對帳、四種寫法比較、每行與整張捨入的比較、double 轉 decimal 的印出結果）都在 Ubuntu 24.04、.NET SDK 8.0.134 實際執行過；JavaScript 的 `Math.round` 結果用 Node.js 22 執行；`grep` 在示範專案上執行。示範資料是程式產生的虛構訂單，文中的「收據金額」是用收據規則（decimal、每行四捨五入到元）計算的，代表收銀機開出的金額，不是實際收據。資料庫欄位型別的建議依一般資料型別的特性，沒有在本文執行。執行結果圖是把終端機輸出重排成圖片，表格圖是把四種寫法的輸出（另加上精確值一欄）重排成表格。
