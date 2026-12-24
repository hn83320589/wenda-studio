---
title: 老闆說「做個線上報修 App 就不會漏單」，三個月的紀錄一對：漏掉的 9 張早就登記進 Excel 了：需求寫成規格之前，先畫「現在怎麼做」
date: 2026-12-24
category: 系統分析
summary: 想做新系統的時候，說出口的常常已經是一個解法，問題本身反而沒講清楚。這篇用一個維修公司的示範情境，說明怎麼跟著一張單走一遍畫出現況流程、用三個月的舊資料確認問題落在哪個交接點、再把「做一個 App」改寫成能驗收的條件。文中 C# 程式實際執行過。
---

一家做水電、冷氣維修的小公司，老闆、一位助理、三位師傅。上個月有客人打電話來罵：「我四天前就報修了，到現在都沒人來。」

老闆找人做系統，開口第一句是：

> 「我想做一個 App，讓客人可以線上報修，這樣就不會漏單了。」

聽起來很合理，也很容易直接開始估價：客人登入、填報修表單、上傳照片、後台列表、推播通知……做完大概要一兩個月。

但這句話裡其實有兩件事。「不會漏單」是老闆想要的結果；「線上報修 App」是他猜的解法。解法要對，前提是單子真的漏在「客人報修」這一步。如果單子是在報修之後才漏掉的，App 做得再好，該漏的還是會漏。

這篇示範的做法，是在寫規格之前先花一點時間做三件事：**跟著一張單走一遍，畫出現在怎麼做；用手上的舊資料確認問題落在哪裡；最後把需求寫成做完之後能驗收的條件。**

以下的公司、人名、單號、時間與數字都是虛構的示範情境。文中的 C# 程式在 Ubuntu 24.04、.NET SDK 8.0.134 實際執行過，輸出與文中相同。

## 第一步：跟著一張單走一遍，問「上週那張」，別問「通常怎麼做」

畫現況流程，最常見的錯誤是請老闆描述「我們的流程」。老闆描述的，通常是他以為的流程，或是剛開業時定下來的流程。

比較準的問法，是挑一張**上週實際發生的單**，從頭問到尾：

- 這張單是怎麼進來的？電話、LINE、還是客人直接到店？
- 第一個知道的人是誰？他寫在哪裡？
- 下一個人怎麼知道輪到他了？他從哪裡看到這張單？
- 每一步做完，留下了什麼紀錄？紀錄在誰手上？
- 最後怎麼算「結束」？錢是根據什麼收的？

問完一張，再問例外：**下班之後、週末、師傅請假、客人改時間、修一次修不好**，這些時候誰接手、寫在哪裡。漏單通常發生在例外，不會發生在大家天天在做的那條路上。

另外，盡量拿到實際的東西：空白的紙本單據、正在用的 Excel、群組的對話匯出。照片或匯出檔比口述可靠，也是下一步要用的資料。（拿到的資料裡有客人的姓名、電話、地址，分析時先換成代號；本文的示範資料也已經是代號。）

這個示範情境問完之後，畫出來的現況是這樣：

```mermaid caption="現況流程（示範情境）：一張單的資料分散在 Excel、LINE 群組、紙本和師傅身上；紅色是交接之後沒有留下紀錄的地方，橘色是客人問進度時助理要做的事"
flowchart TB
    A["客人報修<br/>電話、LINE、到店"] --> B["登記到 Excel 叫修紀錄<br/>平日：助理<br/>週六下午、晚上：老闆補登"]
    B --> C["① 派工<br/>助理看 Excel<br/>把新單貼進 LINE 群組<br/>Excel 上看不出派了沒"]
    C --> D["師傅到場維修"]
    D --> E["師傅在群組回「完工」<br/>客人在紙本完工單上簽名"]
    E --> F["② 紙本完工單帶回公司<br/>助理照紙本<br/>補上 Excel 的完工日"]
    F --> G["月底依 Excel 完工日請款"]
    Q["客人打來問進度"] -.-> H["助理往上翻 LINE 群組<br/>找不到就打給師傅"]
    style C fill:#F6D5CF,stroke:#B03A2E
    style F fill:#F6D5CF,stroke:#B03A2E
    style H fill:#F6E7CC,stroke:#C9861F
```

畫出來之後，有兩個地方特別可疑：

- **① 派工。** 「這張單派了沒」只存在 LINE 群組裡，Excel 上看不出來。助理每天要靠記憶判斷哪幾張是新的、還沒貼過。
- **② 完工回報。** 師傅在群組說完工，但請款看的是 Excel 的完工日，而完工日要等紙本帶回來才會補上。同一件事記在兩個地方，只有其中一個算數。

不過，這只是「可疑」。流程圖畫得出哪裡**可能**出事，畫不出哪裡**真的**出事、出了幾次。這要用資料確認。

## 第二步：用三個月的舊資料，確認問題落在哪個交接點

手上有兩份資料：Excel 叫修紀錄（每張單的登記時間、來源、客戶代號、問題、完工日、請款月、備註），和 LINE 派工群組的對話匯出。兩份都是平常就在產生的東西，不需要另外請人記錄。

把兩份對起來，就能回答幾個問題：

1. Excel 有登記、群組裡卻從來沒出現派工訊息的單，有幾張？什麼時候登記的？
2. 師傅在群組說完工了、Excel 卻沒有完工日的單，有幾張？這些單月底不會請款。
3. 從登記到派工等了多久？客人打來問進度的次數，跟等待時間有沒有關係？

示範用的群組匯出是簡化過的格式，每行是「日期 時間 發言者 內容」，派工訊息寫成「派工 R0123 …」，完工寫成「R0123 完工」。實際的 LINE 匯出格式不一樣，解析的部分要照實際檔案調整。

```csharp
// 現況分析：把 Excel 叫修紀錄和 LINE 派工群組對起來，找出單子在哪個交接點出事
// 用法：dotnet run -- <叫修紀錄.csv> <派工群組.txt>
using System.Globalization;
using System.Text.RegularExpressions;

var inv = CultureInfo.InvariantCulture;
var tickets = File.ReadLines(args[0]).Skip(1).Select(l => l.Split(',')).Select(c => new Ticket(
    c[0], DateTime.ParseExact(c[1], "yyyy-MM-dd HH:mm", inv), c[2], c[3], c[5],
    c[6] == "" ? null : DateOnly.ParseExact(c[6], "yyyy-MM-dd", inv), c[8])).ToList();

// 群組訊息只認兩種：「派工 R0123 …」和「R0123 完工」
var dispatched = new Dictionary<string, DateTime>();
var finished = new Dictionary<string, DateTime>();
var msg = new Regex(@"^(\d{4}/\d\d/\d\d \d\d:\d\d) \S+ (?:派工 (R\d{4})|(R\d{4}) 完工)");
foreach (var line in File.ReadLines(args[1]))
{
    var m = msg.Match(line);
    if (!m.Success) continue;
    var at = DateTime.ParseExact(m.Groups[1].Value, "yyyy/MM/dd HH:mm", inv);
    if (m.Groups[2].Success) dispatched.TryAdd(m.Groups[2].Value, at);
    else finished.TryAdd(m.Groups[3].Value, at);
}

string Day(DateTime t) => $"{t:MM-dd}({"日一二三四五六"[(int)t.DayOfWeek]}) {t:HH:mm}";
string Slot(DateTime t) => t.DayOfWeek switch
{
    DayOfWeek.Sunday => "週日",
    DayOfWeek.Saturday => t.Hour < 12 ? "週六上午" : "週六 12:00 後",
    _ => t.Hour is >= 8 and < 17 ? "平日上班時間" : "平日 17:00 後",
};
int Asks(Ticket t) => !t.Note.Contains("問進度") ? 0 : Regex.Match(t.Note, @"x(\d)") is { Success: true } x ? int.Parse(x.Groups[1].Value) : 1;
double Median(IEnumerable<double> xs) { var a = xs.Order().ToArray(); return a.Length == 0 ? 0 : a.Length % 2 == 1 ? a[a.Length / 2] : (a[a.Length / 2 - 1] + a[a.Length / 2]) / 2; }

Console.WriteLine($"叫修紀錄 {tickets.Count} 張（{tickets.Min(t => t.At):yyyy-MM-dd} ～ {tickets.Max(t => t.At):yyyy-MM-dd}），群組派工 {dispatched.Count} 則、完工 {finished.Count} 則");
Console.WriteLine("來源：" + string.Join("｜", tickets.GroupBy(t => t.Source).OrderByDescending(g => g.Count()).Select(g => $"{g.Key} {g.Count()}")));

// ① Excel 有登記，群組裡找不到派工訊息
var missed = tickets.Where(t => !dispatched.ContainsKey(t.Id)).ToList();
Console.WriteLine($"\n① Excel 有登記、群組裡沒有派工：{missed.Count} 張");
foreach (var t in missed)
{
    var again = tickets.FirstOrDefault(n => n.Customer == t.Customer && n.Problem == t.Problem && n.At > t.At && n.At <= t.At.AddDays(7));
    Console.WriteLine($"   {t.Id} {Day(t.At)} {t.Source} {t.Problem}  " +
        (again is null ? "之後沒有再登記" : $"→ {Day(again.At)} 客人再打來，另開 {again.Id}（{(again.At - t.At).TotalDays:F0} 天後）"));
}
Console.WriteLine("   依登記時段：" + string.Join("｜", missed.GroupBy(t => Slot(t.At)).OrderByDescending(g => g.Count()).Select(g => $"{g.Key} {g.Count()}")));
Console.WriteLine("   依來源：" + string.Join("｜", missed.GroupBy(t => t.Source).OrderByDescending(g => g.Count()).Select(g => $"{g.Key} {g.Count()}")));

// ② 師傅在群組說完工了，Excel 沒有完工日，月底就不會請款
var unbilled = tickets.Where(t => finished.ContainsKey(t.Id) && t.Done is null).ToList();
Console.WriteLine($"\n② 群組裡回報完工、Excel 沒有完工日（沒請款）：{unbilled.Count} 張");
Console.WriteLine("   " + string.Join("、", unbilled.Select(t => $"{t.Id}（{finished[t.Id]:MM-dd} 完工）")));

// ③ 依登記時段分組：漏派幾張、等派工多久、客人打來問進度幾次
string Pad(string x, int width) => x.PadRight(width - x.Count(c => c > 127));   // 中文字佔兩格
Console.WriteLine("\n③ 依登記時段分組");
Console.WriteLine("   登記時段        張數  漏派  等派工(中位數)  問進度  每 10 張被問");
string[] slots = { "平日上班時間", "平日 17:00 後", "週六上午", "週六 12:00 後", "週日" };
foreach (var s in slots)
{
    var g = tickets.Where(t => Slot(t.At) == s).ToList();
    var waits = g.Where(t => dispatched.ContainsKey(t.Id)).Select(t => (dispatched[t.Id] - t.At).TotalHours);
    var asks = g.Sum(Asks);
    Console.WriteLine($"   {Pad(s, 14)}{g.Count,6}{g.Count(t => !dispatched.ContainsKey(t.Id)),6}{Median(waits),11:F1} 小時{asks,8}{asks * 10.0 / g.Count,11:F1}");
}
Console.WriteLine($"   合計{tickets.Count,16}{missed.Count,6}{"",16}{tickets.Sum(Asks),8}{tickets.Sum(Asks) * 10.0 / tickets.Count,11:F1}");

record Ticket(string Id, DateTime At, string Source, string Customer, string Problem, DateOnly? Done, string Note);
```

在示範資料上執行的結果：

```text
$ dotnet run -- ../叫修紀錄.csv ../派工群組.txt
叫修紀錄 313 張（2026-09-01 ～ 2026-11-30），群組派工 304 則、完工 304 則
來源：電話 210｜LINE 83｜現場 20

① Excel 有登記、群組裡沒有派工：9 張
   R0021 09-05(六) 18:22 LINE 冷氣不冷  → 09-09(三) 09:38 客人再打來，另開 R0031（4 天後）
   R0087 09-26(六) 18:10 LINE 冷氣不冷  → 09-30(三) 14:31 客人再打來，另開 R0101（4 天後）
   R0163 10-17(六) 18:54 LINE 冷氣不冷  → 10-21(三) 15:43 客人再打來，另開 R0172（4 天後）
   R0174 10-21(三) 17:07 電話 冷氣漏水  → 10-24(六) 15:03 客人再打來，另開 R0183（3 天後）
   R0192 10-27(二) 09:11 電話 插座跳電  → 10-31(六) 15:36 客人再打來，另開 R0207（4 天後）
   R0208 10-31(六) 16:21 電話 熱水器不熱  → 11-04(三) 15:32 客人再打來，另開 R0222（4 天後）
   R0210 10-31(六) 16:41 LINE 熱水器不熱  → 11-02(一) 15:39 客人再打來，另開 R0213（2 天後）
   R0259 11-14(六) 18:35 LINE 插座跳電  → 11-16(一) 09:27 客人再打來，另開 R0262（2 天後）
   R0277 11-20(五) 18:39 LINE 馬桶漏水  → 11-23(一) 09:20 客人再打來，另開 R0282（3 天後）
   依登記時段：週六 12:00 後 6｜平日 17:00 後 2｜平日上班時間 1
   依來源：LINE 6｜電話 3

② 群組裡回報完工、Excel 沒有完工日（沒請款）：5 張
   R0011（09-04 完工）、R0045（09-16 完工）、R0102（10-01 完工）、R0141（10-12 完工）、R0215（11-05 完工）

③ 依登記時段分組
   登記時段        張數  漏派  等派工(中位數)  問進度  每 10 張被問
   平日上班時間     174     1        1.4 小時      28        1.6
   平日 17:00 後     72     2       13.8 小時      40        5.6
   週六上午          20     0        1.4 小時       3        1.5
   週六 12:00 後     34     6       40.1 小時      44       12.9
   週日              13     0       15.1 小時       3        2.3
   合計             313     9                     118        3.8
```

## 讀結果：漏掉的單早就登記好了

先看 ①。九張漏派的單，**全部都已經登記在 Excel 裡**，而且其中六張是客人自己用 LINE 傳來的。也就是說，這幾張單在「客人報修」這一步完全沒有問題：客人報了、公司也收到了、也寫下來了，漏在登記之後、派工之前。

這九張最後都是客人過了兩到四天自己打電話來催，助理才另開一張新單。所以 Excel 裡的 313 張，實際上是 304 件報修，其中九件被登記了兩次。這也是為什麼程式要比對「同一位客戶、同一個問題、七天內再登記」：漏掉的單通常就是這樣被發現的。

再看 ③ 的分組，問題集中得很明顯：

- **週六 12:00 後登記的 34 張，漏了 6 張。** 平日上班時間登記的 174 張，只漏了 1 張。
- 週六下午的單，從登記到派工的中位數是 **40.1 小時**，平日上班時間是 1.4 小時。
- 客人打來問進度的次數，也跟著等待時間走：週六下午的單每 10 張被問 12.9 次，平日上班時間是 1.6 次。

② 是另一個交接點：五張單師傅在群組裡回報完工了，Excel 卻沒有完工日。照現在的流程，這五張不會請款。

這幾個數字有兩點要注意：

- **程式找到的是候選名單，每一張都要回頭查證。** 例如師傅在群組裡把單號打錯，程式也會把那張算成「沒派工」。示範情境裡，這九張和五張都回頭對過紙本與群組，確認屬實。
- **「問進度」的次數是下限。** 它來自助理手寫的備註，忙的時候不一定會記。只能拿來比較時段之間的差異，不能當成精確的次數。

## 第三步：數字告訴你在哪裡，人告訴你為什麼

資料指出了「週六下午」和「完工回報」兩個位置，接下來拿著這兩個位置回去問人。示範情境裡問到的是：

- **週六下午的單。** 助理週六只上半天，下午和週日的單由老闆用手機補登進 Excel。週一早上，助理要從 Excel 裡找出「週末進來、還沒貼過群組」的單，但 Excel 沒有「派了沒」這一欄，只能靠印象往下找。平日晚上補登的單也是同樣的情況，只是隔一個晚上，比較不容易漏。
- **完工沒請款的單。** 紙本完工單在師傅車上放了幾天，後來找不到了。師傅覺得自己已經在群組回報過，助理則是沒看到紙本就不會補完工日。
- **客人問進度。** 助理要在群組裡往上翻，找到那張單派給誰，再打給師傅問到哪了。週六下午的單等得久，客人就打得多。
- **平日上班時間漏掉的那一張，問不出原因。** 這種就老實列進「還不知道」，不要硬湊一個理由。

到這裡，老闆一開始的那句話可以重新看一次：「做一個 App 讓客人線上報修，就不會漏單。」這三個月裡，客人報修這一步沒有漏過任何一張；漏單發生在**登記之後沒有人知道它還沒派**，和**完工之後只有紙本算數**。線上報修 App 改善的是入口，這兩個地方它碰不到。

## 第四步：把「做一個 App」改寫成要解決的問題，再寫成能驗收的條件

找到問題落點之後，需求就可以重寫了。每一條需求都要能回答一個問題：**做完之後，怎麼確認它做到了？**

```figure caption="把老闆原本說的話改寫成驗收條件（示範情境）：每一條都寫明怎麼測、什麼算通過；「線上報修」和這次查到的問題無關，先不做" width="480"
<div style="font-family:var(--sans);color:#1B2B3A;font-size:14.5px;line-height:1.6;display:flex;flex-direction:column;gap:8px">
<div style="border:1px solid #C9D6DB;border-radius:8px;overflow:hidden"><div style="background:#F6F1E8;padding:6px 12px;font-weight:700">「不要再漏單」</div><div style="padding:8px 12px">每張單登記後一定有狀態，一開始是「待派工」。每天 08:00 的待辦清單列出所有還在待派工的單。<br><span style="color:#2F7F78;font-weight:700">驗收：</span>週六下午登記 3 張，週一早上待辦清單上 3 張都在。</div></div>
<div style="border:1px solid #C9D6DB;border-radius:8px;overflow:hidden"><div style="background:#F6F1E8;padding:6px 12px;font-weight:700">「師傅修完要記得回報」</div><div style="padding:8px 12px">師傅在手機上按「完工」就算完工，這張單自動進入「待請款」，不需要等紙本。<br><span style="color:#2F7F78;font-weight:700">驗收：</span>師傅按完工、不交紙本，月底的請款清單裡有這張。</div></div>
<div style="border:1px solid #C9D6DB;border-radius:8px;overflow:hidden"><div style="background:#F6F1E8;padding:6px 12px;font-weight:700">「客人一直打來問」</div><div style="padding:8px 12px">輸入客戶代號或電話，畫面顯示目前狀態、派給哪位師傅。<br><span style="color:#2F7F78;font-weight:700">驗收：</span>助理接到電話，不翻群組、不打給師傅就能回答。</div></div>
<div style="border:1px solid #C9D6DB;border-radius:8px;overflow:hidden"><div style="background:#F6F1E8;padding:6px 12px;font-weight:700">（查資料時發現）重複開單</div><div style="padding:8px 12px">同一位客戶 7 天內有未完工的單，登記時提示前一張單號與狀態。<br><span style="color:#2F7F78;font-weight:700">驗收：</span>拿這三個月的 9 組重複單來測，9 組都要跳出提示。</div></div>
<div style="border:1px dashed #9AAAB2;border-radius:8px;overflow:hidden;color:#5A6B75"><div style="background:#EEF3F2;padding:6px 12px;font-weight:700">「讓客人線上報修」</div><div style="padding:8px 12px">這次先不做。三個月內入口沒有漏過單，客人也已經習慣用電話和 LINE。等上面幾項穩定後再評估。</div></div>
</div>
```

驗收條件有幾個寫法上的重點：

- **寫「怎麼測」，不寫「要好用」。** 「狀態要清楚」沒辦法驗收；「週六下午登記 3 張，週一早上清單上 3 張都在」可以，做的人和驗收的人看到的是同一件事。
- **用真實發生過的情況當測試案例。** 三個月裡的九組重複單、週六下午那六張漏派，都是現成的案例。拿它們來測，比憑空想的情境更接近會出事的地方。
- **明確寫下「這次不做」的東西和理由。** 線上報修沒有被否決，只是排在後面。寫下來，之後有人問「當初為什麼沒做」，有地方可以查。

整理之後，這次真正要做的功能其實很小：

```mermaid caption="改寫後要做的功能（示範情境）：每張單都有狀態；原本沒有紀錄的兩個交接點，改成按一下就留下紀錄"
flowchart TB
    A["登記<br/>電話、LINE、到店都一樣"] --> B["待派工"]
    B -- "助理指派師傅" --> C["已派工"]
    C -- "師傅在手機按完工" --> D["已完工・待請款"]
    D -- "月底請款" --> E["已請款"]
    B -.-> W["每天 08:00 待辦清單<br/>列出所有待派工的單"]
    A -.-> P["同一位客戶 7 天內<br/>有未完工的單<br/>登記時提示"]
    style B fill:#F6E7CC,stroke:#C9861F
    style D fill:#DCEAE7,stroke:#2F7F78
```

一張有狀態的叫修單、一份每天早上的待辦清單、師傅手機上的一顆「完工」按鈕、一個查詢畫面。比一開始想的「客人用的 App 加後台」小很多，也直接對著查到的兩個交接點。

## 第五步：上線之後，用同一支程式驗收

這一步本文沒有實際執行，因為示範情境裡新系統還不存在；以下是做法的說明。

第二步的程式不要丟。新系統上線三個月後，把新系統的叫修單匯出，用同樣的方式再算一次。新系統裡派工時間和完工時間都直接存在單上，不用再去對群組，程式反而更簡單。

這時候，第二步的數字就成了比較的基準：

- 漏派：原本 9 張，目標 0 張。
- 完工沒請款：原本 5 張，目標 0 張。
- 週六 12:00 後登記的單，每 10 張被問進度幾次：原本 12.9 次，目標由老闆決定。

最後一項的目標值，在示範情境裡沒有替老闆決定。系統能做到的是讓助理查得到狀態；客人等不等得住，還要看週末有沒有人派工，那屬於排班，系統沒辦法單獨解決。這種「系統管得到」和「系統管不到」的邊界，在規格裡也要寫清楚，免得上線後才發現大家期待的不一樣。

## 結論

這次的示範裡，老闆想要的是「不會漏單」，說出口的是「線上報修 App」。把現況畫出來、拿三個月的資料一對，漏掉的九張單全部都已經登記進 Excel，問題落在登記之後的派工和完工回報。

- **先問上週那張單怎麼走，別問流程。** 實際走一遍，才看得到例外；漏單通常發生在例外。
- **流程圖指出可疑的地方，資料確認真的出事的地方。** 用平常就在產生的紀錄（Excel、群組匯出）就夠了，程式找出來的每一筆都要回頭查證。
- **數字告訴你在哪裡，人告訴你為什麼。** 問不出原因的，列進「還不知道」。
- **需求寫成驗收條件。** 每一條都寫明怎麼測、什麼算通過，並用真實發生過的情況當測試案例。
- **寫下這次不做的東西和理由，也寫下系統管不到的事。**
- **分析用的程式留下來**，上線後拿同一支程式驗收。

如果你也想做一套新系統或加一個新功能，但還說不太清楚要做什麼，問達工作室可以先陪你把現在的做法畫出來，用手上的舊資料找出問題落在哪，再整理成做的人和驗收的人都看得懂的規格。

> 本文的 C# 分析程式在 Ubuntu 24.04、.NET SDK 8.0.134 實際執行過，文中的執行結果與實際輸出相同。示範用的 Excel 叫修紀錄（CSV）與 LINE 派工群組匯出是另一支腳本產生的虛構資料（未列出），群組匯出格式經過簡化，和 LINE 實際的匯出格式不同。第五步「上線後用同一支程式驗收」沒有實際執行。現況流程、驗收條件與改寫後的功能都屬於示範情境的判斷。
