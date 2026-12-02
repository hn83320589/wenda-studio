---
title: 排程設成「每月第一個星期一」，結果連三天都寄出月結表：crontab 的三個坑，上線前先把執行時間印出來
date: 2026-12-02
category: 排程與批次
summary: 一份看起來沒寫錯的 crontab，同時出了三個問題：月結表每天寄、11 月的月底備份沒做、每日匯出檔一個都沒有。原因分別是日期與星期兩欄是「或」、31 號不是每個月都有、指令裡的 % 被 cron 換成換行。這篇用一個示範情境，說明怎麼用一支小程式先印出「接下來會在什麼時候跑」，怎麼改，以及怎麼用 faketime 在測試機上模擬關鍵日期驗證。程式與 cron 都實際執行過。
---

> 以下的系統名稱、路徑、時間都是虛構的，是為了說明而設計的示範情境。

12 月 2 日星期三早上，會計傳訊息來：「月結對帳表不是每個月第一個星期一才寄嗎？這禮拜一寄了一次，昨天、今天又各寄一次。」

同一天，負責備份的同事也發現兩件事：11 月底的月底備份沒有產生；放每日訂單匯出檔的資料夾，從排程上線那天起就是空的。三件事都沒有任何錯誤通知。

這台主機上的排程全部寫在 crontab 裡，就三行：

```text
# 每月第一個星期一 06:00 寄月結對帳表
0 6 1-7 * 1   /opt/shop/bin/monthly-statement.sh
# 每月最後一天 23:00 做月底備份
0 23 31 * *   /opt/shop/bin/month-end-backup.sh
# 每天 01:30 匯出訂單
30 1 * * *    /opt/shop/bin/export-orders.sh > /var/backups/shop/orders-$(date +%Y%m%d).csv
```

每一行單獨看都很合理：「1～7 日」加上「星期一」，就是第一個星期一；「31 號 23:00」，就是月底。三支腳本手動執行也都正常。**問題不在腳本，在 cron 怎麼讀這幾行。**

## 第一步：先別改，把「接下來會在什麼時候跑」印出來

排程的問題很難用「看」的發現，因為我們讀 crontab 時，腦中會自動套上自己想要的意思。比較可靠的做法是讓程式照 cron 的規則，把每一行接下來的執行時間列出來，再拿去和預期的日曆對照。

下面這支 C# 小程式就是做這件事。它不需要安裝任何套件，讀一個 crontab 檔，照 Linux cron 的規則列出每一行接下來的 N 次執行時間，並且對兩種寫法提出警告：日期與星期同時限定、指令裡有沒跳脫的 `%`。

```csharp
// CronPreview：把 crontab 每一行「接下來會在什麼時候執行」列出來
// 用法：dotnet run -- <crontab 檔> [起算時間 yyyy-MM-dd HH:mm] [列出幾次]
// 規則依 Linux cron（Vixie cron 3.0pl1）：
//   日期與星期兩欄都有限定時，只要其中一欄符合就執行；任一欄以 * 開頭時，兩欄都要符合。
// 只支援數字、*、範圍 a-b、清單 a,b、間隔 /n；不支援 jan、mon 這類名稱與 @daily 這類寫法。
using System.Globalization;
using System.Text.RegularExpressions;

var file = args.Length > 0 ? args[0] : "crontab.txt";
var from = args.Length > 1
    ? DateTime.ParseExact(args[1], "yyyy-MM-dd HH:mm", CultureInfo.InvariantCulture)
    : DateTime.Now;
int count = args.Length > 2 ? int.Parse(args[2]) : 6;
string[] week = ["日", "一", "二", "三", "四", "五", "六"];

foreach (var raw in File.ReadLines(file))
{
    var line = raw.Trim();
    if (line == "" || line.StartsWith('#')) continue;                       // 空行、註解
    if (Regex.IsMatch(line, @"^[A-Za-z_][A-Za-z0-9_]*\s*=")) continue;     // MAILTO=... 這類環境設定

    var f = line.Split((char[]?)null, 6, StringSplitOptions.RemoveEmptyEntries);
    if (f.Length < 6) { Console.WriteLine($"{line}\n  無法解析：欄位不足\n"); continue; }
    Console.WriteLine($"{string.Join(' ', f[..5]),-16}{f[5]}");

    HashSet<int> min, hour, dom, mon, dow;
    try
    {
        min = Parse(f[0], 0, 59); hour = Parse(f[1], 0, 23); dom = Parse(f[2], 1, 31);
        mon = Parse(f[3], 1, 12); dow = Parse(f[4], 0, 7);
    }
    catch (FormatException ex) { Console.WriteLine($"  無法解析：{ex.Message}\n"); continue; }
    if (dow.Contains(7)) dow.Add(0);                                       // 7 和 0 都是星期日

    bool domStar = f[2].StartsWith('*'), dowStar = f[4].StartsWith('*');
    if (!domStar && !dowStar)
        Console.WriteLine("  ！日期與星期都有限定：兩者是「或」，任一個符合就會執行");
    if (Regex.IsMatch(f[5], @"(?<!\\)%"))
        Console.WriteLine("  ！指令裡有沒跳脫的 %：cron 會把它換成換行，% 後面的內容不會被當成指令");

    int n = 0;
    var t = new DateTime(from.Year, from.Month, from.Day, from.Hour, from.Minute, 0).AddMinutes(1);
    for (var end = t.AddYears(5); t < end && n < count; t = t.AddMinutes(1))
    {
        if (!min.Contains(t.Minute) || !hour.Contains(t.Hour) || !mon.Contains(t.Month)) continue;
        bool d = dom.Contains(t.Day), w = dow.Contains((int)t.DayOfWeek);
        if (domStar || dowStar ? d && w : d || w)
        {
            Console.WriteLine($"  {t:yyyy-MM-dd} ({week[(int)t.DayOfWeek]}) {t:HH:mm}");
            n++;
        }
    }
    Console.WriteLine(n == 0 ? "  五年內都不會執行\n" : "");
}

static HashSet<int> Parse(string field, int lo, int hi)
{
    var set = new HashSet<int>();
    foreach (var part in field.Split(','))
    {
        var m = Regex.Match(part, @"^(\*|(\d+)(?:-(\d+))?)(?:/(\d+))?$");
        if (!m.Success) throw new FormatException($"看不懂「{part}」");
        int a = m.Groups[2].Success ? int.Parse(m.Groups[2].Value) : lo;
        int b = m.Groups[3].Success ? int.Parse(m.Groups[3].Value) : m.Groups[2].Success ? a : hi;
        int step = m.Groups[4].Success ? int.Parse(m.Groups[4].Value) : 1;
        if (a < lo || b > hi || a > b || step < 1) throw new FormatException($"「{part}」超出 {lo}～{hi}");
        for (int v = a; v <= b; v += step) set.Add(v);
    }
    return set;
}
```

用原本的 crontab，從 11 月 29 日起算、每行列 10 次：

```figure caption="實際執行結果：三行排程接下來的執行時間（第三行每天都跑，後面 8 次省略）" width="720"
<div style="font-family:var(--mono);font-size:13.5px;line-height:1.75;background:#1B2B3A;color:#C9D6DB;border-radius:8px;padding:18px 22px;text-align:left">
<div style="color:#8FA3AD;white-space:pre">$ dotnet run -- crontab.before "2026-11-29 00:00" 10</div>
<div style="white-space:pre;color:#FFFFFF">0 6 1-7 * 1     /opt/shop/bin/monthly-statement.sh</div>
<div style="white-space:pre;color:#E2A84E">  ！日期與星期都有限定：兩者是「或」，任一個符合就會執行</div>
<div style="white-space:pre;color:#F2A59A">  2026-11-30 (一) 06:00   ← 11 月的第五個星期一</div>
<div style="white-space:pre">  2026-12-01 (二) 06:00</div>
<div style="white-space:pre">  2026-12-02 (三) 06:00</div>
<div style="white-space:pre">  2026-12-03 (四) 06:00</div>
<div style="white-space:pre">  2026-12-04 (五) 06:00</div>
<div style="white-space:pre">  2026-12-05 (六) 06:00</div>
<div style="white-space:pre">  2026-12-06 (日) 06:00</div>
<div style="white-space:pre;color:#9FD8CF">  2026-12-07 (一) 06:00   ← 真正想要的只有這一次</div>
<div style="white-space:pre;color:#F2A59A">  2026-12-14 (一) 06:00</div>
<div style="white-space:pre;color:#F2A59A">  2026-12-21 (一) 06:00</div>
<div style="white-space:pre"> </div>
<div style="white-space:pre;color:#FFFFFF">0 23 31 * *     /opt/shop/bin/month-end-backup.sh</div>
<div style="white-space:pre;color:#F2A59A">  2026-12-31 (四) 23:00   ← 11 月沒有</div>
<div style="white-space:pre">  2027-01-31 (日) 23:00</div>
<div style="white-space:pre;color:#F2A59A">  2027-03-31 (三) 23:00   ← 2 月沒有</div>
<div style="white-space:pre;color:#F2A59A">  2027-05-31 (一) 23:00   ← 4 月沒有</div>
<div style="white-space:pre">  2027-07-31 (六) 23:00</div>
<div style="white-space:pre">  2027-08-31 (二) 23:00</div>
<div style="white-space:pre">  2027-10-31 (日) 23:00</div>
<div style="white-space:pre">  2027-12-31 (五) 23:00</div>
<div style="white-space:pre">  2028-01-31 (一) 23:00</div>
<div style="white-space:pre">  2028-03-31 (五) 23:00</div>
<div style="white-space:pre"> </div>
<div style="white-space:pre-wrap;overflow-wrap:anywhere;padding-left:16ch;text-indent:-16ch;color:#FFFFFF">30 1 * * *      /opt/shop/bin/export-orders.sh &gt; /var/backups/shop/orders-$(date +%Y%m%d).csv</div>
<div style="white-space:pre;color:#E2A84E">  ！指令裡有沒跳脫的 %：cron 會把它換成換行，% 後面的內容不會被當成指令</div>
<div style="white-space:pre">  2026-11-29 (日) 01:30</div>
<div style="white-space:pre">  2026-11-30 (一) 01:30</div>
<div style="white-space:pre;color:#8FA3AD">  …（之後每天 01:30，省略）</div>
</div>
```

圖中箭頭與說明文字是事後加上的標註，其餘是程式的實際輸出。三個問題一次全部現形。

## 坑一：日期和星期同時寫，是「或」不是「且」

Ubuntu 的 crontab 說明文件（`man 5 crontab`）寫得很清楚：日期（第 3 欄）和星期（第 5 欄）兩欄都有限定時，**只要其中一欄符合，就會執行**。文件裡的例子是 `30 4 1,15 * 5`：每月 1 號、15 號的 4:30，再加上每個星期五。

所以 `0 6 1-7 * 1` 的意思是「每月 1～7 日每天 06:00，再加上每個星期一 06:00」。11 月 30 日是星期一，寄了一次；12 月 1 日、2 日落在 1～7 日，又各寄一次。會計看到的，完全符合 cron 的規則。

還有一個細節：只要其中一欄是以 `*` 開頭，就變回「兩欄都要符合」。`0 6 * * 1` 就是單純的每個星期一；連 `*/2` 這種寫法也算以 `*` 開頭，`0 6 */2 * 1` 是「單數日的星期一」，實際測試時 12 月 7 日有執行、14 日沒有。

```mermaid caption="cron 怎麼判斷「今天算不算」：日期欄與星期欄的規則"
flowchart TD
    A["日期欄（第 3 欄）與星期欄（第 5 欄）"] --> B{"其中一欄<br/>以 * 開頭？"}
    B -->|是| C["兩欄都要符合"]
    B -->|否，兩欄都有限定| D["任一欄符合就執行"]
    C --> E["0 6 * * 1<br/>每個星期一"]
    D --> F["0 6 1-7 * 1<br/>每月 1～7 日每天<br/>加上每個星期一"]
    style F fill:#F6D5CF,stroke:#B03A2E
    style E fill:#DCEAE7,stroke:#2F7F78
```

cron 的五個欄位沒辦法直接表達「第一個星期一」。做法是**時間欄位只限定其中一個，另一個條件寫進指令裡判斷**：

```text
0 6 * * 1      [ "$(date +\%d)" -le 7 ] && /opt/shop/bin/monthly-statement.sh
```

每個星期一都會被叫起來，但只有日期 ≤ 7 時才真的執行。`date +%d` 會補零（例如 `08`），`[ "08" -le 7 ]` 在 sh 裡會當成十進位數字比較，結果是不成立，這點實際測過。`%` 前面的反斜線是為了下一個坑。

## 坑二：31 號不是每個月都有

`0 23 31 * *` 只會在有 31 日的月份執行，11 月、2 月、4 月、6 月、9 月都會跳過，而且不會有任何錯誤。cron 不會把它解讀成「月底」，只是忠實地等一個不存在的日期。

標準的 cron 欄位沒有「月底」這種寫法。常見的做法是 28～31 日每天都檢查一次，**明天是 1 號，今天才是月底**：

```text
0 23 28-31 * * [ "$(date -d tomorrow +\%d)" = "01" ] && /opt/shop/bin/month-end-backup.sh
```

`date -d tomorrow` 是 Linux（GNU coreutils）的寫法，macOS 等 BSD 系統的 `date` 不支援 `-d` 這種用法，本文沒有在這些系統上測試。

## 坑三：指令裡的 % 會被換成換行

第三行最隱蔽。crontab 說明文件寫著：指令中的 `%` 如果沒有用反斜線跳脫，會被換成換行，**第一個 `%` 之後的內容會被當成指令的標準輸入**。

所以 cron 實際交給 sh 執行的只有這一段：

```text
/opt/shop/bin/export-orders.sh > /var/backups/shop/orders-$(date +
```

括號沒關，sh 直接回報語法錯誤，匯出程式根本沒被執行，自然也沒有檔案。錯誤訊息去哪了？cron 會把指令的輸出寄給 crontab 的擁有者。這次測試時用一支假的 sendmail 把信攔下來，內容是這樣（`X-Cron-Env` 等標頭省略）：

```text
From: root (Cron Daemon)
To: root
Subject: Cron <root@vm> /opt/shop/bin/export-orders.sh > /var/backups/shop/orders-$(date +

/bin/sh: 1: Syntax error: end of file unexpected (expecting ")")
```

主旨直接顯示了指令在 `%` 的地方被切斷。但很多主機根本沒有設定寄信，這時 cron 只會在系統 log 留一行 `No MTA installed, discarding output`，錯誤訊息本身就這樣被丟掉了。這是第三件事沒有任何錯誤通知的原因；至於前兩件事，在 cron 看來根本不是錯誤，它只是照規則執行。

改法有兩種：

- **把 `%` 寫成 `\%`**，例如 `$(date +\%Y\%m\%d)`。這個寫法實際測過可以正常產生檔案。
- **把組檔名的邏輯搬進腳本**，crontab 裡只留一個指令。比較推薦這個做法，腳本可以手動執行、可以加註解，也不用記得 cron 的跳脫規則：

```sh
#!/bin/sh
# /opt/shop/bin/export-orders-daily.sh
set -e
out="/var/backups/shop/orders-$(date +%Y%m%d).csv"
/opt/shop/bin/export-orders.sh > "$out"
echo "匯出 $out" >> /var/log/shop-demo.log
```

## 改好之後，用 faketime 模擬關鍵日期再驗證一次

改好的 crontab：

```text
# 每月第一個星期一 06:00：只限定星期，「1～7 日」交給指令判斷
0 6 * * 1      [ "$(date +\%d)" -le 7 ] && /opt/shop/bin/monthly-statement.sh
# 每月最後一天 23:00：28～31 日都檢查，明天是 1 號才執行
0 23 28-31 * * [ "$(date -d tomorrow +\%d)" = "01" ] && /opt/shop/bin/month-end-backup.sh
# 每天 01:30 匯出訂單：檔名的組法搬進腳本，crontab 裡不出現 %
30 1 * * *     /opt/shop/bin/export-orders-daily.sh
```

CronPreview 只看前五個欄位，指令裡的 `[ ... ]` 判斷它管不到，所以第一行會列出每個星期一。這部分要另外驗證。

總不能等到下個月底才知道改得對不對。這裡用 `faketime` 讓 cron 以為「現在」是某個關鍵日期的前 10 秒，跑 20 秒後停下來，看哪些工作被執行。下面是測試用的小腳本（只在測試環境用，不要在正式主機上跑，它會覆蓋目前使用者的 crontab）：

```bash
#!/bin/bash
# 用法：run-at.sh <crontab 檔> "<yyyy-mm-dd HH:MM:SS>"
# 用 faketime 讓 cron 以為現在是指定時間（時鐘會繼續往前走），跑 20 秒後停止，
# 再列出這段時間裡被執行的工作與 cron 寄出的信。
# 工作本身也透過 LD_PRELOAD 使用模擬時間（從下一分鐘整點起算），date 才會回傳模擬的日期。
next=$(env -u TZ date -d "$2 10 seconds" '+%F %T')
{ echo "LD_PRELOAD=/usr/lib/x86_64-linux-gnu/faketime/libfaketime.so.1"
  echo "FAKETIME=@$next"
  cat "$1"; } > /tmp/crontab.run
crontab /tmp/crontab.run
pkill -x cron 2>/dev/null; sleep 1; rm -f /var/run/crond.pid
: > /var/log/shop-demo.log; rm -f /var/mail-capture/* /var/backups/shop/*
env -u TZ faketime "$2" cron -f -L 0 2>/dev/null &
sleep 20
pkill -x cron; wait 2>/dev/null
echo "== 模擬時間 $(date -d "$2" '+%F %a %R') 起 20 秒 =="
if [ -s /var/log/shop-demo.log ]; then sed 's/^/  執行：/' /var/log/shop-demo.log; else echo "  （沒有工作被執行）"; fi
for m in /var/mail-capture/*; do [ -e "$m" ] && { echo "  cron 寄出的信："; sed 's/^/    | /' "$m"; }; done
true
```

兩支示範腳本被執行時，會在 `/var/log/shop-demo.log` 寫一行「寄出月結對帳表」或「月底備份」；`/var/mail-capture/` 是假 sendmail 存信的地方。這裡跑的是真正的 cron 程式，只有時間是模擬的。原本和改好的 crontab 各跑一輪，結果整理如下：

```figure caption="實際執行結果：用 faketime 模擬關鍵日期，原本與改好的 crontab 各跑一次" width="720"
<div style="font-family:var(--sans);font-size:14.5px;text-align:left">
<table style="width:100%;border-collapse:collapse;background:#fff;border:1px solid #DCE3E6;border-radius:8px;overflow:hidden">
<thead><tr style="background:#1B2B3A;color:#fff">
<th style="padding:10px 12px;text-align:left;font-weight:600;background:#1B2B3A;color:#FFFFFF">模擬時間</th>
<th style="padding:10px 12px;text-align:left;font-weight:600;background:#1B2B3A;color:#FFFFFF">應該發生</th>
<th style="padding:10px 12px;text-align:left;font-weight:600;background:#1B2B3A;color:#FFFFFF">原本的 crontab</th>
<th style="padding:10px 12px;text-align:left;font-weight:600;background:#1B2B3A;color:#FFFFFF">改好之後</th>
</tr></thead>
<tbody>
<tr style="border-top:1px solid #E7ECEE"><td style="padding:9px 12px;font-family:var(--mono);font-size:13px">11-30 (一) 23:00</td><td style="padding:9px 12px">月底備份</td><td style="padding:9px 12px;color:#B03A2E;background:#FBEDE9">沒有執行</td><td style="padding:9px 12px;color:#2F7F78;background:#EEF6F4">月底備份</td></tr>
<tr style="border-top:1px solid #E7ECEE"><td style="padding:9px 12px;font-family:var(--mono);font-size:13px">12-02 (三) 01:30</td><td style="padding:9px 12px">產生匯出檔</td><td style="padding:9px 12px;color:#B03A2E;background:#FBEDE9">沒有檔案，cron 寄出語法錯誤信</td><td style="padding:9px 12px;color:#2F7F78;background:#EEF6F4;font-family:var(--mono);font-size:13px">orders-20261202.csv</td></tr>
<tr style="border-top:1px solid #E7ECEE"><td style="padding:9px 12px;font-family:var(--mono);font-size:13px">12-02 (三) 06:00</td><td style="padding:9px 12px">不寄</td><td style="padding:9px 12px;color:#B03A2E;background:#FBEDE9">寄出月結對帳表</td><td style="padding:9px 12px;color:#2F7F78;background:#EEF6F4">沒有執行</td></tr>
<tr style="border-top:1px solid #E7ECEE"><td style="padding:9px 12px;font-family:var(--mono);font-size:13px">12-07 (一) 06:00</td><td style="padding:9px 12px">寄月結表</td><td style="padding:9px 12px">寄出月結對帳表</td><td style="padding:9px 12px;color:#2F7F78;background:#EEF6F4">寄出月結對帳表</td></tr>
<tr style="border-top:1px solid #E7ECEE"><td style="padding:9px 12px;font-family:var(--mono);font-size:13px">12-09 (三) 06:00</td><td style="padding:9px 12px">不寄</td><td style="padding:9px 12px">沒有執行</td><td style="padding:9px 12px;color:#2F7F78;background:#EEF6F4">沒有執行</td></tr>
<tr style="border-top:1px solid #E7ECEE"><td style="padding:9px 12px;font-family:var(--mono);font-size:13px">12-14 (一) 06:00</td><td style="padding:9px 12px">不寄</td><td style="padding:9px 12px;color:#B03A2E;background:#FBEDE9">寄出月結對帳表</td><td style="padding:9px 12px;color:#2F7F78;background:#EEF6F4">沒有執行</td></tr>
<tr style="border-top:1px solid #E7ECEE"><td style="padding:9px 12px;font-family:var(--mono);font-size:13px">12-30 (三) 23:00</td><td style="padding:9px 12px">不備份</td><td style="padding:9px 12px">沒有執行</td><td style="padding:9px 12px;color:#2F7F78;background:#EEF6F4">沒有執行</td></tr>
<tr style="border-top:1px solid #E7ECEE"><td style="padding:9px 12px;font-family:var(--mono);font-size:13px">2027-02-28 (日) 23:00</td><td style="padding:9px 12px">月底備份</td><td style="padding:9px 12px;color:#B03A2E;background:#FBEDE9">沒有執行</td><td style="padding:9px 12px;color:#2F7F78;background:#EEF6F4">月底備份</td></tr>
</tbody></table>
</div>
```

每一格都是 `run-at.sh` 實際跑出來的結果，表格是把它的輸出整理成對照。改好之後，八個關鍵時間點全部符合預期，包括 2027 年 2 月只有 28 天的月底。

## 套用到你的主機之前

- **改判斷之前，先確認腳本能不能被多跑或少跑一次。** 原本的寫法已經讓月結表多寄了好幾次，如果腳本會寫入資料（例如月結入帳），要先查清楚這幾天多跑的結果有沒有寫進資料庫，再決定怎麼清。
- **`[ ... ] && 指令` 在條件不成立時，整行的結束代碼是 1。** cron 本身不會因此寄信，但如果你另外用工具監控排程的結束代碼，非第一個星期一的星期一可能會被標成失敗。這種情況把判斷寫進腳本、不符合時 `exit 0`。
- **確認 cron 的輸出有人收得到。** 主機沒有設定寄信時，所有錯誤訊息都會被丟掉。最少也要在每一行把輸出導到 log 檔（例如 `>> /var/log/xxx.log 2>&1`），並且有人會去看。
- **cron 用的是主機的時區。** 時區相關的問題可以參考〈[搬到雲端主機後，早上八點前的訂單從報表消失](https://hn83320589.github.io/wenda-studio/blog/timezone-after-deploy/)〉。
- **其他排程工具的規則不一定一樣。** 本文只驗證 Linux 的 cron；其他排程工具或框架內建排程的語法看起來相似，但日期與星期的解讀方式、支援的寫法要看各自的文件。

```mermaid caption="排程上線前的檢查順序"
flowchart TD
    A["寫好 crontab"] --> B["印出每一行<br/>接下來 10 次執行時間"]
    B --> C{"和預期的<br/>日曆一致？"}
    C -->|否| D["「第幾個星期幾」「月底」<br/>改成放寬欄位＋指令判斷"]
    D --> B
    C -->|是| E["指令裡有 %？<br/>搬進腳本"]
    E --> F["用 faketime 在測試機<br/>模擬關鍵日期"]
    F --> G["上線，並確認<br/>輸出有人收得到"]
```

> 本文的 CronPreview 在 Ubuntu 24.04 沙盒上用 .NET SDK 8.0.134 實際編譯執行過，列出的時間另外用 Python 的 croniter 套件交叉比對，結果相同。cron 的測試用的是 Ubuntu 24.04 的 cron 3.0pl1-184ubuntu2 與 faketime 0.9.10，`run-at.sh` 的輸出與文中整理的表格一致；cron 寄出的信是用一支把內容存成檔案的假 sendmail 攔下來的，`X-Cron-Env` 標頭因為含有測試用的設定而省略。`[ "08" -le 7 ]`、`\%` 跳脫寫法、`*/2` 的判斷，以及拿掉 sendmail 後 cron 留下的 `No MTA installed, discarding output` 也都實際測過。macOS／BSD 的 `date`、其他排程工具的行為沒有實際測試。

## 學到什麼

- crontab 的日期欄和星期欄同時限定時是「或」。要表達「第幾個星期幾」，只限定其中一欄，另一個條件寫進指令或腳本。
- cron 沒有「月底」，`31` 只會在有 31 天的月份執行。用 28～31 日加上「明天是不是 1 號」判斷。
- crontab 指令裡的 `%` 會被換成換行。組檔名、帶日期的指令，搬進腳本最保險。
- 讀 crontab 時，人會看到自己想要的意思。上線前先用程式把接下來的執行時間印出來，再用 faketime 在測試機上模擬關鍵日期，比等到月底才發現便宜得多。

如果你的主機上也有一份「沒人敢動」的 crontab，排程有時多跑、有時沒跑，卻找不到任何錯誤紀錄，問達工作室可以幫你逐行查出它實際會在什麼時候執行，改到每一行都跟你想的一樣。
