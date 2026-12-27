---
title: 客人 Email 少打一個 @、連按四次送出，主機兩個核心就滿載 20 秒：舊系統裡的 Email 正則表達式回溯爆炸
date: 2026-12-27
category: 接手舊系統
summary: 一個課程報名網站每隔幾天就有半分鐘全站變慢、CPU 衝到滿，過一下又自己好了。這篇用示範情境重現：客人把 Email 少打一個 @，接手時就在的驗證用了一個有巢狀量詞的正則表達式，29 個字要算 13 秒，連按四次就占滿兩個核心，連帶讓其他人的請求排隊。文中說明怎麼從存取紀錄找到共同點、怎麼用一支小程式掃出系統裡所有會爆的 pattern、四種修法各自擋得住什麼，以及改寫前後怎麼確認判斷結果完全一樣。程式都在沙盒以 .NET 8 實際執行過。
---

一個課程報名網站，客服陸續接到這種回報：「剛剛網站整個很慢，課程列表轉了好幾秒才出來」，可是再問一次，又說現在正常了。主機監控看得到那段時間 CPU 衝到 100%，持續半分鐘左右，然後自己降下來。大約每隔幾天發生一次，時間不固定。

接手的工程師一開始的想法是主機太小，主機商的建議也是升級方案。不過平常 CPU 只有個位數，尖峰時段也沒有比較慢，「偶爾滿載半分鐘」不太像是流量造成的。

以下的系統名稱、Email、時間都是虛構的示範情境。程式在 Ubuntu 24.04 沙盒（2 個 CPU 核心）以 .NET 8（SDK 8.0.134）實際執行；網站用 .NET 內建的 `HttpListener` 寫成一個最小的報名網站代替，使用者的操作用 `curl` 模擬，下面會說明怎麼對應。

## 示範網站：接手時就在的驗證工具

報名網站有兩個網址：`GET /courses` 列出課程，`POST /signup` 送出報名。送出時會先檢查 Email 格式，用的是系統裡一支共用的驗證工具：

```csharp
using System.Text.RegularExpressions;

// 接手時就在的驗證工具（示範用，pattern 為本文虛構情境的寫法）
public static class InputCheck
{
    public static bool IsEmail(string s) =>
        Regex.IsMatch(s, @"^([a-zA-Z0-9]+[._-]?)*[a-zA-Z0-9]+@([a-zA-Z0-9]+[.-]?)*[a-zA-Z0-9]+\.[a-zA-Z]{2,}$");

    public static bool IsMobile(string s) => Regex.IsMatch(s, @"^09\d{8}$");
}
```

網站每處理完一個請求，就寫一行紀錄：時間、方法、路徑、狀態碼、耗時，以及這個請求是在第幾秒開始處理的。處理請求的部分節錄如下：

```csharp
// 節錄：每個請求丟到執行緒集區處理，結束時寫一行紀錄
while (true)
{
    var ctx = await listener.GetContextAsync();
    _ = Task.Run(() => Handle(ctx));
}

void Handle(HttpListenerContext ctx)
{
    var sw = Stopwatch.StartNew();
    var start = t0.Elapsed.TotalSeconds;
    // …（/courses 直接回傳課程；/signup 讀出 email 欄位，呼叫 InputCheck.IsEmail，不合格回 400）
    Console.WriteLine($"[{t0.Elapsed.TotalSeconds,5:F1}s] {ctx.Request.HttpMethod,-4} {path,-9} {status} {sw.ElapsedMilliseconds,6} ms  (開始於 {start:F1}s)");
}
```

## 第一步：把「慢的那半分鐘」重現出來

客服回報的時段裡，報名表單都有人在送出，所以先假設跟報名有關。下面這支腳本模擬兩件事同時發生：有人每 0.5 秒看一次課程列表（代表其他使用者），第 3 秒有一位客人報名，Email 少打了 @，畫面一直沒反應，他就連按了 4 次送出。腳本同時每 2 秒記錄一次網站程式用掉多少 CPU：

```bash
#!/bin/bash
# 模擬：其他人每 0.5 秒看一次課程列表；第 3 秒有一位客人 Email 少打 @，連按 4 次送出
# 用法：./load-sim.sh            （原本的驗證）
#       FIXED=1 ./load-sim.sh    （修正後的驗證）
cd "$(dirname "$0")"; rm -f courses.lat cpu.log
EMAIL="chenyutingtaipei1988gmail.com"
FIXED=$FIXED ./SignupSite/out/SignupSite > site.log & pid=$!
sleep 1
( hz=$(getconf CLK_TCK); prev=0
  while kill -0 $pid 2>/dev/null; do
    cur=$(awk '{print $14+$15}' /proc/$pid/stat 2>/dev/null) || break
    [ $prev -gt 0 ] && echo $(( (cur-prev)*100/hz/2 )) >> cpu.log
    prev=$cur; sleep 2
  done ) & tpid=$!
( for i in $(seq 1 ${ROUNDS:-90}); do
    curl -s -o /dev/null -w "%{time_total}\n" http://localhost:5080/courses >> courses.lat
    sleep 0.5
  done ) & lpid=$!
sleep 3
echo "[模擬] 客人送出 email=$EMAIL，連按 4 次"
for i in 1 2 3 4; do
  curl -s -o /dev/null -w "[模擬] 第 $i 次送出：%{http_code}，等了 %{time_total} 秒\n" \
       -d "email=$EMAIL" http://localhost:5080/signup &
  sleep 0.3
done
wait %3 %4 %5 %6 2>/dev/null
wait $lpid
kill $tpid $pid 2>/dev/null; wait 2>/dev/null
echo "[結果] 課程列表請求 $(wc -l < courses.lat) 次，回應時間："
sort -n courses.lat | awk '{a[NR]=$1} END {printf "  中位數 %.3f 秒、最慢 %.3f 秒、超過 1 秒的 %d 次\n", a[int((NR+1)/2)], a[NR], c} $1>1 {c++}'
echo "[結果] 站台程式 CPU 使用率（每 2 秒取樣，200% = 2 核心全滿）："; sed 's/$/%/' cpu.log | tr '\n' ' '; echo
```

```figure caption="實際執行結果：客人每次送出都等了 16～23 秒才看到「格式不正確」，這段時間兩個核心全滿" width="760"
<div style="font-family:var(--mono);font-size:13px;line-height:1.75;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left;overflow-wrap:anywhere">
<div style="color:#8FA3AD">$ ROUNDS=60 ./load-sim.sh</div>
<div>[模擬] 客人送出 email=chenyutingtaipei1988gmail.com，連按 4 次</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">[模擬] 第 2 次送出：400，等了 16.284261 秒</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">[模擬] 第 3 次送出：400，等了 19.002348 秒</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">[模擬] 第 4 次送出：400，等了 21.025224 秒</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">[模擬] 第 1 次送出：400，等了 23.563129 秒</div>
<div>[結果] 課程列表請求 60 次，回應時間：</div>
<div style="background:rgba(217,164,65,.22);border-left:3px solid #D9A441;margin:0 -12px;padding:0 9px;color:#fff">  中位數 0.001 秒、最慢 6.503 秒、超過 1 秒的 2 次</div>
<div>[結果] 站台程式 CPU 使用率（每 2 秒取樣，200% = 2 核心全滿）：</div>
<div>2% 85% <span style="color:#FFB4A8;font-weight:700">199% 199% 201% 201% 200% 199% 200% 197% 198% 199%</span> 139% 20% 0% 0% 0% 0% 6%</div>
</div>
```

一位客人、一個打錯的 Email，就讓兩個核心滿載超過 20 秒。客人自己最久等了 23 秒多才看到「Email 格式不正確」，其他人看課程列表，最慢的一次等了 6.5 秒。這跟客服描述的「偶爾整個很慢，過一下就好」對得上。

## 第二步：存取紀錄裡，慢的請求有什麼共同點

實際的系統裡沒有這支模擬腳本，能看的是網站的紀錄。把那段時間的紀錄拿出來看：

```figure caption="網站自己的紀錄（節錄）：慢的四筆都是 POST /signup、都回 400；第 3、4 次晚了 2～5 秒才開始處理；課程列表在紀錄裡都是 0～1 ms" width="760"
<div style="font-family:var(--mono);font-size:13px;line-height:1.75;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left;overflow-wrap:anywhere;white-space:pre-wrap"><div>[  0.0s] 啟動（原本的驗證）</div><div>[  4.1s] GET  /courses  200      0 ms  (開始於 4.1s)</div><div style="background:rgba(217,164,65,.22);border-left:3px solid #D9A441;margin:0 -12px;padding:0 9px;color:#fff">[  6.5s] GET  /courses  200      1 ms  (開始於 6.5s)</div><div style="background:rgba(217,164,65,.22);border-left:3px solid #D9A441;margin:0 -12px;padding:0 9px;color:#fff">[ 13.5s] GET  /courses  200      0 ms  (開始於 13.5s)</div><div>[ 14.0s] GET  /courses  200      0 ms  (開始於 14.0s)</div><div style="color:#8FA3AD">　…</div><div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">[ 20.6s] POST /signup   400  16283 ms  (開始於 4.3s)</div><div style="color:#8FA3AD">　…</div><div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">[ 23.6s] POST /signup   400  17112 ms  (開始於 6.5s)</div><div style="color:#8FA3AD">　…</div><div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">[ 25.9s] POST /signup   400  16431 ms  (開始於 9.5s)</div><div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">[ 27.6s] POST /signup   400  23562 ms  (開始於 4.0s)</div></div>
```

這份紀錄有三個線索：

1. **慢的請求全部是 `POST /signup`，而且全部回 400。** 每一筆都要 16～23 秒，同一段時間的課程列表在紀錄裡是 0～1 ms；回 400 代表程式判斷「格式不正確」，所以最可疑的是判斷格式的那一段，也就是驗證。
2. **第 3、4 次送出，晚了 2～5 秒才開始處理。** 對照腳本，這兩次是在 4.6 秒、4.9 秒送出的，紀錄卻寫「開始於 6.5s」「開始於 9.5s」。
3. **課程列表在紀錄裡都是 0～1 ms，用戶端卻等過 6.5 秒。** 在 7.0 秒左右送出的那一次，13.5 秒才開始處理。

第 2、3 點是同一件事：請求在排隊。這台主機有 2 個核心，.NET 執行緒集區的最小工作執行緒數也是 2（本文環境用 `ThreadPool.GetMinThreads` 查到的值）。依 .NET 文件，執行緒數量在最小值以內會隨需要立即建立，超過之後集區可能先等現有的工作做完，不一定馬上加開。前兩次送出把這 2 條都卡在驗證裡，後面進來的請求只能排隊；從這次的紀錄看，大約每隔 2～4 秒才多一條可以用。

```mermaid caption="兩條執行緒都卡在 Email 驗證時，後面的請求只能排隊；紀錄裡的耗時從開始處理才算，排隊的時間看不到"
sequenceDiagram
    participant C as 客人（連按 4 次）
    participant O as 其他使用者
    participant P as 執行緒集區
    C->>P: 第 1、2 次送出
    Note over P: 2 條執行緒都在算 Email 驗證<br/>CPU 200%
    C->>P: 第 3、4 次送出
    O->>P: 看課程列表
    Note over P: 沒有空的執行緒<br/>請求排隊
    P-->>P: 約 2～4 秒加開一條
    P->>O: 課程列表（紀錄：1 ms，實際等了數秒）
    P->>C: 格式不正確（16～23 秒後）
```

這也說明了為什麼只看紀錄裡「耗時最久的請求」容易漏掉線索：被拖慢的課程列表在紀錄裡永遠是 0 ms。要找兇手，看的是同一段時間裡「自己就很慢」的請求，這裡就是那四筆報名。

## 第三步：把驗證拿出來單獨量

懷疑是驗證，就把 `IsEmail` 拿出來，用越來越長、沒有 @ 的英數字串測，看時間怎麼變：

```csharp
static void Grow()
{
    var re = new Regex(@"^([a-zA-Z0-9]+[._-]?)*[a-zA-Z0-9]+@([a-zA-Z0-9]+[.-]?)*[a-zA-Z0-9]+\.[a-zA-Z]{2,}$");
    double prev = 0;
    for (int n = 18; n <= 28; n++)
    {
        var input = new string('a', n);                  // 沒有 @ 的英數字串
        var sw = Stopwatch.StartNew();
        re.IsMatch(input);
        var ms = sw.Elapsed.TotalMilliseconds;
        Console.WriteLine($"{n} 個字 | {ms,9:F1} ms{(prev > 0 ? $" | 是前一個的 {ms / prev:F1} 倍" : "")}");
        prev = ms;
    }
}
```

```figure caption="實際執行結果：每多一個字，時間就加倍；28 個字要 17 秒" width="640"
<div style="font-family:var(--mono);font-size:13px;line-height:1.75;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left;overflow-wrap:anywhere">
<div style="color:#8FA3AD">$ ./RegexCheck grow</div>
<div>18 個字 |      19.3 ms</div>
<div>19 個字 |      37.7 ms | 是前一個的 2.0 倍</div>
<div>20 個字 |      75.1 ms | 是前一個的 2.0 倍</div>
<div>21 個字 |     140.6 ms | 是前一個的 1.9 倍</div>
<div>22 個字 |     264.5 ms | 是前一個的 1.9 倍</div>
<div>23 個字 |     531.3 ms | 是前一個的 2.0 倍</div>
<div>24 個字 |    1056.5 ms | 是前一個的 2.0 倍</div>
<div>25 個字 |    2115.6 ms | 是前一個的 2.0 倍</div>
<div>26 個字 |    4225.0 ms | 是前一個的 2.0 倍</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">27 個字 |    8475.1 ms | 是前一個的 2.0 倍</div>
<div style="background:rgba(176,58,46,.38);border-left:3px solid #E06A5C;margin:0 -12px;padding:0 9px;color:#fff">28 個字 |   16972.9 ms | 是前一個的 2.0 倍</div>
</div>
```

「每多一個字就加倍」是正則表達式回溯爆炸（catastrophic backtracking）的典型樣子。客人打的 `chenyutingtaipei1988gmail.com` 是 29 個字，中間有 `.`，實測要 13 秒左右；一個 26 個字、沒有 @ 的字串要 4 秒；如果有人故意貼一串 40 個字的英數字，照這個倍數算會是好幾個小時（這一點沒有實際跑，是從上面的倍數推算）。

## 為什麼會這樣：分隔字元是「可有可無」

問題在 `@` 前面這一段：

```text
([a-zA-Z0-9]+[._-]?)*[a-zA-Z0-9]+
```

括號裡是「一段英數字，後面可以接一個 `.`、`_` 或 `-`」，整組可以重複。原作者的意思是「用分隔字元隔開的幾段英數字」，可是分隔字元寫成了可有可無（`?`），於是一串連續的英數字，也能被切成好幾段，每一段都算「後面沒接分隔字元」。

以 `abcd` 為例，光是括號這一組，就有這麼多種切法：

```figure caption="同一串 abcd，括號那一組可以切成 8 種；n 個字有 2 的 n−1 次方種，比對失敗時，回溯引擎會把每一種都試過才放棄" width="640"
<div style="font-family:var(--sans);font-size:14px;color:#1B2B3A;background:#F7F5F0;border-radius:10px;padding:18px 20px;line-height:1.6">
<div style="display:grid;grid-template-columns:repeat(4,1fr);gap:8px;font-family:var(--mono);font-size:15px;text-align:center">
<div style="background:#fff;border:1px solid #D9D4C7;border-radius:6px;padding:6px">[abcd]</div>
<div style="background:#fff;border:1px solid #D9D4C7;border-radius:6px;padding:6px">[abc][d]</div>
<div style="background:#fff;border:1px solid #D9D4C7;border-radius:6px;padding:6px">[ab][cd]</div>
<div style="background:#fff;border:1px solid #D9D4C7;border-radius:6px;padding:6px">[ab][c][d]</div>
<div style="background:#fff;border:1px solid #D9D4C7;border-radius:6px;padding:6px">[a][bcd]</div>
<div style="background:#fff;border:1px solid #D9D4C7;border-radius:6px;padding:6px">[a][bc][d]</div>
<div style="background:#fff;border:1px solid #D9D4C7;border-radius:6px;padding:6px">[a][b][cd]</div>
<div style="background:#fff;border:1px solid #D9D4C7;border-radius:6px;padding:6px">[a][b][c][d]</div>
</div>
<div style="margin-top:12px;font-size:13px;color:#5B6770">每個字和下一個字之間，可以「切」或「不切」：4 個字有 3 個縫，2×2×2 = 8 種。字串裡有 @ 而且格式正確時，引擎很快就找到一種成功的切法，完全感覺不到；沒有 @ 時，每一種都會失敗，引擎只好全部試完。</div>
</div>
```

所以平常大家輸入正確的 Email，驗證都在 1 ms 內，測試時也不會發現。只有「長、而且最後不合格」的輸入才會觸發：少打 @、把電話姓名一起貼進 Email 欄、機器人亂填的字串都算。

.NET 的 `Regex.IsMatch` 預設沒有逾時（本文環境印出來是 `InfiniteMatchTimeout`），所以它會一直算到試完為止，這段時間占著一條執行緒、一個核心。

## 第四步：系統裡還有哪些會爆

找到一個之後，接著要問的是「還有沒有別的」。先用 grep 把系統裡所有的正則表達式列出來，C#、Razor 頁面和前端 JavaScript 都要找：

```bash
grep -rnE --include=*.cs --include=*.cshtml --include=*.js 'Regex|RegularExpression|/\^' .
```

```text
./Controllers/CourseAdminController.cs:1:using System.Text.RegularExpressions;
./Controllers/CourseAdminController.cs:5:    static readonly Regex UrlRule = new(@"^(https?://)?([\w-]+\.)+[\w-]+(/[\w\-./?%&=]*)?$");
./Controllers/CourseAdminController.cs:6:    static readonly Regex TagRule = new(@"^(\w+\s?)*$");
./wwwroot/js/signup.js:1:const emailRule = /^([a-zA-Z0-9]+[._-]?)*[a-zA-Z0-9]+@([a-zA-Z0-9]+[.-]?)*[a-zA-Z0-9]+\.[a-zA-Z]{2,}$/;
./Models/SignupForm.cs:5:    [Required, RegularExpression(@"^[\u4e00-\u9fa5A-Za-z ]{1,30}$")]
./Helpers/InputCheck.cs:1:using System.Text.RegularExpressions;
./Helpers/InputCheck.cs:6:        Regex.IsMatch(s, @"^([a-zA-Z0-9]+[._-]?)*[a-zA-Z0-9]+@([a-zA-Z0-9]+[.-]?)*[a-zA-Z0-9]+\.[a-zA-Z]{2,}$");
./Helpers/InputCheck.cs:8:    public static bool IsMobile(string s) => Regex.IsMatch(s, @"^09\d{8}$");
```

（這是本文示範用的虛構原始碼，真實系統通常會多很多筆。）

一個一個用眼睛看，容易漏，也很難說服別人「這個安全」。比較穩的做法是把 pattern 貼進一支小程式，用同一組怪輸入測：前面接幾種常見開頭，中間把一小段字重複 n 次，最後接一個不合格的字，逼引擎把所有切法試完。每一次比對設 1 秒逾時，避免測試程式自己卡住：

```csharp
// 怪輸入：前綴 + 重複片段 n 次 + 結尾（最後一個字故意不合格，逼它把所有拆法試完）
string[] prefixes = { "", "a@", "http://" };
string[] units = { "a", "1", "a.", "a-", "a " };
string[] suffixes = { "!", "" };
int[] lengths = { 12, 16, 20, 24 };

foreach (var (where, p) in patterns)
{
    var re = new Regex(p, RegexOptions.None, TimeSpan.FromSeconds(1));
    string worstShape = ""; double[] worst = new double[lengths.Length];
    foreach (var pre in prefixes) foreach (var u in units) foreach (var suf in suffixes)
    {
        var times = new double[lengths.Length];
        for (int i = 0; i < lengths.Length; i++)
        {
            var input = pre + string.Concat(Enumerable.Repeat(u, lengths[i] / u.Length)) + suf;
            var sw = Stopwatch.StartNew();
            try { re.IsMatch(input); times[i] = sw.Elapsed.TotalMilliseconds; }
            catch (RegexMatchTimeoutException) { for (int j = i; j < times.Length; j++) times[j] = double.PositiveInfinity; break; }
        }
        if (Compare(times, worst) > 0) { worst = times; worstShape = $"\"{pre}\"+\"{u}\"×n+\"{suf}\""; }
        if (worst[^1] < 1) worstShape = "（每一種都在 1ms 內）";
    }
    bool danger = worst[^1] >= 100 || worst[^1] > 10 * Math.Max(worst[^2], 0.01) && worst[^1] > 1;
    // …（輸出一行：位置、最慢的輸入、四種長度的時間、判定）
}
```

```figure caption="實際執行結果（整理成表格，數字未更動）：Email 之外，後台的「標籤」驗證也會爆，這一個之前沒人回報過" width="820"
<div style="font-family:var(--sans);font-size:14px;color:#1B2B3A;background:#F7F5F0;border-radius:10px;padding:18px 20px">
<table style="width:100%;border-collapse:collapse;line-height:1.5">
<thead><tr style="border-bottom:2px solid #1B2B3A;text-align:left">
<th style="padding:6px 8px">位置</th><th style="padding:6px 8px">最慢的輸入</th><th style="padding:6px 8px;text-align:right">n=16</th><th style="padding:6px 8px;text-align:right">n=20</th><th style="padding:6px 8px;text-align:right">n=24</th><th style="padding:6px 8px">判定</th></tr></thead>
<tbody>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(176,58,46,.08)"><td style="padding:6px 8px">InputCheck.cs:6<br>Email</td><td style="padding:6px 8px;font-family:var(--mono);font-size:12.5px">"a@"+"1"×n+"!"</td><td style="padding:6px 8px;text-align:right">13ms</td><td style="padding:6px 8px;text-align:right">201ms</td><td style="padding:6px 8px;text-align:right;color:#B03A2E;font-weight:700">&gt;1 秒</td><td style="padding:6px 8px;color:#B03A2E;font-weight:700">危險</td></tr>
<tr style="border-bottom:1px solid #D9D4C7"><td style="padding:6px 8px">InputCheck.cs:8<br>手機</td><td style="padding:6px 8px;color:#5B6770">每一種都在 1ms 內</td><td style="padding:6px 8px;text-align:right">&lt;1ms</td><td style="padding:6px 8px;text-align:right">&lt;1ms</td><td style="padding:6px 8px;text-align:right">&lt;1ms</td><td style="padding:6px 8px">正常</td></tr>
<tr style="border-bottom:1px solid #D9D4C7"><td style="padding:6px 8px">SignupForm.cs:5<br>姓名</td><td style="padding:6px 8px;color:#5B6770">每一種都在 1ms 內</td><td style="padding:6px 8px;text-align:right">&lt;1ms</td><td style="padding:6px 8px;text-align:right">&lt;1ms</td><td style="padding:6px 8px;text-align:right">&lt;1ms</td><td style="padding:6px 8px">正常</td></tr>
<tr style="border-bottom:1px solid #D9D4C7"><td style="padding:6px 8px">CourseAdminController.cs:5<br>連結</td><td style="padding:6px 8px;color:#5B6770">每一種都在 1ms 內</td><td style="padding:6px 8px;text-align:right">&lt;1ms</td><td style="padding:6px 8px;text-align:right">&lt;1ms</td><td style="padding:6px 8px;text-align:right">&lt;1ms</td><td style="padding:6px 8px">正常</td></tr>
<tr style="background:rgba(176,58,46,.08)"><td style="padding:6px 8px">CourseAdminController.cs:6<br>標籤</td><td style="padding:6px 8px;font-family:var(--mono);font-size:12.5px">""+"a"×n+"!"</td><td style="padding:6px 8px;text-align:right">11ms</td><td style="padding:6px 8px;text-align:right">178ms</td><td style="padding:6px 8px;text-align:right;color:#B03A2E;font-weight:700">&gt;1 秒</td><td style="padding:6px 8px;color:#B03A2E;font-weight:700">危險</td></tr>
</tbody></table>
<div style="margin-top:10px;font-size:13px;color:#5B6770">n 是重複片段的總字數；n=12 時五個 pattern 都在 1ms 內，表格省略。「&gt;1 秒」表示超過測試設定的 1 秒逾時而中止。</div>
</div>
```

標籤的 `^(\w+\s?)*$` 跟 Email 是同一種寫法：空白可有可無，於是一串連續的字可以切成很多段。它只在後台用，碰到的機會比較小，可是後台人員貼一段長文字進標籤欄，一樣會卡住一條執行緒。

這支測試程式抓得到的是「同一段字重複很多次」這一類爆法，不保證抓得到所有寫法。它的用處是把「看起來怪怪的」變成「量得出來」，抓到的一定要修，沒抓到的，pattern 本身有巢狀量詞（括號裡有 `+` 或 `*`，括號外又有 `*` 或 `+`）的，還是要再看一眼。

前端的 `signup.js` 也有同一個 pattern（本文的示範網站沒有接上前端檢查，請求直接送到主機）。拿 Node.js 22 跑同樣的 `chenyutingtaipei1988gmail.com`，實測 678 ms；`a` 重複 30 個再接 `!` 要 872 ms，每多 2 個字約變成 4 倍。如果前端用它在送出前檢查，卡住的會是客人自己的瀏覽器分頁，不會拖慢主機，但客人看到的一樣是「按了沒反應」。瀏覽器裡沒有實際測。

## 四種修法，各擋得住什麼

常見的修法有四種。拿同樣兩個輸入（客人少打 @ 的 29 個字，和一串 254 個字的故意輸入）各量一次：

```csharp
var ways = new (string Name, Func<string, bool> Check)[]
{
    ("原本", s => new Regex(oldP, RegexOptions.None, TimeSpan.FromSeconds(60)).IsMatch(s)),
    ("只加長度上限 254", s => s.Length <= 254 && new Regex(oldP, RegexOptions.None, TimeSpan.FromSeconds(60)).IsMatch(s)),
    ("原本＋逾時 100ms", s => new Regex(oldP, RegexOptions.None, TimeSpan.FromMilliseconds(100)).IsMatch(s)),
    ("改寫 pattern", s => new Regex(newP).IsMatch(s)),
    ("原本＋NonBacktracking", s => new Regex(oldP, RegexOptions.NonBacktracking).IsMatch(s)),
};
```

「原本」這一列為了讓測試跑得完，設了 60 秒逾時；實際系統裡的原本寫法沒有逾時。

```figure caption="實際執行結果（整理成表格，數字未更動）：只加長度上限擋不住；逾時是保險；改寫或 NonBacktracking 才是真的修好" width="820"
<div style="font-family:var(--sans);font-size:14px;color:#1B2B3A;background:#F7F5F0;border-radius:10px;padding:18px 20px">
<table style="width:100%;border-collapse:collapse;line-height:1.5">
<thead><tr style="border-bottom:2px solid #1B2B3A;text-align:left">
<th style="padding:6px 8px">寫法</th><th style="padding:6px 8px;text-align:right">少打 @<br><span style="font-weight:400;font-size:12px">29 字</span></th><th style="padding:6px 8px;text-align:right">故意輸入<br><span style="font-weight:400;font-size:12px">254 字</span></th><th style="padding:6px 8px">說明</th></tr></thead>
<tbody>
<tr style="border-bottom:1px solid #D9D4C7"><td style="padding:6px 8px">原本</td><td style="padding:6px 8px;text-align:right;color:#B03A2E;font-weight:700">13,173.8 ms</td><td style="padding:6px 8px;text-align:right;color:#B03A2E;font-weight:700">60 秒仍未完成</td><td style="padding:6px 8px">實際系統沒有逾時，會一直算下去</td></tr>
<tr style="border-bottom:1px solid #D9D4C7"><td style="padding:6px 8px">只加長度上限 254</td><td style="padding:6px 8px;text-align:right;color:#B03A2E;font-weight:700">13,164.9 ms</td><td style="padding:6px 8px;text-align:right;color:#B03A2E;font-weight:700">60 秒仍未完成</td><td style="padding:6px 8px">26 個字就要 4 秒，254 的上限太寬</td></tr>
<tr style="border-bottom:1px solid #D9D4C7"><td style="padding:6px 8px">原本＋逾時 100ms</td><td style="padding:6px 8px;text-align:right">99.3 ms<br><span style="font-size:12px;color:#5B6770">逾時例外</span></td><td style="padding:6px 8px;text-align:right">99.6 ms<br><span style="font-size:12px;color:#5B6770">逾時例外</span></td><td style="padding:6px 8px">不會卡死，但每次仍燒 0.1 秒 CPU，例外要自己接</td></tr>
<tr style="border-bottom:1px solid #D9D4C7;background:rgba(63,138,92,.10)"><td style="padding:6px 8px">改寫 pattern</td><td style="padding:6px 8px;text-align:right">0.2 ms</td><td style="padding:6px 8px;text-align:right">0.1 ms</td><td style="padding:6px 8px">分隔字元改成一定要有</td></tr>
<tr style="background:rgba(63,138,92,.10)"><td style="padding:6px 8px">原本＋NonBacktracking</td><td style="padding:6px 8px;text-align:right">28.7 ms</td><td style="padding:6px 8px;text-align:right">1.1 ms</td><td style="padding:6px 8px">.NET 7 起提供；含建立物件的時間</td></tr>
</tbody></table>
<div style="margin-top:10px;font-size:13px;color:#5B6770">每一列都在呼叫時才建立 Regex 物件，所以時間包含建立的成本。NonBacktracking 單獨量：建立 25.2 ms，同一個物件第 1 次比對 9.84 ms，第 2 次起 0.01 ms 以下，所以要像下面的修正版一樣存成 static 重複使用。</div>
</div>
```

逐一說明：

- **只加長度上限：擋不住。** Email 一般採用的長度上限是 254 個字元，這個上限該加，但 26 個字就要 4 秒，上限再怎麼合理都太寬。它的作用是限制「最壞能壞到哪裡」，搭配其他修法用。
- **加逾時：保險，算不上修好。** 逾時一到會丟出 `RegexMatchTimeoutException`，呼叫的地方要接住，決定當成「格式不正確」還是回錯誤；而且每個怪輸入仍然要燒滿逾時的時間。順帶一提，本文環境查到 `[RegularExpression]` 這個 attribute 預設有 2000 ms 逾時，直接呼叫 `Regex.IsMatch` 則沒有，同一個 pattern 放在不同地方，行為不一樣。
- **改寫 pattern：根本的修法。** 把「一段英數字，後面可以接分隔字元」改成「一段英數字，之後每個分隔字元後面一定要接英數字」：`[a-zA-Z0-9]+([._-][a-zA-Z0-9]+)*`。這樣一串連續的英數字只有一種切法，失敗時不用回頭重試。
- **NonBacktracking：不改 pattern 也能修。** .NET 7 起提供的 `RegexOptions.NonBacktracking` 不使用回溯，官方文件說明它的執行時間跟輸入長度成正比。限制是不支援 lookaround（`(?=…)`）、反向參考（`\1`）、atomic group 等語法，本文環境實測遇到這些會在建立時丟出 `NotSupportedException`。

## 改寫之前，先確認判斷結果一模一樣

改 pattern 最怕的是「效能修好了，判斷標準也跟著變了」：原本擋得掉的放行，原本可以過的被擋。所以改寫後要跟原本逐筆比對，分兩部分：手挑的例子，和大量隨機產生的短字串（短到原本的 pattern 也能很快跑完）：

```csharp
// 二、隨機產生大量短字串（短到原本的 pattern 也跑得完），三種寫法逐筆比對
var rnd = new Random(20261227);
const string alphabet = "ab1._-@";
int total = 200_000, accepted = 0, diffNew = 0, diffNb = 0;
for (int i = 0; i < total; i++)
{
    var chars = new char[rnd.Next(1, 13)];
    for (int j = 0; j < chars.Length; j++) chars[j] = alphabet[rnd.Next(alphabet.Length)];
    var s = new string(chars) + (rnd.Next(2) == 0 ? ".tw" : "");
    bool o = oldRe.IsMatch(s);
    if (o) accepted++;
    if (newRe.IsMatch(s) != o) diffNew++;
    if (nbRe.IsMatch(s) != o) diffNb++;
}
```

```text
$ ./RegexCheck compare
輸入 | 原本 | 改寫 | NonBacktracking
chen.yuting@gmail.com | 過 | 過 | 過
yt_chen-1988@mail.example.com.tw | 過 | 過 | 過
a@b.co | 過 | 過 | 過
ken.lin@example-shop.tw | 過 | 過 | 過
chenyuting1988gmail.com | 擋 | 擋 | 擋
chen..yuting@gmail.com | 擋 | 擋 | 擋
.chen@gmail.com | 擋 | 擋 | 擋
chen.@gmail.com | 擋 | 擋 | 擋
chen@gmail | 擋 | 擋 | 擋
chen@gmail.c | 擋 | 擋 | 擋
chen@-gmail.com | 擋 | 擋 | 擋
chen@gmail..com | 擋 | 擋 | 擋
chen yuting@gmail.com | 擋 | 擋 | 擋
chen+news@gmail.com | 擋 | 擋 | 擋
陳@gmail.com | 擋 | 擋 | 擋
chen@gmail.com  | 擋 | 擋 | 擋

隨機字串 200,000 筆（原本的 pattern 判定合格 1,133 筆）
  改寫後與原本結果不同：0 筆
  NonBacktracking 與原本結果不同：0 筆
```

三種寫法在 16 個手挑例子和 20 萬筆隨機字串上，結果完全一樣。

表格裡有一筆值得多看一眼：`chen+news@gmail.com` 這種帶 `+` 的地址，有些信箱服務允許，原本的 pattern 會擋掉，改寫後也照樣擋。這是刻意的：這次只修效能，不改規則。要不要讓 `+` 通過，是另一個決定，要先問清楚業務上需不需要，改了也要另外通知。

標籤的 `^(\w+\s?)*$` 用同樣方式改寫成 `^(\w+(\s\w+)*\s?)?$`，再用 20 萬筆隨機字串比對，結果也是 0 筆不同，254 個字的怪輸入 0.8 ms（這段比對程式和上面的寫法相同，文中沒有列出）。

## 修正後的驗證，和再跑一次

修正版把三件事放在一起：長度先擋、pattern 改寫、逾時當保險，並且把 Regex 物件存成 static，只建立一次：

```csharp
using System.Text.RegularExpressions;

// 修正後：長度先擋、pattern 改成沒有巢狀量詞的寫法、再加逾時當保險
public static class InputCheckFixed
{
    static readonly Regex Email = new(
        @"^[a-zA-Z0-9]+([._-][a-zA-Z0-9]+)*@[a-zA-Z0-9]+([.-][a-zA-Z0-9]+)*\.[a-zA-Z]{2,}$",
        RegexOptions.CultureInvariant,
        TimeSpan.FromMilliseconds(100));

    public static bool IsEmail(string s)
    {
        if (s.Length is 0 or > 254) return false;
        try { return Email.IsMatch(s); }
        catch (RegexMatchTimeoutException)
        {
            Console.Error.WriteLine($"[警告] Email 驗證逾時，長度 {s.Length}");
            return false;
        }
    }
}
```

逾時那一段照理不會再發生；萬一以後有人又改出會爆的 pattern，至少每次只燒 0.1 秒，而且紀錄裡會留下警告，不會再是「偶爾卡住半分鐘，沒人知道為什麼」。

同一支模擬腳本，換成修正後的驗證：

```text
$ FIXED=1 ROUNDS=30 ./load-sim.sh
[模擬] 客人送出 email=chenyutingtaipei1988gmail.com，連按 4 次
[模擬] 第 1 次送出：400，等了 0.005935 秒
[模擬] 第 2 次送出：400，等了 0.000902 秒
[模擬] 第 3 次送出：400，等了 0.000822 秒
[模擬] 第 4 次送出：400，等了 0.002305 秒
[結果] 課程列表請求 30 次，回應時間：
  中位數 0.001 秒、最慢 0.014 秒、超過 1 秒的 0 次
[結果] 站台程式 CPU 使用率（每 2 秒取樣，200% = 2 核心全滿）：
2% 4% 4% 2% 0% 0% 8%
```

客人一送出就看到「Email 格式不正確」，自然也不會連按四次；課程列表最慢 0.014 秒，CPU 沒有超過 10%。主機不用升級。

## 排查順序

```mermaid caption="CPU 偶爾滿載、過一下自己好：從紀錄找到驗證，再掃出所有會爆的 pattern"
flowchart TD
    A["CPU 偶爾滿載<br/>過一陣子自己恢復"] --> B["那段時間的紀錄裡<br/>找「自己就很慢」的請求"]
    B --> C{"慢的請求有<br/>共同點嗎？"}
    C -->|"同一個網址、都回 400"| D["把那個網址用到的<br/>驗證拿出來單獨量"]
    C -->|"看不出來"| X["改查排程、外部呼叫<br/>或資料量"]
    D --> E{"輸入每長一點<br/>時間就倍增？"}
    E -->|"是"| F["grep 列出所有 pattern<br/>用怪輸入逐一掃描"]
    E -->|"否"| X
    F --> G["改寫 pattern 或用 NonBacktracking<br/>加長度上限與逾時"]
    G --> H["跟原本逐筆比對<br/>判斷結果要一樣"]
    H --> I["同樣的情境再跑一次"]
```

## 學到什麼

- **CPU 偶爾滿載、自己恢復，先別急著加硬體。** 先找那段時間裡「自己就很慢」的請求有什麼共同點；這個例子是同一個網址、而且都是失敗的請求。
- **紀錄裡的耗時，通常不含排隊的時間。** 被拖慢的請求在紀錄裡可能是 0 ms，用戶端那邊卻等了好幾秒。
- **「每多一個字就加倍」是回溯爆炸的特徵。** 平常的輸入完全正常，只有「長、而且最後不合格」的輸入才會觸發，測試時很難碰到。
- **看到括號裡有 `+`、括號外又有 `*`，分隔字元卻是可有可無，就要小心。** 把分隔字元改成一定要有，或改用 NonBacktracking。
- **`Regex.IsMatch` 預設沒有逾時。** 長度上限和逾時都該加，但它們是保險，pattern 本身還是要修。
- **改 pattern 前後要逐筆比對。** 這次只修效能，規則要不要放寬，另外決定。

如果你的系統也有「偶爾整個很慢、過一下又好了」的狀況，找不到原因、主機商只建議升級，問達工作室可以先從那段時間的紀錄找出共同點，把卡住的那一段程式重現出來，修好之後再用同樣的情境驗證一次。

> 本文的示範網站、模擬腳本與 RegexCheck 的 grow、scan、compare、options 四個指令，都在 Ubuntu 24.04 沙盒（2 個 CPU 核心，.NET SDK 8.0.134）實際執行過；文中的程式碼與執行時相同（標示「節錄」與「…」處為省略），輸出為實際輸出，表格是把輸出整理成表格，數字未更動。網站以 `HttpListener` 代替正式的 Web 伺服器，使用者操作以 `curl` 模擬；每次執行的秒數會有些微差異，例如另一次執行時客人的四次送出分別等了 15.9～22.4 秒。執行緒集區「大約每隔 2～4 秒加開一條」是從本次紀錄觀察到的現象，不同環境與 .NET 版本可能不同。Node.js 的數字以 Node.js 22.24.0 實測，瀏覽器沒有實際測試；40 個字要好幾個小時是從倍數推算，沒有實際執行。Email 的 pattern 與原始碼都是本文虛構的示範寫法；NonBacktracking 從 .NET 7 開始提供、執行時間與輸入長度成正比、不支援的語法，取自 .NET 官方文件，不支援語法的部分另在本文環境實測了 lookahead、反向參考、atomic group、lookbehind 四種。
